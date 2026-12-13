"""The few settings a person can change while the factory runs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..runrecord import RunRecord, list_runs
from .errors import Invalid


class GetSettings:
    def __init__(self, root: Path, worker: Any):
        self.root, self.worker = Path(root), worker

    def execute(self) -> dict:
        queued = sum(1 for d in list_runs(self.root) if RunRecord.load(d).run["status"] == "queued")
        w = self.worker
        return {"maxWorkers": w.max_workers, "limit": w.MAX_LIMIT, "working": w.active_count(), "queued": queued,
                "autoMerge": w.auto_merge, "waitOnOverlap": w.wait_on_overlap}


class ChangeSettings:
    """Only the settings that are given change."""

    def __init__(self, worker: Any, current: GetSettings):
        self.worker, self.current = worker, current

    def execute(self, *, max_workers: int | None = None, auto_merge: bool | None = None, wait_on_overlap: bool | None = None) -> dict:
        if max_workers is not None:
            if not 1 <= max_workers <= self.worker.MAX_LIMIT:
                raise Invalid(f"maxWorkers must be between 1 and {self.worker.MAX_LIMIT}")
            self.worker.set_max_workers(max_workers)
        if auto_merge is not None:
            self.worker.set_auto_merge(auto_merge)
        if wait_on_overlap is not None:
            self.worker.set_wait_on_overlap(wait_on_overlap)
        return self.current.execute()
