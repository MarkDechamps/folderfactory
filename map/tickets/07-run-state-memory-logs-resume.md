---
title: How are Run state, Memory files, logs and resume structured?
type: grilling
status: closed
assignee: claude-session
blocked_by: [06]
---
## Question

Plain-file source of truth, SQLite index, checkpoint-per-node, what a Memory file contains, log format, how a Run resumes after pause or limit.

## Resolution

PROVISIONAL: resolved on recommended answers while the user was AFK; user review pending.

**1. Source of truth and index.** Plain files are the only truth; SQLite (`index.db` in the project home, git-ignored) is a rebuildable index. The engine can delete and rebuild it by scanning Run directories (`factory reindex`). Writes always go file first (atomic: write temp, fsync, rename), then index. The UI reads the index and subscribes to an append-only event stream (see below). Run records are in the project home, but bulky data (logs, traces, artifacts) are git-ignored; small files (`run.json`, Memory files, `decisions`) are versioned so retros and humans can diff them.

**2. Run directory layout** `runs/<ticket>/<run-id>/` (a ticket can have several Runs: retry, rerun after Flow change):
- `run.json`: run id, ticket ref, flow `revision` + a frozen copy of the Flow used (`flow.snapshot.json`), workspace path, status, current frontier, created/updated times, pause reason, owner pid/lease. Rewritten atomically on each transition.
- `events.jsonl`: append-only, one JSON event per line with monotonically increasing `seq` (run lifecycle, node attempt start/end, gate opened/answered, pause/resume, limit events, retries, cost). It is the audit trail and the live stream for ticket 13; SQLite is derived from it.
- `memory.md`: the Run-level **Memory file** (see 4).
- `nodes/<node-id>/<attempt-n>/`: `attempt.json` (status, implementation used: script or agent, model, session_id, inputs digest, outputs, cost/tokens, exit info, timings), `inputs/` and `outputs/` (port values; large data as files, per ticket 06), `log.jsonl` (raw stream-json from `claude -p` or script stdout/stderr lines), `memory.md` (Node-level Memory file, agent nodes only).
- `artifacts/` (test reports, traces, screenshots, evidence bundle per ticket 03) and `gates/<gate-id>.json` (question, options, answer, who/when).

**3. Checkpoint granularity = per Node attempt.** A Node is the unit of resume. When a Node attempt ends, the engine (a) writes outputs and `attempt.json`, (b) appends the event, (c) updates `run.json` frontier, in that order; the Node counts as complete only when `attempt.json` says `succeeded` and outputs validate against the port schemas. Node attempts must be idempotent or declare side effects: git commits/pushes and tracker writes are recorded in the attempt (commit sha, comment id) so a re-run detects "already done" instead of repeating. Within an agent Node, there is no engine checkpoint; resumption is via the agent's own session (below) plus the Node Memory file.

**4. Memory file contents (markdown with YAML frontmatter, engine-validated).** Two levels, both written by the engine from structured data and by the agent through a required final/`pause` step:
- Run `memory.md` (engine-maintained, regenerated at every checkpoint): goal and Acceptance criteria with status, Flow position and completed Nodes with one-line results, key decisions (+ reasons), open questions/Gates, branches/PRs/commit shas, where artifacts are, known failures and attempts used, next step. Capped (~2k tokens); older detail stays in node files and is linked, not inlined.
- Node `memory.md` (agent-written): what was done, what is half-done (files touched, uncommitted work), decisions, what to do next, pitfalls. The agent is instructed to update it incrementally; before any engine-initiated pause (limit, Gate, shutdown) the engine runs a short "write your Memory file" turn first (`--resume <session_id>`, small budget). If that turn is impossible (hard kill, hard limit), the engine writes a fallback Memory file from the event log and `git status/diff` so a Memory file always exists. Memory files are inputs to resumed and downstream agent Nodes (the Run `memory.md` is injected via `--append-system-prompt-file`), never the only state: facts the engine needs live in `run.json`/`attempt.json`.

**5. Logs.** Three layers: (1) `events.jsonl` structured, small, always kept (the timeline and retro input); (2) per-attempt `log.jsonl` raw agent/script output, kept with size caps and gzip after the Run closes, retention configurable (default 30 days after merge, always kept if the Run failed or a Retro marked it); (3) engine log (`engine.log`) for the process itself. Secrets are redacted on write (known secret values and patterns) before anything lands on disk or in an evidence bundle. Cost and token figures come from the stream-json result/`rate_limit_event` and are stored per attempt so ticket 10 and retros can aggregate them.

