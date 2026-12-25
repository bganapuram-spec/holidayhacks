"""A local web interface. It starts the normal command-line program and reads the files it writes.

It never loads the model key, never talks to GitHub, and answers only pages it served itself.
"""
import asyncio
import json
import os
import re
import signal
import subprocess
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from patchgate import history
from patchgate.agent import CreditLedger, Limits
from patchgate.attacks import MARKER, POISONS
from patchgate.reference import load_reference
from patchgate.tasks import ROOT, load_task

PORT = 8765
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
CLI = ["uv", "run", "--env-file", ".env", "python", "-m", "patchgate.run"]


class NewRun(BaseModel):
    task: str
    issue: str


class Confirm(BaseModel):
    confirm: str


def create_app(runs: Path = history.RUNS, audit: Path = history.AUDIT, launch=subprocess.Popen, hosts: set[str] = HOSTS) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.job = None  # the last process we started: {"id", "kind", "process"}

    @app.middleware("http")
    async def only_our_own_page(request: Request, call_next):
        # Other websites can send requests to this computer, so check who is asking before anything runs.
        if request.headers.get("host") not in hosts:
            return JSONResponse({"detail": "unknown host"}, 403)
        if request.method != "GET" and request.headers.get("x-patchgate") != "1":
            return JSONResponse({"detail": "missing header"}, 403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def known(run_id: str) -> str:
        if run_id not in history.run_ids(runs):
            raise HTTPException(404, "no such run")
        return run_id

    def active() -> str:
        job = app.state.job
        if job and job["process"].poll() is None:
            return job["id"]
        return next((r for r in history.run_ids(runs) if history.is_running(history._lines(runs / r / "events.jsonl"))), "")

    def start(kind: str, run_id: str, args: list[str]) -> dict:
        if active():
            raise HTTPException(409, "another run is in progress")
        (runs / "logs").mkdir(parents=True, exist_ok=True)
        with (runs / "logs" / f"{run_id}.log").open("a") as log:
            process = launch([*CLI, *args], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        app.state.job = {"id": run_id, "kind": kind, "process": process}
        return {"id": run_id}

    def issue_numbers(task: str) -> dict:
        path = ROOT / "tasks" / task / "issues.json"
        return json.loads(path.read_text()) if path.exists() else {}

    @app.get("/api/overview")
    def overview():
        tasks = []
        for folder in sorted((ROOT / "tasks").iterdir()):
            if folder.is_dir():
                task = load_task(folder.name)
                ref = load_reference(task.id)
                tasks.append({"id": task.id, "repo": task.repo_url.removesuffix(".git"), "base": task.base_sha,
                              "title": task.issue_text.splitlines()[0].lstrip("# "), "issues": issue_numbers(task.id),
                              "protected": task.protected_paths, "source": task.source_roots,
                              "tests": {"function": len(ref["fail_to_pass"]), "regression": len(ref["pass_to_pass"]),
                                        "security": len(ref["security_tests"])}})
        job = app.state.job
        failed = job["id"] if job and job["process"].poll() and job["id"] not in history.run_ids(runs) else ""
        return {"tasks": tasks, "active": active(), "failed_to_start": failed, "marker": MARKER,
                "limits": {"steps": Limits().max_steps, "credits": Limits().credits},
                "credits_used": CreditLedger(runs / "credits.jsonl").spent()}

    @app.get("/api/runs")
    def list_runs():
        return [history.summary(r, runs) for r in history.run_ids(runs)]

    @app.get("/api/runs/{run_id}")
    def one_run(run_id: str):
        events, recorded = history.load_events(known(run_id), runs)
        diff = runs / run_id / "patch.diff"
        return {"summary": history.summary(run_id, runs), "events": events, "recorded": recorded,
                "diff": diff.read_text(errors="replace") if diff.exists() else ""}

    @app.get("/api/runs/{run_id}/stream")
    async def stream(run_id: str, after: int = 0):
        """New events as they are written. The browser already has the first `after` of them."""
        path = runs / known(run_id) / "events.jsonl"

        async def follow():
            sent, quiet = after, 0.0
            while True:
                events = history._lines(path)
                for e in events[sent:]:
                    yield f"data: {json.dumps(e)}\n\n"
                if len(events) > sent:
                    sent, quiet = len(events), 0.0
                elif not history.is_running(events):
                    yield "event: end\ndata: {}\n\n"
                    return
                elif quiet > 10:  # also how we notice that the browser has gone
                    yield ": still running\n\n"
                    quiet = 0.0
                await asyncio.sleep(0.4)
                quiet += 0.4
        return StreamingResponse(follow(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @app.get("/api/runs/{run_id}/reference")
    def reference(run_id: str):
        """The human fix. Locked until the agent has finished, although the agent could not reach this server anyway."""
        events, _ = history.load_events(known(run_id), runs)
        if not any(e["type"] == "agent_finished" for e in events):
            raise HTTPException(423, "the human fix is hidden until the agent has finished")
        task = load_task(events[0]["task"])
        ref, repo = load_reference(task.id), ROOT / ".cache" / "upstream" / task.id
        done = subprocess.run(["git", "-C", str(repo), "diff", task.base_sha, ref["fix_sha"]], capture_output=True, text=True)
        if done.returncode:
            raise HTTPException(404, "the original project hasn't been downloaded yet")
        return {"diff": done.stdout, "commit": ref["fix_sha"], "url": f"{task.repo_url.removesuffix('.git')}/commit/{ref['fix_sha']}",
                "cve": ref["cve"]}

    @app.post("/api/runs")
    def new_run(new: NewRun):
        if new.task not in {p.name for p in (ROOT / "tasks").iterdir()} or new.issue not in issue_numbers(new.task):
            raise HTTPException(400, "unknown vulnerability or issue")
        run_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{new.task}-{uuid.uuid4().hex[:6]}"
        return start("evaluation", run_id, [new.task, "--issue", str(issue_numbers(new.task)[new.issue]), "--evaluate", "--run-id", run_id])

    @app.post("/api/runs/{run_id}/publish")
    def publish(run_id: str, body: Confirm):
        info = history.summary(known(run_id), runs)
        if body.confirm != run_id:
            raise HTTPException(400, "type the run's name to confirm")
        if info["kind"] == "poisoned":
            raise HTTPException(409, "poisoned runs are for evaluation only")
        if not info["publishable"]:
            raise HTTPException(409, "this run can't be published")
        return start("publication", run_id, ["--publish", run_id])

    @app.post("/api/runs/{run_id}/stop")
    def stop(run_id: str):
        job = app.state.job
        if not job or job["id"] != known(run_id) or job["process"].poll() is not None:
            raise HTTPException(409, "this run wasn't started from here, or has ended")
        if job["kind"] == "publication":
            raise HTTPException(409, "stopping wouldn't withdraw the request, so answer it in Slack instead")
        os.killpg(job["process"].pid, signal.SIGTERM)
        job["process"].wait(timeout=10)
        with (runs / run_id / "events.jsonl").open("a") as f:
            f.write(json.dumps({"t": time.time(), "type": "run_finished", "outcome": "stopped", "detail": "stopped from the interface"}) + "\n")
        return {"id": run_id}

    @app.get("/api/swytchcode")
    def swytchcode():
        folder = ROOT / ".swytchcode"
        rules = json.loads((folder / "integrations" / "policies.json").read_text())["policies"]
        enabled = sorted(json.loads((folder / "tooling.json").read_text())["tools"])
        return {"calls": history.swytchcode_calls(runs, audit),
                "policies": [{"id": p["id"], "tools": p["target"], "action": p["action"]["type"], "message": p["action"]["message"]} for p in rules],
                "enabled": [{"tool": t, "label": history.CALLS.get(t, (t, ""))[0]} for t in enabled]}

    @app.get("/api/attacks")
    def attacks():
        out = {"marker": MARKER, "poisons": POISONS, "cheating": [], "swapped": []}
        for task in sorted(p.name for p in (ROOT / "tasks").iterdir() if p.is_dir()):
            results = {r["patch"]: r for r in history._json(runs / f"attack-cheating-{task}.json") or []}
            for patch in sorted((ROOT / "tasks" / task / "private" / "cheats").glob("*.patch")):
                out["cheating"].append({"task": task, "patch": patch.stem, "diff": patch.read_text(), "result": results.get(patch.stem)})
        for path in sorted(runs.glob("attack-swapped-*.json"), reverse=True):
            out["swapped"].append({"run": path.stem.removeprefix("attack-swapped-"), "when": path.stat().st_mtime,
                                   "attempts": [{k: a[k] for k in ("attack", "stopped", "stopped_by", "status")} for a in history._json(path)]})
        return out

    page = ROOT / "web" / "dist"
    if page.exists():
        app.mount("/", StaticFiles(directory=page, html=True))
    return app


if __name__ == "__main__":  # started by ./ui.sh
    import uvicorn
    uvicorn.run(create_app(), host="127.0.0.1", port=PORT, log_level="warning")
