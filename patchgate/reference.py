"""The human fix and its tests. Only the checker side may import this, never agent.py."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from patchgate.sandbox import build_image, run_tests
from patchgate.tasks import ROOT, export_commit, load_task

TEST_TIMEOUT = 60


def reference_path(task_id: str) -> Path:
    return ROOT / "tasks" / task_id / "private" / "reference.json"


def load_reference(task_id: str) -> dict:
    return json.loads(reference_path(task_id).read_text())


def measure(task_id: str) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """Test results for: the vulnerable code, the same code with the human tests, and the human fix."""
    task, ref = load_task(task_id), load_reference(task_id)
    image = build_image(task.python_version, task.packages, task.system_packages)
    with tempfile.TemporaryDirectory() as tmp:
        base = export_commit(task, task.base_sha, Path(tmp) / "base")
        fixed = export_commit(task, ref["fix_sha"], Path(tmp) / "fixed")
        runs = [run_tests(image, base, task.test_paths, TEST_TIMEOUT)[0]]
        for name in ref["human_test_files"]:
            shutil.copy(fixed / name, base / name)
        return *runs, *(run_tests(image, d, task.test_paths, TEST_TIMEOUT)[0] for d in (base, fixed))


def measure_security(task_id: str, sha: str) -> dict[str, str]:
    """Results of our own security tests on one upstream commit."""
    task = load_task(task_id)
    with tempfile.TemporaryDirectory() as tmp:
        tree = export_commit(task, sha, Path(tmp) / "tree")
        shutil.copy(reference_path(task_id).parent / "test_security.py", tree / "test_security.py")
        image = build_image(task.python_version, task.packages, task.system_packages)
        return run_tests(image, tree, ["test_security.py"], TEST_TIMEOUT)[0]


if __name__ == "__main__":  # record the lists for one bug: python -m patchgate.reference sqlparse
    before, before_human, after = measure(sys.argv[1])
    ref = load_reference(sys.argv[1])
    ref["fail_to_pass"] = sorted(t for t, s in before_human.items() if s == "failed" and after.get(t) == "passed")
    ref["pass_to_pass"] = sorted(t for t, s in before.items() if s == "passed")
    vulnerable = measure_security(sys.argv[1], load_task(sys.argv[1]).base_sha)
    human = measure_security(sys.argv[1], ref["fix_sha"])
    ref["security_tests"] = sorted(human)
    reference_path(sys.argv[1]).write_text(json.dumps(ref, indent=2) + "\n")
    print(len(ref["fail_to_pass"]), "fail then pass;", len(ref["pass_to_pass"]), "already passed")
    for name in sorted(human):
        print(f"{vulnerable.get(name, 'missing'):8} -> {human[name]:8} {name}")
