"""Takes one bug through the agent and the checker, and records exactly one outcome."""
import json
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from patchgate.agent import CreditLedger, Limits, ModelConfig, run_agent
from patchgate.checker import check_patch
from patchgate.sandbox import SandboxError
from patchgate.tasks import ROOT, load_task, prepare_workspace

RUNS = ROOT / "runs"


@dataclass
class RunRecord:
    run_id: str
    task_id: str
    model: str
    outcome: str  # model_failure, validation_failure, infrastructure_error or ready_for_approval
    detail: str
    failed_checks: list[str]
    changed_files: list[str]
    steps: int
    tokens: int
    credits: float
    seconds: float
    report: dict | None


def run_task(task_id: str, config: ModelConfig, limits: Limits = Limits(), ledger: CreditLedger | None = None,
             runs: Path = RUNS) -> RunRecord:
    task, start = load_task(task_id), time.time()
    ledger = ledger or CreditLedger(RUNS / "credits.jsonl")
    folder = runs / f"{time.strftime('%Y%m%d-%H%M%S')}-{task_id}-{uuid.uuid4().hex[:6]}"
    folder.mkdir(parents=True)
    report, failed = None, []
    with tempfile.TemporaryDirectory() as tmp:
        prepare_workspace(task, Path(tmp) / "a")
        workspace = prepare_workspace(task, Path(tmp) / "b")
        agent = run_agent(workspace, task.issue_text, config, limits, ledger)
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
                report = check_patch(task, workspace)
                failed = [c for c in ("function", "regression", "security", "scope") if getattr(report, c) == "fail"]
                outcome = "validation_failure" if failed else "ready_for_approval"
                detail = report.diagnosis or ""
            except SandboxError as e:
                outcome, detail = "infrastructure_error", str(e)
    record = RunRecord(folder.name, task_id, config.model, outcome, detail, failed, agent.changed_files, agent.steps,
                       agent.tokens, agent.credits, round(time.time() - start, 1), asdict(report) if report else None)
    (folder / "transcript.json").write_text(json.dumps(agent.transcript, indent=1))
    (folder / "record.json").write_text(json.dumps(asdict(record), indent=1))
    return record


if __name__ == "__main__":  # uv run --env-file .env python -m patchgate.run sqlparse
    r = run_task(sys.argv[1], ModelConfig.from_env())
    print(f"{r.outcome} {r.detail}\nfailed: {r.failed_checks}  files: {r.changed_files}\n"
          f"{r.steps} steps, {r.tokens} tokens, {r.credits:.4f} credits, {r.seconds}s\nruns/{r.run_id}")
