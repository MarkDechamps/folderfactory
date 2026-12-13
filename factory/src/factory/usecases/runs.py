"""Finding a Run, stopping it, continuing it."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from ..runrecord import RunNotFound, RunRecord
from .errors import Conflict, Malformed, NotFound

SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

STOPPABLE = {"queued", "running", "retrying", "following_up", "waiting_gate", "waiting_input", "paused_limit", "paused_manual"}


class Scheduler(Protocol):
    """What the use cases need from whoever runs Runs."""

    def wake(self) -> None: ...
    def is_active(self, run_dir: Path) -> bool: ...
    def cancel(self, run_dir: Path, run_id: str) -> None: ...


def check_identifier(part: str) -> str:
    """A ticket, Run or gate id becomes part of a file path, so it must not be able to leave the Runs folder."""
    if not SAFE.match(part):
        raise Malformed("invalid identifier")
    return part


def find_run(root: Path, ticket: str, run_id: str) -> RunRecord:
    d = Path(root) / check_identifier(ticket) / check_identifier(run_id)
    try:
        return RunRecord.load(d)
    except RunNotFound:
        raise NotFound("run not found") from None


class StopRun:
    def __init__(self, root: Path, scheduler: Scheduler):
        self.root, self.scheduler = Path(root), scheduler

    def execute(self, ticket: str, run_id: str) -> dict:
        rec = find_run(self.root, ticket, run_id)
        if rec.run["status"] not in STOPPABLE:
            raise Conflict(f"this Run is {rec.run['status']}; there is nothing to stop")
        if self.scheduler.is_active(rec.dir):
            self.scheduler.cancel(rec.dir, run_id)  # the engine ends the Run as soon as the agent is gone
            return {"status": "stopping"}
        rec.set_status("cancelled", reason="Stopped by you.")
        return {"status": "cancelled"}


class ResumeRun:
    """Continue a failed or stopped Run from the step where it stopped (a flaky test, a killed agent), not from the start."""

    def __init__(self, root: Path, scheduler: Scheduler):
        self.root, self.scheduler = Path(root), scheduler

    def execute(self, ticket: str, run_id: str) -> dict:
        rec = find_run(self.root, ticket, run_id)
        if rec.run["status"] not in ("failed", "cancelled"):
            raise Conflict(f"this Run is {rec.run['status']}; only a failed or stopped Run can be continued")
        (rec.dir / "retro.json").unlink(missing_ok=True)  # a continued Run gets a fresh look back when it ends again
        rec.update_run(resumedAt=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
        rec.set_status("queued", reason=None, resumedBy="person")
        self.scheduler.wake()
        return {"status": "queued"}
