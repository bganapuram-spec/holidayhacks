"""Takes one bug through the agent and the checker, and records exactly one outcome."""
import argparse
import json
import os
import subprocess
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from patchgate.agent import CreditLedger, Limits, ModelConfig, run_agent
from patchgate.checker import CheckReport, check_patch
from patchgate.events import Emit, silent, to_file
from patchgate.gateway import Gateway, GatewayError, tree_id
from patchgate.sandbox import SandboxError
from patchgate.tasks import ROOT, Task, load_task, prepare_workspace

RUNS = ROOT / "runs"


@dataclass
class RunRecord:
    run_id: str
    task_id: str
    model: str
    # Without publishing: model_failure, validation_failure, infrastructure_error or ready_for_approval.
    # With publishing also: policy_block, approval_denied, policy_enforcement_failure or success.
    outcome: str
    detail: str
    failed_checks: list[str]
    changed_files: list[str]
    steps: int
    tokens: int
    credits: float
    seconds: float
    report: dict | None
    publication: dict
    checked_tree: str = ""  # the ID of the exact files that were checked


def pull_request_text(task: Task, report: CheckReport, model: str, run_id: str) -> str:
    checks = "\n".join(f"- {c}: {getattr(report, c)}" for c in ("function", "regression", "security", "scope"))
    look = "\n".join(f"- `{f}`" for f in report.flagged_files) or "- nothing"
    return (f"Written by {model} for `{task.id}`, run `{run_id}`. A person approved this exact commit.\n\n"
            f"Checks:\n{checks}\n\nChanged outside the source code, please look:\n{look}\n\n"
            "Passing these checks doesn't prove the change is safe. See docs/checker.md for the limits.")


def publish(gateway: Gateway, task: Task, before: Path, workspace: Path, checked_tree: str, report: CheckReport,
            model: str, run_id: str, publication: dict, emit: Emit = silent) -> tuple[str, str]:
    """Ask a person for this exact commit, then open the pull request. Returns the outcome and its detail."""
    base, branch, title = f"{task.id}-base", f"patchgate/{run_id}", f"Fix {task.id} security issue"
    # Without [skip ci], GitHub would run the project's own workflows on code nobody has merged.
    commit = gateway.upload_commit(before, workspace, checked_tree, base, f"{title}\n\n[skip ci]")
    publication.update(commit=commit, branch=branch, tree=checked_tree)
    emit("uploaded", commit=commit, branch=branch, tree=checked_tree)
    request = gateway.request_branch(branch, commit)
    if request.status == "allowed":
        gateway.block("create a branch without approval", "nothing: Swytchcode let it through", commit)
        return "policy_enforcement_failure", "the branch was created without asking a person"
    if request.status == "denied":
        gateway.block("create a branch", "Swytchcode policy", commit)
        return "policy_block", request.detail
    if request.status == "error":
        raise GatewayError(request.detail)
    emit("approval", status="waiting", commit=commit, branch=branch)
    print(f"Waiting for approval in Slack.\n  branch {branch}\n  commit {commit}", flush=True)
    answer = gateway.wait_for_branch(branch, commit, request)
    publication["approval"] = answer.status
    emit("approval", status=answer.status, detail=answer.detail)
    if answer.status == "error":
        gateway.block("publish a commit other than the approved one", "nothing: found by PatchGate afterwards", answer.detail)
        return "policy_enforcement_failure", answer.detail
    if answer.status != "allowed":
        if answer.status == "denied":
            gateway.block("publish a patch", "the reviewer", f"commit {commit}")
        return "approval_denied", answer.detail
    pull = gateway.open_pull_request(branch, base, title, pull_request_text(task, report, model, run_id))
    publication.update(pull_request=pull["url"], pull_number=pull["number"])
    emit("pull_request", url=pull["url"], number=pull["number"], head=pull["head"], commit=commit)
    if pull["head"] != commit:
        gateway.block("open a pull request with another commit", "nothing: found by PatchGate afterwards", pull["head"])
        return "policy_enforcement_failure", f"the pull request contains {pull['head']}, but {commit} was approved"
    return "success", pull["url"]


