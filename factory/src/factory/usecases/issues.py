"""Issues on the tracker: list the open ones, search for one outside that list, pick one up, scout for tech debt."""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..runrecord import FINISHED, RunRecord, list_runs
from ..runtime import pickup_warnings
from .errors import Conflict, Invalid, NotConfigured, NotFound, Upstream

HOLD_LABEL = "factory:hold"
DEPENDS = re.compile(r"(?:blocked by|depends on|needs|requires|after|waits for)\s+(?:issue\s+)?#(\d+)", re.I)


def _runs_by_ticket(root: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for d in list_runs(root):
        r = RunRecord.load(d).run
        if r.get("ticket"):
            out.setdefault(r["ticket"], []).append({"ticket": r["ticket"], "runId": r["runId"], "status": r["status"], "updatedAt": r.get("updatedAt")})
    return out


def _normal(i: dict) -> dict:
    """A tracker item with its Run-record id and display key. A GitHub item may come with only a number (and its dependencies in the body)."""
    if "id" in i:
        return {"dependsOn": [], **i}
    n = i["number"]
    return {**i, "id": f"gh-{n}", "key": f"#{n}", "dependsOn": [f"gh-{d}" for d in DEPENDS.findall(i.get("body") or "")]}


def ticket_id(ref: str | int) -> str:
    """What the pick route gets: a GitHub issue number ("12") or a ticket id ("gh-12", "PROJ-123")."""
    ref = str(ref).strip()
    return f"gh-{ref.lstrip('#')}" if ref.lstrip("#").isdigit() else ref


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
            raise NotConfigured("this server was started without a project, so it cannot list tickets")
        if refresh or self.clock() - self._at > self.ttl:
            try:
                self._items, self._at = self.intake.list(), self.clock()
            except Exception as e:
                raise Upstream(f"cannot read tickets from {getattr(self.intake, 'kind', 'the tracker')}: {e}") from None
        return self._with_runs(self._items)

    def _with_runs(self, items: list[dict], **extra: Any) -> list[dict]:
        runs = _runs_by_ticket(self.root)
        return [{**i, "held": any(l["name"] == HOLD_LABEL for l in i.get("labels", [])), "runs": runs.get(i["id"], []),
                 "run": _blocking(runs.get(i["id"], [])), **extra} for i in map(_normal, items)]

    MIN_SEARCH = 3

    def search(self, text: str) -> list[dict]:
        """Tickets outside the list that match ``text`` by key or title (marked ``outside``), for a person who wants one that is not in
        the sprint. Tickets already in the list are left out; text shorter than ``MIN_SEARCH`` (and not a ticket number) finds nothing."""
        if self.intake is None:
            raise NotConfigured("this server was started without a project, so it cannot search tickets")
        text = (text or "").strip()
        if len(text) < self.MIN_SEARCH and not text.isdigit() or not hasattr(self.intake, "search"):
            return []
        listed = {i["id"] for i in self.execute()}
        try:
            found = self.intake.search(text)
        except Exception as e:
            raise Upstream(f"cannot search tickets on {getattr(self.intake, 'kind', 'the tracker')}: {e}") from None
        return [i for i in self._with_runs(found, outside=True) if i["id"] not in listed]


class PickIssue:
    """Queue a Run for an open issue, once: a held issue, one waiting for another open issue, or one that already has a live Run is refused."""

    def __init__(self, intake: Any, issues: ListIssues, lock: threading.Lock):
        self.intake, self.issues, self.lock = intake, issues, lock

    def execute(self, ref: str | int) -> dict:
        if self.intake is None:
            raise NotConfigured("this server was started without a project")
        tid = ticket_id(ref)
        with self.lock:
            listed = self.issues.execute(refresh=True)
            item = next((i for i in listed if i["id"] == tid), None) or self._outside(tid)
            if item is None:
                raise NotFound(f"ticket {tid} is not open or not pickable")
            name = item["key"]
            if item["held"]:
                raise Conflict(f"ticket {name} is labelled {HOLD_LABEL}; remove the label first")
            keys = {i["id"]: i["key"] for i in listed}
            # A ticket found outside the list names only its open blockers (Jira), which need not be in the list.
            waiting_on = [keys.get(d, d) for d in dict.fromkeys(item.get("dependsOn") or []) if (d in keys or item.get("outside")) and d != tid]
            if waiting_on:
                raise Conflict(f"ticket {name} waits for " + ", ".join(waiting_on) + ", which is still open. Finish and merge that first.")
            if item["run"]:
                raise Conflict(f"ticket {name} already has Run {item['run']['runId']} ({item['run']['status']})")
            d = self._pick(item["number"] if tid.startswith("gh-") and "number" in item else tid)
        return self._picked(tid, d)

    def _outside(self, tid: str) -> dict | None:
        """A ticket that is not in the list but that the tracker finds by its key, the way a person found it with the search."""
        if tid.startswith("gh-"):
            return None
        return next((i for i in self.issues.search(tid) if i["id"] == tid), None)

    def created(self, key: str) -> dict:
        """Pick up a ticket the factory just created (a tech-debt draft a person approved with "and pick it up"). It need not be in the
        pickable list (a new ticket is often outside the sprint), so only a live Run for it stops the pick-up."""
        if self.intake is None:
            raise NotConfigured("this server was started without a project")
        tid = ticket_id(key)
        with self.lock:
            live = _blocking(_runs_by_ticket(self.issues.root).get(tid, []))
            if live:
                raise Conflict(f"ticket {key} already has Run {live['runId']} ({live['status']})")
            d = self._pick(int(tid[3:]) if tid.startswith("gh-") else tid)
        return self._picked(tid, d)

    def _pick(self, ref: str | int) -> Path:
        try:
            return Path(self.intake.pick(ref))
        except Exception as e:
            raise Upstream(str(e)) from None

    def _picked(self, tid: str, d: Path) -> dict:
        """The answer to a pick-up: the queued Run, and what could not be done on the ticket (assign, move), if anything."""
        self.issues.invalidate()
        warnings = pickup_warnings(d)
        return {"ticket": tid, "runId": d.name, **({"warnings": warnings} if warnings else {})}


PICKED = "picked.json"  # in a tech-debt Run: the Run that picked up the ticket it created, or why that failed


class PickCreatedTicket:
    """After a tech-debt Run ends: when the person chose "Create ticket and pick it up", pick up the ticket it created, once.
    The outcome is written next to the Run (``picked.json``), so a restart or a second call never picks it up twice."""

    def __init__(self, pick: PickIssue):
        self.pick = pick

    def execute(self, run_dir: Path) -> dict | None:
        from ..engine import replay

        rec = RunRecord.load(run_dir)
        marker = rec.dir / "artifacts" / PICKED
        if rec.run["status"] != "succeeded" or marker.exists():
            return None
        outputs = replay(rec.flow(), rec).outputs
        made = next((o for o in outputs.values() if isinstance(o, dict) and o.get("pickUp") is True and o.get("issueKey")), None)
        if made is None:
            return None
        try:
            result = {"key": made["issueKey"], **self.pick.created(made["issueKey"])}
        except Exception as e:  # noqa: BLE001 - recorded for the person; the ticket exists either way
            result = {"key": made["issueKey"], "error": str(e)}
        marker.parent.mkdir(exist_ok=True)
        marker.write_text(json.dumps(result, indent=2), "utf-8")
        return result


class ScoutTechDebt:
    """Start the tech-debt scout. The drafted issue arrives as a Gate in the inbox; nothing is created on GitHub until it is approved."""

    def __init__(self, root: Path, intake: Any, lock: threading.Lock):
        self.root, self.intake, self.lock = Path(root), intake, lock

    MAX_IDEA = 4000

    def execute(self, idea: str | None = None) -> dict:
        """Without ``idea`` the AI looks for one piece of tech debt (one such scan at a time). With it, the person described the tech debt
        and the AI only writes it up, asking a few questions if it must; several of those may run at once."""
        if self.intake is None or not hasattr(self.intake, "scout"):
            raise NotConfigured("this server was started without a project")
        idea = (idea or "").strip() or None
        if idea and len(idea) > self.MAX_IDEA:
            raise Invalid(f"describe the tech debt in at most {self.MAX_IDEA} characters")
        with self.lock:
            for d in list_runs(self.root) if not idea else []:
                r = RunRecord.load(d).run
                if r.get("ticket", "").startswith("debt-") and r["status"] not in FINISHED and not (r.get("inputs", {}).get("ticket") or {}).get("idea"):
                    raise Conflict(f"a scan is already in progress ({r['runId']}, {r['status']}); answer or finish it first")
            try:
                d = Path(self.intake.scout(idea) if idea else self.intake.scout())
            except Exception as e:
                raise Upstream(str(e)) from None
        return {"ticket": d.parent.name, "runId": d.name}