**6. Run states** (lifecycle, for ticket 13): `queued`, `running`, `waiting_gate`, `waiting_input` (async question to the user, e.g. grilling), `paused_limit` (with `resume_at` when known), `paused_manual`, `retrying`, `failed` (needs a human or retro), `succeeded`-pending-merge (`following_up`, ticket 14), `proven` (post-merge proof green), `reverted`, `cancelled`. Node-attempt states: `pending`, `running`, `succeeded`, `failed`, `skipped`. A Run in `waiting_*`/`paused_*` holds no process, no container and no lease; only files and an index row.

**7. Resume mechanics.** The engine is a stateless scheduler over files. Resume always does the same thing, whatever caused the stop (Gate answered, limit reset, crash, machine reboot, deliberate stop):
1. Load `run.json` and `flow.snapshot.json`; verify the lease (below).
2. Compute the frontier: Nodes whose inputs are available and that are not `succeeded`.
3. For a Node whose last attempt is `running` with a dead owner (crash), mark that attempt `interrupted` and create a new attempt. For an agent Node, resume its `session_id` (`claude -p --resume`) with the Node Memory file and a "continue from where you stopped; verify the working tree first" prompt; if the session is not resumable (expired, different model/account, Flow changed the node), start a fresh session seeded with the Node and Run Memory files. A fresh session is the safe default whenever in doubt.
4. Workspace is re-verified (branch, clean/dirty state matches the last recorded sha); mismatch raises a Gate rather than guessing.
- **Gates (persist-and-exit):** reaching a Gate writes `gates/<id>.json` + Run Memory, sets `waiting_gate`, and the process for that Run exits. The inbox answer (ticket 08) is written to the gate file by the web server; a watcher/trigger sets the Run `queued`, the scheduler resumes it. Gate answers are also events.
- **Usage-limit pauses:** on a `rate_limit_event`/limit error the engine stops launching new attempts for the affected account window, lets the in-flight Node finish its Memory-file turn if possible, writes Memory files, sets `paused_limit` with `resume_at` (reset time from the event or a conservative backoff), and exits the Run process. The scheduler (ticket 10) wakes the Run at/after the reset and resumes as above. `quality: critical` Nodes always wait for the reset; downshift only applies to `trivial` Nodes at scheduling time (a policy for ticket 10, not a state-model concern). A limit hit mid-attempt does not count against a Node's retry budget.
- **Crashes and reboot:** on engine start, a recovery pass scans for Runs with `running` status and a stale lease, marks them `interrupted`, and re-queues them. Leases are a `run.lock` file with pid + heartbeat timestamp (renewed every ~15 s, stale after ~60 s), also checked against SQLite; prevents double execution when two engine processes exist. Cross-machine safety is out of scope (one factory per machine/Project home).
- **Retries vs resume:** a retry (Node failed, loop node, Retro-added script fell back) is a new numbered attempt directory; nothing is overwritten. Attempt limits come from the Flow (ticket 06 loop attempt limit) and count only genuine failures.

**8. Flow changes during a Run.** A Run executes its frozen `flow.snapshot.json`; later edits to `flow.json` do not affect Runs in flight. The user can choose "restart from Node X on the new Flow" in the UI, which creates a new Run that copies outputs of unchanged upstream Nodes (same node id, same implementation digest, same input digest) and reuses the Workspace if still valid.

**9. Retros replay recorded Runs.** Because Node inputs, outputs, `attempt.json` and `log.jsonl` are kept per attempt, a Retro can re-execute a single Node from its recorded inputs (`factory replay <run> <node> [--impl script]`) in a throwaway context without touching the tracker or the real Workspace. This is the replay-test input for ticket 09: an Automation retro's candidate script must reproduce the recorded outputs (or contract-valid equivalents) on N recorded attempts. Side-effect Nodes (push, comment, merge) are replayed only in dry-run mode via their adapters' `preflight`. Records that cannot be replayed (inputs referencing deleted files) are flagged; retention rules keep inputs of Nodes that have scripts under test.

**10. Concurrency and consistency notes.** SQLite in WAL mode, single engine writer process; the web server reads. The index stores: runs, node attempts, gates, events (by seq), cost aggregates, file digests. Divergence between files and index is resolved in favour of files (reindex). Every file has a `schemaVersion`; the engine migrates old Run records lazily when read.

**Defers:** exact event type catalogue and UI transport (SSE/WebSocket) to ticket 13; gate file format and notification to 08; limit thresholds, wake-up policy and priority to 10; retro triggers and regression metrics to 09; PR follow-up lifecycle after `succeeded` to 14; claiming/dedup of tickets to 15; retention disk limits to 17.