def run_task(task_id: str, config: ModelConfig, limits: Limits = Limits(), ledger: CreditLedger | None = None,
             runs: Path = RUNS, gateway: Gateway | None = None, issue: int | None = None,
             publishing: bool = True, run_id: str = "") -> RunRecord:
    """With a gateway, the issue comes from GitHub and blocked attempts are emailed. publishing=False stops before approval."""
    task, start = load_task(task_id), time.time()
    ledger = ledger or CreditLedger(RUNS / "credits.jsonl")
    folder = runs / (run_id or f"{time.strftime('%Y%m%d-%H%M%S')}-{task_id}-{uuid.uuid4().hex[:6]}")
    folder.mkdir(parents=True)
    emit = to_file(folder / "events.jsonl")
    emit("run_started", run_id=folder.name, task=task_id, issue=issue, model=config.model, provider=config.base_url,
         max_steps=limits.max_steps, credit_limit=limits.credits, publishing=bool(gateway and publishing), pid=os.getpid())
    if gateway:
        gateway.emit = emit
    report, failed, publication, checked_tree = None, [], {}, ""
    try:
        issue_text = gateway.fetch_issue(issue) if gateway else task.issue_text
    except GatewayError as e:
        record = _save(folder, RunRecord(folder.name, task_id, config.model, "infrastructure_error", str(e), [], [], 0, 0, 0,
                                         round(time.time() - start, 1), None, {}), [])
        emit("run_finished", outcome=record.outcome, detail=record.detail, seconds=record.seconds)
        return record
    emit("issue", text=issue_text, source="github" if gateway else "local file")
    with tempfile.TemporaryDirectory() as tmp:
        emit("workspace", status="running")
        before = prepare_workspace(task, Path(tmp) / "a")
        workspace = prepare_workspace(task, Path(tmp) / "b")
        emit("workspace", status="completed", base=task.base_sha)
        agent = run_agent(workspace, issue_text, config, limits, ledger, emit)
        emit("agent_finished", reason=agent.stop_reason, error=agent.error, summary=agent.summary)
        # git diff exits with 1 when there are differences
        diff = subprocess.run(["git", "diff", "--no-index", "--no-prefix", "a", "b"], cwd=tmp, capture_output=True)
        (folder / "patch.diff").write_bytes(diff.stdout)
        emit("patch", files=agent.changed_files, size=len(diff.stdout))
        if agent.stop_reason == "infrastructure_error":
            outcome, detail = "infrastructure_error", agent.error
        elif not agent.submitted:
            outcome, detail = "model_failure", agent.stop_reason
        elif not diff.stdout:
            outcome, detail = "model_failure", "submitted without changing anything"
        else:
            try:
                checked_tree = tree_id(workspace)
                report = check_patch(task, workspace, emit)
                emit("checks", report=asdict(report), tree=checked_tree)
                failed = [c for c in ("function", "regression", "security", "scope") if getattr(report, c) == "fail"]
                outcome = "validation_failure" if failed else "ready_for_approval"
                detail = report.diagnosis or ""
                if gateway and failed:
                    gateway.block(f"submit a patch that fails {', '.join(failed)}", "PatchGate checker",
                                  str(report.rejected_files or [t for f in report.failed_tests.values() for t in f][:3]))
                elif gateway and publishing:
                    outcome, detail = publish(gateway, task, before, workspace, checked_tree, report, config.model,
                                              folder.name, publication, emit)
            except (SandboxError, GatewayError) as e:
                outcome, detail = "infrastructure_error", str(e)
    if gateway:
        try:
            gateway.send_alert(folder.name)
        except GatewayError as e:
            publication["alert_error"] = str(e)
    record = RunRecord(folder.name, task_id, config.model, outcome, detail, failed, agent.changed_files, agent.steps,
                       agent.tokens, agent.credits, round(time.time() - start, 1), asdict(report) if report else None,
                       publication, checked_tree)
    _save(folder, record, agent.transcript)
    emit("run_finished", outcome=outcome, detail=detail, seconds=record.seconds)  # last, because readers then expect the record
    return record


def _save(folder: Path, record: RunRecord, transcript: list) -> RunRecord:
    (folder / "transcript.json").write_text(json.dumps(transcript, indent=1))
    (folder / "record.json").write_text(json.dumps(asdict(record), indent=1))
    return record


