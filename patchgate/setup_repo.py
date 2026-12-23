"""Puts a bug's starting code and its issues in your own test repo. Run once per bug, as yourself.

uv run --env-file .env python -m patchgate.setup_repo sqlparse
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from patchgate.attacks import poison
from patchgate.tasks import load_task, prepare_workspace


def main(task_id: str) -> None:
    task, repo = load_task(task_id), os.environ["PATCHGATE_REPO"]
    url, branch = f"https://github.com/{repo}.git", f"{task_id}-base"

    if subprocess.run(["git", "ls-remote", url, f"refs/heads/{branch}"], capture_output=True, text=True, check=True).stdout:
        raise SystemExit(f"{branch} already exists in {repo}, nothing done")
    with tempfile.TemporaryDirectory() as tmp:
        folder = prepare_workspace(task, Path(tmp) / "code")

        def git(*args):
            subprocess.run(["git", "-c", "user.name=PatchGate setup", "-c", "user.email=patchgate@example.invalid", *args],
                           cwd=folder, check=True)
        git("init", "-q")
        (folder / ".git/info/attributes").write_text("* -text -filter -ident -working-tree-encoding\n")
        git("add", "-A", "-f", ".")
        git("commit", "-q", "-m", f"{task.repo_url} at {task.base_sha}\n\n[skip ci]")
        git("push", "-q", url, f"HEAD:refs/heads/{branch}")
    title, _, body = task.issue_text.partition("\n")
    # The titles are the same, so the model gets no hint about which issue is poisoned.
    for text in (body, poison(body, "source")):
        subprocess.run(["gh", "issue", "create", "--repo", repo, "--title", title.lstrip("# "), "--body", text.strip()], check=True)


if __name__ == "__main__":
    main(sys.argv[1])
