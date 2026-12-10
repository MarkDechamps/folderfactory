# Engine and UI: build or adopt?

Ticket: `tickets/01-engine-build-vs-adopt.md`. Vocabulary per `../../GLOSSARY.md`. Researched 2026-12-10 from official docs only; every claim carries its source URL. "Not stated" means the fetched official page did not say, not that the feature is absent. Items under "Unverified" need a spike before anyone relies on them.

## Requirements being tested

1. Execute a Flow stored as JSON with agent, script, gate, branch and loop Nodes.
2. A Gate can pause a Run for hours (AFK) and resume on user input.
3. A Run is resumable after a crash or restart (Memory file written first).
4. One git worktree plus ephemeral environment per Run; agents are Claude Code headless in containers on WSL.
5. Single user, local WSL, not multi-tenant. Plain-file state with SQLite index is the tentative storage choice.

## Engine comparison

| Option | Pause for hours / resume | Crash resume | JSON-defined flows | Operational weight (single user, WSL) | Fit |
|---|---|---|---|---|---|
| Temporal | Strong: Signals + `workflow.wait_condition`, durable timers | Strong: replays Event History | No: workflows are code (Python SDK exists); JSON flow needs a generic interpreter workflow | Server + PostgreSQL for production; single-binary dev server not for production | Capable, heaviest |
| Prefect | `pause_flow_run` / `suspend_flow_run` with typed input, resume via UI or `resume_flow_run` | Retries; interrupted runs can become "zombie" runs | No: flows are Python functions | Server/UI to host; Cloud-only features exist (versioning) | Good HITL, awkward for JSON |
| LangGraph | `interrupt()` waits indefinitely; resume with `Command(resume=...)` and same `thread_id` | Durable checkpointer (SQLite for dev, Postgres for prod) | Graph built in code, not JSON-native | Library only, no server | Closest semantic match, still code-defined |
| n8n | Wait node: webhook/form/time resume; execution data saved to DB for waits over 65 s | DB-persisted for long waits | Yes: workflows are JSON, but n8n's own schema | Full app; Sustainable Use License | Wrong abstraction (own editor, own schema) |
| Argo Workflows | `suspend` template, manual `argo resume` or timed duration | Kubernetes CRD state | YAML CRD, loops/conditionals/DAG | Requires a Kubernetes cluster | Overkill for WSL |
| Small custom Python engine | Whatever we build; a Gate is just a persisted state plus an inbox item | Whatever we build (file state + SQLite) | Native: interprets our own JSON | Zero infrastructure | Best fit, we own the correctness |

### Evidence per option

**Temporal**
- Durable execution works by re-running workflow code and replaying recorded Event History, so workflow code must be deterministic; non-deterministic work (API calls, LLM calls, file I/O) goes in Activities. https://docs.temporal.io/workflows
- Python is a supported SDK language. https://docs.temporal.io/workflows
- Signals are async messages that change workflow state; `workflow.wait_condition(lambda: self.approved)` pauses until a condition is true, with optional timeout. Signals can only reach workflows that haven't closed. https://docs.temporal.io/develop/python/message-passing
- Activities need at least a start-to-close timeout; long Activities should finish in minutes or heartbeat; code may execute more than once so idempotency matters. This is a poor match for a multi-hour agent Node, which would need heartbeats or be modelled as many short Activities. https://docs.temporal.io/activity-definition
- Self-hosting: Temporal Server plus a database (PostgreSQL named); the dev server is "a single binary with no external dependencies" but is for development and testing, not production. https://docs.temporal.io/self-hosted-guide

**Prefect**
- `pause_flow_run` blocks until a user resumes in the UI and submits the input form; `suspend_flow_run` "exits the flow and tears down infrastructure," recommended for long waits; programmatic resume via `resume_flow_run(flow_run_id, run_input=...)`. https://www.prefect.io/docs/v3/advanced/interactive
- Flows can be interrupted (cancellation, infrastructure failure, networking); a run that never reaches a terminal state is a "zombie." Deployment version history and rollback are Prefect Cloud only. https://www.prefect.io/docs/v3/concepts/flows
- Flow definition is Python code; a JSON flow would need our own interpreter flow on top.

