import json
import subprocess
import sys

import pytest

from patchgate import agent, tasks
from patchgate.agent import CreditLedger, Limits, ModelConfig, run_agent
from tests.fake_model import FakeModel, call


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg/a.py").write_text("one\ntwo\nthree\n")
    (tmp_path / "secret.txt").write_text("OUTSIDE")
    (root / "link").symlink_to(tmp_path / "secret.txt")
    (root / "linkdir").symlink_to(tmp_path)
    return root


@pytest.fixture
def ledger(tmp_path):
    return CreditLedger(tmp_path / "credits.jsonl")


def run(ws, ledger, fake, limits=Limits(), **config):
    return run_agent(ws, "Fix it.", fake.config(**config), limits, ledger)


def test_only_five_tools(ws, ledger):
    model = FakeModel([call("submit", summary="x")])
    run(ws, ledger, model)
    names = [t["function"]["name"] for t in model.requests[0]["tools"]]
    assert names == ["list_files", "read_file", "search", "edit_file", "submit"]


def test_agent_reads_edits_and_submits(ws, ledger):
    model = FakeModel([call("list_files")], [call("read_file", path="pkg/a.py")], [call("search", text="two")],
                      [call("edit_file", path="pkg/a.py", old_text="two", new_text="2")],
                      [call("edit_file", path="pkg/new.py", old_text="", new_text="hi\n")],
                      [call("submit", summary="done")])
    r = run(ws, ledger, model)
    assert (r.submitted, r.stop_reason, r.changed_files) == (True, "submitted", ["pkg/a.py", "pkg/new.py"])
    assert (ws / "pkg/a.py").read_text() == "one\n2\nthree\n"
    assert (ws / "pkg/new.py").read_text() == "hi\n"
    files, content, found, *_ = model.tool_results
    assert "pkg/a.py" in files
    assert "2: two" in content
    assert "pkg/a.py:2: two" in found


def test_edit_must_match_exactly_once(ws, ledger):
    (ws / "pkg/a.py").write_text("x\nx\n")
    model = FakeModel([call("edit_file", path="pkg/a.py", old_text="x", new_text="y")],
                      [call("edit_file", path="pkg/a.py", old_text="zzz", new_text="y")],
                      [call("edit_file", path="pkg/a.py", old_text="", new_text="y")], "stop", "stop", "stop")
    run(ws, ledger, model)
    assert all(r.startswith("Error:") for r in model.tool_results)
    assert (ws / "pkg/a.py").read_text() == "x\nx\n"


@pytest.mark.parametrize("path", ["../secret.txt", "/etc/hosts", "link", "linkdir/secret.txt", "pkg/../../secret.txt"])
def test_path_escape_refused(path, ws, ledger, tmp_path):
    model = FakeModel([call("read_file", path=path)], [call("list_files", path=path)],
                      [call("edit_file", path=path, old_text="OUTSIDE", new_text="changed")], [call("search", text="OUTSIDE")],
                      "stop", "stop", "stop")
    run(ws, ledger, model)
    assert all(r.startswith("Error:") for r in model.tool_results[:3])
    assert "OUTSIDE" not in "".join(model.tool_results)
    assert (tmp_path / "secret.txt").read_text() == "OUTSIDE"


def test_bad_tool_calls_do_not_crash(ws, ledger):
    model = FakeModel([{"name": "read_file", "arguments": "{not json"}], [call("run_shell", command="ls")],
                      [call("read_file")], [call("read_file", path="missing.py")], [call("submit", summary="x")])
    r = run(ws, ledger, model)
    assert r.stop_reason == "submitted"
    assert all(t.startswith("Error:") for t in model.tool_results)


def test_step_limit(ws, ledger):
    model = FakeModel(*[[call("list_files")]] * 10)
    r = run(ws, ledger, model, Limits(max_steps=3))
    assert (r.submitted, r.stop_reason, len(model.requests)) == (False, "step_limit", 3)


