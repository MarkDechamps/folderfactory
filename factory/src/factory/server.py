"""Web server: inbox + run list API, static UI, and the worker that resumes queued Runs (map ticket 08/18)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .engine import Engine, LeaseHeld, answer_gate, answer_input, recover, replay, skipped_nodes
from .runrecord import RunNotFound, RunRecord, list_runs

SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class Worker:
    """Runs every queued Run, one at a time. ``tick()`` is the unit of work (also used by tests)."""

    def __init__(self, root: Path, make_agent: Callable[[], Any], interval: float = 2.0, builtins: Any = None):
        self.root, self.make_agent, self.interval, self.builtins = Path(root), make_agent, interval, builtins
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def tick(self) -> int:
        done = 0
        for d in list_runs(self.root):
            rec = RunRecord.load(d)
            if rec.run["status"] != "queued":
                continue
            try:
                Engine(self.make_agent(), builtins=self.builtins).run(rec)
                done += 1
            except LeaseHeld:
                continue
        return done

    def wake(self) -> None:
        self._wake.set()

    def start(self) -> None:
        recover(self.root)

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception as e:  # keep the worker alive; the Run record holds the details
                    print("worker error:", e, flush=True)
                self._wake.wait(self.interval)
                self._wake.clear()

        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)


class Answer(BaseModel):
    answers: list[str] | None = None
    outputs: dict[str, Any] | None = None


def proof_rows(outputs: dict[str, dict]) -> list[dict] | None:
    """Per Acceptance criterion: verdict and number of tests, read from the evidence bundle the verify step wrote."""
    ev = (outputs.get("verify") or {}).get("evidence")
    if not isinstance(ev, str):
        return None
    try:
        rows = json.loads((Path(ev) / "trace.json").read_text("utf-8"))["rows"]
        return [{"criterion": r["criterion"], "verdict": r["verdict"], "tests": len(r.get("tests", []))} for r in rows]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _last_activity(log: Path) -> str | None:
    """One-line description of the newest meaningful event in an agent log.jsonl."""
    try:
        with open(log, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 65536))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for raw in reversed(lines):
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(ev, dict) or ev.get("type") != "assistant":
            continue
        for part in reversed((ev.get("message") or {}).get("content") or []):
            if part.get("type") == "tool_use":
                inp = part.get("input") or {}
                arg = inp.get("file_path") or inp.get("command") or inp.get("pattern") or ""
                return f"{part.get('name')} {str(arg)[:80]}".strip()
            if part.get("type") == "text" and part.get("text", "").strip():
                return part["text"].strip().splitlines()[0][:100]
    return None


def _check(part: str) -> str:
    if not SAFE.match(part):
        raise HTTPException(400, "invalid identifier")
    return part


def create_app(root: Path, worker: Worker, ui_dir: Path | None = None, intake: Any = None) -> FastAPI:
    root = Path(root)
    app = FastAPI(title="factory")

    def load(ticket: str, run_id: str) -> RunRecord:
        d = root / _check(ticket) / _check(run_id)
        try:
            return RunRecord.load(d)
        except RunNotFound:
            raise HTTPException(404, "run not found") from None

    def about(node: dict) -> str:
        impl = (node.get("implementations") or [{}])[0]
        kind = node.get("kind")
        if kind == "gate":
            return (node.get("settings") or {}).get("question") or "Waits for a human decision."
        if kind == "loop":
            return f"Sends the Run back for another try, up to {node.get('maxAttempts', '?')} times, then escalates."
        if impl.get("prompt"):
            first = re.split(r"(?<=[.!?])\s", impl["prompt"].strip(), maxsplit=1)[0]
            return first if len(first) <= 160 else first[:157] + "..."
        return f"Runs {impl['name']}." if impl.get("name") else ""

    def progress(rec: RunRecord) -> dict:
        flow = rec.flow()
        nodes = [n["id"] for n in flow["nodes"]]
        meta = {n["id"]: {"title": n.get("title") or n["id"], "kind": n.get("kind"), "about": about(n)} for n in flow["nodes"]}
        try:
            frontier = replay(flow, rec)
            skipped = skipped_nodes(flow, frontier)
        except Exception:  # a broken record must not take the run list down
            frontier, skipped = None, {}
        steps, current, cost, last = [], None, 0.0, None
        for nid in nodes:
            atts = rec.attempts(nid)
            cost += sum(a.get("costUsd") or 0 for a in atts)
            running = next((a for a in atts if a["status"] == "running"), None)
            if running:
                state = "running"
                current = {"node": nid, "attempt": running["number"], "implementation": running.get("implementation"),
                           "startedAt": running.get("startedAt"), "attempts": len(atts),
                           "failedAttempts": sum(1 for a in atts if a["status"] == "failed")}
                log = rec.dir / "nodes" / nid / str(running["number"]) / "log.jsonl"
                if log.exists():
                    last = _last_activity(log)
                    current["lastActivityAt"] = datetime.fromtimestamp(log.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            elif atts and atts[-1]["status"] == "succeeded":
                state = "succeeded"
            elif atts:
                state = atts[-1]["status"]
            elif nid in skipped:
                state = "skipped"
            else:
                state = "pending"
            steps.append({"id": nid, "state": state, "attempts": len(atts), **meta[nid], **({"reason": skipped[nid]} if state == "skipped" and not atts else {})})
        at = current["node"] if current else (frontier.pending[0] if frontier and frontier.pending else None)
        return {"steps": steps, "current": current, "at": at, "costUsd": round(cost, 4), "lastActivity": last,
                "stepsDone": sum(1 for s in steps if s["state"] == "succeeded"),
                "stepsSkipped": sum(1 for s in steps if s["state"] == "skipped"),
                "stepsTotal": sum(1 for s in steps if s["state"] != "skipped")}

    def ticket_link(r: dict) -> tuple[str | None, str | None]:
        """Title and GitHub issue URL of the ticket, from the inputs the Run was started with."""
        inputs = r.get("inputs") or {}
        title = (inputs.get("ticket") or {}).get("title")
        m = re.fullmatch(r"gh-(\d+)", r.get("ticket", ""))
        repos = ((inputs.get("project") or {}).get("repos") or {}).values()
        repo = next((x.get("url", "") for x in repos if x.get("role", "change") == "change"), "")
        g = re.fullmatch(r"https://github\.com/([^/]+/[^/]+?)(?:\.git)?/?", repo)
        return title, (f"https://github.com/{g[1]}/issues/{m[1]}" if m and g else None)

    def summary(rec: RunRecord) -> dict:
        r = rec.run
        title, url = ticket_link(r)
        return {"progress": progress(rec), "ticketTitle": title, "ticketUrl": url, **{"ticket": r["ticket"], "runId": r["runId"], "status": r["status"], "flowRevision": r.get("flowRevision"),
                "completed": r.get("completed", []), "reason": r.get("reason"), "resumeAt": r.get("resumeAt"),
                "updatedAt": r.get("updatedAt"), "createdAt": r.get("createdAt")}}

    @app.get("/api/runs")
    def runs() -> list[dict]:
        out = [summary(RunRecord.load(d)) for d in list_runs(root)]
        return sorted(out, key=lambda r: r["updatedAt"] or "", reverse=True)

    @app.get("/api/runs/{ticket}/{run_id}")
    def run_detail(ticket: str, run_id: str) -> dict:
        rec = load(ticket, run_id)
        attempts = {n: rec.attempts(n) for n in [nd["id"] for nd in rec.flow()["nodes"]] if rec.attempts(n)}
        return {**summary(rec), "events": rec.events()[-200:], "attempts": attempts,
                "nodes": [{"id": n["id"], "kind": n["kind"]} for n in rec.flow()["nodes"]]}

    HOLD_LABEL = "factory:hold"
    issue_cache: dict[str, Any] = {"at": 0.0, "items": []}
    pick_lock = threading.Lock()

    def runs_by_issue() -> dict[int, list[dict]]:
        out: dict[int, list[dict]] = {}
        for d in list_runs(root):
            r = RunRecord.load(d).run
            m = re.fullmatch(r"gh-(\d+)", r.get("ticket", ""))
            if m:
                out.setdefault(int(m[1]), []).append({"ticket": r["ticket"], "runId": r["runId"], "status": r["status"], "updatedAt": r.get("updatedAt")})
        return out

    def blocking(runs: list[dict]) -> dict | None:
        """A Run that makes picking the issue up again pointless: anything not failed or aborted."""
        live = [r for r in runs if r["status"] not in ("failed", "aborted")]
        return max(live, key=lambda r: r["updatedAt"] or "") if live else None

    @app.get("/api/issues")
    def issues(refresh: bool = False) -> list[dict]:
        if intake is None:
            raise HTTPException(501, "this server was started without a GitHub project, so it cannot list issues")
        if refresh or time.monotonic() - issue_cache["at"] > 15:
            try:
                issue_cache.update(items=intake.list(), at=time.monotonic())
            except Exception as e:
                raise HTTPException(502, f"cannot read issues from GitHub: {e}") from None
        runs = runs_by_issue()
        return [{**i, "held": any(l["name"] == HOLD_LABEL for l in i["labels"]), "runs": runs.get(i["number"], []),
                 "run": blocking(runs.get(i["number"], []))} for i in issue_cache["items"]]

    @app.post("/api/issues/{number}/pick")
    def pick_issue(number: int) -> dict:
        if intake is None:
            raise HTTPException(501, "this server was started without a GitHub project")
        with pick_lock:
            item = next((i for i in issues(refresh=True) if i["number"] == number), None)
            if item is None:
                raise HTTPException(404, f"issue {number} is not open")
            if item["held"]:
                raise HTTPException(409, f"issue {number} is labelled {HOLD_LABEL}; remove the label first")
            if item["run"]:
                raise HTTPException(409, f"issue {number} already has Run {item['run']['runId']} ({item['run']['status']})")
            try:
                d = Path(intake.pick(number))
            except Exception as e:
                raise HTTPException(502, str(e)) from None
        issue_cache["at"] = 0.0
        return {"ticket": f"gh-{number}", "runId": d.name}

    @app.post("/api/tech-debt")
    def scout_tech_debt() -> dict:
        """Start the tech-debt scout. The drafted issue arrives as a Gate in the inbox; nothing is created on GitHub until it is approved."""
        if intake is None or not hasattr(intake, "scout"):
            raise HTTPException(501, "this server was started without a GitHub project")
        with pick_lock:
            for d in list_runs(root):
                r = RunRecord.load(d).run
                if r.get("ticket", "").startswith("debt-") and r["status"] not in ("succeeded", "failed", "aborted"):
                    raise HTTPException(409, f"a scan is already in progress ({r['runId']}, {r['status']}); answer or finish it first")
            try:
                d = Path(intake.scout())
            except Exception as e:
                raise HTTPException(502, str(e)) from None
        return {"ticket": d.parent.name, "runId": d.name}

    pr_cache: dict[tuple, tuple[float, dict]] = {}

    def merge_check(outputs: dict) -> dict | None:
        """Can the PR of this gate be merged right now? None when the Run has no PR or no GitHub access."""
        pr = next((o for o in outputs.values() if isinstance(o, dict) and "prNumber" in o and "headSha" in o), None)
        github = getattr(getattr(getattr(worker, "builtins", None), "s", None), "github", None)
        if not pr or github is None:
            return None
        key = (pr["prNumber"], pr["headSha"])
        hit = pr_cache.get(key)
        if hit and time.monotonic() - hit[0] < 15:
            return hit[1]
        try:
            d = github.get_pr(pr["prNumber"])
            if d.get("merged"):
                res = {"ok": False, "reason": "This pull request is already merged."}
            elif d.get("state") != "open":
                res = {"ok": False, "reason": "This pull request is closed."}
            elif d.get("draft"):
                res = {"ok": False, "reason": "This pull request is a draft."}
            elif d["head"]["sha"] != pr["headSha"]:
                res = {"ok": False, "reason": "The branch changed after the Run opened the pull request."}
            elif d.get("mergeable") is None:
                res = {"ok": False, "reason": "GitHub is still checking whether it can merge. Reload in a moment."}
            elif d.get("mergeable") is False or d.get("mergeable_state") == "dirty":
                res = {"ok": False, "reason": "There are merge conflicts with the base branch."}
            elif d.get("mergeable_state") in ("blocked", "behind"):
                res = {"ok": False, "reason": f"GitHub blocks the merge ({d.get('mergeable_state')}): required checks or reviews are missing."}
            else:
                res = {"ok": True, "reason": None}
        except Exception as e:  # noqa: BLE001 - GitHub down must not break the inbox
            return {"ok": False, "reason": f"Cannot ask GitHub: {e}"}
        pr_cache[key] = (time.monotonic(), res)
        return res

    @app.get("/api/inbox")
    def inbox() -> list[dict]:
        items = []
        for d in list_runs(root):
            rec = RunRecord.load(d)
            if rec.run["status"] not in ("waiting_gate", "waiting_input"):
                continue
            gates = d / "gates"
            if not gates.exists():
                continue
            context = None
            for p in sorted(gates.glob("*.json")):
                g = json.loads(p.read_text("utf-8"))
                if g.get("status") != "open":
                    continue
                if context is None:
                    st = replay(rec.flow(), rec)
                    context = {"completed": rec.run.get("completed", []), "lastOutputs": st.outputs}
                title, url = ticket_link(rec.run)
                items.append({"ticketTitle": title, "ticketUrl": url, "ticket": rec.run["ticket"], "runId": rec.run["runId"], "gateId": g["id"], "kind": g.get("kind", "gate"),
                              "node": g["node"], "question": g.get("question"), "questions": g.get("questions"), "suggestions": g.get("suggestions"),
                              "outputs": g.get("outputs"), "summary": g.get("summary"), "createdAt": g.get("createdAt"),
                              "context": context, "proof": proof_rows(context["lastOutputs"]) if context and "merge" in g["node"] else None,
                              "costUsd": progress(rec)["costUsd"] if context and "merge" in g["node"] else None,
                              "merge": merge_check(context["lastOutputs"]) if context and "merge" in json.dumps(g.get("outputs") or {}) else None})
        return sorted(items, key=lambda i: i["createdAt"] or "")

    @app.post("/api/inbox/{ticket}/{run_id}/{gate_id}/answer")
    def answer(ticket: str, run_id: str, gate_id: str, body: Answer) -> dict:
        rec = load(ticket, run_id)
        path = rec.dir / "gates" / f"{_check(gate_id)}.json"
        if not path.exists():
            raise HTTPException(404, "no such inbox item")
        gate = json.loads(path.read_text("utf-8"))
        if gate["status"] != "open":
            raise HTTPException(409, "already answered")
        try:
            if gate.get("kind") == "input":
                if body.answers is None:
                    raise ValueError("this item needs `answers` (one per question)")
                answer_input(rec, gate_id, body.answers)
            else:
                if body.outputs is None:
                    raise ValueError("this item needs `outputs`")
                answer_gate(rec, gate_id, body.outputs)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        worker.wake()
        return {"status": RunRecord.load(rec.dir).run["status"]}

    if ui_dir and Path(ui_dir).exists():
        ui = Path(ui_dir)
        if (ui / "assets").exists():
            app.mount("/assets", StaticFiles(directory=ui / "assets"), name="assets")

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(ui / "index.html")

    return app
