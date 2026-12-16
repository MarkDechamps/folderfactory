"""The few settings a person can change while the factory runs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import settings
from ..runrecord import RunRecord, list_runs
from .errors import Invalid


class GetSettings:
    def __init__(self, root: Path, worker: Any):
        self.root, self.worker = Path(root), worker

    def execute(self) -> dict:
        queued = sum(1 for d in list_runs(self.root) if RunRecord.load(d).run["status"] == "queued")
        w = self.worker
        return {"maxWorkers": w.max_workers, "limit": w.MAX_LIMIT, "working": w.active_count(), "queued": queued,
                "autoMerge": w.auto_merge, "waitOnOverlap": w.wait_on_overlap,
                "updateTicketComments": w.update_ticket_comments, "updateTicketStatus": w.update_ticket_status,
                "assignOnPickup": w.assign_on_pickup, "startedStatus": getattr(w, "started_status", None),
                "runFullTestSuite": w.run_full_test_suite, "runModuleTests": w.run_module_tests,
                "autoDeleteHandled": w.auto_delete_handled, "autoDeleteHandledWeeks": w.auto_delete_handled_weeks,
                "autoCleanupDone": getattr(w, "auto_cleanup_done", False), "autoCleanupDoneDays": getattr(w, "auto_cleanup_done_days", 7),
                "runCostCapUsd": getattr(w, "run_cost_cap_usd", 0.0), "dailyCostCapUsd": getattr(w, "daily_cost_cap_usd", 0.0),
                "models": {k: w.settings[k] for k in settings.MODELS} if hasattr(w, "settings") else {},
                "extraRepos": list(w.settings.get("extraRepos", [])) if hasattr(w, "settings") else [],
                "tracker": getattr(w, "tracker_kind", None)}


class ChangeSettings:
    """Only the settings that are given change."""

    def __init__(self, worker: Any, current: GetSettings):
        self.worker, self.current = worker, current

    def execute(self, *, max_workers: int | None = None, auto_merge: bool | None = None, wait_on_overlap: bool | None = None,
                update_ticket_comments: bool | None = None, update_ticket_status: bool | None = None, assign_on_pickup: bool | None = None,
                run_full_test_suite: bool | None = None, run_module_tests: bool | None = None,
                auto_delete_handled: bool | None = None, auto_delete_handled_weeks: int | None = None,
                auto_cleanup_done: bool | None = None, auto_cleanup_done_days: int | None = None,
                run_cost_cap_usd: float | None = None, daily_cost_cap_usd: float | None = None, models: dict[str, str] | None = None,
                extra_repos: list[dict] | None = None) -> dict:
        if max_workers is not None and not 1 <= max_workers <= self.worker.MAX_LIMIT:
            raise Invalid(f"maxWorkers must be between 1 and {self.worker.MAX_LIMIT}")
        low, high = settings.WEEKS
        if auto_delete_handled_weeks is not None and not low <= auto_delete_handled_weeks <= high:
            raise Invalid(f"the number of weeks must be between {low} and {high}")
        if auto_cleanup_done_days is not None and not settings.DAYS[0] <= auto_cleanup_done_days <= settings.DAYS[1]:
            raise Invalid(f"the number of days must be between {settings.DAYS[0]} and {settings.DAYS[1]}")
        for cap in (run_cost_cap_usd, daily_cost_cap_usd):
            if cap is not None and not 0 <= cap <= 10000:
                raise Invalid("a cost cap must be between 0 (off) and 10000 dollars")
        for key in models or {}:
            if key not in settings.MODELS:
                raise Invalid(f"unknown model setting {key}")
        if extra_repos is not None:
            self._check_repos(extra_repos)
        self.worker.change_settings(**(models or {}), maxWorkers=max_workers, autoMerge=auto_merge, waitOnOverlap=wait_on_overlap, updateTicketComments=update_ticket_comments,
                                    updateTicketStatus=update_ticket_status, assignOnPickup=assign_on_pickup, runFullTestSuite=run_full_test_suite,
                                    runModuleTests=run_module_tests, autoDeleteHandled=auto_delete_handled, autoDeleteHandledWeeks=auto_delete_handled_weeks,
                                    autoCleanupDone=auto_cleanup_done, autoCleanupDoneDays=auto_cleanup_done_days,
                                    runCostCapUsd=run_cost_cap_usd, dailyCostCapUsd=daily_cost_cap_usd, extraRepos=extra_repos)
        return self.current.execute()

    def _check_repos(self, repos: list[dict]) -> None:
        """Every repository usable, each name and each repository once, and none named like one of the project's own (they share the
        cache folder) or the same repository as one of them (the ticket would read it twice)."""
        project = dict(getattr(self.worker, "project_repos", {}))  # name -> URL
        own = {settings.same_repo(u): n for n, u in project.items() if u}
        names: set[str] = set()
        urls: dict[str, str] = {}
        for r in repos:
            problem = settings.repo_problem(r)
            if problem:
                raise Invalid(problem)
            name, url = r["name"].strip(), settings.same_repo(r["url"])
            if name in names:
                raise Invalid(f"the name {name} is used twice")
            if name in project:
                raise Invalid(f"the name {name} is already one of the project's own repositories")
            if url in urls:
                raise Invalid(f"{name} is the same repository as {urls[url]}")
            if url in own:
                raise Invalid(f"{name} is the same repository as {own[url]}, one of the project's own repositories")
            names.add(name)
            urls[url] = name
