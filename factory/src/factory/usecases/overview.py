"""What the run list and the run page show: one summary per Run, with a step-by-step progress."""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import testtimes
from ..advice import ADVICE_COSTS, advice_cost
from ..engine import State, replay, skipped_nodes
from ..runrecord import RunNotFound, RunRecord, RunView, list_runs
from .doing import doing, history
from .runs import find_run
from .ticketstatus import pull_request


def last_activity(log: Path) -> str | None:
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


def describe_step(node: dict) -> str:
    """One sentence on what a step of the flow does, for the tooltip."""
    impl = (node.get("implementations") or [{}])[0]
    kind = node.get("kind")
    if kind == "gate":
        return (node.get("settings") or {}).get("question") or "Waits for a human decision."
    if impl.get("prompt"):
        first = re.split(r"(?<=[.!?])\s", impl["prompt"].strip(), maxsplit=1)[0]
        return first if len(first) <= 160 else first[:157] + "..."
    return f"Runs {impl['name']}." if impl.get("name") else ""


def ticket_link(run: dict) -> tuple[str | None, str | None]:
    """Title and URL of the ticket (GitHub issue or Jira), from the inputs the Run was started with."""
    inputs = run.get("inputs") or {}
    title = (inputs.get("ticket") or {}).get("title")
    if (inputs.get("ticket") or {}).get("url"):
        return title, inputs["ticket"]["url"]
    m = re.fullmatch(r"gh-(\d+)", run.get("ticket", ""))
    repos = ((inputs.get("project") or {}).get("repos") or {}).values()
    repo = next((x.get("url", "") for x in repos if x.get("role", "change") == "change"), "")
    g = re.fullmatch(r"https://github\.com/([^/]+/[^/]+?)(?:\.git)?/?", repo)
    return title, (f"https://github.com/{g[1]}/issues/{m[1]}" if m and g else None)


def _behind_the_scenes(flow: dict) -> set[str]:
    """Nodes the progress bar leaves out until they run: retry loops (the step they send back shows the retry) and the
    escalation steps that only a used-up loop leads to."""
    loops = {n["id"] for n in flow["nodes"] if n.get("kind") == "loop"}
    incoming: dict[str, list[dict]] = {}
    for e in flow["edges"]:
        incoming.setdefault(e["to"], []).append(e)
    escalations = {nid for nid, es in incoming.items()
                   if all(e["from"] in loops and (e.get("when") or {}).get("route") == "exhausted" for e in es)}
    return loops | escalations


def frontier_of(rec: RunRecord) -> State | None:
    """The replayed state of the Run; None when its record cannot be replayed (a broken record must not take the run list down)."""
    try:
        return replay(rec.flow(), rec)
    except Exception:  # noqa: BLE001
        return None


def progress(rec: RunRecord, frontier: State | None | bool = False) -> dict:
    """``frontier``: the Run's replayed state when the caller has it already (see ``frontier_of``)."""
    flow = rec.flow()
    order = [n["id"] for n in flow["nodes"]]
    hidden = _behind_the_scenes(flow)
    loops = {n["id"] for n in flow["nodes"] if n.get("kind") == "loop"}
    meta = {n["id"]: {"title": n.get("title") or n["id"], "kind": n.get("kind"), "about": describe_step(n)} for n in flow["nodes"]}
    if frontier is False:
        frontier = frontier_of(rec)
    try:
        skipped = skipped_nodes(flow, frontier) if frontier else {}
    except Exception:  # noqa: BLE001
        frontier, skipped = None, {}
    waiting = set(frontier.pending) if frontier else set()
    # An escalation shows once it is reached: waiting for a person, or answered. A loop never shows.
    nodes = [nid for nid in order if nid not in hidden or (nid not in loops and (nid in waiting or rec.attempts(nid)))]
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
            tests = testtimes.running(rec.dir) if running.get("implementation") == "builtin" else None
            if tests:
                current["tests"] = tests  # {startedAt, kind, estimateSeconds}: the board fills this step's bar
            log = rec.dir / "nodes" / nid / str(running["number"]) / "log.jsonl"
            if log.exists():
                last = last_activity(log)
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
    if at is not None and at not in nodes:  # a hidden node: point at the shown step before it, so the board keeps its column
        at = next((nid for nid in reversed(order[:order.index(at)]) if nid in nodes), None) if at in order else None
    # A step that runs again (attempt 2 or later) is working on a fix: a failed test, a failed check or a review remark sent it back.
    cost += advice_cost(rec.dir)  # what the factory's own AI answers cost: Inbox questions, "wait, what?", the retro
    approved_at, waiting_since = _gate_times(rec)
    fixing = bool(current and current["attempt"] > 1 and meta[current["node"]]["kind"] != "gate")
    now = current["node"] if current else (frontier.pending[0] if frontier and frontier.pending else None)
    base = ((((rec.run.get("inputs") or {}).get("project")) or {}).get("baseBranch")) or "main"
    return {"steps": steps, "current": current, "at": at, "fixing": fixing, "doing": doing(rec, flow, now, base),
            "stepSince": (current or {}).get("startedAt") or waiting_since, "planApprovedAt": approved_at, "costUsd": round(cost, 4), "lastActivity": last,
            "stepsDone": sum(1 for s in steps if s["state"] == "succeeded"),
            "stepsSkipped": sum(1 for s in steps if s["state"] == "skipped"),
            "stepsTotal": sum(1 for s in steps if s["state"] != "skipped")}


