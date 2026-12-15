"""Inputs the engine computes from the Run record instead of taking them from the blackboard (see ``Engine(computed=...)``).

- ``personNote``: what a person wrote with their last decision at a gate, until the next work step has read it. Without this a note typed
  with "retry" or "accept" reached nobody, because only some steps declare a ``note`` input.
- ``caseFile``: the Run's history in short, for the senior check (the ``judge`` step): every step, how it ended, and what it said.

``decisions`` lists what that senior check decided, for the pull request and the merge gate.
"""

from __future__ import annotations

import json
from typing import Callable

from .runrecord import RunRecord

FIELDS = ("decision", "verdict", "stalled", "redSha", "checkedSha", "reason", "summary", "dispute", "judgment", "note", "proofKinds", "waivers", "state")
LONG = 1200  # characters kept of one text field
MAX_STEPS = 80


def _attempts(rec: RunRecord, flow: dict) -> list[dict]:
    """Every finished attempt of every node, oldest first."""
    atts = [a for n in flow["nodes"] for a in rec.attempts(n["id"]) if a.get("finishedAt")]
    return sorted(atts, key=lambda a: a["finishedAt"])


def person_note(rec: RunRecord, flow: dict) -> str | None:
    """The note of the latest gate answer (a later answer without a note replaces it), as long as no step that reads ``personNote`` has
    run since."""
    nodes = {n["id"]: n for n in flow["nodes"]}
    pending = None
    for a in _attempts(rec, flow):
        node = nodes[a["node"]]
        if a["status"] != "succeeded":
            continue
        if node.get("kind") == "gate":
            out = rec.read_outputs(a["node"], a["number"]) or {}
            note = str(out.get("note") or "").strip()
            fresh = note and note != str(out.get("reason") or "").strip()  # "changes" already sends the text as the step's `reason`
            title = node.get("title") or node["id"]
            pending = f"A person answered '{out.get('decision', '-')}' at '{title}' and wrote this for you: {note}" if fresh else None
        elif "personNote" in node.get("inputs", {}):
            pending = None
    return pending


def _short(value: object) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= LONG else text[:LONG] + " […]"


def case_file(rec: RunRecord, flow: dict) -> str:
    """Plain text, oldest step first. Retry loops are left out: their rounds show in the steps they repeat."""
    nodes = {n["id"]: n for n in flow["nodes"]}
    lines = [f"Ticket {rec.run.get('ticket')}, Run {rec.run.get('runId')}."]
    steps = [a for a in _attempts(rec, flow) if nodes[a["node"]].get("kind") != "loop"]
    if len(steps) > MAX_STEPS:
        lines.append(f"({len(steps) - MAX_STEPS} older steps left out.)")
    for a in steps[-MAX_STEPS:]:
        head = f"- {a['finishedAt']} {a['node']} #{a['number']}: {a['status']}"
        if a["status"] != "succeeded":
            lines.append(head + (f" ({_short(a['error'])})" if a.get("error") else ""))
            continue
        out = rec.read_outputs(a["node"], a["number"]) or {}
        lines.append(head)
        lines += [f"    {k}: {_short(out[k])}" for k in FIELDS if out.get(k) not in (None, "", [], {})]
    return "\n".join(lines)


def decisions(rec: RunRecord, flow: dict) -> list[str]:
    """What the senior check decided by itself (not the questions it passed to a person), oldest first, in its own plain words. When the
    same check decides again right after itself (the same problem came back, for example a flaky test), only its latest words are kept:
    a reviewer reads one decision, not the same one twice."""
    out: list[tuple[str, str]] = []
    for a in _attempts(rec, flow):
        res = (rec.read_outputs(a["node"], a["number"]) or {}) if a["status"] == "succeeded" else {}
        if res.get("judgment") and res.get("decision") != "ask":
            entry = (a["node"], str(res["judgment"]).strip())
            if out and out[-1][0] == a["node"]:
                out[-1] = entry
            else:
                out.append(entry)
    return [text for _, text in out]


PROVIDERS: dict[str, Callable[[RunRecord, dict], object]] = {"personNote": person_note, "caseFile": case_file}
