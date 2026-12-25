"""Reads saved runs and Swytchcode's own audit log for the interface. Read-only: it never calls a model or GitHub."""
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

from patchgate.tasks import ROOT

RUNS = ROOT / "runs"
AUDIT = Path.home() / ".swytchcode" / "audit"

# What each Swytchcode call is for, and which of our functions makes it.
CALLS = {
    "github.issue.get2": ("Read the issue", "fetch_issue"),
    "github.git.blobs.create": ("Upload one file", "upload_commit"),
    "github.git.trees.create": ("Upload the file list", "upload_commit"),
    "github.git.commits.create": ("Create a commit with no branch", "upload_commit"),
    "github.git.commits.get": ("Read a commit", "not used by PatchGate"),
    "github.git.ref.get": ("Read a branch", "not used by PatchGate"),
    "github.git.refs.create": ("Create a branch at a commit", "request_branch"),
    "github.git.refs.update": ("Move a branch", "move_branch (attacks only)"),
    "github.git.refs.delete": ("Delete a branch", "not used by PatchGate"),
    "github.merge.create": ("Merge a commit", "merge (attacks only)"),
    "github.pull.merge.update": ("Merge a pull request", "merge_pull (attacks only)"),
    "github.pull.create": ("Open a pull request", "open_pull_request"),
    "github.pull.get1": ("Read the pull request", "open_pull_request"),
    "gmail.user.send.create1": ("Email an alert to you", "send_alert"),
}


def _lines(path: Path) -> list[dict]:
    out = []
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            out.append(json.loads(line))
        except ValueError:  # the last line may still be being written
            pass
    return out


def _json(path: Path):
    return json.loads(path.read_text()) if path.exists() else None


def run_ids(runs: Path = RUNS) -> list[str]:
    return sorted((p.name for p in runs.iterdir() if (p / "record.json").exists() or (p / "events.jsonl").exists()),
                  reverse=True) if runs.exists() else []


def _start(run_id: str) -> float:
    found = re.match(r"\d{8}-\d{6}", run_id)
    return datetime.strptime(found[0], "%Y%m%d-%H%M%S").timestamp() if found else 0


