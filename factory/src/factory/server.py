"""Web server: the HTTP face of the use cases, and the worker that resumes queued Runs (map ticket 08/18)."""

from __future__ import annotations

from datetime import datetime, timezone
import threading
import time
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from urllib.parse import urlparse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import glossary as glossary_lib
from . import costcap, settings
from .engine import Engine, LeaseHeld, recover
from .runcontext import PROVIDERS
from .runrecord import RunRecord, list_runs
from .usecases import errors
from .usecases.cleanup import REMOVED_FILE, Cleanup
from .usecases.handled import DeleteHandled, Dismissals, ListHandled
from .usecases.inbox import AnswerInboxItem, AskAboutInboxItem, ListInbox, proof_rows  # noqa: F401  (proof_rows is re-exported)
from .usecases.issues import ListIssues, PickCreatedTicket, PickIssue, ScoutTechDebt
from .usecases.merge import CheckApproval, CheckMerge, SweepMergeGates
from .usecases.overview import ListRuns, RunSummaries, ShowRun
from .usecases.runs import ResumeRun, StopRun
from .usecases.settings import ChangeSettings, GetSettings
from .usecases.ticketstatus import TicketStatus

# How each kind of refusal is shown over HTTP.
STATUS = {errors.Malformed: 400, errors.NotFound: 404, errors.Conflict: 409, errors.Invalid: 422,
          errors.Upstream: 502, errors.Unavailable: 503, errors.NotConfigured: 501}