def created_ticket(rec: RunRecord) -> dict | None:
    """The ticket a tech-debt Run created (its create-issue step): key, url and the drafted title. None until it exists."""
    flow = rec.flow()
    for n in flow["nodes"]:
        if not any(i.get("name") == "create-issue" for i in n.get("implementations") or []):
            continue
        done = [a for a in rec.attempts(n["id"]) if a["status"] == "succeeded"]
        out = rec.read_outputs(n["id"], done[-1]["number"]) if done else None
        if out and out.get("issueUrl"):
            return {"key": out.get("issueKey") or "", "url": out["issueUrl"], "title": _latest_draft_title(rec)}
    return None


def is_tech_debt(run: dict) -> bool:
    """A Run of the tech-debt flow (it writes a ticket; it does not work on one)."""
    return str(run.get("ticket", "")).startswith("debt-")


def _latest_draft_title(rec: RunRecord) -> str | None:
    """The newest title written by a step that declares a ``title`` output (the scout): the draft the create step was given."""
    flow = rec.flow()
    drafts = [(a.get("finishedAt") or "", d, a["number"]) for d in (m["id"] for m in flow["nodes"] if "title" in (m.get("outputs") or {}))
              for a in rec.attempts(d) if a["status"] == "succeeded"]
    return next(((rec.read_outputs(d, num) or {}).get("title") for _, d, num in sorted(drafts, reverse=True)), None)


def tech_debt_title(rec: RunRecord, made: dict | None = None) -> str:
    """What a tech-debt Run does, in plain words, so it never shows the same title as the ticket it created: "Write a tech-debt ticket"
    while drafting, "Tech-debt ticket drafted: <title>" while it waits for approval, "Created <key>: <title>" once created."""
    made = made if made is not None else created_ticket(rec)
    if made:
        return f"Created {made['key']}: {made['title']}" if made.get("title") else f"Created {made['key']}"
    draft = _latest_draft_title(rec) if rec.run.get("status") == "waiting_gate" else None
    if draft:
        return f"Tech-debt ticket drafted: {draft}"
    idea = ((rec.run.get("inputs") or {}).get("ticket") or {}).get("idea")
    if idea:
        first = idea.strip().splitlines()[0]
        return "Write a tech-debt ticket: " + (first if len(first) <= 60 else first[:57] + "...")
    return "Write a tech-debt ticket"


def summary(rec: RunRecord) -> dict:
    """What the run list and the run page show of one Run, its ``history`` included."""
    return _summarize(rec)[0]


def _summarize(rec: RunRecord) -> tuple[dict, State | None]:
    r = rec.run
    title, url = ticket_link(r)
    made = created_ticket(rec)
    if made:
        url = made["url"]
    debt = is_tech_debt(r)
    if debt:
        title = tech_debt_title(rec, made)
    base = ((r.get("inputs") or {}).get("project") or {}).get("baseBranch") or "main"
    frontier = frontier_of(rec)
    pr = pull_request(frontier.outputs) if frontier else None  # shown on the board whatever the Run is doing, not only at a gate
    return ({"pr": {"number": pr[0], "url": pr[1]} if pr and pr[1] else None, "progress": progress(rec, frontier), "history": history(rec, rec.flow(), base), "ticketTitle": title, "ticketUrl": url,
             "ticketKey": made["key"] if made else None, "runKind": "tech-debt" if debt else "ticket",
             "ticket": r["ticket"], "runId": r["runId"], "status": r["status"], "flowRevision": r.get("flowRevision"),
             "completed": r.get("completed", []), "reason": r.get("reason"), "resumeAt": r.get("resumeAt"),
             "updatedAt": r.get("updatedAt"), "createdAt": r.get("createdAt")}, frontier)


