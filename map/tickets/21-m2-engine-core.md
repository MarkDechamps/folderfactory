---
title: M2: Engine core with a fake agent
type: task
status: open
assignee:
blocked_by: [19,20]
---
## Question

Build the Python engine: executes the flow graph with script nodes, branches and loops (attempt limits), checkpoints per Node attempt, resumes after kill, persists Gates as waiting state, runs an ordered list of implementations with fallback, uses a fake agent adapter. Done when: kill-and-resume tests pass at every checkpoint; a loop terminates at its limit; a script implementation falls back to the agent on contract mismatch.
