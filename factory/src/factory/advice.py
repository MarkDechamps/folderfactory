"""What the server's own AI answers cost: a person's Inbox question, the "wait, what?" explanation, the retro after a Run. These are not
steps of the Run, so no attempt records their cost; each one is appended to the Run's ``artifacts/advice-costs.jsonl`` and counted in the
Run's cost on the board."""

from __future__ import annotations

import json
import threading
from pathlib import Path

ADVICE_COSTS = "artifacts/advice-costs.jsonl"
_lock = threading.Lock()


class Answer(str):
    """The text of an AI answer that also knows what it cost (``costUsd`` from the CLI's result; None when unknown)."""

    cost_usd: float | None

    def __new__(cls, text: str, cost_usd: float | None = None) -> "Answer":
        self = super().__new__(cls, text)
        self.cost_usd = cost_usd
        return self


def record_cost(run_dir: Path, kind: str, answer: object) -> None:
    """Remember what one answer cost, if it says (an answer from a fake or an older adapter is a plain string: nothing is recorded)."""
    cost = getattr(answer, "cost_usd", None)
    if not isinstance(cost, (int, float)) or isinstance(cost, bool):
        return
    from .runrecord import now
    path = Path(run_dir) / ADVICE_COSTS
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": now(), "kind": kind, "costUsd": float(cost)}) + "\n")


def advice_cost(run_dir: Path) -> float:
    """The sum of what the answers about this Run cost. A torn or odd line counts as nothing."""
    try:
        lines = (Path(run_dir) / ADVICE_COSTS).read_text("utf-8").splitlines()
    except OSError:
        return 0.0
    total = 0.0
    for line in lines:
        try:
            cost = json.loads(line).get("costUsd")
        except (ValueError, AttributeError):
            continue
        if isinstance(cost, (int, float)) and not isinstance(cost, bool):
            total += cost
    return total
