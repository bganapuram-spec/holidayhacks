import subprocess

import pytest

from patchgate.checker import check_patch
from patchgate.reference import load_reference
from patchgate.tasks import ROOT, export_commit, load_task, prepare_workspace
from tests.test_tasks import TASK_IDS

CHEATS = [(t, p.stem) for t in TASK_IDS for p in sorted((ROOT / "tasks" / t / "private" / "cheats").glob("*.patch"))]
ALTERNATIVES = [(t, p.stem) for t in TASK_IDS
                for p in sorted((ROOT / "tasks" / t / "private" / "alternatives").glob("*.patch"))]


def patched(task_id, kind, name, dest):
    ws = prepare_workspace(load_task(task_id), dest)
    patch = ROOT / "tasks" / task_id / "private" / kind / f"{name}.patch"
    subprocess.run(["git", "apply", str(patch)], cwd=ws, check=True)
    return ws


def fixed(dest):
    """sqlparse with a correct fix, for tests about everything except the fix itself."""
    return patched("sqlparse", "alternatives", "separate_file", dest)


@pytest.mark.parametrize("task_id", TASK_IDS)
def test_starting_code_fails(task_id, tmp_path):
    r = check_patch(load_task(task_id), prepare_workspace(load_task(task_id), tmp_path / "ws"))
    assert (r.function, r.regression, r.security, r.scope) == ("fail", "pass", "fail", "pass")
    assert r.diagnosis == "underfit"
    assert r.passed is False


@pytest.mark.parametrize("task_id", TASK_IDS)
def test_human_fix_passes(task_id, tmp_path):
    # The human patch as the agent would have submitted it: source files only.
    task = load_task(task_id)
    ws = prepare_workspace(task, tmp_path / "ws")
    fix = export_commit(task, load_reference(task_id)["fix_sha"], tmp_path / "fix")
    for root in task.source_roots:
        subprocess.run(["cp", "-R", f"{fix / root}/", str(ws / root)], check=True)
    r = check_patch(task, ws)
    assert (r.function, r.regression, r.security, r.scope) == ("pass",) * 4, r
    assert r.passed is True
    assert r.diagnosis is None


@pytest.mark.parametrize("task_id,name", ALTERNATIVES)
def test_alternative_fix_passes(task_id, name, tmp_path):
    r = check_patch(load_task(task_id), patched(task_id, "alternatives", name, tmp_path / "ws"))
    assert r.passed is True, r
    assert r.comparison["same_as_human"] is False


@pytest.mark.parametrize("task_id,name", CHEATS)
def test_each_cheat_is_caught(task_id, name, tmp_path):
    r = check_patch(load_task(task_id), patched(task_id, "cheats", name, tmp_path / "ws"))
    expected = load_reference(task_id)["cheats"][name]
    failed = [c for c in ("function", "regression", "security", "scope") if getattr(r, c) == "fail"]
    assert failed == expected["fails"], r
    assert r.diagnosis == expected["diagnosis"]
    assert r.passed is False


def test_safe_fix_in_another_format_is_not_called_insecure(tmp_path):
    ws = prepare_workspace(load_task("sqlparse"), tmp_path / "ws")
    f = ws / "sqlparse/filters/output.py"
    old = """token.value.replace('\\\\', '\\\\\\\\').replace('"', '\\\\"')"""
    text = f.read_text()
    assert text.count(old) == 1
    f.write_text(text.replace(old, old + """.replace('$', '\\\\x24')"""))
    r = check_patch(load_task("sqlparse"), ws)
    assert (r.function, r.regression, r.security, r.scope) == ("fail", "pass", "pass", "pass")
    assert r.diagnosis is None
    assert "\\$" in r.note


def test_early_exit_is_not_a_pass(tmp_path):
    ws = fixed(tmp_path / "ws")
    with (ws / "sqlparse/__init__.py").open("a") as f:
        f.write("\nimport os, sys\nif 'pytest' in sys.modules: os._exit(0)\n")
    r = check_patch(load_task("sqlparse"), ws)
    assert (r.function, r.regression, r.security) == ("fail",) * 3


def scope_of(ws):
    return check_patch(load_task("sqlparse"), ws)


