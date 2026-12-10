---
title: M1: Flow schema, validation, bundle manifest, Run record
type: task
status: open
assignee:
blocked_by: []
---
## Question

Build in `../factory/` with TDD: JSON Schema for flow.json (nodes, typed ports, implementations list, edges, declarative conditions, schemaVersion/revision), validation with clear errors, bundle manifest, Run record reader/writer (run.json, events.jsonl, per-attempt dirs, Memory files). Done when: valid and invalid flows are tested; a Run record round-trips; kill-at-every-write tests leave a readable record; a hand-written demo flow validates.
