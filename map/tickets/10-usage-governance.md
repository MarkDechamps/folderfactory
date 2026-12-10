---
title: How does the usage script govern limits?
type: grilling
status: closed
assignee: claude-session
blocked_by: [02]
---
## Question

What it measures, thresholds, the scheduler behaviour (pause, downshift only trivial nodes, wait for reset, never reduce quality), priority between Runs.

## Resolution

PROVISIONAL: resolved on recommended answers while the user was AFK; user review pending.

Governing rule: quality is never traded for usage. The only lever is time (wait for the reset) plus the explicit `quality: trivial` opt-in. Nothing downshifts silently.

**1. Billing mode is a per-installation setting (`billing: subscription | api`), chosen in first-run setup.**
- Default for colleagues' copies and any shared use: `api` (API key, the compliant path; usable with `--bare`; real dollar metering).
- `subscription` is allowed only for the owner's own single-user copy, with a visible note that automating a personal subscription from a custom orchestrator is policy-grey. The spike "policy confirmation" stays open; it does not block the design.
- Guard: the engine strips `ANTHROPIC_API_KEY` from the Node environment in subscription mode (a stray key silently switches billing) and fails the Run's preflight if the mode and credentials disagree. In subscription mode it omits `--bare` and constrains with `--setting-sources`/`--settings`/`--tools`/`--agents`.
- The usage script exposes one interface to the scheduler for both modes: `can_start(node, estimate) -> go | wait_until(ts)`. The scheduler never knows which mode is active.

**2. What is measured (usage ledger, SQLite table plus JSONL per Run in the Project home).**
- Per Node invocation: model, `modelUsage` tokens, `total_cost_usd` (list-price estimate), duration, outcome, session_id. Attributed to Run, Node, ticket and retro kind.
- Subscription windows: latest `rate_limit_event` (status, utilization, resetsAt) captured from every stream, plus a cheap `claude -p "/usage"` poll when idle (at most every 15 min, never while rejected). Status-line sink used only if the spike shows it fires in `-p`. Treat window data as best-effort and staleness-tagged (`observed_at`).
- API mode: cumulative spend per day/week/month from the ledger; optional authoritative reconcile against the Console later (fog).
- The ledger also feeds retros (cost per Node is the signal for the automation retro) and the live visualisation.

**3. Thresholds and scheduler behaviour (single central scheduler in the engine; Nodes never decide).**
- Subscription: `utilization < 80%` normal. `80-95%` (`allowed_warning`): finish running Nodes, start no new `quality: critical` Node unless its estimate fits in the remaining headroom; trivial Nodes continue. `>= 95%` or `rejected`: start nothing new; drain in-flight Nodes.
- API: user-set optional soft cap (daily and weekly USD). At 80% of a cap: warn via the inbox. At 100%: same as `rejected` (pause until the period rolls over, or until the user raises the cap, which is a Gate-style inbox action). Default is no cap plus a mandatory per-Node `--max-budget-usd` ceiling.
- Per-Node ceiling: each Node gets `--max-budget-usd` and `--max-turns` from defaults by Node kind (overridable in the node panel). Hitting `error_max_budget_usd` or `error_max_turns` is a Node failure routed by the Flow's normal failure edge, NOT a reason to downshift. Leave headroom since the cap is a client-side estimate.
- Estimates: rolling median of that Node's last N ledger entries (cold start: a conservative per-kind default). Used only for the start check above.

**4. Pause protocol (limit hit mid-Node or before a Node).**
1. On `rejected`, `credits_required`, a limit message, or `api_retry` with `rate_limit`: stop starting Nodes, let the in-flight wrap-up allowance finish, then SIGINT (clean) any still running.
2. Write the Memory file BEFORE the pause is recorded (state, decisions, next steps, session_id, the Node to resume). If the process was killed or the write cannot be confirmed, the engine reconstructs a Memory file from run state and the last stream events; the Run is not marked `paused_usage` until the file exists on disk.
3. Persist `paused_usage` with `resume_at = resetsAt` (plus 60 s jitter margin; unknown reset: probe at increasing intervals 5/15/30/60 min using the cheap `/usage` call).
4. At `resume_at`, re-check via `can_start`, then `--resume <session_id>` (or a fresh session seeded from the Memory file if the model changed or the session is gone). Weekly-window waits can be days; that is accepted. The inbox shows "waiting for limit reset until <time>" once, no repeated pings; a push notification only if the wait exceeds a configurable threshold (default 12 h) so the user can choose to add credits.
- No auto-purchase of extra usage credits, ever. The user may enable it per installation; default off.
- `--fallback-model` is only allowed for overload/unavailability and only to a model of equal or higher tier for `critical` nodes; never configured for limit exhaustion.

