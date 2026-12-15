"""The cost caps (Settings page): what one Run, and all Runs on one day, may spend on AI before the factory pauses and asks a person.

Spending is what the attempts record (``costUsd``, from the CLI's result) plus the server's own AI answers about the Run (``advice``). A
person who lets a Run go on gives it a fresh allowance: the cap counts from what was spent when they said so. The day is the UTC day.
A cap of 0 is off.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .advice import ADVICE_COSTS, advice_cost
from .engine import BUDGET_GATE as GATE  # gate ids: <node>-<activation>-budget<k>
from .runrecord import RunRecord, list_runs


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def run_cost(rec: RunRecord) -> float:
    """What the Run spent so far: its attempts and the AI answers about it."""
    total = 0.0
    for d in (rec.dir / "nodes").glob("*/*/attempt.json") if (rec.dir / "nodes").exists() else []:
        try:
            total += float(json.loads(d.read_text("utf-8")).get("costUsd") or 0)
        except (OSError, ValueError, TypeError):
            continue
    return total + advice_cost(rec.dir)


def day_cost(root: Path, day: str) -> float:
    """What every Run under ``root`` spent on ``day`` (YYYY-MM-DD, UTC): attempts by the day they finished, answers by the day they were given."""
    total = 0.0
    for run_dir in list_runs(root):
        for d in (run_dir / "nodes").glob("*/*/attempt.json"):
            try:
                doc = json.loads(d.read_text("utf-8"))
                if str(doc.get("finishedAt") or doc.get("startedAt") or "").startswith(day):
                    total += float(doc.get("costUsd") or 0)
            except (OSError, ValueError, TypeError):
                continue
        try:
            lines = (run_dir / ADVICE_COSTS).read_text("utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                e = json.loads(line)
                if str(e.get("at") or "").startswith(day):
                    total += float(e.get("costUsd") or 0)
            except (ValueError, TypeError, AttributeError):
                continue
    return total


def _allowed(rec: RunRecord) -> list[dict]:
    """The cost-cap gates of this Run a person answered with "go on"."""
    d = rec.dir / "gates"
    out = []
    for p in sorted(d.glob(f"*-{GATE}*.json")) if d.exists() else []:
        try:
            g = json.loads(p.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if g.get("status") == "answered" and (g.get("answer") or {}).get("decision") == "retry":
            out.append(g)
    return out


def over(rec: RunRecord, root: Path, run_cap: float, day_cap: float, day: str | None = None) -> dict | None:
    """Has the Run, or today, spent its cap since a person last let it go on? Then what to ask them, with the figures; else None."""
    day = day or _today()
    allowed = _allowed(rec)
    spent = run_cost(rec)
    if run_cap > 0:
        since = max([float(g.get("runSpentUsd") or 0) for g in allowed if g.get("cap") == "run"], default=0.0)
        if spent - since >= run_cap:
            return {"cap": "run", "capUsd": run_cap, "runSpentUsd": round(spent, 4), "question": (
                f"This ticket's AI work has cost ${spent:.2f} so far, and the cap per ticket is ${run_cap:.2f} (Settings). The factory "
                "paused it so you can look before it spends more.\n\nChoose Retry to let it go on (it may spend the cap once more before it "
                "asks again), or abort this Run.")}
    if day_cap > 0:
        today = day_cost(root, day)
        since = max([float(g.get("daySpentUsd") or 0) for g in allowed if g.get("cap") == "day" and g.get("day") == day], default=None)
        if today - (since if since is not None else 0.0) >= day_cap:
            return {"cap": "day", "capUsd": day_cap, "day": day, "daySpentUsd": round(today, 4), "runSpentUsd": round(spent, 4), "question": (
                f"The factory's AI work has cost ${today:.2f} today (UTC), and the cap per day is ${day_cap:.2f} (Settings). This ticket "
                "is paused so you can look before it spends more.\n\nChoose Retry to let this ticket go on today, or abort this Run.")}
    return None
