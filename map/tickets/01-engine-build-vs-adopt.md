---
title: Engine and UI: build or adopt?
type: research
status: closed
assignee:
blocked_by: []
---
## Question

Compare Temporal, Prefect, LangGraph, n8n, Argo and a small custom Python engine for executing JSON flows with agent/script/gate/branch/loop nodes, pause-for-hours AFK gates, resumability, and per-Run worktrees. Also compare React Flow vs other diagram libraries for the composer. Output a recommendation with trade-offs. Findings: research/engine-build-vs-adopt.md

## Resolution

Recommendation (research, not yet confirmed by the user): small custom Python engine over `.factory/flow.json`; Gate = write Memory file, persist `waiting_gate` in SQLite, exit, resume on inbox answer; React Flow (MIT) for the composer, mapped to/from flow.json; keep the node-execution interface narrow so Temporal could replace the engine later. Unverified claims (LangGraph restart resume, Prefect suspend timeouts, per-Run worktrees) need a spike before reliance. Full findings: ../research/engine-build-vs-adopt.md
