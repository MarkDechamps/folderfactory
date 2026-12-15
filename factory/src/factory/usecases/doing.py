"""What is this ticket doing right now, in words a person reads on the board: "Adding tests", "Fixing the PR review remarks",
"Fixing the build: a test failed on the pull request", "Fixing a merge conflict with main"...

The words come from the step that works now. When an earlier step sent the work back (a failed check, a review remark, a merge conflict,
failing tests), the reason it was sent back says more than the step's name, so that is shown instead."""

from __future__ import annotations

import json

from ..runrecord import FINISHED, RunRecord

# by built-in name for script steps, by node id for agent steps
ACTIVITY = {
    "setup-workspace": "Preparing the workspace",
    "grill": "Reading the ticket (it may ask you questions)",
    "plan": "Writing the plan",
    "overlap-check": "Checking whether another ticket changes the same files",
    "test-first": "Adding tests",
    "red-check": "Checking that the new tests fail before the change",
    "test-review": "Reviewing the new tests",
    "implement": "Adding the implementation",
    "run-tests": "Running the tests",
    "test-guard": "Checking that the new tests were not changed",
    "review": "Reviewing the code",
    "open-pr": "Opening or updating the pull request",
    "follow-up": "Waiting for the build on the pull request",
    "merge": "Merging the pull request",
    "retro-enqueue": "Writing down lessons",
    "list-issues": "Reading the existing tickets",
    "scout": "Looking for technical debt",
    "create-issue": "Creating the ticket",
    "judge": "A senior check looks at why the work is stuck",
}

# what the senior check (catalogue node ``judge``) decided, as the reason the next step runs
JUDGED = {"retry": "Trying again with the senior check's instruction", "recheck": "Checking again after the senior check's decision",
          "accept": "Going on: the senior check accepted the tests", "replan": "Rewriting the plan: the senior check found a problem in it",
          "ask": "The senior check asks a person to decide"}

WAITING = {
    "queued": "Queued: waiting for a free place (see Settings: how many tickets may work at once)",
    "waiting_input": "Waiting for you: an agent asked a question (see the Inbox)",
    "paused_limit": "Paused: the AI usage limit was reached; it carries on by itself",
}


def _key(node: dict) -> str:
    impl = (node.get("implementations") or [{}])[0]
    return impl.get("name") if impl.get("type") == "builtin" and impl.get("name") else node["id"]


def _origin(node: dict) -> str:
    return str(node.get("origin") or "").removeprefix("catalogue/")


def _own_words(node: dict) -> bool:
    """A step that is named for what it does even when a failure led to it: the senior check is not 'fixing' anything itself."""
    return _origin(node) == "judge"


def activity(node: dict) -> str:
    """What a step does, when nothing sent work back to it."""
    if node.get("kind") == "gate":
        question = (node.get("settings") or {}).get("question") or "a decision"
        return f"Waiting for you: {question}"
    return ACTIVITY.get(_key(node)) or ACTIVITY.get(_origin(node)) or node.get("title") or node["id"]


def _build(failed: list) -> str:
    if any("test" in str(n).lower() for n in failed):
        return "Fixing the build: a test failed on the pull request"
    return "Fixing the build: " + (", ".join(map(str, failed)) + " failed on the pull request" if failed else "a check failed on the pull request")


def sent_back(node: dict, out: dict, base: str) -> str | None:
    """Why this result sends work back, in a few words; None when it does not."""
    reason = str(out.get("reason") or "")
    if out.get("judgment"):
        return JUDGED.get(str(out.get("decision")))
    if out.get("reviewRemarks"):
        return "Fixing the PR review remarks"
    if out.get("state") == "needs-fix" or out.get("decision") == "changes":
        if out.get("failed") or reason.startswith("The checks on the pull request failed"):
            return _build(out.get("failed") or [])
        if "merge conflicts" in reason:
            return f"Fixing a merge conflict with {base}"
        if out.get("decision") == "changes":
            return "Making the changes you asked for"
        return "Fixing the pull request"
    decision = out.get("decision")
    if decision == "revise":
        return "Rewriting the plan, as you asked"
    if decision == "retry":
        return "Trying again, as you asked"
    if out.get("verdict") != "fail":
        return None
    key = _key(node)
    if key == "run-tests":
        return "Fixing tests that this change broke" if "now fail" in reason else "Fixing failing tests"
    if key == "test-guard":
        return "Undoing changes to the locked tests"
    if key == "red-check":
        return "Linking the new tests to their criteria" if "has no test linked" in reason else "Fixing the new tests: they must fail before the change"
    if key == "test-review":
        return "Fixing the new tests after their review"
    if key == "review":
        return "Fixing the remarks of the code review"
    return f"Fixing what '{node.get('title') or node['id']}' found"


