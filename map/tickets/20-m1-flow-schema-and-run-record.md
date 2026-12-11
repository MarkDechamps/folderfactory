---
title: M1: Flow schema, validation, bundle manifest, Run record
type: task
status: closed
assignee: claude-session
blocked_by: []
---
## Question

Build in `../factory/` with TDD: JSON Schema for flow.json (nodes, typed ports, implementations list, edges, declarative conditions, schemaVersion/revision), validation with clear errors, bundle manifest, Run record reader/writer (run.json, events.jsonl, per-attempt dirs, Memory files). Done when: valid and invalid flows are tested; a Run record round-trips; kill-at-every-write tests leave a readable record; a hand-written demo flow validates.

## Resolution

Built in `../factory/` (Python 3.12, `jsonschema`, pytest; a plain `.venv` because `uv` is not installed here). 44 tests pass (`cd factory && .venv/bin/python -m pytest`).

- **Flow schema** (`schemas/flow.schema.json`, `flow.py`): nodes of kind `agent|script|gate|loop`, JSON-Schema ports, ordered `implementations` (script then agent fallback), edges with `bind` and declarative `when` (output comparison or `route`). Semantic checks add: duplicate ids, unknown nodes/ports, bound port type mismatch, **every cycle must pass through a loop node**, loop needs `maxAttempts`, unreachable nodes. Errors carry a path and a code and print readably. This caught a real mistake in the first draft of the demo flow (an unbounded plan-revise cycle).
- **Bundle manifest** (`schemas/manifest.schema.json`, `bundle.py`): `check_bundle` validates manifest + flow together, requires `${param}` and `secret:<name>` references to be declared, script paths and skills to be listed and present, and the flow schema version to match.
- **Run record** (`runrecord.py`): the layout of ticket 07 (`run.json`, `flow.snapshot.json`, `events.jsonl`, per-attempt dirs with outputs, Memory files). Atomic writes; append-only events tolerate one torn trailing line and repair it on the next append; a half-created Run has no `run.json` and loads as `RunNotFound`.
- **Kill test**: a hook crashes the writer before each of ~hundreds of individual write steps in a full lifecycle; after every crash the record loads, seq numbers are contiguous, JSON files parse, and the record accepts further work.
- **Finding to carry into M2:** a crash between `attempt.json` and the `run.json` update leaves the cached `completed` list stale. `attempt.json` is the truth, so `RunRecord.reconcile()` rebuilds it; the engine's recovery pass must call it (together with `mark_all_interrupted()`).
- Demo flow + manifest: `factory/examples/demo-bundle/` (script files are stubs until M4/M6).
- Not done here: the zip export script, lease/lock file and SQLite index (M2), Flow-change diffing.