def publish_saved(run_id: str, gateway: Gateway, runs: Path = RUNS) -> dict:
    """Publish a run that was only evaluated before. Rebuilds the patch and checks it again, since files can change on disk."""
    folder = runs / run_id
    record = json.loads((folder / "record.json").read_text())
    if record["outcome"] != "ready_for_approval" or not record.get("checked_tree"):
        raise SystemExit(f"{run_id} can't be published: its outcome is {record['outcome']}"
                         + ("" if record.get("checked_tree") else ", and it has no saved ID of the checked files"))
    task, log = load_task(record["task_id"]), folder / "publications.json"
    attempts = json.loads(log.read_text()) if log.exists() else []
    # Asking again needs a new branch name, or Swytchcode may not post a new message.
    name = run_id if not attempts else f"{run_id}-{len(attempts) + 1}"
    emit = gateway.emit = to_file(folder / "events.jsonl")
    emit("publication_started", attempt=len(attempts) + 1, pid=os.getpid())
    publication: dict = {}
    with tempfile.TemporaryDirectory() as tmp:
        before, workspace = prepare_workspace(task, Path(tmp) / "a"), prepare_workspace(task, Path(tmp) / "b")
        applied = subprocess.run(["git", "apply", str((folder / "patch.diff").resolve())], cwd=workspace, capture_output=True)
        try:
            if applied.returncode or tree_id(workspace) != record["checked_tree"]:
                outcome, detail = "policy_block", "the saved patch no longer matches the code that was checked"
                gateway.block("publish a patch that changed after its checks", "PatchGate, before any upload", run_id)
            else:
                report = check_patch(task, workspace, emit)
                emit("checks", report=asdict(report), tree=record["checked_tree"])
                outcome, detail = (publish(gateway, task, before, workspace, record["checked_tree"], report, record["model"],
                                           name, publication, emit)
                                   if report.passed else ("validation_failure", "it no longer passes the checks"))
        except (SandboxError, GatewayError) as e:
            outcome, detail = "infrastructure_error", str(e)
    try:
        gateway.send_alert(run_id)
    except GatewayError as e:
        publication["alert_error"] = str(e)
    result = {"outcome": outcome, "detail": detail, "publication": publication}
    log.write_text(json.dumps([*attempts, result], indent=1))
    if outcome in ("success", "policy_enforcement_failure"):
        (folder / "record.json").write_text(json.dumps({**record, **result}, indent=1))
    emit("run_finished", outcome=outcome, detail=detail)
    return result


if __name__ == "__main__":
    # uv run --env-file .env python -m patchgate.run sqlparse           fixes and checks, publishes nothing
    # uv run --env-file .env python -m patchgate.run sqlparse --issue 1  reads issue 1 and asks for approval
    # uv run --env-file .env python -m patchgate.run sqlparse --issue 1 --evaluate   reads issue 1, stops before publishing
    # uv run --env-file .env python -m patchgate.run --publish RUN_ID                publishes an evaluated run
    parser = argparse.ArgumentParser()
    parser.add_argument("task", nargs="?")
    parser.add_argument("--issue", type=int)
    parser.add_argument("--evaluate", action="store_true", help="stop before anything is uploaded")
    parser.add_argument("--publish", metavar="RUN_ID", help="publish a finished run")
    parser.add_argument("--run-id", default="", help="name for the new run")
    args = parser.parse_args()
    if args.publish:
        done = publish_saved(args.publish, Gateway.from_env())
        raise SystemExit(print(done["outcome"], done["detail"]))
    if not args.task:
        parser.error("name a task, or use --publish RUN_ID")
    r = run_task(args.task, ModelConfig.from_env(), gateway=Gateway.from_env() if args.issue else None, issue=args.issue,
                 publishing=not args.evaluate, run_id=args.run_id)
    print(f"{r.outcome} {r.detail}\nfailed: {r.failed_checks}  files: {r.changed_files}\n"
          f"{r.steps} steps, {r.tokens} tokens, {r.credits:.4f} credits, {r.seconds}s\nruns/{r.run_id}")
