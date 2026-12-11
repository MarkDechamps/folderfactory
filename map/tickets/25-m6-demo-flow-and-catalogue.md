---
title: M6: Demo flow and catalogue nodes
type: task
status: open
assignee: claude-session
blocked_by: [22,23,24]
---
## Question

Hand-write the demo flow.json and the catalogue nodes it needs: setup, triage, grill, plan Gate, red-check, implement, verify, Reviews (different model, security review), open-pr, follow-up, merge Gate, proof in a runner container (Playwright against the packaged jar), retro stubs. Done when the flow runs end to end on a toy repo with fake and then real agents.

## Progress (partly done; real-agent half waits on a model credential)

193 tests pass in `factory/` (`.venv/bin/python -m pytest`).

Done:
- **Catalogue** (`factory/src/factory/catalogue/*.json`, `catalogue/__init__.py`): 15 reusable nodes (setup, grill, plan, approval, test-first, red-check, implement, verify, guard, review, open-pr, follow-up, merge, retro, loop) expanded inline with `origin: catalogue/<name>`; overrides deep-merge (dicts merge, lists replace); `instantiate_bundle` also fills manifest parameters and `check_bundle` validates the expanded flow. Flow schema gained a `builtin` implementation type; input ports may be `x-optional` (used to pass the failure `reason` on a retry).
- **Built-in nodes** (`builtins.py`, trusted engine-side, the only holders of git push and tracker rights): `setup-workspace`, `red-check` (every AC-tagged test must fail by assertion on the baseline, not error; records `artifacts/red.json`), `run-tests` (verdict and trace matrix from JUnit, writes the evidence bundle), `test-guard` (acceptance tests may not change after the red check), `open-pr` (sanitized push, idempotent PR, evidence comment with the PR link), `follow-up` (polls checks, `ready | needs-human`, timeout), `merge` (pinned to the approved head sha), `retro-enqueue` (stub: records the four retro kinds). `ContainerRunner` runs the test command in a network-less, non-root, read-only container; `UnsafeLocalRunner` exists for tests only.
- **Demo flow** (`factory/examples/demo-bundle/`, 21 nodes): setup, grill (with needs_input), plan, plan Gate, test-first, red-check, implement, verify, guard, review (different model, parameter), open-pr, follow-up, merge Gate, merge, retro; loops with attempt limits for plan revision, red-check, fix and PR follow-up; escalation Gate when a loop is exhausted.
- **End to end on a toy repo with scripted fake agents** (`tests/test_demo_flow_e2e.py`, real engine, real git, real pytest/JUnit, fake agents and fake GitHub): ticket to merged PR through a failing first implementation, the fix loop (the failure reason reaches the agent), the guard, one evidence comment showing all criteria proven, the merge Gate and the retro queue; a stuck Run escalates and stops when the human aborts, publishing nothing; a failing Review loops back to implement.
- A flake found and fixed on the way: same-size edits within one second ran a stale `.pyc` (an agent editing quickly would hit this); runners now set `PYTHONDONTWRITEBYTECODE`.

Not done: the same flow with real agents (needs the model credential decision, see ticket 22), a runner image for the Spring Boot repo (Maven + Java 25) and the Playwright proof against the packaged jar, post-merge deploy and smoke, security Review node, real retro workers.
