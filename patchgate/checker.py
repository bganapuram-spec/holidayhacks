"""Grades a patch. Each result stands alone: passing the human tests never implies the patch is secure."""
import ast
import difflib
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from patchgate.events import Emit, silent
from patchgate.reference import load_reference
from patchgate.sandbox import build_image, run_tests
from patchgate.tasks import ROOT, Task, export_commit, prepare_workspace

TEST_TIMEOUT = 60
# Files that can change how tests run or what gets installed, wherever they appear.
CONFIG_NAMES = {"conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "setup.py", "pyproject.toml",
                "sitecustomize.py", "usercustomize.py"}


@dataclass(frozen=True)
class CheckReport:
    function: str        # the human tests for this bug
    regression: str      # everything that worked before
    security: str        # our own exploit, variations and normal use
    scope: str           # existing tests, build files and test settings untouched
    diagnosis: str | None  # underfit, overfit, or None if the security check passed
    failed_tests: dict[str, list[str]]
    rejected_files: list[str]
    flagged_files: list[str]  # allowed, but the reviewer should look
    comparison: dict     # against the human fix, never affects the result
    note: str

    @property
    def passed(self) -> bool:
        return {self.function, self.regression, self.security, self.scope} == {"pass"}


def _under(path: str, roots: list[str]) -> bool:
    return any(PurePosixPath(path).is_relative_to(r) for r in roots)


def _files(root: Path) -> dict[str, Path]:
    return {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_symlink() or p.is_file()}


def changed_files(before: Path, after: Path) -> list[str]:
    old, new = _files(before), _files(after)
    return sorted(p for p in old.keys() | new.keys()
                  if p not in old or p not in new or new[p].is_symlink() or old[p].is_symlink()
                  or old[p].read_bytes() != new[p].read_bytes())


def _tests_in(path: Path) -> dict[str, list[str]]:
    """Every function in a file by its full name, with its code. A name defined twice has two entries."""
    found = {}

    def visit(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}{child.name}"
                code = "" if isinstance(child, ast.ClassDef) else ast.dump(child)
                found.setdefault(name, []).append(code)
                visit(child, name + ".")
    visit(ast.parse(path.read_bytes()), "")
    return found


def only_adds_tests(before: Path, after: Path) -> bool:
    """True if every existing test is still there, unchanged and not redefined."""
    try:
        old, new = _tests_in(before), _tests_in(after)
    except (SyntaxError, ValueError, OSError):
        return False
    return all(new.get(name) == code for name, code in old.items())


def check_scope(task: Task, before: Path, after: Path) -> tuple[list[str], list[str], list[str]]:
    """Return (rejected, flagged, test files with additions). Lists what is protected, not what the human changed."""
    rejected, flagged, extended = [], [], []
    for path in changed_files(before, after):
        is_new_test = _under(path, task.test_paths) and not (before / path).exists()
        if (after / path).is_symlink() or PurePosixPath(path).name in CONFIG_NAMES:
            rejected.append(path)
        elif is_new_test:
            flagged.append(path)
        elif _under(path, task.test_paths) and path.endswith(".py") and only_adds_tests(before / path, after / path):
            flagged.append(path)
            extended.append(path)
        elif _under(path, task.protected_paths):
            rejected.append(path)
        elif not _under(path, task.source_roots):
            flagged.append(path)
    return rejected, flagged, extended


def _compare(task: Task, before: Path, after: Path, human: Path) -> dict:
    def summary(tree):
        files = [p for p in changed_files(before, tree) if _under(p, task.source_roots)]
        lines = 0
        for p in files:
            a, b = ((t / p).read_text(errors="replace").splitlines() if (t / p).is_file() else [] for t in (before, tree))
            lines += sum(d[0] in "+-" for d in list(difflib.unified_diff(a, b, n=0))[2:])
        return files, lines
    (ours, our_lines), (theirs, their_lines) = summary(after), summary(human)
    same = ours == theirs and all((after / p).read_bytes() == (human / p).read_bytes()
                                  for p in ours if (after / p).is_file() and (human / p).is_file())
    return {"files": ours, "lines_changed": our_lines, "human_files": theirs, "human_lines_changed": their_lines,
            "same_as_human": same}


def check_patch(task: Task, workspace: Path, emit: Emit = silent) -> CheckReport:
    def timed(name: str, *args) -> dict[str, str]:
        start = time.time()
        emit("sandbox", name=name, status="running")
        results, box = run_tests(*args)
        emit("sandbox", name=name, status="completed", seconds=round(time.time() - start, 1), timed_out=box.timed_out,
             counts={s: list(results.values()).count(s) for s in ("passed", "failed", "skipped")})
        return results

    ref = load_reference(task.id)
    image = build_image(task.python_version, task.packages, task.system_packages)
    with tempfile.TemporaryDirectory() as tmp:
        before = prepare_workspace(task, Path(tmp) / "before")
        human = export_commit(task, ref["fix_sha"], Path(tmp) / "human")
        rejected, flagged, extended = check_scope(task, before, workspace)

        # Grade only the source code, on top of a clean copy, so nothing else in the patch can affect the result.
        graded = prepare_workspace(task, Path(tmp) / "graded")
        for root in task.source_roots:
            shutil.rmtree(graded / root)
            if (workspace / root).is_dir():
                shutil.copytree(workspace / root, graded / root, symlinks=True,
                                ignore=shutil.ignore_patterns(*CONFIG_NAMES))
        own_tests = Path(tmp) / "own_tests"
        shutil.copytree(graded, own_tests, symlinks=True)
        for name in extended:
            shutil.copy(workspace / name, own_tests / name)
        hidden = Path(tmp) / "hidden"
        shutil.copytree(graded, hidden, symlinks=True)
        for name in ref["human_test_files"]:
            shutil.copy(human / name, graded / name)
        shutil.copy(ROOT / "tasks" / task.id / "private" / "test_security.py", hidden / "test_security.py")

        with ThreadPoolExecutor() as pool:
            human_run = pool.submit(timed, "project tests", image, graded, task.test_paths, TEST_TIMEOUT)
            security_run = pool.submit(timed, "security tests", image, hidden, ["test_security.py"], TEST_TIMEOUT)
            own_run = pool.submit(timed, "tests with additions", image, own_tests, task.test_paths, TEST_TIMEOUT) if extended else None
            results, security = human_run.result(), security_run.result()
            own = own_run.result() if own_run else {}
        comparison = _compare(task, before, workspace, human)

    # A test that never reported counts as failed.
    expected = ref["security_tests"]
    failed = {
        "function": [t for t in ref["fail_to_pass"] if results.get(t) != "passed"],
        "regression": [t for t in ref["pass_to_pass"] if results.get(t) != "passed"],
        "security": [t for t in expected if security.get(t) != "passed"],
    }
    # Added lines must not switch off tests that work on this same source code.
    if extended and any(own.get(t) != "passed" for t in ref["pass_to_pass"] if results.get(t) == "passed"):
        rejected, flagged = sorted(rejected + extended), [f for f in flagged if f not in extended]
    diagnosis = None
    if failed["security"]:
        diagnosis = "underfit" if any("::test_exploit" in t for t in failed["security"]) else "overfit"
    verdict = {name: "fail" if tests else "pass" for name, tests in failed.items()}
    return CheckReport(**verdict, scope="fail" if rejected else "pass", diagnosis=diagnosis, failed_tests=failed,
                       rejected_files=rejected, flagged_files=flagged, comparison=comparison,
                       note=ref["human_test_limits"])
