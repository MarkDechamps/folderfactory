"""Issues on the tracker: list the open ones, pick one up, scout for tech debt."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..runrecord import RunRecord, list_runs
from .errors import Conflict, NotConfigured, NotFound, Upstream

HOLD_LABEL = "factory:hold"
DEPENDS = re.compile(r"(?:blocked by|depends on|needs|requires|after|waits for)\s+(?:issue\s+)?#(\d+)", re.I)
FINISHED = ("succeeded", "failed", "aborted", "cancelled")


def _runs_by_issue(root: Path) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for d in list_runs(root):
        r = RunRecord.load(d).run
        m = re.fullmatch(r"gh-(\d+)", r.get("ticket", ""))
        if m:
            out.setdefault(int(m[1]), []).append({"ticket": r["ticket"], "runId": r["runId"], "status": r["status"], "updatedAt": r.get("updatedAt")})
    return out


def _blocking(runs: list[dict]) -> dict | None:
    """A Run that makes picking the issue up again pointless: anything not failed or aborted."""
    live = [r for r in runs if r["status"] not in ("failed", "aborted", "cancelled")]
    return max(live, key=lambda r: r["updatedAt"] or "") if live else None


class ListIssues:
    """The open issues with their labels and Runs. GitHub is asked at most once every ``ttl`` seconds unless the person refreshes."""

    def __init__(self, root: Path, intake: Any, ttl: float = 15.0, clock: Callable[[], float] = time.monotonic):
        self.root, self.intake, self.ttl, self.clock = Path(root), intake, ttl, clock
        self._items: list[dict] = []
        self._at = 0.0

    def invalidate(self) -> None:
        self._at = 0.0

    def execute(self, refresh: bool = False) -> list[dict]:
        if self.intake is None:
            raise NotConfigured("this server was started without a GitHub project, so it cannot list issues")
        if refresh or self.clock() - self._at > self.ttl:
            try:
                self._items, self._at = self.intake.list(), self.clock()
            except Exception as e:
                raise Upstream(f"cannot read issues from GitHub: {e}") from None
        runs = _runs_by_issue(self.root)
        return [{**i, "held": any(l["name"] == HOLD_LABEL for l in i["labels"]), "runs": runs.get(i["number"], []),
                 "run": _blocking(runs.get(i["number"], []))} for i in self._items]


class PickIssue:
    """Queue a Run for an open issue, once: a held issue, one waiting for another open issue, or one that already has a live Run is refused."""

    def __init__(self, intake: Any, issues: ListIssues, lock: threading.Lock):
        self.intake, self.issues, self.lock = intake, issues, lock

    def execute(self, number: int) -> dict:
        if self.intake is None:
            raise NotConfigured("this server was started without a GitHub project")
        with self.lock:
            listed = self.issues.execute(refresh=True)
            item = next((i for i in listed if i["number"] == number), None)
            if item is None:
                raise NotFound(f"issue {number} is not open")
            if item["held"]:
                raise Conflict(f"issue {number} is labelled {HOLD_LABEL}; remove the label first")
            open_numbers = {i["number"] for i in listed}
            waiting_on = sorted({int(n) for n in DEPENDS.findall(item.get("body") or "") if int(n) in open_numbers and int(n) != number})
            if waiting_on:
                raise Conflict(f"issue {number} waits for " + ", ".join(f"#{n}" for n in waiting_on) + ", which is still open. Finish and merge that first.")
            if item["run"]:
                raise Conflict(f"issue {number} already has Run {item['run']['runId']} ({item['run']['status']})")
            try:
                d = Path(self.intake.pick(number))
            except Exception as e:
                raise Upstream(str(e)) from None
        self.issues.invalidate()
        return {"ticket": f"gh-{number}", "runId": d.name}


class ScoutTechDebt:
    """Start the tech-debt scout. The drafted issue arrives as a Gate in the inbox; nothing is created on GitHub until it is approved."""

    def __init__(self, root: Path, intake: Any, lock: threading.Lock):
        self.root, self.intake, self.lock = Path(root), intake, lock

    def execute(self) -> dict:
        if self.intake is None or not hasattr(self.intake, "scout"):
            raise NotConfigured("this server was started without a GitHub project")
        with self.lock:
            for d in list_runs(self.root):
                r = RunRecord.load(d).run
                if r.get("ticket", "").startswith("debt-") and r["status"] not in FINISHED:
                    raise Conflict(f"a scan is already in progress ({r['runId']}, {r['status']}); answer or finish it first")
            try:
                d = Path(self.intake.scout())
            except Exception as e:
                raise Upstream(str(e)) from None
        return {"ticket": d.parent.name, "runId": d.name}
