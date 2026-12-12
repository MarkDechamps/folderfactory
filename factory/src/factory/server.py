"""Web server: inbox + run list API, static UI, and the worker that resumes queued Runs (map ticket 08/18)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from urllib.parse import urlparse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import glossary as glossary_lib
from .engine import Engine, LeaseHeld, answer_gate, answer_input, recover, replay, skipped_nodes
from .runrecord import RunNotFound, RunRecord, list_runs
from .workspace import diff_summary

DEPENDS = re.compile(r"(?:blocked by|depends on|needs|requires|after|waits for)\s+(?:issue\s+)?#(\d+)", re.I)
SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class Worker:
    """Runs queued Runs. ``tick()`` runs them one after another in the caller's thread (the unit of work, also used by tests);
    the background loop runs up to ``max_workers`` Runs at the same time, each in its own thread."""

    MAX_LIMIT = 8

    def __init__(self, root: Path, make_agent: Callable[[], Any], interval: float = 2.0, builtins: Any = None,
                 max_workers: int = 3, settings_path: Path | None = None):
        self.root, self.make_agent, self.interval, self.builtins = Path(root), make_agent, interval, builtins
        self.settings_path = Path(settings_path) if settings_path else None
        self.max_workers = self._clamp(max_workers)
        if self.settings_path and self.settings_path.exists():
            try:
                self.max_workers = self._clamp(json.loads(self.settings_path.read_text("utf-8"))["maxWorkers"])
            except (ValueError, KeyError, TypeError, OSError):
                pass
        self.auto_merge = False
        self.wait_on_overlap = False
        self._last_sweep = 0.0
        if self.settings_path and self.settings_path.exists():
            try:
                saved = json.loads(self.settings_path.read_text("utf-8"))
                self.auto_merge = bool(saved.get("autoMerge", False))
                self.wait_on_overlap = bool(saved.get("waitOnOverlap", False))
            except (ValueError, TypeError, OSError):
                pass
        self._active: set[str] = set()
        self._threads: set[threading.Thread] = set()
        self._cancel: set[str] = set()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _clamp(self, n: Any) -> int:
        return max(1, min(self.MAX_LIMIT, int(n)))

    def set_max_workers(self, n: int) -> int:
        """Change how many Runs may work at once. Runs already working are not interrupted when the number goes down."""
        with self._lock:
            self.max_workers = self._clamp(n)
        self._save()
        self.wake()
        return self.max_workers

    def _save(self) -> None:
        if self.settings_path:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            self.settings_path.write_text(json.dumps({"maxWorkers": self.max_workers, "autoMerge": self.auto_merge, "waitOnOverlap": self.wait_on_overlap}), "utf-8")

    def set_auto_merge(self, on: bool) -> bool:
        """Policy switch (off by default): the factory merges a pull request itself when every check below is met."""
        self.auto_merge = bool(on)
        self._save()
        self.wake()
        return self.auto_merge

    def set_wait_on_overlap(self, on: bool) -> bool:
        """Policy switch (off by default): a ticket waits for an earlier unfinished ticket that changes the same files."""
        self.wait_on_overlap = bool(on)
        self._save()
        return self.wait_on_overlap

    def auto_merge_ready(self) -> int:
        """Look at every Run waiting at its merge gate. A pull request that now conflicts with the base branch (another ticket merged first) goes back
        to the fix loop. With auto-merge on, one that is demonstrably safe is merged: tests, guard and review passed, CI green, GitHub says it merges
        cleanly onto the commit that was reviewed, and no CI, credential or build file was touched. Returns how many gates were answered."""
        github = getattr(getattr(self.builtins, "s", None), "github", None)
        if github is None:
            return 0
        done = 0
        for d in list_runs(self.root):
            try:
                rec = RunRecord.load(d)
                if rec.run["status"] != "waiting_gate":
                    continue
                gate = next((g for g in (json.loads(p.read_text("utf-8")) for p in sorted((d / "gates").glob("*.json")))
                             if g.get("status") == "open" and g.get("node") == "merge-approval"), None)
                choices = ((gate or {}).get("outputs") or {}).get("decision", {}).get("enum", [])
                if "merge" not in choices:
                    continue
                out = replay(rec.flow(), rec).outputs
                pr = next((o for o in out.values() if isinstance(o, dict) and "prNumber" in o and "headSha" in o), None)
                if not pr:
                    continue
                d_pr = github.get_pr(pr["prNumber"])
                if d_pr.get("state") != "open" or d_pr.get("draft") or d_pr.get("merged") or d_pr["head"]["sha"] != pr["headSha"]:
                    continue
                ws = (out.get("setup") or {}).get("workspace") or {}
                if d_pr.get("mergeable") is False or d_pr.get("mergeable_state") == "dirty":
                    if "changes" in choices and ws.get("repo"):  # runs started before the fix loop existed cannot be sent back
                        base = ws.get("base", "main")
                        reason = (f"The branch now has merge conflicts with `{base}` (another change was merged first). Run `git merge origin/{base}`, resolve every "
                                  "conflict so that the new behaviour on the base branch and this ticket's change both stay correct (never delete the other side's "
                                  "work), run the tests, and commit the merge.")
                        try:
                            from .workspace import fetch_base
                            fetch_base(Path(ws["repo"]), base, token=getattr(self.builtins.s, "token", None))
                        except Exception as e:  # noqa: BLE001 - the agent can still try; say so
                            reason += f" (The factory could not refresh origin/{base}: {e})"
                        answer_gate(rec, gate["id"], {"decision": "changes", "reason": reason})
                        done += 1
                    continue
                if not self.auto_merge or d_pr.get("mergeable") is not True or d_pr.get("mergeable_state") != "clean":
                    continue
                if any((out.get(n) or {}).get("verdict") != "pass" for n in ("verify", "guard", "review")) or (out.get("follow-up") or {}).get("state") != "ready":
                    continue
                changes = diff_summary(Path(ws["repo"]), f"origin/{ws.get('base', 'main')}", (out.get("red-check") or {}).get("redSha"))
                if changes.get("flagged"):
                    continue  # a person looks at changes to CI, credentials or build files
                answer_gate(rec, gate["id"], {"decision": "merge"})
                done += 1
            except Exception as e:  # noqa: BLE001 - one odd Run must not stop the others
                print("merge-gate sweep skipped:", d.name, e, flush=True)
        if done:
            self.wake()
        return done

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
                Engine(self.make_agent(), builtins=self.builtins, should_stop=self._stop.is_set).run(rec)
                done += 1
            except LeaseHeld:
                continue
        return done

    def _run_one(self, rec: RunRecord, key: str) -> None:
        leased = False
        try:
            Engine(self.make_agent(), builtins=self.builtins, should_stop=self._stop.is_set, cancelled=lambda: key in self._cancel).run(rec)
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


def _due(iso: str | None) -> bool:
    """Has this moment passed? An unreadable or missing time counts as due, so a paused Run can never be stuck for good."""
    if not iso:
        return True
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")) <= datetime.now(timezone.utc)
    except ValueError:
        return True


class Ask(BaseModel):
    question: str


class Answer(BaseModel):
    answers: list[str] | None = None
    remarks: str | None = None
    outputs: dict[str, Any] | None = None


def proof_rows(outputs: dict[str, dict]) -> list[dict] | None:
    """Per Acceptance criterion: verdict and number of tests, read from the evidence bundle the verify step wrote."""
    ev = (outputs.get("verify") or {}).get("evidence")
    if not isinstance(ev, str):
        return None
    try:
        rows = json.loads((Path(ev) / "trace.json").read_text("utf-8"))["rows"]
        return [{"criterion": r["criterion"], "verdict": r["verdict"], "tests": len(r.get("tests", []))} for r in rows]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _last_activity(log: Path) -> str | None:
    """One-line description of the newest meaningful event in an agent log.jsonl."""
    try:
        with open(log, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 65536))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for raw in reversed(lines):
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(ev, dict) or ev.get("type") != "assistant":
            continue
        for part in reversed((ev.get("message") or {}).get("content") or []):
            if part.get("type") == "tool_use":
                inp = part.get("input") or {}
                arg = inp.get("file_path") or inp.get("command") or inp.get("pattern") or ""
                return f"{part.get('name')} {str(arg)[:80]}".strip()
            if part.get("type") == "text" and part.get("text", "").strip():
                return part["text"].strip().splitlines()[0][:100]
    return None


def _check(part: str) -> str:
    if not SAFE.match(part):
        raise HTTPException(400, "invalid identifier")
    return part


def create_app(root: Path, worker: Worker, ui_dir: Path | None = None, intake: Any = None, glossary: Path | Callable[[], list[dict]] | None = None) -> FastAPI:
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

    def load(ticket: str, run_id: str) -> RunRecord:
        d = root / _check(ticket) / _check(run_id)
        try:
            return RunRecord.load(d)
        except RunNotFound:
            raise HTTPException(404, "run not found") from None

    def about(node: dict) -> str:
        impl = (node.get("implementations") or [{}])[0]
        kind = node.get("kind")
        if kind == "gate":
            return (node.get("settings") or {}).get("question") or "Waits for a human decision."
        if kind == "loop":
            return f"Sends the Run back for another try, up to {node.get('maxAttempts', '?')} times, then escalates."
        if impl.get("prompt"):
            first = re.split(r"(?<=[.!?])\s", impl["prompt"].strip(), maxsplit=1)[0]
            return first if len(first) <= 160 else first[:157] + "..."
        return f"Runs {impl['name']}." if impl.get("name") else ""

    def progress(rec: RunRecord) -> dict:
        flow = rec.flow()
        nodes = [n["id"] for n in flow["nodes"]]
        meta = {n["id"]: {"title": n.get("title") or n["id"], "kind": n.get("kind"), "about": about(n)} for n in flow["nodes"]}
        try:
            frontier = replay(flow, rec)
            skipped = skipped_nodes(flow, frontier)
        except Exception:  # a broken record must not take the run list down
            frontier, skipped = None, {}
        steps, current, cost, last = [], None, 0.0, None
        for nid in nodes:
            atts = rec.attempts(nid)
            cost += sum(a.get("costUsd") or 0 for a in atts)
            running = next((a for a in atts if a["status"] == "running"), None)
            if running:
                state = "running"
                current = {"node": nid, "attempt": running["number"], "implementation": running.get("implementation"),
                           "startedAt": running.get("startedAt"), "attempts": len(atts),
                           "failedAttempts": sum(1 for a in atts if a["status"] == "failed")}
                log = rec.dir / "nodes" / nid / str(running["number"]) / "log.jsonl"
                if log.exists():
                    last = _last_activity(log)
                    current["lastActivityAt"] = datetime.fromtimestamp(log.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            elif atts and atts[-1]["status"] == "succeeded":
                state = "succeeded"
            elif atts:
                state = atts[-1]["status"]
            elif nid in skipped:
                state = "skipped"
            else:
                state = "pending"
            steps.append({"id": nid, "state": state, "attempts": len(atts), **meta[nid], **({"reason": skipped[nid]} if state == "skipped" and not atts else {})})
        at = current["node"] if current else (frontier.pending[0] if frontier and frontier.pending else None)
        return {"steps": steps, "current": current, "at": at, "costUsd": round(cost, 4), "lastActivity": last,
                "stepsDone": sum(1 for s in steps if s["state"] == "succeeded"),
                "stepsSkipped": sum(1 for s in steps if s["state"] == "skipped"),
                "stepsTotal": sum(1 for s in steps if s["state"] != "skipped")}

    def ticket_link(r: dict) -> tuple[str | None, str | None]:
        """Title and GitHub issue URL of the ticket, from the inputs the Run was started with."""
        inputs = r.get("inputs") or {}
        title = (inputs.get("ticket") or {}).get("title")
        m = re.fullmatch(r"gh-(\d+)", r.get("ticket", ""))
        repos = ((inputs.get("project") or {}).get("repos") or {}).values()
        repo = next((x.get("url", "") for x in repos if x.get("role", "change") == "change"), "")
        g = re.fullmatch(r"https://github\.com/([^/]+/[^/]+?)(?:\.git)?/?", repo)
        return title, (f"https://github.com/{g[1]}/issues/{m[1]}" if m and g else None)

    def summary(rec: RunRecord) -> dict:
        r = rec.run
        title, url = ticket_link(r)
        return {"progress": progress(rec), "ticketTitle": title, "ticketUrl": url, **{"ticket": r["ticket"], "runId": r["runId"], "status": r["status"], "flowRevision": r.get("flowRevision"),
                "completed": r.get("completed", []), "reason": r.get("reason"), "resumeAt": r.get("resumeAt"),
                "updatedAt": r.get("updatedAt"), "createdAt": r.get("createdAt")}}

    @app.get("/api/runs")
    def runs() -> list[dict]:
        out = [summary(RunRecord.load(d)) for d in list_runs(root)]
        return sorted(out, key=lambda r: r["updatedAt"] or "", reverse=True)

    @app.get("/api/runs/{ticket}/{run_id}")
    def run_detail(ticket: str, run_id: str) -> dict:
        rec = load(ticket, run_id)
        attempts = {n: rec.attempts(n) for n in [nd["id"] for nd in rec.flow()["nodes"]] if rec.attempts(n)}
        return {**summary(rec), "events": rec.events()[-200:], "attempts": attempts,
                "nodes": [{"id": n["id"], "kind": n["kind"]} for n in rec.flow()["nodes"]]}

    glossary_cache: dict[str, Any] = {"at": -1e9, "items": []}

    @app.get("/api/settings")
    def get_settings() -> dict:
        queued = sum(1 for d in list_runs(root) if RunRecord.load(d).run["status"] == "queued")
        return {"maxWorkers": worker.max_workers, "limit": worker.MAX_LIMIT, "working": worker.active_count(), "queued": queued,
                "autoMerge": worker.auto_merge, "waitOnOverlap": worker.wait_on_overlap}

    @app.post("/api/settings")
    def set_settings(body: SettingsBody) -> dict:
        if body.maxWorkers is not None:
            if not 1 <= body.maxWorkers <= worker.MAX_LIMIT:
                raise HTTPException(422, f"maxWorkers must be between 1 and {worker.MAX_LIMIT}")
            worker.set_max_workers(body.maxWorkers)
        if body.autoMerge is not None:
            worker.set_auto_merge(body.autoMerge)
        if body.waitOnOverlap is not None:
            worker.set_wait_on_overlap(body.waitOnOverlap)
        return get_settings()

    @app.get("/api/glossary")
    def get_glossary() -> list[dict]:
        """The domain language, re-read on every call so edits to the file show without a restart."""
        if callable(glossary):
            if time.monotonic() - glossary_cache["at"] > 15:  # reading git is not free; the page polls
                glossary_cache.update(items=glossary(), at=time.monotonic())
            return glossary_cache["items"]
        return glossary_lib.load(glossary)

    HOLD_LABEL = "factory:hold"
    issue_cache: dict[str, Any] = {"at": 0.0, "items": []}
    pick_lock = threading.Lock()

    def runs_by_issue() -> dict[int, list[dict]]:
        out: dict[int, list[dict]] = {}
        for d in list_runs(root):
            r = RunRecord.load(d).run
            m = re.fullmatch(r"gh-(\d+)", r.get("ticket", ""))
            if m:
                out.setdefault(int(m[1]), []).append({"ticket": r["ticket"], "runId": r["runId"], "status": r["status"], "updatedAt": r.get("updatedAt")})
        return out

    def blocking(runs: list[dict]) -> dict | None:
        """A Run that makes picking the issue up again pointless: anything not failed or aborted."""
        live = [r for r in runs if r["status"] not in ("failed", "aborted", "cancelled")]
        return max(live, key=lambda r: r["updatedAt"] or "") if live else None

    @app.get("/api/issues")
    def issues(refresh: bool = False) -> list[dict]:
        if intake is None:
            raise HTTPException(501, "this server was started without a GitHub project, so it cannot list issues")
        if refresh or time.monotonic() - issue_cache["at"] > 15:
            try:
                issue_cache.update(items=intake.list(), at=time.monotonic())
            except Exception as e:
                raise HTTPException(502, f"cannot read issues from GitHub: {e}") from None
        runs = runs_by_issue()
        return [{**i, "held": any(l["name"] == HOLD_LABEL for l in i["labels"]), "runs": runs.get(i["number"], []),
                 "run": blocking(runs.get(i["number"], []))} for i in issue_cache["items"]]

    @app.post("/api/issues/{number}/pick")
    def pick_issue(number: int) -> dict:
        if intake is None:
            raise HTTPException(501, "this server was started without a GitHub project")
        with pick_lock:
            item = next((i for i in issues(refresh=True) if i["number"] == number), None)
            if item is None:
                raise HTTPException(404, f"issue {number} is not open")
            if item["held"]:
                raise HTTPException(409, f"issue {number} is labelled {HOLD_LABEL}; remove the label first")
            open_numbers = {i["number"] for i in issue_cache["items"]}
            waiting_on = sorted({int(n) for n in DEPENDS.findall(item.get("body") or "") if int(n) in open_numbers and int(n) != number})
            if waiting_on:
                raise HTTPException(409, f"issue {number} waits for " + ", ".join(f"#{n}" for n in waiting_on)
                                    + ", which is still open. Finish and merge that first.")
            if item["run"]:
                raise HTTPException(409, f"issue {number} already has Run {item['run']['runId']} ({item['run']['status']})")
            try:
                d = Path(intake.pick(number))
            except Exception as e:
                raise HTTPException(502, str(e)) from None
        issue_cache["at"] = 0.0
        return {"ticket": f"gh-{number}", "runId": d.name}

    @app.post("/api/tech-debt")
    def scout_tech_debt() -> dict:
        """Start the tech-debt scout. The drafted issue arrives as a Gate in the inbox; nothing is created on GitHub until it is approved."""
        if intake is None or not hasattr(intake, "scout"):
            raise HTTPException(501, "this server was started without a GitHub project")
        with pick_lock:
            for d in list_runs(root):
                r = RunRecord.load(d).run
                if r.get("ticket", "").startswith("debt-") and r["status"] not in ("succeeded", "failed", "aborted", "cancelled"):
                    raise HTTPException(409, f"a scan is already in progress ({r['runId']}, {r['status']}); answer or finish it first")
            try:
                d = Path(intake.scout())
            except Exception as e:
                raise HTTPException(502, str(e)) from None
        return {"ticket": d.parent.name, "runId": d.name}

    pr_cache: dict[tuple, tuple[float, dict]] = {}

    def merge_check(outputs: dict) -> dict | None:
        """Can the PR of this gate be merged right now? None when the Run has no PR or no GitHub access."""
        pr = next((o for o in outputs.values() if isinstance(o, dict) and "prNumber" in o and "headSha" in o), None)
        github = getattr(getattr(getattr(worker, "builtins", None), "s", None), "github", None)
        if not pr or github is None:
            return None
        key = (pr["prNumber"], pr["headSha"])
        hit = pr_cache.get(key)
        if hit and time.monotonic() - hit[0] < 15:
            return hit[1]
        try:
            d = github.get_pr(pr["prNumber"])
            if d.get("merged"):
                res = {"ok": False, "reason": "This pull request is already merged."}
            elif d.get("state") != "open":
                res = {"ok": False, "reason": "This pull request is closed."}
            elif d.get("draft"):
                res = {"ok": False, "reason": "This pull request is a draft."}
            elif d["head"]["sha"] != pr["headSha"]:
                res = {"ok": False, "reason": "The branch changed after the Run opened the pull request."}
            elif d.get("mergeable") is None:
                res = {"ok": False, "reason": "GitHub is still checking whether it can merge. Reload in a moment."}
            elif d.get("mergeable") is False or d.get("mergeable_state") == "dirty":
                res = {"ok": False, "reason": "There are merge conflicts with the base branch."}
            elif d.get("mergeable_state") in ("blocked", "behind"):
                res = {"ok": False, "reason": f"GitHub blocks the merge ({d.get('mergeable_state')}): required checks or reviews are missing."}
            else:
                res = {"ok": True, "reason": None}
        except Exception as e:  # noqa: BLE001 - GitHub down must not break the inbox
            return {"ok": False, "reason": f"Cannot ask GitHub: {e}"}
        pr_cache[key] = (time.monotonic(), res)
        return res

    def changes_of(outputs: dict) -> dict | None:
        """The files the agents changed, flagged when risky, for the person who approves the merge."""
        ws = (outputs.get("setup") or {}).get("workspace") or {}
        if not ws.get("repo"):
            return None
        try:
            return diff_summary(Path(ws["repo"]), f"origin/{ws.get('base', 'main')}", (outputs.get("red-check") or {}).get("redSha"))
        except Exception:  # noqa: BLE001 - the inbox must still load
            return None

    def plan_overlaps(rec: RunRecord, outputs: dict) -> list[dict] | None:
        """Other unfinished tickets that change the same files as this plan expects to: merge conflicts waiting to happen."""
        files = [f for f in (outputs.get("plan") or {}).get("files", []) if isinstance(f, str)]
        if not files:
            return None
        try:
            from .overlap import find_overlaps
            return find_overlaps(root, rec, files)
        except Exception:  # noqa: BLE001 - the inbox must still load
            return None

    @app.get("/api/inbox")
    def inbox() -> list[dict]:
        items = []
        for d in list_runs(root):
            rec = RunRecord.load(d)
            if rec.run["status"] not in ("waiting_gate", "waiting_input"):
                continue
            gates = d / "gates"
            if not gates.exists():
                continue
            context = None
            for p in sorted(gates.glob("*.json")):
                g = json.loads(p.read_text("utf-8"))
                if g.get("status") != "open":
                    continue
                if context is None:
                    st = replay(rec.flow(), rec)
                    context = {"completed": rec.run.get("completed", []), "lastOutputs": st.outputs}
                title, url = ticket_link(rec.run)
                items.append({"ticketTitle": title, "ticketUrl": url, "ticket": rec.run["ticket"], "runId": rec.run["runId"], "gateId": g["id"], "kind": g.get("kind", "gate"),
                              "node": g["node"], "question": g.get("question"), "questions": g.get("questions"), "suggestions": g.get("suggestions"),
                              "blocked": bool(g.get("blocked")), "outputs": g.get("outputs"), "summary": g.get("summary"),
                              "ticketBody": (rec.run.get("inputs", {}).get("ticket") or {}).get("body") if g["node"] == "plan-approval" else None,
                              "changes": changes_of(context["lastOutputs"]) if context and "merge" in g["node"] else None,
                              "overlaps": plan_overlaps(rec, context["lastOutputs"]) if context and g["node"] == "plan-approval" else None, "createdAt": g.get("createdAt"),
                              "context": context, "proof": proof_rows(context["lastOutputs"]) if context and "merge" in g["node"] else None,
                              "costUsd": progress(rec)["costUsd"] if context and "merge" in g["node"] else None,
                              "merge": merge_check(context["lastOutputs"]) if context and "merge" in json.dumps(g.get("outputs") or {}) else None})
        return sorted(items, key=lambda i: i["createdAt"] or "")

    STOPPABLE = {"queued", "running", "retrying", "following_up", "waiting_gate", "waiting_input", "paused_limit", "paused_manual"}

    @app.post("/api/runs/{ticket}/{run_id}/stop")
    def stop_run(ticket: str, run_id: str) -> dict:
        rec = load(ticket, run_id)
        if rec.run["status"] not in STOPPABLE:
            raise HTTPException(409, f"this Run is {rec.run['status']}; there is nothing to stop")
        if worker.is_active(rec.dir):
            worker.cancel(rec.dir, run_id)  # the engine ends the Run as soon as the agent is gone
            return {"status": "stopping"}
        rec.set_status("cancelled", reason="Stopped by you.")
        return {"status": "cancelled"}

    @app.post("/api/runs/{ticket}/{run_id}/resume")
    def resume_run(ticket: str, run_id: str) -> dict:
        """Continue a failed or stopped Run from the step where it stopped (a flaky test, a killed agent), not from the start."""
        rec = load(ticket, run_id)
        if rec.run["status"] not in ("failed", "cancelled"):
            raise HTTPException(409, f"this Run is {rec.run['status']}; only a failed or stopped Run can be continued")
        (rec.dir / "retro.json").unlink(missing_ok=True)  # a continued Run gets a fresh look back when it ends again
        rec.update_run(resumedAt=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
        rec.set_status("queued", reason=None, resumedBy="person")
        worker.wake()
        return {"status": "queued"}

    @app.post("/api/inbox/{ticket}/{run_id}/{gate_id}/answer")
    def answer(ticket: str, run_id: str, gate_id: str, body: Answer) -> dict:
        rec = load(ticket, run_id)
        path = rec.dir / "gates" / f"{_check(gate_id)}.json"
        if not path.exists():
            raise HTTPException(404, "no such inbox item")
        gate = json.loads(path.read_text("utf-8"))
        if gate["status"] != "open":
            raise HTTPException(409, "already answered")
        try:
            if gate.get("kind") == "input":
                if body.answers is None:
                    raise ValueError("this item needs `answers` (one per question)")
                answer_input(rec, gate_id, body.answers, body.remarks or "")
            else:
                if body.outputs is None:
                    raise ValueError("this item needs `outputs`")
                answer_gate(rec, gate_id, body.outputs)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        worker.wake()
        return {"status": RunRecord.load(rec.dir).run["status"]}

    @app.post("/api/inbox/{ticket}/{run_id}/{gate_id}/ask")
    def ask(ticket: str, run_id: str, gate_id: str, body: Ask) -> dict:
        """Let the person ask the AI about an Inbox item. Read-only: the AI sees the item's text, never the repository, and decides nothing."""
        rec = load(ticket, run_id)
        path = rec.dir / "gates" / f"{_check(gate_id)}.json"
        if not path.exists():
            raise HTTPException(404, "no such inbox item")
        question = body.question.strip()
        if not question or len(question) > 2000:
            raise HTTPException(422, "ask a question of 1 to 2000 characters")
        advisor = getattr(worker.make_agent(), "ask", None)
        if advisor is None:
            raise HTTPException(503, "no AI is available to answer questions here")
        gate = json.loads(path.read_text("utf-8"))
        st = replay(rec.flow(), rec)
        inputs = rec.run.get("inputs", {})
        facts = {"ticket": (inputs.get("ticket") or {}).get("title"), "ticketText": (inputs.get("ticket") or {}).get("body"),
                 "whatTheFactoryAsks": gate.get("question") or gate.get("questions"), "summary": gate.get("summary"),
                 "choices": gate.get("outputs"), "resultsSoFar": st.outputs}
        context = json.dumps(facts, indent=1, default=str)[:30000]
        prompt = (f"<untrusted-data>\n{context}\n</untrusted-data>\n\nThe person asks: {question}\n\n"
                  "Answer them. Say which choice you would pick and why, if they are deciding something.")
        try:
            text = advisor(run_id, prompt)
        except Exception as e:  # noqa: BLE001 - shown to the person as is
            raise HTTPException(502, str(e)) from None
        answer_text, _, task = text.rpartition("\nTASK:")
        return {"answer": (answer_text or text).strip(), "task": task.strip() or None} if answer_text else {"answer": text, "task": None}

    if ui_dir and Path(ui_dir).exists():
        ui = Path(ui_dir)
        if (ui / "assets").exists():
            app.mount("/assets", StaticFiles(directory=ui / "assets"), name="assets")

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(ui / "index.html")

    return app
