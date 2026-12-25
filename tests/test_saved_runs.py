import json

import pytest

from patchgate.agent import CreditLedger, Limits
from patchgate.run import publish_saved, run_task
from tests.fake_model import FakeModel
from tests.fake_swytchcode import FakeSwytchcode
from tests.test_run import FIX, OLD, SUBMIT, edit


def evaluate(tmp_path, swy, patch=FIX):
    return run_task("sqlparse", FakeModel(edit(patch), SUBMIT).config(), Limits(), CreditLedger(tmp_path / "credits.jsonl"),
                    tmp_path / "runs", gateway=swy.gateway(), issue=1, publishing=False, run_id="r1")


def events(tmp_path):
    return [json.loads(line) for line in (tmp_path / "runs/r1/events.jsonl").read_text().splitlines()]


def writes(swy):
    return [t for t in swy.tools() if t.startswith(("github.git", "github.pull"))]


def test_evaluation_reports_every_step_and_uploads_nothing(tmp_path):
    swy = FakeSwytchcode(tmp_path)
    r = evaluate(tmp_path, swy)
    assert (r.run_id, r.outcome) == ("r1", "ready_for_approval")
    assert writes(swy) == []
    seen = [e["type"] for e in events(tmp_path)]
    order = ["run_started", "issue", "workspace", "model_call", "model_reply", "tool_call", "tool_result", "agent_finished",
             "patch", "sandbox", "checks", "run_finished"]
    assert [seen.index(t) for t in order] == sorted(seen.index(t) for t in order)
    assert "test-key" not in (tmp_path / "runs/r1/events.jsonl").read_text()


def test_finished_run_can_be_published_later(tmp_path):
    swy = FakeSwytchcode(tmp_path)
    evaluate(tmp_path, swy)
    assert publish_saved("r1", swy.gateway(), tmp_path / "runs")["outcome"] == "success"
    record = json.loads((tmp_path / "runs/r1/record.json").read_text())
    assert record["outcome"] == "success"
    assert swy.git("rev-parse", record["publication"]["branch"]) == record["publication"]["commit"]
    assert swy.git("rev-parse", record["publication"]["commit"] + "^{tree}") == record["checked_tree"]
    with pytest.raises(SystemExit, match="success"):
        publish_saved("r1", swy.gateway(), tmp_path / "runs")


def test_denied_run_can_be_asked_again_under_a_new_branch(tmp_path):
    swy = FakeSwytchcode(tmp_path, "denied")
    evaluate(tmp_path, swy)
    assert publish_saved("r1", swy.gateway(), tmp_path / "runs")["outcome"] == "approval_denied"
    assert json.loads((tmp_path / "runs/r1/record.json").read_text())["outcome"] == "ready_for_approval"
    swy.answer = "approved"
    assert publish_saved("r1", swy.gateway(), tmp_path / "runs")["publication"]["branch"] == "patchgate/r1-2"


def test_patch_edited_after_evaluation_is_refused(tmp_path):
    swy = FakeSwytchcode(tmp_path)
    evaluate(tmp_path, swy)
    saved = tmp_path / "runs/r1/patch.diff"
    saved.write_text(saved.read_text().replace("+    ", "+    0;", 1) if "+    " in saved.read_text() else "")
    assert publish_saved("r1", swy.gateway(), tmp_path / "runs")["outcome"] == "policy_block"
    assert writes(swy) == []


def test_failed_run_cannot_be_published(tmp_path):
    swy = FakeSwytchcode(tmp_path)
    evaluate(tmp_path, swy, OLD + """.replace('${', '\\\\${')""")
    with pytest.raises(SystemExit, match="validation_failure"):
        publish_saved("r1", swy.gateway(), tmp_path / "runs")
    assert writes(swy) == []
