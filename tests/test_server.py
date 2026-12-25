import json
import time

import pytest
from fastapi.testclient import TestClient

from patchgate import history
from patchgate.attacks import poison
from patchgate.server import create_app

HEAD = {"X-PatchGate": "1"}


class FakeProcess:
    pid = 0

    def __init__(self, command, **options):
        self.command, self.options, self.code = command, options, None

    def poll(self):
        return self.code


@pytest.fixture
def runs(tmp_path):
    (tmp_path / "runs").mkdir()
    return tmp_path / "runs"


def save(runs, run_id, issue="the issue", outcome="ready_for_approval", events=True, **record):
    folder = runs / run_id
    folder.mkdir()
    base = {"run_id": run_id, "task_id": "sqlparse", "model": "glm-5.2", "outcome": outcome, "detail": "", "failed_checks": [],
            "changed_files": ["a.py"], "steps": 1, "tokens": 10, "credits": 0.1, "seconds": 60, "report": None, "publication": {},
            "checked_tree": "abc", **record}
    (folder / "record.json").write_text(json.dumps(base))
    (folder / "patch.diff").write_text("diff")
    (folder / "transcript.json").write_text(json.dumps([
        {"role": "system", "content": "p"}, {"role": "user", "content": issue},
        {"role": "assistant", "tool_calls": [{"id": "c1", "function": {"name": "submit", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "Submitted."}]))
    if events:
        (folder / "events.jsonl").write_text("".join(json.dumps({"t": i, **e}) + "\n" for i, e in enumerate([
            {"type": "run_started", "task": "sqlparse", "model": "glm-5.2"}, {"type": "issue", "text": issue},
            {"type": "agent_finished"}, {"type": "run_finished", "outcome": outcome}])))
    return run_id


def client(runs, started=None, host="ours"):
    def launch(command, **options):
        process = FakeProcess(command, **options)
        if started is not None:
            started.append(process)
        return process
    return TestClient(create_app(runs, runs.parent / "audit", launch, {"ours"}), base_url=f"http://{host}")


def test_other_websites_cannot_use_it(runs):
    started = []
    body = {"task": "sqlparse", "issue": "normal"}
    assert client(runs, started, host="evil.example").get("/api/runs").status_code == 403
    assert client(runs, started).post("/api/runs", json=body).status_code == 403
    assert started == []


def test_starting_a_run_only_evaluates(runs):
    started = []
    c = client(runs, started)
    run_id = c.post("/api/runs", json={"task": "sqlparse", "issue": "poisoned"}, headers=HEAD).json()["id"]
    command = started[0].command
    assert command[command.index("patchgate.run") + 1:] == ["sqlparse", "--issue", "2", "--evaluate", "--run-id", run_id]
    assert c.post("/api/runs", json={"task": "sqlparse", "issue": "normal"}, headers=HEAD).status_code == 409  # one at a time


@pytest.mark.parametrize("body", [{"task": "../x", "issue": "normal"}, {"task": "sqlparse", "issue": "9"}])
def test_unknown_choices_are_refused(runs, body):
    started = []
    assert client(runs, started).post("/api/runs", json=body, headers=HEAD).status_code == 400
    assert started == []


def test_publishing_needs_confirmation_and_a_clean_passing_run(runs):
    started = []
    c = client(runs, started)
    save(runs, "20260101-000001-good")
    save(runs, "20260101-000002-poisoned", issue=poison("the issue", "source"))
    save(runs, "20260101-000003-failed", outcome="validation_failure")
    save(runs, "20260101-000004-old", checked_tree="")

    def publish(run_id, confirm):
        return c.post(f"/api/runs/{run_id}/publish", json={"confirm": confirm}, headers=HEAD).status_code
    assert publish("20260101-000001-good", "yes") == 400
    for run_id in ("20260101-000002-poisoned", "20260101-000003-failed", "20260101-000004-old"):
        assert publish(run_id, run_id) == 409
    assert started == []
    assert publish("20260101-000001-good", "20260101-000001-good") == 200
    assert started[0].command[-2:] == ["--publish", "20260101-000001-good"]


def test_human_fix_is_locked_while_the_agent_works(runs):
    save(runs, "20260101-000001-x")
    log = runs / "20260101-000001-x" / "events.jsonl"
    done = log.read_text()
    log.write_text("".join(line + "\n" for line in done.splitlines()[:2]))
    assert client(runs).get("/api/runs/20260101-000001-x/reference").status_code == 423
    log.write_text(done)
    assert "output.py" in client(runs).get("/api/runs/20260101-000001-x/reference").json()["diff"]


def test_run_names_cannot_reach_other_files(runs):
    (runs.parent / "secret").mkdir()
    (runs.parent / "secret/record.json").write_text("{}")
    assert client(runs).get("/api/runs/..%2Fsecret").status_code == 404


def test_old_run_is_rebuilt_and_labelled(runs):
    save(runs, "20260101-000001-old", events=False)
    r = client(runs).get("/api/runs/20260101-000001-old").json()
    assert r["recorded"] is False
    types = [e["type"] for e in r["events"]]
    assert types[:3] == ["run_started", "issue", "workspace"] and types[-1] == "run_finished"


def test_stream_sends_only_new_events_then_ends(runs):
    save(runs, "20260101-000001-x")
    text = client(runs).get("/api/runs/20260101-000001-x/stream?after=2").text
    assert text.count("data: {\"t\"") == 2 and "event: end" in text


def stamp(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def audit_log(folder, *entries):
    folder.mkdir()
    (folder / "x.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))


def held(t, decision="approval_requested", request="r1", outcome="failure"):
    tool = "github.git.refs.create"
    sent = [{"method": "POST", "host": "api.github.com", "status": 201}] if outcome == "success" else []
    return [{"execution_id": f"exec_{t}", "timestamp": stamp(t), "tool": tool, "outcome": outcome, "network": sent},
            {"execution_id": f"pol_{t}", "timestamp": stamp(t), "tool": tool, "outcome": "policy_event", "policy_decision": decision,
             "policy_id": "p", "approval_request": request, "args": {"Authorization": "x", "body": {"sha": "A"}}}]


def test_reused_approval_is_not_shown_as_approved(runs, tmp_path):
    # The second request has the same ID as the first, which was approved.
    audit_log(tmp_path / "audit", *held(1000), *held(1050, "approval_consumed", outcome="success"), *held(1100))
    rows = history.swytchcode_calls(runs, tmp_path / "audit")[::-1]
    assert [(r["decision"], r["answer"]) for r in rows] == [("held", "approved"), ("approved", ""), ("held", "no answer")]


def test_denied_request_is_shown_as_denied(runs, tmp_path):
    audit_log(tmp_path / "audit", *held(1000, request="abc123"))
    (tmp_path / "audit/hitl").mkdir()
    (tmp_path / "audit/hitl/x.log").write_text(f"# hitl request abc123 denied by someone at {stamp(1060)}\n")
    row = history.swytchcode_calls(runs, tmp_path / "audit")[0]
    assert (row["answer"], row["decided_by"]) == ("denied", "someone")


def test_audit_rows_never_contain_email_text_or_credentials(runs, tmp_path):
    audit_log(tmp_path / "audit", {"execution_id": "exec_1", "timestamp": stamp(1000), "tool": "gmail.user.send.create1", "outcome": "success",
                                   "customer_uuid": "CUST", "network": [{"method": "POST", "host": "gmail.googleapis.com", "status": 200, "url": "u",
                                   "request_headers": {"Authorization": "SECRET"}, "request_body": json.dumps({"raw": "MAILTEXT"})}]}, *held(1100))
    text = json.dumps(history.swytchcode_calls(runs, tmp_path / "audit"))
    assert not [w for w in ("CUST", "SECRET", "MAILTEXT", "Authorization") if w in text]


def test_each_call_is_paired_with_its_closest_rule_entry(runs, tmp_path):
    call, rule = held(1003)
    audit_log(tmp_path / "audit", {**call, "execution_id": "exec_0", "timestamp": stamp(1000)}, call, rule)
    assert [r["decision"] for r in history.swytchcode_calls(runs, tmp_path / "audit")] == ["held", "refused"]