class Worker:
    """Runs queued Runs. ``tick()`` runs them one after another in the caller's thread (the unit of work, also used by tests);
    the background loop runs up to ``max_workers`` Runs at the same time, each in its own thread."""

    MAX_LIMIT = 8

    def __init__(self, root: Path, make_agent: Callable[[], Any], interval: float = 2.0, builtins: Any = None,
                 max_workers: int = 3, settings_path: Path | None = None):
        self.root, self.make_agent, self.interval, self.builtins = Path(root), make_agent, interval, builtins
        self.settings_path = Path(settings_path) if settings_path else None
        self.settings = settings.load(self.settings_path, maxWorkers=max_workers)
        try:
            self.settings["maxWorkers"] = self._clamp(self.settings["maxWorkers"])
        except (ValueError, TypeError):
            self.settings["maxWorkers"] = self._clamp(max_workers)
        self._last_sweep = 0.0
        self._active: set[str] = set()
        self._threads: set[threading.Thread] = set()
        self._cancel: set[str] = set()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        data = self.settings_path.parent if self.settings_path else self.root.parent
        self.cleanup = Cleanup(self.root, Dismissals(data / REMOVED_FILE), data)  # one for the loop and the pages: one lock on its file
        self.after_run: list[Callable[[Path], Any]] = []  # called with the Run's folder each time the worker stops working on a Run

    max_workers = property(lambda self: self.settings["maxWorkers"])
    auto_merge = property(lambda self: self.settings["autoMerge"])
    wait_on_overlap = property(lambda self: self.settings["waitOnOverlap"])
    update_ticket_comments = property(lambda self: self.settings["updateTicketComments"])
    update_ticket_status = property(lambda self: self.settings["updateTicketStatus"])
    assign_on_pickup = property(lambda self: self.settings["assignOnPickup"])
    run_full_test_suite = property(lambda self: self.settings["runFullTestSuite"])
    run_module_tests = property(lambda self: self.settings["runModuleTests"])
    auto_delete_handled = property(lambda self: self.settings["autoDeleteHandled"])
    auto_delete_handled_weeks = property(lambda self: self.settings["autoDeleteHandledWeeks"])
    auto_cleanup_done = property(lambda self: self.settings["autoCleanupDone"])
    auto_cleanup_done_days = property(lambda self: self.settings["autoCleanupDoneDays"])
    run_cost_cap_usd = property(lambda self: self.settings["runCostCapUsd"])
    daily_cost_cap_usd = property(lambda self: self.settings["dailyCostCapUsd"])

    def _budget(self, rec: RunRecord) -> dict | None:
        """The engine's cost-cap check (see ``costcap``), with the caps as the Settings page has them now."""
        return costcap.over(rec, self.root, self.run_cost_cap_usd, self.daily_cost_cap_usd)

    def _clamp(self, n: Any) -> int:
        return max(1, min(self.MAX_LIMIT, int(n)))

    def change_settings(self, **values: Any) -> None:
        """Change the given settings (``settings.DEFAULTS`` keys; None leaves one as it is) and remember them. Readers of settings.json
        (tracker, test scope, overlap wait) see the change from their next read; fewer Runs at once never interrupts a working one."""
        given = {k: v for k, v in values.items() if v is not None}
        if not given:
            return
        with self._lock:
            for key, value in given.items():
                if key not in settings.DEFAULTS:
                    raise KeyError(key)
                self.settings[key] = (self._clamp(value) if key == "maxWorkers" else settings.weeks(value) if key == "autoDeleteHandledWeeks"
                                      else settings.days(value) if key == "autoCleanupDoneDays"
                                      else settings.money(value) if key in settings.MONEY
                                      else settings.model(value) if key in settings.MODELS
                                      else settings.repos(value) if key == "extraRepos" else bool(value))
        if self.settings_path:
            settings.save(self.settings_path, self.settings)
        self.wake()

    def set_max_workers(self, n: int) -> int:
        self.change_settings(maxWorkers=n)
        return self.max_workers

    def set_auto_merge(self, on: bool) -> bool:
        self.change_settings(autoMerge=on)
        return self.auto_merge

    def auto_merge_ready(self) -> int:
        """Answer the merge gates the factory may answer by itself (see ``SweepMergeGates``). Returns how many were answered."""
        done = SweepMergeGates(self.root, self.builtins, lambda: self.auto_merge).execute()
        if done:
            self.wake()
        return done

    def auto_cleanup(self) -> int:
        """With the setting on: clean up the tickets done longer ago than its number of days (see ``Cleanup``). Returns how many."""
        if not self.auto_cleanup_done:
            return 0
        return self.cleanup.all_done(older_than_days=self.auto_cleanup_done_days)["cleaned"]

    def is_active(self, run_dir: Path) -> bool:
        with self._lock:
            return str(run_dir) in self._active

    def active_count(self) -> int:
        with self._lock:
            return len(self._active)

    def cancel(self, run_dir: Path, run_id: str) -> None:
        """Stop a Run that is working right now: flag it, then kill its agent container so the engine notices at once."""
        from .container_agent import remove_run_containers
        with self._lock:
            self._cancel.add(str(run_dir))
        remove_run_containers(run_id)

    def tick(self) -> int:
        done = 0
        for d in list_runs(self.root):
            rec = RunRecord.load(d)
            if rec.run["status"] != "queued":
                continue
            try:
                Engine(self.make_agent(), builtins=self.builtins, computed=PROVIDERS, budget=self._budget, should_stop=self._stop.is_set).run(rec)
                done += 1
            except LeaseHeld:
                continue
            self._after(rec.dir)
        return done

    def _after(self, run_dir: Path) -> None:
        for hook in list(self.after_run):
            try:
                hook(run_dir)
            except Exception as e:  # noqa: BLE001 - the Run already has its final status
                print("after-run step failed:", e, flush=True)

    def _run_one(self, rec: RunRecord, key: str) -> None:
        leased = False
        try:
            Engine(self.make_agent(), builtins=self.builtins, computed=PROVIDERS, budget=self._budget, should_stop=self._stop.is_set, cancelled=lambda: key in self._cancel).run(rec)
            self._after(rec.dir)
            self._retro(rec.dir)
        except LeaseHeld:
            leased = True
        except Exception as e:  # the Run record holds the details
            print("worker error:", e, flush=True)
        finally:
            with self._lock:
                self._active.discard(key)
                self._cancel.discard(key)
                self._threads.discard(threading.current_thread())
            if not leased:  # a Run held by another process is retried at the next interval, not in a tight loop
                self.wake()

    def _retro(self, run_dir: Path) -> None:
        """Learn from a Run that just ended. Never raises: the Run already has its final status."""
        try:
            ask = getattr(self.make_agent(), "ask", None)
            if ask is None or self._stop.is_set():
                return
            from .retro import run_retro
            data = self.settings_path.parent if self.settings_path else self.root.parent
            run_retro(RunRecord.load(run_dir), ask, data / "lessons.md", data / "improvements.md")
        except Exception as e:  # noqa: BLE001
            print("retro skipped:", e, flush=True)

    def dispatch(self) -> int:
        """Start queued Runs in their own threads until ``max_workers`` are working. Returns how many were started."""
        started = 0
        for d in list_runs(self.root):
            with self._lock:
                if len(self._active) >= self.max_workers:
                    break
                key = str(d)
                if key in self._active:
                    continue
                rec = RunRecord.load(d)
                if rec.run["status"] == "paused_limit" and _due(rec.run.get("resumeAt")):
                    rec.set_status("queued", reason=None, resumeAt=None)  # the usage window is open again: nobody has to press anything
                    rec = RunRecord.load(d)
                if rec.run["status"] != "queued":
                    continue
                self._active.add(key)
            t = threading.Thread(target=self._run_one, args=(rec, key), daemon=True)
            with self._lock:
                self._threads.add(t)
            t.start()
            started += 1
        return started

    def wake(self) -> None:
        self._wake.set()

    def start(self) -> None:
        recover(self.root)

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.dispatch()
                    if time.monotonic() - self._last_sweep >= 60:  # GitHub is asked about each waiting pull request: once a minute is plenty
                        self._last_sweep = time.monotonic()
                        self.auto_merge_ready()
                        self.auto_cleanup()
                except Exception as e:  # keep the worker alive; the Run record holds the details
                    print("worker error:", e, flush=True)
                self._wake.wait(self.interval)
                self._wake.clear()

        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def join(self, timeout: float = 8.0) -> None:
        """After ``stop()`` and after the containers are gone: wait until the Runs have written down that they were interrupted."""
        deadline = time.monotonic() + timeout
        with self._lock:
            threads = list(self._threads)
        for t in threads:
            t.join(max(0.0, deadline - time.monotonic()))

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)


