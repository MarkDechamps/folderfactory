"""The Inbox's "Handled" view: every question answered and every decision taken, read back from the Run records.

Deleting a handled item only hides it from this list. The hidden items are named in ``inbox-dismissed.json`` in the data folder (next to
``settings.json``), never in a Run's folder: the engine replays the gate files, so a gate file is never changed or removed here."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from ..runcontext import decisions
from ..runrecord import RunNotFound, RunView, list_runs, now
from .errors import Conflict, Invalid, NotFound
from .inbox import proof_rows, read_thread
from .overview import frontier_of, stamp, ticket_link
from .runs import check_identifier, find_run

DISMISSED_FILE = "inbox-dismissed.json"

# The step results a handled card shows (the plan, the checks before a merge); the rest of a Run's results stays out of the answer.
SHOWN_OUTPUTS = ("plan", "grill", "verify", "review", "guard", "follow-up")


def key_of(ticket: str, run_id: str, gate_id: str) -> str:
    return f"{ticket}/{run_id}/{gate_id}"


def _when(iso: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None


class Dismissals:
    """The handled items a person deleted: ``{"<ticket>/<run>/<gate>": "<when it was deleted>"}`` in one small JSON file."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def read(self) -> dict[str, str]:
        try:
            data = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in data.items() if isinstance(k, str)} if isinstance(data, dict) else {}

    def add(self, keys: list[str]) -> int:
        """Remember these keys as deleted (atomically: a reader never sees half a file). Returns how many were new."""
        with self._lock:
            known = self.read()
            new = [k for k in keys if k not in known]
            if not new:
                return 0
            at = now()
            known.update({k: at for k in new})
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f".{self.path.name}.tmp")
            tmp.write_text(json.dumps(known, indent=1, sort_keys=True), "utf-8")
            os.replace(tmp, self.path)
            return len(new)


class ListHandled:
    """Every answered gate and question of every Run, newest first, without the deleted ones. Asked when the person opens the view, not
    polled. A Run's items are worked out once and kept until its files change (``stamp``) or an explanation or a question to the AI is written beside a gate.
    ``auto_delete_days`` (the setting, read on every call) deletes items answered longer ago than that many days, as the person would."""

    def __init__(self, root: Path, dismissals: Dismissals, auto_delete_days: Callable[[], int | None] = lambda: None):
        self.root, self.dismissals, self.auto_delete_days = Path(root), dismissals, auto_delete_days
        self._cache: dict[str, tuple[tuple, list[dict]]] = {}
        self._lock = threading.Lock()

    def execute(self) -> list[dict]:
        items: list[dict] = []
        dirs = list_runs(self.root)
        for d in dirs:
            items += self._items_of(d)
        with self._lock:
            for gone in [k for k in self._cache if Path(k) not in set(dirs)]:
                del self._cache[gone]
        days = self.auto_delete_days()
        if days:
            cutoff = datetime.now(timezone.utc) - timedelta(days=days)
            self.dismissals.add([key_of(i["ticket"], i["runId"], i["gateId"]) for i in items if (_when(i["answeredAt"]) or cutoff) < cutoff])
        hidden = self.dismissals.read()
        shown = [i for i in items if key_of(i["ticket"], i["runId"], i["gateId"]) not in hidden]
        return sorted(shown, key=lambda i: i["answeredAt"] or "", reverse=True)

    def _items_of(self, d: Path) -> list[dict]:
        key = (stamp(d), _explanations(d))
        with self._lock:
            hit = self._cache.get(str(d))
        if hit and hit[0] == key:
            return hit[1]
        try:
            rec = RunView.load(d)
        except RunNotFound:
            return []
        answered = [g for g in rec.gates() if g.get("status") == "answered" and g.get("id")]
        items: list[dict] = []
        if answered:
            frontier = frontier_of(rec)
            outputs = frontier.outputs if frontier else {}
            items = [self._item(rec, g, outputs) for g in answered]
        with self._lock:
            self._cache[str(d)] = (key, items)
        return items

    @staticmethod
    def _item(rec: Any, g: dict, outputs: dict) -> dict:
        title, url = ticket_link(rec.run)
        merging = "merge" in g["node"]
        shown = {k: v for k, v in outputs.items() if isinstance(v, dict)
                 and (k in SHOWN_OUTPUTS or isinstance(v.get("prUrl"), str) or (isinstance(v.get("title"), str) and isinstance(v.get("body"), str)))}
        explanation = None
        path = rec.dir / "gates" / f"{g['id']}.explanation.md"
        try:
            text = path.read_text("utf-8")
            explanation = text.split("-->\n", 1)[1] if text.startswith("<!--") and "-->\n" in text else text
        except OSError:
            pass
        return {"ticketTitle": title, "ticketUrl": url, "ticket": rec.run["ticket"], "runId": rec.run["runId"], "gateId": g["id"],
                "kind": g.get("kind", "gate"), "node": g["node"], "question": g.get("question"), "questions": g.get("questions"),
                "suggestions": g.get("suggestions"), "blocked": bool(g.get("blocked")), "budget": bool(g.get("budget")), "outputs": g.get("outputs"), "summary": g.get("summary"),
                "ticketBody": (rec.run.get("inputs", {}).get("ticket") or {}).get("body") if g["node"] == "plan-approval" else None,
                "createdAt": g.get("createdAt"), "answeredAt": g.get("answeredAt"), "answer": g.get("answer"), "answers": g.get("answers"),
                "remarks": g.get("remarks"), "byFactory": bool(g.get("auto")), "explanation": explanation,
                "thread": read_thread(rec.dir / "gates" / f"{g['id']}.json") or None,
                "context": {"completed": rec.run.get("completed", []), "lastOutputs": shown},
                "proof": proof_rows(outputs) if merging else None,
                "decisions": decisions(rec, rec.flow()) if merging else None,
                "merge": None, "approval": None, "overlaps": None, "changes": None}


def _explanations(d: Path) -> tuple:
    try:
        with os.scandir(d / "gates") as it:
            return tuple(sorted((e.name, e.stat().st_mtime_ns) for e in it if e.name.endswith((".explanation.md", ".thread.jsonl"))))
    except OSError:
        return ()


class DeleteHandled:
    """Hide handled items from the Handled list. Only the list of deleted items changes: the Run's files stay as they are."""

    def __init__(self, root: Path, dismissals: Dismissals, handled: ListHandled):
        self.root, self.dismissals, self.handled = Path(root), dismissals, handled

    def one(self, ticket: str, run_id: str, gate_id: str) -> dict:
        rec = find_run(self.root, ticket, run_id)
        path = rec.dir / "gates" / f"{check_identifier(gate_id)}.json"
        try:
            gate = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            raise NotFound("no such inbox item") from None
        if gate.get("status") != "answered":
            raise Conflict("this item still waits for an answer: only handled items can be deleted")
        self.dismissals.add([key_of(ticket, run_id, gate_id)])
        return {"deleted": 1}

    def older_than(self, days: int) -> dict:
        if days < 1:
            raise Invalid("give a number of days of 1 or more")
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        old = [key_of(i["ticket"], i["runId"], i["gateId"]) for i in self.handled.execute() if (_when(i["answeredAt"]) or cutoff) < cutoff]
        return {"deleted": self.dismissals.add(old)}