def budget_line(rec: RunRecord) -> str:
    """The board's line for a Run the cost cap paused (see ``costcap``)."""
    try:
        g = json.loads((rec.dir / "gates" / f"{rec.run['gate']}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return "Paused: it reached a cost cap. Your decision is needed (see the Inbox)"
    if g.get("cap") == "day":
        return f"Paused: today's AI cost reached the daily cap of ${float(g.get('capUsd') or 0):.2f}. Your decision is needed (see the Inbox)"
    return (f"Paused: this ticket's AI cost (${float(g.get('runSpentUsd') or 0):.2f}) reached its cap of ${float(g.get('capUsd') or 0):.2f}. "
            "Your decision is needed (see the Inbox)")


def doing(rec: RunRecord, flow: dict, now: str | None, base: str = "main") -> str | None:
    """One line for the board. ``now`` is the step that works or is next; None when the Run is finished."""
    status = rec.run.get("status")
    if status in FINISHED or not now:
        return None
    if status in WAITING:
        return WAITING[status]
    if status == "waiting_gate" and "-budget" in str(rec.run.get("gate") or ""):
        return budget_line(rec)
    nodes = {n["id"]: n for n in flow["nodes"]}
    node = nodes.get(now)
    if node is None:
        return None
    loops = {nid for nid, n in nodes.items() if n.get("kind") == "loop"}
    done = [a for nid in nodes for a in rec.attempts(nid) if a["status"] == "succeeded" and nid not in loops and nid != now]
    last = max(done, key=lambda a: a.get("finishedAt") or "") if done else None
    why = sent_back(nodes[last["node"]], rec.read_outputs(last["node"], last["number"]) or {}, base) if last else None
    if node.get("kind") == "gate":
        # a gate that a failure led to is an escalation: say what got stuck, not the long question (the Inbox shows that)
        if why == JUDGED["ask"]:
            return "Waiting for you: the senior check could not solve it alone (see the Inbox)"
        return f"Stuck after several tries at: {why[0].lower() + why[1:]}. Your decision is needed (see the Inbox)" if why else activity(node)
    if status == "waiting_gate":  # a work step that reported itself blocked, and the same reason came back: a person decides
        return f"Waiting for you: '{node.get('title') or now}' is blocked (see the Inbox)"
    if why and not _own_words(node):
        return why
    if _key(node) == "scout" and ((rec.run.get("inputs") or {}).get("ticket") or {}).get("idea"):
        return "Writing the ticket from your description (it may ask you questions)"
    return "Preparing another try" if now in loops else activity(node)


# -- the ticket's path: every step it took, in plain words ----------------------------------------------------------------------------------

_FAIL = {"run-tests": "some tests failed", "test-guard": "the locked tests were changed", "red-check": "the new tests are not ready yet",
         "test-review": "the review of the tests found problems", "review": "the code review found problems"}
_ENDED = {"failed": "stopped with an error", "interrupted": "interrupted (a restart or a stop)", "running": "running now"}


def _result(node: dict, att: dict, out: dict, base: str) -> str:
    """How one step ended, in a few words."""
    if att["status"] != "succeeded":
        return _ENDED.get(att["status"], att["status"])
    if node.get("kind") == "gate":
        back = sent_back(node, out, base) if out.get("decision") == "changes" else None
        return "sent back: " + back[0].lower() + back[1:] if back and back != "Making the changes you asked for" else f"answer: {out.get('decision', '-')}"
    if out.get("judgment"):
        return str(out["judgment"])
    if out.get("state") == "ready":
        return "the build is green and the pull request can merge"
    if out.get("state") == "needs-human":
        return "the build took too long; a person is asked"
    back = sent_back(node, out, base) if out.get("state") == "needs-fix" else None
    if back:
        return "sent back: " + back[0].lower() + back[1:]
    if out.get("verdict") == "pass":
        return "passed"
    if out.get("verdict") == "fail":
        return _FAIL.get(_key(node), "failed")
    if "prUrl" in out:
        return "pull request ready"
    return "done"


def history(rec: RunRecord, flow: dict, base: str = "main", limit: int = 200) -> list[dict]:
    """Every step the ticket took, oldest first: {at, endedAt, what, result, state}. A step that ran because an earlier one sent the work back
    is named after that reason ("Fixing the PR review remarks"). A person's decision starts when the question was asked, not when it was answered.
    Retry loops are bookkeeping and left out; a question still open is the last line."""
    nodes = {n["id"]: n for n in flow["nodes"]}
    loops = {nid for nid, n in nodes.items() if n.get("kind") == "loop"}
    atts = [a for nid in nodes if nid not in loops for a in rec.attempts(nid)]
    gates = {g["id"]: g for g in rec.gates() if "id" in g}

    def start(a: dict) -> str:
        return (gates.get(a.get("gate") or "") or {}).get("createdAt") or a.get("startedAt") or ""

    atts.sort(key=start)
    out, last_done = [], None
    for a in atts:
        node = nodes[a["node"]]
        outputs = (rec.read_outputs(a["node"], a["number"]) or {}) if a["status"] == "succeeded" else {}
        why = sent_back(nodes[last_done["node"]], rec.read_outputs(last_done["node"], last_done["number"]) or {}, base) if last_done else None
        if node.get("kind") == "gate":
            what = (JUDGED["ask"] if why == JUDGED["ask"] else f"Stuck after several tries at: {why[0].lower() + why[1:]}. A person decides") if why else activity(node)
        else:
            what = activity(node) if _own_words(node) or not why else why
        out.append({"at": start(a), "endedAt": a.get("finishedAt"), "what": what, "result": _result(node, a, outputs, base), "state": a["status"]})
        if a["status"] == "succeeded":
            last_done = a
    for g in sorted(gates.values(), key=lambda g: g.get("createdAt") or ""):
        if g.get("status") == "open" and g.get("node") in nodes:
            what = activity(nodes[g["node"]]) if g.get("kind") != "input" else "Waiting for you: an agent asked a question (see the Inbox)"
            out.append({"at": g.get("createdAt"), "endedAt": None, "what": what, "result": "waiting for you", "state": "waiting"})
    return out[-limit:]
