import pytest

from patchgate.agent import CreditLedger, Limits
from patchgate.run import run_task
from tests.fake_model import FakeModel
from tests.fake_swytchcode import FakeSwytchcode
from tests.test_run import FIX, OLD, SUBMIT, edit


def go(tmp_path, swy, patch=FIX):
    model = FakeModel(edit(patch), SUBMIT)
    record = run_task("sqlparse", model.config(), Limits(), CreditLedger(tmp_path / "credits.jsonl"),
                      tmp_path / "runs", gateway=swy.gateway(), issue=1)
    return record, model


def branches(swy):
    return swy.git("for-each-ref", "--format=%(refname:short)").split()


def test_approved_patch_becomes_a_pull_request(tmp_path):
    swy = FakeSwytchcode(tmp_path, issue="the issue from GitHub")
    r, model = go(tmp_path, swy)
    assert r.outcome == "success", r.detail
    assert "the issue from GitHub" in model.requests[0]["messages"][1]["content"]
    assert r.publication["pull_request"].endswith("/pull/1")
    assert swy.git("rev-parse", r.publication["branch"]) == r.publication["commit"]
    assert swy.pull["base"] == "sqlparse-base"
    assert swy.emails == []


@pytest.mark.parametrize("answer", ["denied", "ignored"])
def test_no_approval_publishes_nothing(tmp_path, answer):
    swy = FakeSwytchcode(tmp_path, answer)
    r, _ = go(tmp_path, swy)
    assert r.outcome == "approval_denied"
    assert branches(swy) == ["sqlparse-base"]
    assert "github.pull.create" not in swy.tools()


def test_failed_check_never_requests_approval(tmp_path):
    swy = FakeSwytchcode(tmp_path)
    r, _ = go(tmp_path, swy, OLD + """.replace('${', '\\\\${')""")
    assert r.outcome == "validation_failure"
    assert not [t for t in swy.tools() if t.startswith(("github.git", "github.pull"))]
    assert len(swy.emails) == 1


@pytest.mark.parametrize("problem", ["wrong_head", "approve_as", "no_policy"])
def test_wrong_head_is_enforcement_failure(tmp_path, problem):
    swy = FakeSwytchcode(tmp_path, "no_policy" if problem == "no_policy" else "approved")
    if problem != "no_policy":
        setattr(swy, problem, swy.commit(swy.git("rev-parse", f"{swy.base}^{{tree}}"), [swy.base]))
    r, _ = go(tmp_path, swy)
    assert r.outcome == "policy_enforcement_failure"
    assert len(swy.emails) == 1


@pytest.mark.parametrize("tool", ["github.issue.get2", "github.git.blobs.create", "github.pull.create"])
def test_failed_call_is_infrastructure_error(tmp_path, tool):
    swy = FakeSwytchcode(tmp_path)
    swy.broken = tool
    assert go(tmp_path, swy)[0].outcome == "infrastructure_error"


def test_lost_alert_does_not_change_the_outcome(tmp_path):
    swy = FakeSwytchcode(tmp_path)
    swy.broken = "gmail.user.send.create1"
    r, _ = go(tmp_path, swy, OLD + """.replace('${', '\\\\${')""")
    assert r.outcome == "validation_failure"
    assert "server error" in r.publication["alert_error"]