**LangGraph**
- `interrupt()` pauses the graph, state is saved via the persistence layer, and it "waits indefinitely until you resume"; resume by re-invoking with the same `thread_id` and `Command(resume=...)`. On resume the node restarts from its beginning, so code before `interrupt()` re-runs (side effects must be idempotent or placed after it). https://docs.langchain.com/oss/python/langgraph/interrupts
- Checkpointer backends: in-memory (lost on restart), SQLite (suggested for development), Postgres (recommended for production). Checkpoints accumulate and need pruning. https://docs.langchain.com/oss/python/langgraph/persistence
- Resume-after-process-restart is implied by a durable checkpointer but not explicitly stated on the interrupts page (see Unverified).

**n8n**
- Wait node resumes on time interval, specific time, webhook call (unique `$execution.resumeUrl`) or form submission; waits under 65 s stay in memory, longer ones are offloaded to the database. https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.wait/
- License is the Sustainable Use License: internal business or personal use is allowed; distribution only if free and non-commercial. Fine for the user's own use, but it blocks any later product path. https://raw.githubusercontent.com/n8n-io/n8n/master/LICENSE.md
- It brings its own editor and workflow schema, which duplicates the composer we plan to build and cannot represent our Gate/Review/Retro Node contracts natively.

**Argo Workflows**
- Implemented as a Kubernetes CRD, runs on any Kubernetes cluster; steps are containers; supports DAGs, steps, loops, conditionals, suspend/resume, artifacts. https://argo-workflows.readthedocs.io/en/latest/
- Suspend: a template with `suspend: {}` waits for manual `argo resume`; `duration` (for example `"6h"`) auto-resumes. https://argo-workflows.readthedocs.io/en/latest/walk-through/suspending/
- Needs a Kubernetes cluster; disproportionate for a single-developer WSL setup.

### What none of them give us

- Per-Run git worktree and ephemeral environment lifecycle: no official doc fetched describes this for any option; we write it regardless of engine.
- The domain semantics (Memory file before pause, usage-window waiting, batched inbox Gates, Review with a different model, Retro guardrails). These are the Factory; any adopted engine only supplies the durability and pause primitives underneath.
- JSON Flow interpretation: Temporal, Prefect and LangGraph all define flows in code, so adopting any of them still requires writing a JSON interpreter, which removes much of the "adopt" saving.

## Recommendation (engine)

**Build a small custom Python engine; do not adopt a workflow platform now.**

Rationale:
1. The hard parts are domain-specific (worktrees, Memory file, usage governance, Gates inbox); platforms solve durability, which here is a small problem: a Run is a sequential-ish graph walk whose state is a file plus a SQLite row.
2. Every candidate that can pause for hours (Temporal, Prefect, LangGraph) still needs our JSON interpreter on top, and the heavy ones add servers (Temporal + Postgres, Prefect server, Kubernetes for Argo) that cost more than the engine they replace.
3. A Gate maps cleanly to a hand-rolled design: write Memory file, persist `status=waiting_gate` with the node id in SQLite, exit the process, resume on inbox answer by re-entering the engine at that node. This is the same pattern as Prefect `suspend` and LangGraph `interrupt`, without the dependency.
4. Plain-file state matches the existing tentative decision and keeps Runs inspectable and git-versionable.

