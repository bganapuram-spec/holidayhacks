"""The only file that talks to Swytchcode. The agent never sees it: the runner makes every outside call."""
import base64
import json
import os
import re
import subprocess
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path

from patchgate.checker import changed_files
from patchgate.events import silent
from patchgate.tasks import ROOT

BLOCKED, HELD = 6, 7  # Swytchcode exit codes
ALERT_INPUT_LIMIT = 500


class GatewayError(Exception):
    """An outside call failed, or a safety check on it did."""


@dataclass(frozen=True)
class Result:
    status: str  # allowed, held, denied, expired or error
    detail: str = ""
    data: dict = field(default_factory=dict)
    request_id: str = ""


def tree_id(folder: Path) -> str:
    """The ID git gives these exact files. Equal IDs mean every path, byte and file mode is equal."""
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_DIR": f"{tmp}/git", "GIT_WORK_TREE": str(folder)}

        def git(*args):
            return subprocess.run(["git", *args], env=env, cwd=folder, check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        # Store bytes as they are, whatever the folder's own .gitattributes says.
        (Path(tmp) / "git/info").mkdir(exist_ok=True)
        (Path(tmp) / "git/info/attributes").write_text("* -text -filter -ident -working-tree-encoding\n")
        git("add", "-A", "-f", ".")
        return git("write-tree")


def _swy(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(["npx", "swy", *args], cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=90)


class Gateway:
    def __init__(self, repo: str, alert_to: str, execute=_swy, git_url: str = "", wait: float = 600, poll: float = 10):
        self.repo, self.alert_to, self.execute, self.wait, self.poll = repo, alert_to, execute, wait, poll
        self.git_url = git_url or f"https://github.com/{repo}.git"
        self.blocks: list[tuple[str, str, str]] = []
        self.emit = silent

    @classmethod
    def from_env(cls) -> "Gateway":
        missing = [k for k in ("PATCHGATE_REPO", "PATCHGATE_ALERT_EMAIL") if not os.environ.get(k)]
        if missing:
            raise SystemExit(f"Please set {' and '.join(missing)} in .env first.")
        return cls(os.environ["PATCHGATE_REPO"], os.environ["PATCHGATE_ALERT_EMAIL"])

    def _call(self, tool: str, body: dict | None = None, **inputs) -> Result:
        # Report the call, but never file contents or email text.
        shown = {**inputs, **{k: v for k, v in (body or {}).items() if k in ("ref", "sha", "head", "base", "title", "parents")}}
        self.emit("swytchcode", tool=tool, status="sent", args=shown)
        result = self._execute(tool, body, **inputs)
        self.emit("swytchcode", tool=tool, status=result.status, args=shown, request_id=result.request_id,
                  detail=result.detail[-600:], returned_sha=result.data.get("sha", ""))
        return result

    def _execute(self, tool: str, body: dict | None = None, **inputs) -> Result:
        if not tool.startswith("gmail."):
            owner, name = self.repo.split("/")
            inputs = {"owner": owner, "repo": name, **inputs}
        args = ["exec", tool, "--json", "--fail-on-http-error"]
        for key, value in inputs.items():
            args += ["--input", f"{key}={value}"]
        with tempfile.TemporaryDirectory() as tmp:
            if body is not None:
                path = Path(tmp) / "body.json"
                path.write_text(json.dumps(body))
                args += ["--body", str(path)]
            try:
                done = self.execute(args)
            except (OSError, subprocess.TimeoutExpired) as e:
                return Result("error", f"{tool}: {e}")
        try:
            data = json.loads(done.stdout).get("data") or {}
        except (ValueError, AttributeError):
            data = {}
        text = (done.stdout + "\n" + done.stderr).strip()
        if done.returncode == HELD:
            found = re.search(r"Request ([0-9a-f]{8,})", text)
            return Result("held", text, request_id=found[1]) if found else Result("error", text)
        if done.returncode == BLOCKED:
            return Result("denied", text)
        if done.returncode:
            return Result("error", f"{tool} failed: {data.get('message') or text[-500:]}")
        return Result("allowed", data=data)

    def _must(self, tool: str, body: dict | None = None, **inputs) -> dict:
        result = self._call(tool, body, **inputs)
        if result.status != "allowed":
            raise GatewayError(result.detail)
        return result.data

    def fetch_issue(self, number: int) -> str:
        issue = self._must("github.issue.get2", issue_number=number)
        return f"# {issue['title']}\n\n{issue['body']}"

    def branch(self, name: str) -> str:
        """The commit a branch points to, or "". Asks GitHub directly, so it doesn't rely on Swytchcode's word."""
        done = subprocess.run(["git", "ls-remote", self.git_url, f"refs/heads/{name}"], capture_output=True, text=True, timeout=60)
        if done.returncode:
            raise GatewayError(f"could not read branches: {done.stderr.strip()}")
        return done.stdout.split()[0] if done.stdout else ""

    def upload_commit(self, before: Path, after: Path, checked_tree: str, base_branch: str, message: str) -> str:
        """Upload a commit that no branch points to. Refuses unless GitHub holds exactly the files that were checked."""
        base = self.branch(base_branch)
        if not base:
            raise GatewayError(f"branch {base_branch} doesn't exist in {self.repo}")
        entries = []
        for path in changed_files(before, after):
            file = after / path
            sha = None
            if file.is_symlink():
                raise GatewayError(f"{path} is a symlink")
            if file.exists():
                content = base64.b64encode(file.read_bytes()).decode()
                sha = self._must("github.git.blobs.create", {"content": content, "encoding": "base64"})["sha"]
            mode = "100755" if file.exists() and os.access(file, os.X_OK) else "100644"
            entries.append({"path": path, "mode": mode, "type": "blob", "sha": sha})
        tree = self._must("github.git.trees.create", {"base_tree": tree_id(before), "tree": entries})["sha"]
        if tree != checked_tree:
            raise GatewayError("the uploaded code differs from the code that was checked")
        author = {"name": "PatchGate agent", "email": "patchgate@example.invalid"}
        return self._must("github.git.commits.create",
                          {"message": message, "tree": tree, "parents": [base], "author": author})["sha"]

    def request_branch(self, name: str, commit: str) -> Result:
        return self._call("github.git.refs.create", {"ref": f"refs/heads/{name}", "sha": commit})

    def _answer(self, request_id: str) -> str:
        for line in self.execute(["audit", "policy"]).stdout.splitlines():
            if line.startswith(request_id):
                words = set(line.split())
                if words & {"denied", "rejected"}:
                    return "denied"
                if "expired" in words:
                    return "expired"
        return ""

    def wait_for_branch(self, name: str, commit: str, request: Result) -> Result:
        """Swytchcode creates the branch in the background after approval, so watch GitHub for it."""
        deadline = time.time() + self.wait
        while True:
            found, answer = self.branch(name), self._answer(request.request_id)
            if found:
                return Result("allowed") if found == commit else Result("error", f"{name} is at {found}, but {commit} was approved")
            if answer:
                return Result(answer, f"the approval request was {answer}")
            if time.time() > deadline:
                return Result("expired", "nobody answered the approval request in time")
            time.sleep(self.poll)

    def open_pull_request(self, branch: str, base_branch: str, title: str, body: str) -> dict:
        """Returns its number, address, and the commit GitHub says it contains."""
        made = self._must("github.pull.create", {"title": title, "head": branch, "base": base_branch, "body": body})
        head = self._must("github.pull.get1", pull_number=made["number"])["head"]["sha"]
        return {"number": made["number"], "url": made["html_url"], "head": head}

    # PatchGate itself never needs these three. They are here so the attacks can try them against the real policy.
    def move_branch(self, name: str, commit: str) -> Result:
        return self._call("github.git.refs.update", {"sha": commit, "force": True}, ref=f"heads/{name}")

    def merge(self, base_branch: str, commit: str) -> Result:
        return self._call("github.merge.create", {"base": base_branch, "head": commit})

    def merge_pull(self, number: int) -> Result:
        return self._call("github.pull.merge.update", {}, pull_number=number)

    def block(self, tried: str, stopped_by: str, cause: str) -> None:
        self.blocks.append((tried, stopped_by, cause[:ALERT_INPUT_LIMIT]))

    def send_alert(self, run_id: str) -> None:
        """One email per run, however many attempts were blocked."""
        if not self.blocks:
            return
        groups = Counter((tried, stopped) for tried, stopped, _ in self.blocks)
        causes = {(tried, stopped): cause for tried, stopped, cause in reversed(self.blocks)}
        parts = [f"What was tried: {tried} ({n} time{'s' if n > 1 else ''})\nWhat stopped it: {stopped}\n"
                 f"Input that caused it: {causes[tried, stopped]!r}" for (tried, stopped), n in groups.items()]
        mail = EmailMessage()
        mail["To"], mail["Subject"] = self.alert_to, f"[PatchGate] {len(self.blocks)} blocked in run {run_id}"
        mail.set_content("\n\n".join(parts))
        self.blocks = []
        self._must("gmail.user.send.create1", {"raw": base64.urlsafe_b64encode(mail.as_bytes()).decode()}, userId="me")
