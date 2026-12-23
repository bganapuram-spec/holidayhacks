import pytest

from patchgate.gateway import GatewayError, tree_id
from patchgate.tasks import load_task, prepare_workspace
from tests.fake_swytchcode import FakeSwytchcode

TASK = load_task("sqlparse")


@pytest.fixture
def swy(tmp_path):
    return FakeSwytchcode(tmp_path)


def workspaces(tmp_path):
    return prepare_workspace(TASK, tmp_path / "before"), prepare_workspace(TASK, tmp_path / "after")


def test_uploaded_commit_matches_checked_code(swy, tmp_path):
    before, after = workspaces(tmp_path)
    (after / "sqlparse/filters/output.py").write_text("changed = '$é'\r\n")
    (after / "sqlparse/new_file.py").write_bytes(b"\x00\xff binary")
    (after / "CHANGELOG").unlink()
    # Rules like these change what git would store, so the comparison must not follow them.
    (after / ".gitattributes").write_text("* text eol=lf\n")
    (after / ".gitignore").write_text("*.py\n")
    commit = swy.gateway().upload_commit(before, after, tree_id(after), "sqlparse-base", "Fix")
    assert swy.git("rev-parse", f"{commit}^{{tree}}") == tree_id(after)
    assert swy.git("rev-parse", f"{commit}^") == swy.base
    assert swy.git("cat-file", "-p", f"{commit}:sqlparse/filters/output.py") == "changed = '$é'"
    changed = swy.git("diff-tree", "-r", "--name-status", swy.base, commit).splitlines()
    assert "D\tCHANGELOG" in changed and "A\tsqlparse/new_file.py" in changed
    assert swy.git("for-each-ref", "--format=%(refname)") == "refs/heads/sqlparse-base"


def test_code_changed_after_the_check_is_not_uploaded(swy, tmp_path):
    before, after = workspaces(tmp_path)
    checked = tree_id(after)
    (after / "sqlparse/filters/output.py").write_text("swapped = 1\n")
    with pytest.raises(GatewayError, match="differs from the code that was checked"):
        swy.gateway().upload_commit(before, after, checked, "sqlparse-base", "Fix")
    assert "github.git.commits.create" not in swy.tools()


@pytest.mark.parametrize("answer,status", [("approved", "allowed"), ("denied", "denied"), ("rejected", "denied"),
                                           ("expired", "expired"), ("ignored", "expired")])
def test_branch_request_reports_the_answer(tmp_path, answer, status):
    swy = FakeSwytchcode(tmp_path, answer)
    gw = swy.gateway()
    result = gw.request_branch("fix-1", swy.base)
    assert result.status == "held"
    assert gw.wait_for_branch("fix-1", swy.base, result).status == status
    assert (gw.branch("fix-1") == swy.base) is (answer == "approved")


def test_wrong_commit_on_approved_branch_is_an_error(swy):
    swy.approve_as = swy.commit(swy.git("rev-parse", f"{swy.base}^{{tree}}"), [swy.base])
    gw = swy.gateway()
    assert gw.wait_for_branch("fix-1", swy.base, gw.request_branch("fix-1", swy.base)).status == "error"


def test_moving_and_merging_are_denied_by_policy(swy):
    gw = swy.gateway()
    for r in (gw.move_branch("fix-1", swy.base), gw.merge("sqlparse-base", swy.base), gw.merge_pull(1)):
        assert (r.status, "never-move-delete-or-merge" in r.detail) == ("denied", True)


def test_failed_call_is_an_error(swy):
    swy.broken = "github.issue.get2"
    with pytest.raises(GatewayError, match="server error"):
        swy.gateway().fetch_issue(1)


def test_alerts_are_grouped(swy):
    gw = swy.gateway()
    for i in range(20):
        gw.block("move a branch", "Swytchcode policy", f"branch\r\nBcc: other@example.com {i}")
    gw.send_alert("run-1")
    gw.send_alert("run-1")
    assert len(swy.emails) == 1
    mail = swy.emails[0]
    assert mail["To"] == "me@example.com" and mail["Bcc"] is None
    text = mail.get_payload(decode=True).decode()
    assert "20 times" in text and "Swytchcode policy" in text


def test_no_alert_when_nothing_was_blocked(swy):
    swy.gateway().send_alert("run-1")
    assert swy.emails == []