class SettingsBody(BaseModel):
    maxWorkers: int | None = None
    autoMerge: bool | None = None
    waitOnOverlap: bool | None = None
    updateTicketComments: bool | None = None
    updateTicketStatus: bool | None = None
    assignOnPickup: bool | None = None
    runFullTestSuite: bool | None = None
    runModuleTests: bool | None = None
    autoDeleteHandled: bool | None = None
    autoDeleteHandledWeeks: int | None = None
    autoCleanupDone: bool | None = None
    autoCleanupDoneDays: int | None = None
    runCostCapUsd: float | None = None
    dailyCostCapUsd: float | None = None
    models: dict[str, str] | None = None  # settings.MODELS keys
    extraRepos: list[dict] | None = None  # [{"name", "url"}]: the whole list, as it should be after the change


def _due(iso: str | None) -> bool:
    """Has this moment passed? An unreadable or missing time counts as due, so a paused Run can never be stuck for good."""
    if not iso:
        return True
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")) <= datetime.now(timezone.utc)
    except ValueError:
        return True


class TechDebtBody(BaseModel):
    idea: str | None = None  # the person describes the tech debt; empty: the AI looks for one


class Ask(BaseModel):
    question: str


class DeleteOlder(BaseModel):
    olderThanDays: int = 30


class Answer(BaseModel):
    answers: list[str] | None = None
    remarks: str | None = None
    outputs: dict[str, Any] | None = None

# The README of this package, shown in the UI as the manual (the "?" next to the Settings gear).
MANUAL = Path(__file__).resolve().parents[2] / "README.md"


