from factory.engine import State, skipped_nodes

FLOW = {
    "nodes": [{"id": n} for n in ["build", "verify", "fix-loop", "escalate", "ship", "done"]],
    "edges": [
        {"from": "build", "to": "verify"},
        {"from": "verify", "to": "ship", "when": {"op": "eq", "output": "verdict", "value": "pass"}},
        {"from": "verify", "to": "fix-loop", "when": {"op": "eq", "output": "verdict", "value": "fail"}},
        {"from": "fix-loop", "to": "build", "when": {"route": "retry"}},
        {"from": "fix-loop", "to": "escalate", "when": {"route": "exhausted"}},
        {"from": "ship", "to": "done"},
    ],
}


def test_untaken_branches_are_skipped_with_a_reason_and_ahead_nodes_are_not():
    st = State(pending=["ship"], succeeded={"build": 1, "verify": 1}, outputs={"build": {}, "verify": {"verdict": "pass"}})
    sk = skipped_nodes(FLOW, st)
    assert set(sk) == {"fix-loop", "escalate"}
    assert "verify verdict = fail (it was pass)" in sk["fix-loop"]
    assert sk["fix-loop"].startswith("it only runs when")
    assert "which was skipped" in sk["escalate"]


def test_a_finished_run_skips_every_node_it_never_ran():
    st = State(pending=[], succeeded={n: 1 for n in ["build", "verify", "ship", "done"]},
               outputs={"build": {}, "verify": {"verdict": "pass"}, "ship": {}, "done": {}})
    assert set(skipped_nodes(FLOW, st)) == {"fix-loop", "escalate"}


def test_a_branch_that_was_taken_is_not_skipped():
    st = State(pending=["fix-loop"], succeeded={"build": 1, "verify": 1}, outputs={"build": {}, "verify": {"verdict": "fail"}})
    assert set(skipped_nodes(FLOW, st)) == set()
