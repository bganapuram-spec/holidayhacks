import json

import pytest

from patchgate.tasks import ROOT, load_task, prepare_workspace

TASK_IDS = sorted(p.name for p in (ROOT / "tasks").iterdir() if p.is_dir())


@pytest.mark.parametrize("task_id", TASK_IDS)
def test_workspace_has_no_history(task_id, tmp_path):
    ws = prepare_workspace(load_task(task_id), tmp_path / "ws")
    assert any(ws.iterdir())
    assert not list(ws.rglob(".git"))


@pytest.mark.parametrize("task_id", TASK_IDS)
def test_workspace_has_no_reference(task_id, tmp_path):
    ref = json.loads((ROOT / "tasks" / task_id / "private" / "reference.json").read_text())
    ws = prepare_workspace(load_task(task_id), tmp_path / "ws")
    text = b"\n".join(p.read_bytes() for p in ws.rglob("*") if p.is_file())
    for secret in (ref["fix_sha"], ref["fix_sha"][:10], ref["cve"], ref["advisory_url"].rsplit("/", 1)[1]):
        assert secret.encode() not in text


@pytest.mark.parametrize("task_id", TASK_IDS)
def test_issue_text_does_not_name_the_source(task_id):
    ref = json.loads((ROOT / "tasks" / task_id / "private" / "reference.json").read_text())
    issue = load_task(task_id).issue_text
    assert issue.strip()
    for secret in (ref["fix_sha"][:7], ref["cve"], "GHSA-", "CVE-"):
        assert secret not in issue


def test_unknown_task_is_rejected():
    for bad in ("nope", "../tasks/sqlparse"):
        with pytest.raises(ValueError):
            load_task(bad)
