---
title: M2: Engine core with a fake agent
type: task
status: closed
assignee: claude-session
blocked_by: [19,20]
---
## Question

Build the Python engine: executes the flow graph with script nodes, branches and loops (attempt limits), checkpoints per Node attempt, resumes after kill, persists Gates as waiting state, runs an ordered list of implementations with fallback, uses a fake agent adapter. Done when: kill-and-resume tests pass at every checkpoint; a loop terminates at its limit; a script implementation falls back to the agent on contract mismatch.

## Resolution

Built in `factory/src/factory/engine.py` (+ `fakes.py`); 69 tests pass.

- **Frontier is replayed from disk**: succeeded attempts, ordered by finish time, are walked through the edges, so resume after a crash, a Gate answer or a usage pause is always "recompute and continue". No in-memory state needed.
- **Semantics decided**: a node activates when *any* incoming edge fires (entries start active); implementations are tried in order, one attempt each, and a failure, timeout, non-zero exit, non-JSON output or contract mismatch (declared output port missing or wrong type) falls to the next; none left = Run `failed`. `loop` nodes answer `route: retry` until entered `maxAttempts` times, then `exhausted`. A node whose outgoing edges all fail to match fails the Run (no silent dead ends). Unbound input ports are filled by port name from the latest upstream output, then from the Run inputs. The frozen Flow is validated before execution.
- **Gates** persist `gates/<node>-<n>.json`, set `waiting_gate` and the process exits holding no lease; `answer_gate` validates the answer against the Gate's output ports and re-queues the Run.
- **Lease** `run.lock` with pid + heartbeat thread; stale after ttl or dead pid; `recover()` re-queues Runs that were `running` with a stale lease (interrupts attempts, reconciles the cache).
- **Usage hook** `can_start(node, impl)` is consulted for agent implementations only; a returned timestamp pauses the Run as `paused_limit` with `resumeAt`.
- **Kill tests**: crash at every individual write step of a full Run (loop, branch, agent, fallback, Gate) and inside every node execution (a `BaseException`, as a real kill); after `recover()` and finishing, the sequence of succeeded (node, activation) pairs equals an uninterrupted Run. Node execution is at-least-once: a kill after a script ran but before its attempt was saved re-runs it, so side-effecting nodes must record their effects (M4).
- **Test lesson**: a fake agent that answers in call order diverges after a crash; `FakeAgent(by_activation=True)` answers per activation.
- New Run state `succeeded` (a flow that ends). `needs_input` turns (`waiting_input`), the SQLite index, parameter substitution and parallel branches are not in M2; pending nodes run one at a time.
