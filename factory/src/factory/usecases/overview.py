"""What the run list and the run page show: one summary per Run, with a step-by-step progress."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from ..engine import replay, skipped_nodes
from ..runrecord import RunRecord, list_runs
from .runs import find_run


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
    if kind == "loop":
        return f"Sends the Run back for another try, up to {node.get('maxAttempts', '?')} times, then escalates."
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


def progress(rec: RunRecord) -> dict:
    flow = rec.flow()
    nodes = [n["id"] for n in flow["nodes"]]
    meta = {n["id"]: {"title": n.get("title") or n["id"], "kind": n.get("kind"), "about": describe_step(n)} for n in flow["nodes"]}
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
    # A step that runs again (attempt 2 or later) is working on a fix: a failed test, a failed check or a review remark sent it back.
    approved_at, waiting_since = _gate_times(rec)
    fixing = bool(current and current["attempt"] > 1 and meta[current["node"]]["kind"] != "gate")
    return {"steps": steps, "current": current, "at": at, "fixing": fixing,
            "stepSince": (current or {}).get("startedAt") or waiting_since, "planApprovedAt": approved_at, "costUsd": round(cost, 4), "lastActivity": last,
            "stepsDone": sum(1 for s in steps if s["state"] == "succeeded"),
            "stepsSkipped": sum(1 for s in steps if s["state"] == "skipped"),
            "stepsTotal": sum(1 for s in steps if s["state"] != "skipped")}


def summary(rec: RunRecord) -> dict:
    r = rec.run
    title, url = ticket_link(r)
    return {"progress": progress(rec), "ticketTitle": title, "ticketUrl": url,
            "ticket": r["ticket"], "runId": r["runId"], "status": r["status"], "flowRevision": r.get("flowRevision"),
            "completed": r.get("completed", []), "reason": r.get("reason"), "resumeAt": r.get("resumeAt"),
            "updatedAt": r.get("updatedAt"), "createdAt": r.get("createdAt")}


class ListRuns:
    def __init__(self, root: Path):
        self.root = Path(root)

    def execute(self) -> list[dict]:
        out = [summary(RunRecord.load(d)) for d in list_runs(self.root)]
        return sorted(out, key=lambda r: r["updatedAt"] or "", reverse=True)


class ShowRun:
    def __init__(self, root: Path):
        self.root = Path(root)

    def execute(self, ticket: str, run_id: str) -> dict:
        rec = find_run(self.root, ticket, run_id)
        attempts = {n: rec.attempts(n) for n in [nd["id"] for nd in rec.flow()["nodes"]] if rec.attempts(n)}
        return {**summary(rec), "events": rec.events()[-200:], "attempts": attempts,
                "nodes": [{"id": n["id"], "kind": n["kind"]} for n in rec.flow()["nodes"]]}


def _gate_times(rec: RunRecord) -> tuple[str | None, str | None]:
    """When the plan was approved, and since when the oldest open gate waits."""
    approved, waiting = None, None
    gates = rec.dir / "gates"
    for p in sorted(gates.glob("*.json")) if gates.exists() else []:
        try:
            g = json.loads(p.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if g.get("status") == "answered" and g.get("node", "").startswith("plan") and (g.get("answer") or {}).get("decision") == "approve":
            approved = g.get("answeredAt")
        if g.get("status") == "open" and (waiting is None or g.get("createdAt", "") < waiting):
            waiting = g.get("createdAt")
    return approved, waiting
