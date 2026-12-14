"""What is this ticket doing right now, in words a person reads on the board: "Adding tests", "Fixing the PR review remarks",
"Fixing the build: a test failed on the pull request", "Fixing a merge conflict with main"...

The words come from the step that works now. When an earlier step sent the work back (a failed check, a review remark, a merge conflict,
failing tests), the reason it was sent back says more than the step's name, so that is shown instead."""

from __future__ import annotations

from ..runrecord import RunRecord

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
}

WAITING = {
    "waiting_input": "Waiting for you: an agent asked a question (see the Inbox)",
    "paused_limit": "Paused: the AI usage limit was reached; it carries on by itself",
}


def _key(node: dict) -> str:
    impl = (node.get("implementations") or [{}])[0]
    return impl.get("name") if impl.get("type") == "builtin" and impl.get("name") else node["id"]


def activity(node: dict) -> str:
    """What a step does, when nothing sent work back to it."""
    if node.get("kind") == "gate":
        question = (node.get("settings") or {}).get("question") or "a decision"
        return f"Waiting for you: {question}"
    return ACTIVITY.get(_key(node)) or node.get("title") or node["id"]


def _build(failed: list) -> str:
    if any("test" in str(n).lower() for n in failed):
        return "Fixing the build: a test failed on the pull request"
    return "Fixing the build: " + (", ".join(map(str, failed)) + " failed on the pull request" if failed else "a check failed on the pull request")


def sent_back(node: dict, out: dict, base: str) -> str | None:
    """Why this result sends work back, in a few words; None when it does not."""
    reason = str(out.get("reason") or "")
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
        return "Marking the new tests with their criteria" if "has no test marked" in reason else "Fixing the new tests: they must fail before the change"
    if key == "test-review":
        return "Fixing the new tests after their review"
    if key == "review":
        return "Fixing the remarks of the code review"
    return f"Fixing what '{node.get('title') or node['id']}' found"


def doing(rec: RunRecord, flow: dict, now: str | None, base: str = "main") -> str | None:
    """One line for the board. ``now`` is the step that works or is next; None when the Run is finished."""
    status = rec.run.get("status")
    if status in ("succeeded", "aborted", "failed", "cancelled") or not now:
        return None
    if status in WAITING:
        return WAITING[status]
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
        return f"Stuck after several tries at: {why[0].lower() + why[1:]}. Your decision is needed (see the Inbox)" if why else activity(node)
    if status == "waiting_gate":  # a work step that reported itself blocked, and the same reason came back: a person decides
        return f"Waiting for you: '{node.get('title') or now}' is blocked (see the Inbox)"
    if why:
        return why
    if _key(node) == "scout" and ((rec.run.get("inputs") or {}).get("ticket") or {}).get("idea"):
        return "Writing the ticket from your description (it may ask you questions)"
    return "Preparing another try" if now in loops else activity(node)
