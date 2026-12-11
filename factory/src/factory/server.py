"""Web server: inbox + run list API, static UI, and the worker that resumes queued Runs (map ticket 08/18)."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .engine import Engine, LeaseHeld, answer_gate, answer_input, recover, replay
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


def _check(part: str) -> str:
    if not SAFE.match(part):
        raise HTTPException(400, "invalid identifier")
    return part


def create_app(root: Path, worker: Worker, ui_dir: Path | None = None) -> FastAPI:
    root = Path(root)
    app = FastAPI(title="factory")

    def load(ticket: str, run_id: str) -> RunRecord:
        d = root / _check(ticket) / _check(run_id)
        try:
            return RunRecord.load(d)
        except RunNotFound:
            raise HTTPException(404, "run not found") from None

    def summary(rec: RunRecord) -> dict:
        r = rec.run
        return {"ticket": r["ticket"], "runId": r["runId"], "status": r["status"], "flowRevision": r.get("flowRevision"),
                "completed": r.get("completed", []), "reason": r.get("reason"), "resumeAt": r.get("resumeAt"),
                "updatedAt": r.get("updatedAt"), "createdAt": r.get("createdAt")}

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
                items.append({"ticket": rec.run["ticket"], "runId": rec.run["runId"], "gateId": g["id"], "kind": g.get("kind", "gate"),
                              "node": g["node"], "question": g.get("question"), "questions": g.get("questions"),
                              "outputs": g.get("outputs"), "summary": g.get("summary"), "createdAt": g.get("createdAt"),
                              "context": context})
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
