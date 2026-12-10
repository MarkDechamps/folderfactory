---
title: M3: Container agent adapter and model gateway
type: task
status: open
assignee:
blocked_by: [21,27]
---
## Question

Run an agent Node as an ephemeral non-root container executing `claude -p` under a sandbox profile (mounts, egress via proxy), with typed turn results, session resume and the model gateway. Done when: a real tiny Node runs in a container and returns a turn result; killing and resuming works; the agent has no git/tracker/Docker credentials; deterministic tests use the fake `claude` executable.
