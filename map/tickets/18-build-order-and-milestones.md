---
title: What is the build order and milestone plan for the factory implementation?
type: grilling
status: closed
assignee: claude-session
blocked_by: []
---
## Question

Design is largely decided (provisionally). Turn it into an executable build plan for `../factory/`: break slice S1 (engine, CLI, hand-written flow, containerised agents, Run record, evidence bundle, GitHub adapter, minimal inbox) into ordered build tasks with their own tests (TDD, kill-and-resume tests, replay tests); where the five sandbox spikes and the `claude -p` limit-behaviour spikes fit; repository layout and language/tooling of `factory/` (Python engine, TypeScript UI); the export-bundle and start scripts; and how the factory builds itself (could its own Flow drive some of this?). Also reconcile the cross-ticket additions listed in the map's fog.

## Resolution

Q2 and Q3 answered by the user (Q2: commit locally for now, this is a spike project; Q3: the agent's choice); Q1, Q4, Q5, Q6 on the recommended answers.

- **Spike project**: the goal is to try the factory and see what it can do; keep scope thin and learn fast.
- **Stack**: Python 3.12 + FastAPI + SQLite + pytest with `uv`; React + TypeScript + Vite UI (React Flow later, Vitest), built in a container and shipped as static files so colleagues need no Node; one `factory` command (`start`, `export-bundle`, `run <ticket>`) behind a thin bootstrapper that installs `uv` at user level. Facts on the dev machine: Python 3.12, Docker 29, git, Claude Code present; `uv`, Node, Maven missing; `gh` 2.45 is too old for `--attach` (needs 2.99+); Java 21 (demo repo needs 25, supplied by containers).
- **Repo**: this folder is a local git repo (map, glossary, `factory/`); no GitHub repo until the user creates one.
- **Spikes**: a short spike 0 gates the engine (`claude -p` limit behaviour, `--resume` after a kill, typed `needs_input`, model gateway); the sandbox spikes (filtered socket proxy, proxy-only network, Playwright in a container, `sbx` under WSL) run in parallel and feed the container adapter.
- **Milestones** (tickets 19-27): spike 0, M1 schema/Run record, M2 engine core with a fake agent, M3 container agent adapter, M4 workspace + GitHub adapter + evidence bundle, M5 web inbox, M6 demo flow + catalogue nodes, M7 run on demo issue 1.
- **Self-hosting**: build S1 by hand in Claude Code sessions, one milestone per session; the factory builds itself from S2.
- **Testing**: pytest unit and node-contract tests, kill-and-resume tests at every checkpoint, a fake `claude` executable for deterministic tests, a few cost-capped real-model tests and one real end-to-end run on a toy repo.
