"""How long do the factory's test runs take? Each run of the tests (red check, verify) is written to ``test-times.jsonl`` in the runs folder, with
the kind of selection it ran (``changed``: only the branch's test classes, ``modules``: also the touched modules, ``full``: everything).
A new test run is estimated from the last runs of the same kind, so the board can fill the running step's bar.

While tests run, ``artifacts/test-run.json`` in the Run says when they started and the estimate (None: no earlier run of that kind)."""

from __future__ import annotations

import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

SAMPLES = 5


def kind_of(command: list[str], scoped: list[str]) -> str:
    if scoped == command:
        return "full"
    return "modules" if any("/**/*" in a for a in scoped) else "changed"


def history(runs_root: Path) -> Path:
    return Path(runs_root) / "test-times.jsonl"


def estimate(runs_root: Path, kind: str) -> float | None:
    """Median seconds of the last runs of this kind; None when there is none yet."""
    try:
        lines = history(runs_root).read_text("utf-8").splitlines()
    except OSError:
        return None
    seconds = []
    for raw in reversed(lines):
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if rec.get("kind") == kind and isinstance(rec.get("seconds"), (int, float)):
            seconds.append(rec["seconds"])
            if len(seconds) == SAMPLES:
                break
    return round(statistics.median(seconds)) if seconds else None


def record(runs_root: Path, kind: str, seconds: float, step: str) -> None:
    line = json.dumps({"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "kind": kind, "step": step, "seconds": round(seconds)})
    with open(history(runs_root), "a", encoding="utf-8") as f:  # one short line per write: parallel Runs do not mix their lines
        f.write(line + "\n")


class Timed:
    """Around one test run: writes test-run.json (start and estimate) before it, and the measured time to the history after it."""

    def __init__(self, run_dir: Path, kind: str, step: str):
        self.run_dir, self.kind, self.step = Path(run_dir), kind, step
        self.root = self.run_dir.parents[1]

    def __enter__(self) -> "Timed":
        self.t0 = time.monotonic()
        (self.run_dir / "artifacts").mkdir(exist_ok=True)
        (self.run_dir / "artifacts" / "test-run.json").write_text(json.dumps({
            "startedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "kind": self.kind,
            "estimateSeconds": estimate(self.root, self.kind)}), "utf-8")
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is None:
            record(self.root, self.kind, time.monotonic() - self.t0, self.step)
        (self.run_dir / "artifacts" / "test-run.json").unlink(missing_ok=True)


def running(run_dir: Path) -> dict | None:
    """The test run in progress in this Run: {startedAt, kind, estimateSeconds}, or None."""
    try:
        return json.loads((Path(run_dir) / "artifacts" / "test-run.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
