"""The person's settings (the Settings page), kept in ``settings.json`` next to the runs folder.

One table of defaults for every reader: the worker (how many Runs at once, auto-merge), the tracker (what it may change on a ticket),
the test scope and the overlap wait. A key the file lacks, or a file that is missing or unreadable, means its default. Readers that must
see a change without a restart call ``value`` each time; the file is tiny."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "maxWorkers": 3,
    "autoMerge": False,             # the factory merges a safe pull request by itself
    "waitOnOverlap": False,         # a ticket waits for an earlier unfinished ticket that changes the same files
    "updateTicketComments": False,  # the factory starts as a quiet guest on the board
    "updateTicketStatus": False,    # the moves after pick-up (to the review status when the pull request opens)
    "assignOnPickup": True,         # a ticket a person picks up is assigned to them and moves to its working status
    "runFullTestSuite": False,      # only the tests the branch added or changed run (the pull request's CI runs them all)
    "runModuleTests": False,
    "autoDeleteHandled": False,     # the Inbox's handled items are deleted from its list (never from the Runs) once they are old
    "autoDeleteHandledWeeks": 4,
    # What AI work may cost (US dollars, as the CLI reports it) before the factory pauses a Run and asks a person; 0 is off. Measured on
    # 14-15 December 2026: a ticket cost $0.5 to $3 (one stuck ticket $6.70 over two days), all tickets together $6 to $11 a day.
    "runCostCapUsd": 5.0,
    "dailyCostCapUsd": 20.0,
}
FLAGS = [k for k, v in DEFAULTS.items() if isinstance(v, bool)]
MONEY = ("runCostCapUsd", "dailyCostCapUsd")
WEEKS = (1, 520)  # what "delete handled items older than X weeks" allows


def saved(path: Path | None) -> dict:
    """What the file says, as it is; {} when there is no file or it cannot be read."""
    if path is None:
        return {}
    try:
        data = json.loads(Path(path).read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load(path: Path | None, **defaults: Any) -> dict:
    """Every setting: the file's value, else the default (``defaults`` overrides the table's). Flags are booleans."""
    out = {**DEFAULTS, **defaults}
    for key, value in saved(path).items():
        if key in out:
            out[key] = (bool(value) if key in FLAGS else weeks(value) if key == "autoDeleteHandledWeeks"
                        else money(value, DEFAULTS[key]) if key in MONEY else value)
    return out


def weeks(value: Any) -> int:
    """A number of weeks within ``WEEKS``; anything unreadable means the default."""
    try:
        return max(WEEKS[0], min(WEEKS[1], int(value)))
    except (ValueError, TypeError):
        return DEFAULTS["autoDeleteHandledWeeks"]


def money(value: Any, default: float = 0.0) -> float:
    """An amount of dollars, 0 or more (0: no cap); anything unreadable means ``default``."""
    try:
        n = float(value)
    except (ValueError, TypeError):
        return default
    return max(0.0, round(n, 2)) if n == n else default


def value(path: Path | None, key: str) -> Any:
    """One setting, read from the file now."""
    return load(path)[key]


def save(path: Path, values: dict) -> None:
    """Write every known setting (atomically: a reader never sees half a file)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps({k: values.get(k, DEFAULTS[k]) for k in DEFAULTS}), "utf-8")
    os.replace(tmp, path)
