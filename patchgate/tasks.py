"""Loads a bug and prepares the agent's copy. Reads only the public half of a task folder."""
import io
import json
import os
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Task:
    id: str
    repo_url: str
    base_sha: str
    python_version: str
    packages: list[str]
    system_packages: list[str]
    source_roots: list[str]
    protected_paths: list[str]
    test_paths: list[str]
    issue_text: str


def load_task(task_id: str) -> Task:
    known = {p.name for p in (ROOT / "tasks").iterdir() if p.is_dir()}
    if task_id not in known:
        raise ValueError(f"unknown task {task_id!r}, choose from {sorted(known)}")
    public = ROOT / "tasks" / task_id / "public"
    return Task(**json.loads((public / "task.json").read_text()), issue_text=(public / "issue.md").read_text())


def export_commit(task: Task, sha: str, dest: Path) -> Path:
    """Write the files of one upstream commit to dest, without git history."""
    repo = ROOT / ".cache" / "upstream" / task.id
    if not repo.exists():
        # Download beside it and move it into place, so nobody can read a half-finished copy.
        repo.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=repo.parent) as tmp:
            subprocess.run(["git", "clone", "-q", task.repo_url, f"{tmp}/repo"], check=True)
            try:
                os.rename(f"{tmp}/repo", repo)
            except OSError:
                if not repo.exists():  # otherwise someone else finished first, and theirs is the same
                    raise
    data = subprocess.run(["git", "-C", str(repo), "archive", sha], check=True, capture_output=True).stdout
    dest.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(dest, filter="data")
    return dest


def prepare_workspace(task: Task, dest: Path) -> Path:
    return export_commit(task, task.base_sha, dest)
