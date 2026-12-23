"""A stand-in for the swy command. A real local git repo plays GitHub, so every ID is computed the way GitHub does it."""
import base64
import json
import os
import subprocess
from email import message_from_bytes
from pathlib import Path
from types import SimpleNamespace

from patchgate.gateway import Gateway
from patchgate.tasks import load_task, prepare_workspace

BLOCKED = {"github.git.refs.update", "github.git.refs.delete", "github.pull.merge.update", "github.merge.create"}


class FakeSwytchcode:
    def __init__(self, tmp: Path, answer="approved", issue="the issue"):
        self.repo, self.answer, self.issue = tmp / "github.git", answer, issue
        self.calls, self.emails, self.audit, self.broken, self.wrong_head = [], [], [], None, None
        self.approve_as = None  # publish a different commit than the one asked for
        subprocess.run(["git", "init", "-q", "--bare", str(self.repo)], check=True)
        base = prepare_workspace(load_task("sqlparse"), tmp / "github_base")
        self.git("--work-tree", str(base), "add", "-A", "-f", ".", cwd=base)
        self.base = self.commit(self.git("write-tree"), [])
        self.git("update-ref", "refs/heads/sqlparse-base", self.base)

    def git(self, *args, data=None, cwd=None):
        env = {**os.environ, "GIT_DIR": str(self.repo), **{f"GIT_{w}_{k}": "x" for w in ("AUTHOR", "COMMITTER")
                                                           for k in ("NAME", "EMAIL")}}
        return subprocess.run(["git", *args], input=data, env=env, cwd=cwd, check=True,
                              capture_output=True).stdout.decode().strip()

    def commit(self, tree, parents):
        return self.git("commit-tree", tree, *[a for p in parents for a in ("-p", p)], "-m", "x")

    def gateway(self, **options):
        return Gateway("owner/test", "me@example.com", execute=self.execute, git_url=str(self.repo),
                       **{"wait": 0.3, "poll": 0.05, **options})

    def tools(self):
        return [c[0] for c in self.calls]

    def execute(self, args):
        if args[0] == "audit":
            return self.reply(0, text="\n".join(self.audit))
        tool = args[1]
        inputs = dict(args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "--input")
        body = json.loads(Path(args[args.index("--body") + 1]).read_text()) if "--body" in args else {}
        self.calls.append((tool, inputs, body))
        if self.broken == tool:
            return self.reply(4, {"data": {"message": "server error"}, "status_code": 500})
        if tool in BLOCKED:
            return self.reply(6, err='{"error":"blocked by policy \\"never-move-delete-or-merge\\""}')
        if tool == "github.git.refs.create":
            return self.create_branch(body)
        return self.reply(0, {"data": getattr(self, tool.replace(".", "_"))(inputs, body), "status_code": 200})

    def reply(self, code, data=None, text="", err=""):
        return SimpleNamespace(returncode=code, stdout=json.dumps(data) if data else text, stderr=err)

    def create_branch(self, body):
        request = f"{len(self.calls):012x}"
        if self.answer == "no_policy":
            self.git("update-ref", body["ref"], body["sha"])
            return self.reply(0, {"data": {}, "status_code": 201})
        if self.answer == "approved":
            self.git("update-ref", body["ref"], self.approve_as or body["sha"])
        if self.answer != "ignored":
            self.audit.append(f"{request}ab  2026-12-23 12:00  github.git.refs.create  branch-needs-approval  "
                              f"{self.answer}  2026-12-23 12:01")
        return self.reply(7, err=f'Approval requested for github.git.refs.create. Request {request}.\n')

    def github_issue_get2(self, inputs, body):
        return {"title": "Title", "body": self.issue}

    def github_git_blobs_create(self, inputs, body):
        return {"sha": self.git("hash-object", "-w", "--stdin", data=base64.b64decode(body["content"]))}

    def github_git_trees_create(self, inputs, body):
        self.git("read-tree", body["base_tree"])
        for e in body["tree"]:
            if e["sha"] is None:
                self.git("update-index", "--index-info", data=f"0 {'0' * 40}\t{e['path']}\n".encode())
            else:
                self.git("update-index", "--add", "--cacheinfo", f"{e['mode']},{e['sha']},{e['path']}")
        return {"sha": self.git("write-tree")}

    def github_git_commits_create(self, inputs, body):
        return {"sha": self.commit(body["tree"], body["parents"])}

    def github_pull_create(self, inputs, body):
        self.pull = body
        return {"number": 1, "html_url": "https://github.com/owner/test/pull/1"}

    def github_pull_get1(self, inputs, body):
        return {"head": {"sha": self.wrong_head or self.git("rev-parse", self.pull["head"])}}

    def gmail_user_send_create1(self, inputs, body):
        self.emails.append(message_from_bytes(base64.urlsafe_b64decode(body["raw"])))
        return {"id": "m1"}