# The files a Run's summary is made from, apart from its attempts (every attempt change also appends to events.jsonl) and its gates.
STAMPED = ("run.json", "events.jsonl", "flow.snapshot.json", ADVICE_COSTS)


def stamp(run_dir: Path) -> tuple:
    """Cheap fingerprint of a Run's files: it changes whenever the Run's summary may change. A few stat calls, no reads."""
    parts: list = []
    for name in STAMPED:
        try:
            parts.append(_stat((run_dir / name).stat()))
        except OSError:
            parts.append(None)
    try:
        with os.scandir(run_dir / "gates") as it:
            parts.append(tuple(sorted((e.name, *_stat(e.stat())) for e in it if e.name.endswith(".json"))))
    except OSError:
        parts.append(None)
    return tuple(parts)


def _stat(st: os.stat_result) -> tuple:
    return st.st_ino, st.st_size, st.st_mtime_ns


class RunSummaries:
    """Each Run's summary, kept in memory until one of its files changes (``stamp``): a finished or waiting Run is not worked out again on
    every poll of the board. A Run with a step at work is always worked out afresh (its agent's log and test timer move on their own)."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[tuple, dict, dict]] = {}
        self._lock = threading.Lock()

    def get(self, run_dir: Path) -> tuple[dict, dict]:
        """(summary with ``history``, the Run's latest output per step). Treat both as read-only: they are shared between requests."""
        key, now = str(run_dir), stamp(run_dir)
        with self._lock:
            hit = self._cache.get(key)
        if hit and hit[0] == now:
            return hit[1], hit[2]
        s, frontier = _summarize(RunView.load(run_dir))
        outputs = frontier.outputs if frontier else {}
        with self._lock:
            if s["progress"]["current"] is None:
                self._cache[key] = (now, s, outputs)
            else:
                self._cache.pop(key, None)
        return s, outputs

    def keep_only(self, run_dirs: list[Path]) -> None:
        """Forget Runs that are gone."""
        keep = {str(d) for d in run_dirs}
        with self._lock:
            for key in [k for k in self._cache if k not in keep]:
                del self._cache[key]


class ListRuns:
    """Every Run's summary, without its history (the run page has that). A Run waiting at its merge gate also says whether colleagues
    approved its pull request (``approval``)."""

    def __init__(self, root: Path, check_approval: Any = None, summaries: RunSummaries | None = None, hidden: Any = None):
        self.root, self.check_approval = Path(root), check_approval
        self.summaries = summaries or RunSummaries()
        self.hidden = hidden  # () -> {"<ticket>/<run>"} of the Runs taken off the board (Maintenance, Clean up)

    def execute(self) -> list[dict]:
        out = []
        dirs = list_runs(self.root)
        self.summaries.keep_only(dirs)
        hidden = self.hidden() if self.hidden else set()
        for d in dirs:
            try:
                full, outputs = self.summaries.get(d)
            except RunNotFound:
                continue
            s = {k: v for k, v in full.items() if k != "history"}
            s["onBoard"] = f"{s['ticket']}/{s['runId']}" not in hidden
            if self.check_approval is not None and s["status"] == "waiting_gate" and (s["progress"] or {}).get("at") == "merge-approval":
                s["approval"] = self.check_approval.execute(outputs)
            out.append(s)
        return sorted(out, key=lambda r: r["updatedAt"] or "", reverse=True)


class ShowRun:
    """One Run for its page: the summary with its ``history``, the newest events and every attempt."""

    def __init__(self, root: Path, summaries: RunSummaries | None = None):
        self.root = Path(root)
        self.summaries = summaries or RunSummaries()

    def execute(self, ticket: str, run_id: str) -> dict:
        rec = RunView.load(find_run(self.root, ticket, run_id).dir)
        nodes = rec.flow()["nodes"]
        attempts = {n["id"]: rec.attempts(n["id"]) for n in nodes if rec.attempts(n["id"])}
        return {**self.summaries.get(rec.dir)[0], "events": rec.events()[-200:], "attempts": attempts,
                "nodes": [{"id": n["id"], "kind": n["kind"]} for n in nodes]}


def _gate_times(rec: RunRecord) -> tuple[str | None, str | None]:
    """When the plan was approved, and since when the oldest open gate waits."""
    approved, waiting = None, None
    for g in rec.gates():
        if g.get("status") == "answered" and g.get("node", "").startswith("plan") and (g.get("answer") or {}).get("decision") == "approve":
            approved = g.get("answeredAt")
        if g.get("status") == "open" and (waiting is None or g.get("createdAt", "") < waiting):
            waiting = g.get("createdAt")
    return approved, waiting