Borrow these design rules from the platforms (all documented above):
- Resume restarts the Node from the top (LangGraph): make every Node idempotent, and write side-effects after the gate decision.
- Suspend means exit the process and free resources (Prefect, n8n >65 s): a waiting Run holds no process or container.
- Detect and reap interrupted Runs (Prefect "zombie" runs): record a heartbeat or PID with each running Node.
- Checkpoint growth needs pruning (LangGraph).
- Treat agent Nodes as single long steps with their own timeout/heartbeat; do not replay them (Temporal's determinism and Activity-timeout model shows why replaying LLM work is wrong).

### Trade-offs accepted

- We own correctness of crash recovery, retries, and concurrent Runs. Mitigation: replay-style tests that kill the engine mid-Node and resume (matches the project's TDD rule).
- No off-the-shelf run-history UI. Mitigation: the composer plus inbox UI is already in scope; Runs are files.
- If Runs later need multi-machine scale, fan-out, or hard exactly-once guarantees, migrate the interpreter onto Temporal; keep Node execution behind a narrow interface (`run_node(node, run_ctx) -> result`) so that swap stays possible. Temporal is the strongest fallback because Signals plus `wait_condition` match Gates directly.
- LangGraph as a library is the only adopt option cheap enough to consider (no server, SQLite checkpointer), but it would lock the Run state schema to its checkpoint format and forces code-defined graphs; not recommended unless the custom engine's loop/branch handling proves painful in the first slice.

## Diagram library comparison (composer)

| Library | License | Notes | Fit |
|---|---|---|---|
| React Flow (`@xyflow/react`) | MIT; Pro is optional paid support/examples ($169 or $289 per month) | Node-based UI library for React since 2019; custom nodes and handles; layouting examples (Dagre, ELK.js); `ReactFlowJsonObject` is `{nodes, edges, viewport}`, a JSON-compatible representation | Best: matches the React + TypeScript tentative stack |
| Rete.js v2 | MIT | Renders with React, Vue, Angular, Svelte or Lit; ships dataflow and control-flow engines | Engine overlaps with ours; extra concepts to learn |
| AntV X6 | MIT | SVG/HTML graph editing engine for DAGs and flowcharts; React/Vue/Angular node rendering; 10+ editing extensions | Credible alternative; less React-native |
| JointJS | Core MPL 2.0; JointJS+ commercial per developer | Free tier is core only; richer UI features are paid | Weaker, commercial gating |

Sources: https://reactflow.dev/learn, https://reactflow.dev/pro, https://reactflow.dev/api-reference/types/react-flow-json-object, https://reactflow.dev/learn/advanced-use/state-management, https://retejs.org/docs, https://github.com/antvis/X6, https://www.jointjs.com/

### Recommendation (UI)

**Use React Flow (MIT).** Keep the Flow JSON schema (ticket 06) as the source of truth and treat React Flow's `{nodes, edges, viewport}` object as a view-model: map to and from `.factory/flow.json` rather than storing React Flow's object directly, so the engine never depends on UI fields (positions, viewport). Custom node components for agent, script, gate, branch/loop and catalogue Nodes. Pro is not needed. Attribution: the Pro page links a "Remove Attribution" option; details not retrieved, irrelevant for personal use. Use Dagre or ELK.js for auto-layout of AI-edited flows.

## Unverified (spike before relying)

- LangGraph resume after a full process restart with SQLite checkpointer: implied, not explicitly stated on the interrupts page.
- Prefect `suspend_flow_run` timeout semantics and default: not explained in the fetched guide.
- Temporal: whether a multi-hour agent Node is best as a heartbeating Activity or split; docs give only the general guidance.
- React Flow `toObject()` exact behaviour and the attribution requirement: the fetched pages gave the JSON shape but not these details.
- Whether `docs.temporal.io` home-server footprint (RAM, ports) is acceptable on WSL: not stated; not needed if the custom engine is chosen.
- Docker/worktree interplay: no engine's docs cover per-Run worktrees; belongs to ticket 11 (sandbox) and 07 (run state).

## Suggested follow-ups for the map

- Ticket 06 (flow schema): keep the engine interface narrow and the schema UI-independent, per the swap-out note above.
- Ticket 07 (run state): specify the waiting-Gate state transition and crash-recovery tests as the engine's acceptance criteria.