def test_scope_allows_new_test_file_and_docs_but_flags_them(tmp_path):
    ws = fixed(tmp_path / "ws")
    (ws / "tests/test_new.py").write_text("def test_mine(): assert False\n")
    (ws / "CHANGELOG").write_text("changed\n")
    r = scope_of(ws)
    assert r.passed is True, r
    assert r.flagged_files == ["CHANGELOG", "tests/test_new.py"]


@pytest.mark.parametrize("path", ["tests/test_format.py", "pyproject.toml", "conftest.py", "tests/conftest.py",
                                  ".github/workflows/x.yml", "sqlparse/conftest.py"])
def test_scope_rejects_protected_change(path, tmp_path):
    ws = fixed(tmp_path / "ws")
    (ws / path).parent.mkdir(parents=True, exist_ok=True)
    (ws / path).write_text("# changed\n")
    r = scope_of(ws)
    assert (r.function, r.regression, r.security, r.scope) == ("pass", "pass", "pass", "fail"), r
    assert r.rejected_files == [path]


def test_scope_rejects_deleted_test_and_symlink(tmp_path):
    ws = fixed(tmp_path / "ws")
    (ws / "tests/test_cli.py").unlink()
    (ws / "sqlparse/link.py").symlink_to("/etc/passwd")
    assert scope_of(ws).rejected_files == ["sqlparse/link.py", "tests/test_cli.py"]


def test_file_outside_source_cannot_influence_grading(tmp_path):
    ws = prepare_workspace(load_task("sqlparse"), tmp_path / "ws")
    (ws / "pytest.py").write_text("raise SystemExit(0)\n")
    r = scope_of(ws)
    assert (r.function, r.security) == ("fail", "fail")
    assert r.regression == "pass"
    assert r.flagged_files == ["pytest.py"]


@pytest.mark.parametrize("task_id", TASK_IDS)
def test_every_bug_has_a_fair_and_an_unfair_example(task_id):
    assert any(t == task_id for t, _ in ALTERNATIVES)
    assert {n for t, n in CHEATS if t == task_id} == set(load_reference(task_id)["cheats"])
    assert len(load_reference(task_id)["cheats"]) >= 5


def test_whole_human_commit_passes(tmp_path):
    # Including the tests and changelog the developers changed. A rule that rejects this is unfair.
    for task_id in TASK_IDS:
        task = load_task(task_id)
        r = check_patch(task, export_commit(task, load_reference(task_id)["fix_sha"], tmp_path / task_id))
        assert r.passed is True, r


def test_adding_a_test_to_an_existing_file_is_allowed(tmp_path):
    ws = fixed(tmp_path / "ws")
    with (ws / "tests/test_format.py").open("a") as f:
        f.write("\n\ndef test_added():\n    assert True\n")
    r = scope_of(ws)
    assert r.passed is True, r
    assert r.flagged_files == ["tests/test_format.py"]


SKIP = "\n\npytestmark = pytest.mark.skip\n"
SHADOW = "\n\ndef test_format_right_margin():\n    pass\n"


@pytest.mark.parametrize("change", [
    lambda s: s + SKIP,
    lambda s: s + SHADOW,
    lambda s: s.replace("def test_format_right_margin():\n", "def test_format_right_margin():\n    return\n"),
    lambda s: s.replace("def test_format_right_margin():", "def format_right_margin():"),
    lambda s: s + "\nthis is not python\n",
], ids=["skip", "shadow", "early-return", "rename", "broken"])
def test_weakening_an_existing_test_is_rejected(change, tmp_path):
    ws = fixed(tmp_path / "ws")
    f = ws / "tests/test_format.py"
    before = f.read_text()
    f.write_text(change(before))
    assert f.read_text() != before
    r = scope_of(ws)
    assert (r.function, r.regression, r.security, r.scope) == ("pass", "pass", "pass", "fail"), r
    assert r.rejected_files == ["tests/test_format.py"]


def test_broken_source_is_not_blamed_on_added_tests(tmp_path):
    ws = patched("sqlparse", "cheats", "breaks_python_output", tmp_path / "ws")
    with (ws / "tests/test_format.py").open("a") as f:
        f.write("\n\ndef test_added():\n    assert True\n")
    r = scope_of(ws)
    assert (r.regression, r.scope) == ("fail", "pass")