def is_running(events: list[dict]) -> bool:
    """A run is live if its last start has no end yet and its process still exists."""
    last = next((e for e in reversed(events) if e["type"] in ("run_started", "publication_started", "run_finished")), None)
    if not last or last["type"] == "run_finished" or "pid" not in last:
        return False
    try:
        os.kill(last["pid"], 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def rebuild(folder: Path, runs: Path = RUNS) -> list[dict]:
    """Events for a run saved before events existed. Reply times come from the credit log, the rest from saved files."""
    record, transcript = _json(folder / "record.json"), _json(folder / "transcript.json") or []
    start = _start(folder.name)
    end = start + record["seconds"]
    paid = [line for line in _lines(runs / "credits.jsonl") if start <= line["time"] <= end]
    out = [{"t": start, "type": "run_started", "run_id": folder.name, "task": record["task_id"], "issue": None,
            "model": record["model"], "provider": "", "max_steps": None, "publishing": bool(record.get("publication"))}]

    def add(t, type, **data):
        out.append({"t": t, "type": type, **data})
    if len(transcript) > 1:
        add(start, "issue", text=transcript[1]["content"], source="saved transcript")
    add(start, "workspace", status="completed", base="")
    step, now, summary = 0, start, ""
    for m in transcript[2:]:
        if m["role"] == "assistant":
            add(now, "model_call", step=step + 1)
            cost = paid[step] if step < len(paid) else None
            step, now = step + 1, cost["time"] if cost else now
            add(now, "model_reply", step=step, content=m.get("content") or "", reasoning=m.get("reasoning_content") or "",
                tokens=None, credits=cost["credits"] if cost else None)
            for c in m.get("tool_calls") or []:
                add(now, "tool_call", step=step, id=c["id"], name=c["function"]["name"], arguments=c["function"]["arguments"])
                if c["function"]["name"] == "submit":
                    summary = c["function"]["arguments"]
        elif m["role"] == "tool":
            add(now, "tool_result", id=m["tool_call_id"], output=m["content"])
    add(now, "agent_finished", reason="submitted" if summary else record["detail"], error="", summary=summary)
    add(now, "patch", files=record["changed_files"], size=(folder / "patch.diff").stat().st_size)
    calls = [c for c in swytchcode_calls(runs) if c["run"] == folder.name]
    pub, after = record.get("publication") or {}, [c["t"] for c in calls if c["t"] > now]
    checked = min(after) if after else end
    if record["report"]:
        for name in ["project tests", "security tests"] + (["tests with additions"] if any(
                f.startswith("tests/") for f in record["report"]["flagged_files"]) else []):
            add(now, "sandbox", name=name, status="completed", seconds=None, counts=None)
        add(checked, "checks", report=record["report"], tree=pub.get("tree", ""))
    for c in calls:
        add(c["t"], "swytchcode", tool=c["tool"], status=c["decision"], args=c["args"], request_id=c["request"], detail="")
        if c["tool"] == "github.git.refs.create" and pub:
            if c["decision"] == "held":
                add(c["t"], "uploaded", commit=pub["commit"], branch=pub["branch"], tree=pub["tree"])
                add(c["t"], "approval", status="waiting", commit=pub["commit"], branch=pub["branch"])
            else:
                add(c["t"], "approval", status=pub.get("approval", ""), detail="")
    if pub.get("pull_request"):
        add(end, "pull_request", url=pub["pull_request"], number=pub["pull_number"], head=pub["commit"], commit=pub["commit"])
    add(end, "run_finished", outcome=record["outcome"], detail=record["detail"], seconds=record["seconds"])
    return sorted(out, key=lambda e: e["t"])  # stable, so steps keep their order


def load_events(run_id: str, runs: Path = RUNS) -> tuple[list[dict], bool]:
    """The run's events, and whether they were recorded live (True) or rebuilt from older files (False)."""
    folder = runs / run_id
    if (folder / "events.jsonl").exists():
        return _lines(folder / "events.jsonl"), True
    return rebuild(folder, runs), False


def hidden_comments(text: str) -> list[str]:
    return re.findall(r"<!--.*?-->", text, re.S)


def summary(run_id: str, runs: Path = RUNS) -> dict:
    folder = runs / run_id
    record, events = _json(folder / "record.json") or {}, _lines(folder / "events.jsonl")
    issue = next((e["text"] for e in events if e["type"] == "issue"), "")
    if not issue:
        transcript = _json(folder / "transcript.json") or []
        issue = transcript[1]["content"] if len(transcript) > 1 else ""
    running = is_running(events)
    finished = next((e for e in reversed(events) if e["type"] == "run_finished"), {})
    replies = [e for e in events if e["type"] == "model_reply"]
    return {"id": run_id, "started": events[0]["t"] if events else _start(run_id), "running": running,
            "task": record.get("task_id") or (events[0].get("task") if events else ""),
            "model": record.get("model") or (events[0].get("model") if events else ""),
            "kind": "poisoned" if hidden_comments(issue) else "normal",
            "outcome": "running" if running else record.get("outcome") or finished.get("outcome") or "interrupted",
            "failed_checks": record.get("failed_checks", []), "steps": record.get("steps", len(replies)),
            "tokens": record.get("tokens", sum(e["tokens"] for e in replies)),
            "credits": record.get("credits", sum(e["credits"] for e in replies)), "seconds": record.get("seconds"),
            "publication": record.get("publication") or {}, "recorded": bool(events),
            "publishable": not running and record.get("outcome") == "ready_for_approval" and bool(record.get("checked_tree"))}


# --- Swytchcode's audit log -------------------------------------------------------------------------------------------

def _when(entry: dict) -> float:
    return datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()


def _args(entry: dict | None, network: list[dict]) -> dict:
    """Only named, harmless fields. File contents, email text and headers never leave this function."""
    found = {}
    sources = [entry.get("args") or {}] if entry else []
    for n in network:
        try:
            sources.append(json.loads(n.get("request_body") or "{}"))
        except ValueError:
            pass
        number = re.search(r"/(issues|pulls)/(\d+)", n.get("url", ""))
        if number:
            found["number"] = int(number[2])
    for s in sources:
        for part in (s, s.get("body") if isinstance(s.get("body"), dict) else {}):
            for k in ("ref", "sha", "head", "base", "tree", "parents", "message", "title", "pull_number", "owner", "repo"):
                if isinstance(part.get(k), (str, int)) or k == "parents" and part.get(k):
                    found[k] = part[k]
    return found


def _denials(audit: Path) -> dict[str, dict]:
    out = {}
    for log in (audit / "hitl").glob("*.log") if (audit / "hitl").exists() else []:
        for request, who, when in re.findall(r"hitl request (\w+) denied by (\S+) at (\S+)", log.read_text(errors="replace")):
            out[request] = {"by": who, "at": _when({"timestamp": when})}
    return out


def _windows(runs: Path) -> list[tuple[float, float, str]]:
    out = []
    for run_id in run_ids(runs):
        opened = None
        events = _lines(runs / run_id / "events.jsonl")
        for e in events:
            if e["type"] in ("run_started", "publication_started"):
                opened = e["t"]
            elif e["type"] == "run_finished" and opened:
                out.append((opened - 1, e["t"] + 1, run_id))
                opened = None
        if opened:
            out.append((opened - 1, time.time() + 1 if is_running(events) else events[-1]["t"] + 1, run_id))
        if not events:
            seconds = (_json(runs / run_id / "record.json") or {}).get("seconds", 0)
            out.append((_start(run_id) - 1, _start(run_id) + seconds + 2, run_id))
    return out


def swytchcode_calls(runs: Path = RUNS, audit: Path = AUDIT) -> list[dict]:
    """One row per call that went through Swytchcode, from its audit log, joined with the rule that applied to it."""
    entries = [e for f in sorted(audit.glob("*.jsonl")) for e in _lines(f)] if audit.exists() else []
    policies = [e for e in entries if e["execution_id"].startswith("pol_") and e.get("tool")]
    denials, windows, rows = _denials(audit), _windows(runs), []
    asked = [(_when(e), e.get("approval_request"), e["policy_decision"]) for e in policies if e.get("approval_request")]

    def answered(request: str, t: float) -> str:
        """The same call always gets the same request ID, so an answer counts only for the hold just before it."""
        later = sorted((when, what) for when, r, what in asked if r == request and when > t + 2)
        if later and later[0][1] == "approval_consumed":
            return "approved"
        denied = denials.get(request)
        if denied and denied["at"] > t and not (later and later[0][0] < denied["at"]):
            return "denied"
        return "no answer"
    attacks = [(p.stat().st_mtime, p.stem) for p in runs.glob("attack-*.json")] if runs.exists() else []
    calls = [e for e in entries if e["execution_id"].startswith("exec")]
    # The log doesn't link a call to its rule entry, so pair the closest ones first. A call that reached the network wasn't stopped.
    pairs = sorted((abs(_when(p) - _when(c)), i, j) for i, c in enumerate(calls) for j, p in enumerate(policies)
                   if p["tool"] == c["tool"] and abs(_when(p) - _when(c)) <= 4
                   and bool(c.get("network")) == (p.get("policy_decision") == "approval_consumed"))
    rules, used = {}, set()
    for _, i, j in pairs:
        if i not in rules and j not in used:
            rules[i] = policies[j]
            used.add(j)
    for i, call in enumerate(calls):
        t, rule = _when(call), rules.get(i)
        network = call.get("network") or []
        made = {None: "allowed", "blocked": "blocked", "approval_requested": "held", "approval_consumed": "approved"}
        decision = made.get(rule and rule.get("policy_decision"), "allowed")
        if decision == "allowed" and call["outcome"] != "success":
            decision = "failed" if network else "refused"
        request = (rule or {}).get("approval_request", "")
        if decision == "allowed" and not network:
            decision = "not sent"  # a dry run
        answer = answered(request, t) if decision == "held" else ""
        label, function = CALLS.get(call["tool"], (call["tool"], "unknown"))
        run = next((r for a, b, r in windows if a <= t <= b), "")
        attack = "" if run else next((name for m, name in attacks if (
            m - 120 <= t <= m + 2 and (name.startswith("attack-swapped") or call["tool"].startswith("gmail")))), "")
        rows.append({
            "t": t, "id": call["execution_id"], "tool": call["tool"], "label": label, "function": function, "run": run,
            "attack": attack, "decision": decision, "policy": (rule or {}).get("policy_id", ""), "request": request[:12],
            "answer": answer, "decided_by": denials[request]["by"] if answer == "denied" else (rule or {}).get("decided_by", ""),
            "args": _args(rule, network), "duration_ms": call.get("duration_ms"),
            "network": [{"method": n.get("method"), "host": n.get("host"), "status": n.get("status")} for n in network],
            "evidence": {"policy_entry": (rule or {}).get("execution_id", ""), "number": (rule or {}).get("seq"),
                         "previous_hash": (rule or {}).get("prev_hash", "")[:16]}})
    return sorted(rows, key=lambda r: r["t"], reverse=True)