def create_app(root: Path, worker: Worker, ui_dir: Path | None = None, intake: Any = None, glossary: Path | Callable[[], list[dict]] | None = None,
               manual: Path = MANUAL, project: str | None = None) -> FastAPI:
    root = Path(root)
    app = FastAPI(title="factory")

    @app.middleware("http")
    async def same_origin_only(request, call_next):
        """A web page you visit must not be able to press buttons here: a browser POST from another site carries its own Origin."""
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            origin = request.headers.get("origin")
            if origin and urlparse(origin).netloc != request.headers.get("host", ""):
                return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
        return await call_next(request)

    @app.exception_handler(errors.UseCaseError)
    async def refused(request, e: errors.UseCaseError):
        return JSONResponse({"detail": str(e)}, status_code=STATUS[type(e)])

    check_merge = CheckMerge(lambda: getattr(worker, "builtins", None))
    check_approval = CheckApproval(lambda: getattr(worker, "builtins", None))
    summaries = RunSummaries()  # one cache for the board and the run page
    show_run = ShowRun(root, summaries)
    get_settings = GetSettings(root, worker)
    change_settings = ChangeSettings(worker, get_settings)
    list_issues = ListIssues(root, intake)
    pick_issue = PickIssue(intake, list_issues, threading.Lock())
    scout = ScoutTechDebt(root, intake, pick_issue.lock)  # one lock: a pick and a scan never start at the same moment
    if intake is not None and hasattr(worker, "after_run"):  # "Create ticket and pick it up": picked once the tech-debt Run has made it
        worker.after_run.append(PickCreatedTicket(pick_issue).execute)
    ticket_status = TicketStatus(root, intake)
    list_inbox = ListInbox(root, check_merge, check_approval)
    stop_run = StopRun(root, worker)
    resume_run = ResumeRun(root, worker)
    answer_item = AnswerInboxItem(root, worker)
    ask_item = AskAboutInboxItem(root, lambda: worker.make_agent(), check_approval)
    glossary_cache: dict[str, Any] = {"at": -1e9, "items": []}
    # Deleted handled items are listed in the data folder (next to settings.json), never in a Run's folder: the engine replays gate files.
    data_dir = Path(worker.settings_path).parent if getattr(worker, "settings_path", None) else root.parent
    dismissals = Dismissals(data_dir / "inbox-dismissed.json")
    list_handled = ListHandled(root, dismissals, lambda: worker.auto_delete_handled_weeks * 7 if getattr(worker, "auto_delete_handled", False) else None)
    delete_handled = DeleteHandled(root, dismissals, list_handled)
    cleanup = getattr(worker, "cleanup", None) or Cleanup(root, Dismissals(data_dir / REMOVED_FILE), data_dir)
    list_runs_ = ListRuns(root, check_approval, summaries, hidden=cleanup.hidden)

    # The board and the Inbox are polled every second: their plain-JSON answers skip FastAPI's response validation.
    @app.get("/api/runs")
    def runs() -> JSONResponse:
        return JSONResponse(list_runs_.execute())

    @app.get("/api/runs/{ticket}/{run_id}")
    def run_detail(ticket: str, run_id: str) -> dict:
        return show_run.execute(ticket, run_id)

    @app.post("/api/runs/{ticket}/{run_id}/stop")
    def stop(ticket: str, run_id: str) -> dict:
        return stop_run.execute(ticket, run_id)

    @app.post("/api/runs/{ticket}/{run_id}/resume")
    def resume(ticket: str, run_id: str) -> dict:
        return resume_run.execute(ticket, run_id)

    @app.get("/api/cleanup")
    def cleanup_list() -> list[dict]:
        return cleanup.list()

    @app.post("/api/cleanup/all")
    def cleanup_all() -> dict:
        return cleanup.all_done()

    @app.post("/api/cleanup/{ticket}")
    def cleanup_one(ticket: str) -> dict:
        return cleanup.one(ticket)

    @app.get("/api/settings")
    def read_settings() -> dict:
        return get_settings.execute()

    @app.post("/api/settings")
    def write_settings(body: SettingsBody) -> dict:
        return change_settings.execute(max_workers=body.maxWorkers, auto_merge=body.autoMerge, wait_on_overlap=body.waitOnOverlap,
                                       update_ticket_comments=body.updateTicketComments, update_ticket_status=body.updateTicketStatus,
                                       assign_on_pickup=body.assignOnPickup,
                                       run_full_test_suite=body.runFullTestSuite, run_module_tests=body.runModuleTests,
                                       auto_delete_handled=body.autoDeleteHandled, auto_delete_handled_weeks=body.autoDeleteHandledWeeks,
                                       auto_cleanup_done=body.autoCleanupDone, auto_cleanup_done_days=body.autoCleanupDoneDays,
                                       run_cost_cap_usd=body.runCostCapUsd, daily_cost_cap_usd=body.dailyCostCapUsd, models=body.models,
                                       extra_repos=body.extraRepos)

    @app.get("/api/glossary")
    def read_glossary() -> list[dict]:
        """The domain language, re-read on every call so edits to the file show without a restart."""
        if callable(glossary):
            if time.monotonic() - glossary_cache["at"] > 15:  # reading git is not free; the page polls
                glossary_cache.update(items=glossary(), at=time.monotonic())
            return glossary_cache["items"]
        return glossary_lib.load(glossary)

    @app.get("/api/project")
    def read_project() -> dict:
        """The name of the project this server runs (project.json ``name``); None without a project."""
        return {"name": project}

    @app.get("/api/manual", response_class=PlainTextResponse)
    def read_manual() -> str:
        """The README as the user manual, re-read on every call so edits show without a restart."""
        return Path(manual).read_text(encoding="utf-8") if Path(manual).is_file() else ""

    @app.get("/api/issues")
    def issues(refresh: bool = False) -> list[dict]:
        return list_issues.execute(refresh)

    @app.get("/api/issues/search")
    def issues_search(q: str = "") -> list[dict]:
        return list_issues.search(q)

    @app.post("/api/issues/{ticket}/pick")
    def pick(ticket: str) -> dict:
        return pick_issue.execute(ticket)

    @app.get("/api/ticket-status")
    def ticket_status_list() -> dict:
        return ticket_status.execute()

    @app.post("/api/ticket-status/{key}/fix")
    def ticket_status_fix(key: str) -> dict:
        return ticket_status.fix(key)

    @app.post("/api/tech-debt")
    def tech_debt(body: TechDebtBody | None = None) -> dict:
        return scout.execute((body.idea if body else None) or None)

    @app.get("/api/inbox")
    def inbox() -> JSONResponse:
        return JSONResponse(list_inbox.execute())

    @app.get("/api/inbox/handled")
    def inbox_handled() -> JSONResponse:
        """Every answered question and decision, newest first; asked when the person opens the Handled view, not polled."""
        return JSONResponse(list_handled.execute())

    @app.post("/api/inbox/handled/clean")
    def inbox_handled_clean(body: DeleteOlder) -> dict:
        return delete_handled.older_than(body.olderThanDays)

    @app.delete("/api/inbox/handled/{ticket}/{run_id}/{gate_id}")
    def inbox_handled_delete(ticket: str, run_id: str, gate_id: str) -> dict:
        return delete_handled.one(ticket, run_id, gate_id)

    @app.post("/api/inbox/{ticket}/{run_id}/{gate_id}/answer")
    def answer(ticket: str, run_id: str, gate_id: str, body: Answer) -> dict:
        return {"status": answer_item.execute(ticket, run_id, gate_id, answers=body.answers, remarks=body.remarks, outputs=body.outputs)}

    @app.post("/api/inbox/{ticket}/{run_id}/{gate_id}/ask")
    def ask(ticket: str, run_id: str, gate_id: str, body: Ask) -> dict:
        return ask_item.execute(ticket, run_id, gate_id, body.question)

    @app.get("/api/inbox/{ticket}/{run_id}/{gate_id}/thread")
    def thread(ticket: str, run_id: str, gate_id: str) -> dict:
        return ask_item.thread(ticket, run_id, gate_id)

    @app.post("/api/inbox/{ticket}/{run_id}/{gate_id}/explain")
    def explain(ticket: str, run_id: str, gate_id: str) -> dict:
        return ask_item.explain(ticket, run_id, gate_id)

    if ui_dir and Path(ui_dir).exists():
        ui = Path(ui_dir)
        if (ui / "assets").exists():
            app.mount("/assets", StaticFiles(directory=ui / "assets"), name="assets")

        @app.get("/")
        def index() -> FileResponse:
            # no-cache: the page names the current hashed assets, so a browser must ask for it again after every UI build
            return FileResponse(ui / "index.html", headers={"Cache-Control": "no-cache"})

    return app