**5. Downshift rule (the only permitted one).**
- `quality` stays `critical | trivial` (ticket 06). Default is `critical`. A Node is `trivial` only if the Flow author (or the user via Process) marked it so; the AI may SUGGEST `trivial` (e.g. via the automation retro or flow-analysis) but the creator confirms, same as other flow-structure changes.
- Model tiers are configured per installation in `models.json`: `critical` -> strong model, `trivial` -> a cheaper model. When a window is tight, only `trivial` Nodes may be started on the cheaper model; this is also their normal model, so "downshift" simply means trivial work keeps flowing while critical work waits.
- A `critical` Node, a Review, a grill, an implement, a test-fix and a security Review never run on a weaker model than configured, in any mode, under any pressure. Review stays a different model from implement; if the Review's model family is the exhausted one while another family still works, the Run waits for that model rather than reusing the implementer's model.
- Where a model-family limit hits (e.g. one family exhausted, another fine): critical work needing the exhausted family waits; Nodes configured for another family proceed (this follows the shared-window facts in the research).
- Script Nodes (the automation retro's output) cost no tokens and are always runnable, which is the real way to save usage.

**6. Priority between Runs and parallelism.**
- A global concurrency limit (default 2 Runs, 1 in subscription mode) is part of this ticket's scheduler; the full parallel-Run resource model (ports, ephemeral envs) stays in the unspecified-parallelism fog.
- Order when capacity is scarce: (1) Runs already holding a Memory file mid-flow (finish what is started) over new intake; (2) Runs unblocking a human Gate answer or PR follow-up (CI failure, review comment, conflicts, ticket 14) over fresh tickets, because open PRs rot; (3) post-merge fix-forward Runs over everything; (4) otherwise tracker priority, then age. A user "bump" action in the UI overrides within a tier.
- Retros and intake run at the lowest priority and are the first to be deferred in a tight window (retro Nodes default `trivial` or script where possible; a lesson retro after a Review may be `critical` and waits like any other).
- Budget reservation: the scheduler keeps a reserve (default 10% of a window or 10% of an API cap) that only follow-up and fix-forward Runs may use.

**7. Interactive-use protection (subscription mode).** Windows are shared with the owner's own chat and Claude Code use. Setting `reserve_for_human_pct` (default 15%): the factory treats `utilization >= 100 - reserve` as the `>= 95%` state for starting new Nodes, so an AFK Run cannot fully starve the user. Optional quiet hours later (fog).

**8. Surfacing.** A usage panel shows window utilisation and reset time (subscription) or spend vs. caps (API), the pause queue with `resume_at`, and per-Run/Node cost. Runs in `paused_usage` appear in the live visualisation as a distinct "waiting for reset" state (ticket 13). Every governance event (warn, pause, resume, cap hit) is written to the Run's log and the ledger.

**9. Interfaces other tickets can rely on.**
- Node setting `quality: critical|trivial`, plus optional `budget_usd` and `max_turns` overrides (flow schema addition for ticket 06 to absorb).
- Run state `paused_usage` with `resume_at`; the Memory file exists before it is entered (ticket 07).
- Usage ledger table and the `can_start(node, estimate)` scheduler hook (ticket 01 node-execution interface stays narrow: the engine calls the hook before launching a Node).
- Installation settings (not Flow settings, so a shared bundle never carries them): `billing`, `models.json` tiers, caps, `reserve_for_human_pct`, concurrency limit, auto-credits flag. First-run setup (ticket 17 / unspecified per-user setup) must collect them.

**Spikes still required (from research, unchanged):** limit-hit exit code and JSON shape of `claude -p`; headless `/usage` parseability and rate limiting; whether `rate_limit_event` fires below warning level; status-line in `-p`; policy confirmation. Thresholds above are defaults to be tuned once the ledger has data.
