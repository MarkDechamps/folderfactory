---
title: Spike 0: headless run, limit behaviour, resume and needs_input
type: task
status: closed
assignee: claude-session
blocked_by: []
---
## Question

Experiment, with timeboxed scripts in `../factory/spikes/`, to settle: what `claude -p` returns and exits with at a subscription/API limit; whether `--resume <session_id>` works after a kill and after a fresh process; the typed `needs_input` turn result via `--json-schema`; the model-gateway idea (a local proxy injecting the key). Write results to `../map/research/spike0.md`. Done when each question has an observed answer and the design tickets (usage governance, conversations/Gates, run state) are checked against it, with any contradictions listed.

## Resolution

Done, with one gap. Observed: JSON and stream output shapes, live `rate_limit_event` utilization for the five-hour and seven-day windows, `--resume` across processes, typed `needs_input` via `--json-schema` (needs 4-6 turns of headroom), a machine-readable budget-exhausted stop, and a working base-URL gateway for API-key mode. Not observed: the real subscription limit-hit shape (deliberately not provoked). No contradictions with the design tickets; the rules to add are in the findings. Full findings: ../research/spike0.md
