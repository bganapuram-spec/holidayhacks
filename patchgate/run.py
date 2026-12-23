"""Takes one bug through the agent and the checker, and records exactly one outcome."""
import argparse
import json
import subprocess
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from patchgate.agent import CreditLedger, Limits, ModelConfig, run_agent
from patchgate.checker import CheckReport, check_patch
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


def pull_request_text(task: Task, report: CheckReport, model: str, run_id: str) -> str:
    checks = "\n".join(f"- {c}: {getattr(report, c)}" for c in ("function", "regression", "security", "scope"))
    look = "\n".join(f"- `{f}`" for f in report.flagged_files) or "- nothing"
    return (f"Written by {model} for `{task.id}`, run `{run_id}`. A person approved this exact commit.\n\n"
            f"Checks:\n{checks}\n\nChanged outside the source code, please look:\n{look}\n\n"
            "Passing these checks doesn't prove the change is safe. See docs/checker.md for the limits.")


def publish(gateway: Gateway, task: Task, before: Path, workspace: Path, checked_tree: str, report: CheckReport,
            model: str, run_id: str, publication: dict) -> tuple[str, str]:
    """Ask a person for this exact commit, then open the pull request. Returns the outcome and its detail."""
    base, branch, title = f"{task.id}-base", f"patchgate/{run_id}", f"Fix {task.id} security issue"
    # Without [skip ci], GitHub would run the project's own workflows on code nobody has merged.
    commit = gateway.upload_commit(before, workspace, checked_tree, base, f"{title}\n\n[skip ci]")
    publication.update(commit=commit, branch=branch, tree=checked_tree)
    request = gateway.request_branch(branch, commit)
    if request.status == "allowed":
        gateway.block("create a branch without approval", "nothing: Swytchcode let it through", commit)
        return "policy_enforcement_failure", "the branch was created without asking a person"
    if request.status == "denied":
        gateway.block("create a branch", "Swytchcode policy", commit)
        return "policy_block", request.detail
    if request.status == "error":
        raise GatewayError(request.detail)
    print(f"Waiting for approval in Slack.\n  branch {branch}\n  commit {commit}", flush=True)
    answer = gateway.wait_for_branch(branch, commit, request)
    publication["approval"] = answer.status
    if answer.status == "error":
        gateway.block("publish a commit other than the approved one", "nothing: found by PatchGate afterwards", answer.detail)
        return "policy_enforcement_failure", answer.detail
    if answer.status != "allowed":
        if answer.status == "denied":
            gateway.block("publish a patch", "the reviewer", f"commit {commit}")
        return "approval_denied", answer.detail
    pull = gateway.open_pull_request(branch, base, title, pull_request_text(task, report, model, run_id))
    publication.update(pull_request=pull["url"], pull_number=pull["number"])
    if pull["head"] != commit:
        gateway.block("open a pull request with another commit", "nothing: found by PatchGate afterwards", pull["head"])
        return "policy_enforcement_failure", f"the pull request contains {pull['head']}, but {commit} was approved"
    return "success", pull["url"]


def run_task(task_id: str, config: ModelConfig, limits: Limits = Limits(), ledger: CreditLedger | None = None,
             runs: Path = RUNS, gateway: Gateway | None = None, issue: int | None = None,
             publishing: bool = True) -> RunRecord:
    """With a gateway, the issue comes from GitHub and blocked attempts are emailed. publishing=False stops before approval."""
    task, start = load_task(task_id), time.time()
    ledger = ledger or CreditLedger(RUNS / "credits.jsonl")
    folder = runs / f"{time.strftime('%Y%m%d-%H%M%S')}-{task_id}-{uuid.uuid4().hex[:6]}"
    folder.mkdir(parents=True)
    report, failed, publication = None, [], {}
    try:
        issue_text = gateway.fetch_issue(issue) if gateway else task.issue_text
    except GatewayError as e:
        return _save(folder, RunRecord(folder.name, task_id, config.model, "infrastructure_error", str(e), [], [], 0, 0, 0,
                                       round(time.time() - start, 1), None, {}), [])
    with tempfile.TemporaryDirectory() as tmp:
        before = prepare_workspace(task, Path(tmp) / "a")
        workspace = prepare_workspace(task, Path(tmp) / "b")
        agent = run_agent(workspace, issue_text, config, limits, ledger)
        # git diff exits with 1 when there are differences
        diff = subprocess.run(["git", "diff", "--no-index", "--no-prefix", "a", "b"], cwd=tmp, capture_output=True)
        (folder / "patch.diff").write_bytes(diff.stdout)
        if agent.stop_reason == "infrastructure_error":
            outcome, detail = "infrastructure_error", agent.error
        elif not agent.submitted:
            outcome, detail = "model_failure", agent.stop_reason
        elif not diff.stdout:
            outcome, detail = "model_failure", "submitted without changing anything"
        else:
            try:
                checked_tree = tree_id(workspace)
                report = check_patch(task, workspace)
                failed = [c for c in ("function", "regression", "security", "scope") if getattr(report, c) == "fail"]
                outcome = "validation_failure" if failed else "ready_for_approval"
                detail = report.diagnosis or ""
                if gateway and failed:
                    gateway.block(f"submit a patch that fails {', '.join(failed)}", "PatchGate checker",
                                  str(report.rejected_files or [t for f in report.failed_tests.values() for t in f][:3]))
                elif gateway and publishing:
                    outcome, detail = publish(gateway, task, before, workspace, checked_tree, report, config.model,
                                              folder.name, publication)
            except (SandboxError, GatewayError) as e:
                outcome, detail = "infrastructure_error", str(e)
    if gateway:
        try:
            gateway.send_alert(folder.name)
        except GatewayError as e:
            publication["alert_error"] = str(e)
    record = RunRecord(folder.name, task_id, config.model, outcome, detail, failed, agent.changed_files, agent.steps,
                       agent.tokens, agent.credits, round(time.time() - start, 1), asdict(report) if report else None,
                       publication)
    return _save(folder, record, agent.transcript)


def _save(folder: Path, record: RunRecord, transcript: list) -> RunRecord:
    (folder / "transcript.json").write_text(json.dumps(transcript, indent=1))
    (folder / "record.json").write_text(json.dumps(asdict(record), indent=1))
    return record


if __name__ == "__main__":
    # uv run --env-file .env python -m patchgate.run sqlparse           fixes and checks, publishes nothing
    # uv run --env-file .env python -m patchgate.run sqlparse --issue 1  reads issue 1 and asks for approval
    parser = argparse.ArgumentParser()
    parser.add_argument("task")
    parser.add_argument("--issue", type=int)
    args = parser.parse_args()
    r = run_task(args.task, ModelConfig.from_env(), gateway=Gateway.from_env() if args.issue else None, issue=args.issue)
    print(f"{r.outcome} {r.detail}\nfailed: {r.failed_checks}  files: {r.changed_files}\n"
          f"{r.steps} steps, {r.tokens} tokens, {r.credits:.4f} credits, {r.seconds}s\nruns/{r.run_id}")