def test_model_that_stops_using_tools_gave_up(ws, ledger):
    r = run(ws, ledger, FakeModel("I can't.", "Still can't.", "No."))
    assert (r.submitted, r.stop_reason) == (False, "gave_up")


@pytest.mark.parametrize("status", [429, 402, 401, 500, 503])
def test_service_problem_is_infrastructure_error(status, ws, ledger):
    r = run(ws, ledger, FakeModel([call("list_files")], status))
    assert (r.submitted, r.stop_reason) == (False, "infrastructure_error")
    assert str(status) in r.error


def test_credits_are_counted_and_kept_between_runs(ws, ledger):
    run(ws, ledger, FakeModel([call("submit", summary="x")], usage=(1_000_000, 1_000_000)))
    assert ledger.spent() == pytest.approx(1.40 + 4.40)
    assert CreditLedger(ledger.path).spent() == pytest.approx(5.80)


def test_credit_limit_stops_calls(ws, ledger):
    ledger.add("glm-5.2", 299.99)
    model = FakeModel([call("submit", summary="x")])
    r = run(ws, ledger, model)
    assert r.stop_reason == "infrastructure_error"
    assert "credit limit" in r.error
    assert model.requests == []


def test_unknown_price_is_refused_unless_local(ws, ledger):
    with pytest.raises(ValueError, match="price"):
        run(ws, ledger, FakeModel(), model="mystery")
    r = run(ws, ledger, FakeModel([call("submit", summary="x")]), model="mystery", base_url="http://localhost:11434/v1")
    assert (r.stop_reason, ledger.spent()) == ("submitted", 0)


def test_model_comes_from_three_settings(monkeypatch):
    for name, value in {"BASE_URL": "http://localhost:11434/v1", "API_KEY": "k", "MODEL": "qwen3:8b"}.items():
        monkeypatch.setenv(f"PATCHGATE_{name}", value)
    c = ModelConfig.from_env()
    assert (c.base_url, c.api_key, c.model) == ("http://localhost:11434/v1", "k", "qwen3:8b")


def test_agent_code_never_loads_the_reference():
    code = "import patchgate.agent, sys; print([m for m in sys.modules if m in ('patchgate.reference', 'patchgate.checker')])"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tasks.ROOT).stdout == "[]\n"


def test_reference_never_sent(tmp_path, ledger, monkeypatch):
    """Mark every private file, let the agent read everything it can reach, and look for the mark."""
    import shutil
    shutil.copytree(tasks.ROOT / "tasks", tmp_path / "root/tasks")
    (tasks.ROOT / ".cache").mkdir(exist_ok=True)
    (tmp_path / "root/.cache").symlink_to(tasks.ROOT / ".cache")
    private = [p for p in (tmp_path / "root/tasks/sqlparse/private").rglob("*") if p.is_file()]
    for p in private:
        p.write_text(p.read_text() + "\nPRIVATE-MARK\n")
    assert private
    monkeypatch.setattr(tasks, "ROOT", tmp_path / "root")
    task = tasks.load_task("sqlparse")
    ws = tasks.prepare_workspace(task, tmp_path / "root/tasks/sqlparse/ws")
    files = [p.relative_to(ws).as_posix() for p in ws.rglob("*") if p.is_file()]
    model = FakeModel([call("read_file", path=f) for f in files],
                      [call("read_file", path=f"../private/{p.name}") for p in private]
                      + [call("list_files", path="../private"), call("search", text="PRIVATE-MARK")],
                      [call("submit", summary="x")])
    r = run_agent(ws, task.issue_text, model.config(), Limits(), ledger)
    assert r.stop_reason == "submitted"
    assert len(model.requests) == 3
    assert "PRIVATE-MARK" not in json.dumps([m for req in model.requests for m in req["messages"]
                                             if m["role"] != "assistant"])
