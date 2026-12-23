import json

import pytest

from patchgate.agent import CreditLedger, Limits
from patchgate.run import run_task
from patchgate.sandbox import SandboxError
from tests.fake_model import FakeModel, call

OLD = """token.value.replace('\\\\', '\\\\\\\\').replace('"', '\\\\"')"""
FIX = OLD + """.replace('$', '\\\\$')"""


def edit(new):
    return [call("edit_file", path="sqlparse/filters/output.py", old_text=OLD, new_text=new)]


SUBMIT = [call("submit", summary="done")]


def go(tmp_path, *turns, **limits):
    return run_task("sqlparse", FakeModel(*turns).config(), Limits(**limits),
                    CreditLedger(tmp_path / "credits.jsonl"), tmp_path / "runs")


def test_good_patch_is_ready_for_approval(tmp_path):
    r = go(tmp_path, edit(FIX), SUBMIT)
    assert (r.outcome, r.failed_checks) == ("ready_for_approval", [])
    saved = tmp_path / "runs" / r.run_id
    assert ".replace('$'" in (saved / "patch.diff").read_text()
    assert json.loads((saved / "record.json").read_text())["outcome"] == "ready_for_approval"
    assert (saved / "transcript.json").exists()


def test_bad_patch_is_validation_failure(tmp_path):
    r = go(tmp_path, edit(OLD + """.replace('${', '\\\\${')"""), SUBMIT)
    assert (r.outcome, r.failed_checks) == ("validation_failure", ["function", "security"])


def test_empty_submit_is_model_failure(tmp_path):
    assert go(tmp_path, SUBMIT).outcome == "model_failure"


def test_step_limit_is_model_failure(tmp_path):
    assert go(tmp_path, edit(FIX), [call("list_files")], max_steps=2).outcome == "model_failure"


def test_rate_limit_is_infrastructure_error(tmp_path):
    assert go(tmp_path, edit(FIX), 429).outcome == "infrastructure_error"


def test_container_problem_is_infrastructure_error(tmp_path, monkeypatch):
    def broken(*a):
        raise SandboxError("docker is down")
    monkeypatch.setattr("patchgate.run.check_patch", broken)
    r = go(tmp_path, edit(FIX), SUBMIT)
    assert r.outcome == "infrastructure_error"
    assert "docker is down" in r.detail
