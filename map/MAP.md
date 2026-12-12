---
label: wayfinder:map
tracker: local-markdown
---
# Map: Folderfactory

Tracker conventions (local-markdown): each ticket is `tickets/NN-slug.md` with frontmatter
`type`, `status` (open|closed), `assignee` (empty = unclaimed), `blocked_by` (ticket ids). Frontier = open, unassigned, all blockers closed.
Resolutions are appended to the ticket under `## Resolution`. Research output lands in `research/`.

## Destination

A **self-improving machine that picks up tickets and produces proven code**: it watches a project's tracker, selects ready tickets, runs the project's Flow autonomously (grill when underspecified, TDD, Reviews, PR, follow-up, merge, post-merge proof), and its retros make each next Run cheaper and better. The Flow composer, live visualisation and Gates are how a developer configures, watches and steers it; they are not the point.
Delivered as a design spec with locked decisions AND a working implementation in `../factory/`.
Demonstrated when, pointed at an existing Spring Boot repo with a few real tickets, it picks them up unprompted, delivers reviewed PRs with test proof, needs the developer only at configured Gates, and a later Run is measurably cheaper or better because of what retros learned. "5x developer speed" is a design driver, not a gate.

## Notes

- **Plan-don't-do override:** execution is carried into this map. Implementation code lives in `../factory/`; decisions live in tickets.
- Vocabulary: always use ../GLOSSARY.md terms (Flow, Node, Run, Gate, Review, Skill file, Memory file, Retro variants, Acceptance criterion).
- Settled at charting (grilling rounds 1-4):
  - Factory = visual, configurable, autonomous agent pipeline. Users: the primary user first; colleagues later receive a zipped Flow bundle as a starting point and run their own copy of the factory (shared bundle, not multi-tenant hosting, not a product).
  - Targets: mostly existing Java/Spring Boot repos, sometimes with frontend. Stack is read from the repo the user points at. Work intake differs per project (user specifies).
  - Flow stored as JSON; central template library, copied into target repo as `.factory/flow.json`. Flow is living; creator and AI discuss it after composing; flow-analysis step runs on every flow change and only asks when ambiguous.
  - Node primitives: agent, script, gate, branch/loop, plus a catalogue (grill, plan, implement, test, Review incl. security review, deploy, e2e, retro, approval). Reviews use a different model + dedicated skill/agent files; model configurable per node, provider-agnostic.
  - Flow starts with grilling; after setup the user chooses Gates; then Run proceeds AFK. Minimise context switching: web inbox + push notification, batched gates.
  - Three retros: automation (python/bash scripts instead of tokens), lesson (adapt skill files after reviews), skill (prune/validate skill files, token budget). AI decides, user does NOT approve scripts/skills; guardrails: replay tests, git-versioned, auto-rollback on regression. Flow-structure changes proposed by AI need the creator's confirmation.
  - TDD is the rule: red-first, every acceptance criterion has an automated test, tests attached to ticket (GitHub Issues first, Jira later, Markdown copy-paste fallback). Post-merge: deploy to ephemeral env, Playwright/API smoke, evidence report; on failure open fix ticket, agent fixes forward, auto-revert after 2 failed attempts.
  - Tentative stack (pending research): React Flow + TypeScript UI, Python engine, agents via Claude Code headless on WSL in containers, git worktree + ephemeral env per Run, plain-file state with SQLite index.
  - Usage script tracks subscription windows and API spend; cheaper models ONLY for trivial nodes, never compromise quality: if a node needs a strong model, wait for the limit reset. Always write Memory file before pausing.
  - The frontend must give a clear, live, animated (fancy is welcome) visual of the state of every task/Run: you can watch work move through the Flow's nodes in real time.
  - Runs must follow up after the PR is opened (CI failures, review comments, conflicts) until merged and proven; see ticket 14.
  - Intake is autonomous: the machine picks up tickets from the project's tracker itself (intake differs per project; the user specifies it). Underspecified tickets trigger async questions via the inbox instead of blocking; see ticket 15.
  - Target machines (colleagues'): Windows laptops with WSL and very little permissions; no admin rights assumed, but Docker Desktop IS available (confirmed by the user). Ticket 16 researches how to use it well under those limits.
  - Web-first: users do not keep Claude Code open. All human conversations (grilling, setup questions, flow-analysis, Process-button help, Gates) happen in the web UI; the engine drives Claude Code headless and surfaces its questions. See ticket 08.
  - Conversational authoring (user idea): the user does not place and wire nodes by hand; they talk to a Flow-authoring agent and the diagram updates live as the conversation goes. The diagram is a live view the user can inspect and nudge; the per-node Process button is the same agent scoped to one node. Edits still appear as a visible, confirmable diff (Flow changes need the creator's confirmation) and the conversation is an inbox thread (ticket 08). See ticket 12.
  - Four retros: automation, lesson, skill, and domain (glossary/ADRs updated on the ticket's own PR).
  - UI components: Shadleaf (shadcn/ui for Thymeleaf, Spring Boot starter, 1.2.0, Boot 4.1.x) is part of the demo web app's stack, with Thymeleaf and htmx.
  - Demo target: the user's public fide-swiss-pairing-engine repo (URL supplied at setup, not stored here): Java 25, Maven, has its own skills, CONTEXT.md glossary and ADRs; demo work = the arbiter web app. The factory never writes into that repo's `.wayfinder/` planning folder.
  - Every task has Memory files and logs; documentation via tracker comments or copy-paste Markdown.

## Decisions so far

<!-- one line per closed ticket -->

- [Engine and UI: build or adopt?](tickets/01-engine-build-vs-adopt.md): custom small Python engine + React Flow; Gates as persist-and-exit; keep node interface narrow so Temporal can swap in later.
- [What can Claude Code headless / Agent SDK do for the factory?](tickets/02-claude-code-headless-capabilities.md): one `claude -p` per Node with per-node model/budget, resume by session_id, limits only via rate_limit_event, container needed for AFK; subscription automation is a grey area, API key is the compliant path.
- [How do GitHub Issues and Jira accept automated comments and test evidence?](tickets/03-tracker-writeback.md): evidence bundle written first, adapters (`preflight`/`publish`) only publish; one updatable comment per Run with a row per Acceptance criterion; fallback chain ends in copy-paste Markdown.
- [How should Docker Desktop on restricted Windows+WSL laptops be used as the agent sandbox?](tickets/16-sandbox-options-restricted-wsl.md): baseline = non-root container on WSL2 backend with egress limits; `sbx` microVM is an ask-IT upgrade; never mount the host docker socket into the agent, let the engine run Testcontainers tests.
- [What is the Flow JSON schema and node I/O contract?](tickets/06-flow-schema-and-node-contracts.md): graph of nodes with JSON-Schema ports; a Node = contract + ordered implementations (script then agent fallback); minimal settings with a Process button; declarative edge conditions; catalogue nodes expanded inline; Project home holds the Flow, repos are `change` or `reference`, Workspace per ticket; domain retro; zip bundle with parameters and overlay; web-first conversations.
- [How are Run state, Memory files, logs and resume structured?](tickets/07-run-state-memory-logs-resume.md) (PROVISIONAL): plain files in `runs/<ticket>/<run-id>/` are the only truth, SQLite a rebuildable index; checkpoint per Node attempt; Run executes a frozen Flow snapshot; fresh-session fallback seeded from Memory files; engine writes a fallback Memory file after a hard kill.
- [How does the usage script govern limits?](tickets/10-usage-governance.md) (PROVISIONAL): billing mode per installation (API key default, subscription only for the owner's own copy); one scheduler with a usage ledger and `can_start` hook; at a limit the Run writes its Memory file, pauses as `paused_usage` and resumes at reset; only `quality: trivial` nodes may use cheaper models.
- [How does the machine pick up tickets on its own?](tickets/15-autonomous-ticket-intake.md) (PROVISIONAL): intake is a per-Project scheduler (not a Flow node) polling the tracker every ~5 min for opt-in `factory:ready` tickets; triage judges readiness; underspecified tickets send batched questions to the inbox without blocking; claims use a lease; autonomy ladder manual -> propose -> auto -> autonomous, new Projects start manual.
- [What exactly is the quality and proof pipeline?](tickets/04-quality-and-proof-pipeline.md) (PROVISIONAL): pass/fail comes from scripts reading JUnit/Playwright results, never agent opinion; red-check on baseline then guard blocking edits to AC tests; trace matrix per criterion; gates Mandatory/Default-on/Opt-in; post-merge proof in an ephemeral env; auto-revert after 2 failed fix-forwards except irreversible migrations.
- [How do web-first conversations, Gates, the approval inbox and notifications work?](tickets/08-gates-approvals-notification.md) (PROVISIONAL): every human interaction is an inbox item with a thread; conversational Nodes end with a typed turn result (`needs_input`), the process exits and answers resume the session; Balanced preset by default (Plan and Merge Gates), no auto-approve on timeout; coalesced notifications via a pluggable Notifier (web push, ntfy) with deep links.
- [How do Project setup and multi-repo ticket Workspaces work end to end?](tickets/17-project-and-workspace-lifecycle.md) (PROVISIONAL): project setup once in the web UI with a baseline check (red baseline: Gate to quarantine `known_red`, open fix ticket, or abort); Workspaces are alternates-clones of a read-only cache (replaces the earlier worktree idea); same branch name and one PR per repo, merged providers-first; compose-based ephemeral env per Run; integrations always stubbed; sandbox mounts only the Workspace read-write, push/PR on the host.
- [How are AFK agents sandboxed and given secrets?](tickets/11-sandbox-and-secrets.md) (PROVISIONAL): every agent Node runs in its own ephemeral non-root container with allowlisted mounts and egress via an allowlisting proxy; the agent never holds git, tracker or Docker credentials (engine pushes, a model gateway injects the key); secrets are `secret:<name>` references; Testcontainers/Playwright proof runs in a separate engine-run runner container; no container runtime means no AFK Runs.
- [How do the three Retros work and stay safe?](tickets/09-retro-system-and-guardrails.md) (PROVISIONAL): retros are enqueue-only Flow nodes drained by a low-priority worker (domain retro runs inline on the ticket's PR); automation, lesson and skill changes are validated by Replay, committed to the Project home, put on probation and auto-reverted on regression (script >20% fallback/failure, skill findings per Run +25%); flow-structure changes are only written as proposals for the creator to confirm; lessons go to a project-local overlay.
- [How does a Run follow up on its PR after it is opened?](tickets/14-pr-followup-loop.md) (PROVISIONAL): a built-in mandatory `follow-up` Node after `open-pr` polls the PR with scripts only (no tokens while idle) and wakes an agent on CI failures, comments or conflicts; fix commits re-run the full proof pipeline; per-class attempt limits end in an escalation; one failure ladder (rerun, fix-forward, stop or revert) shared with the proof pipeline; only allowlisted humans give instructions; merge approval is pinned to the head sha.
- [What is the demo scenario and first vertical slice?](tickets/05-demo-scenario-and-first-slice.md): demo = build the arbiter web app's first journey (D1 walking skeleton, D2 create tournament, D3 register players, D4 pair round 1, D5 results/standings/TRF) on the user's real pairing-engine repo, following its own web-app plan; proof = tagged JUnit/MockMvc tests plus Playwright against the packaged jar in a runner container; factory slice S1 = Python engine + CLI + hand-written flow + containerised agents + evidence bundle + GitHub adapter + minimal inbox; owner protects `main` and provides a scoped token.
- [What is the build order and milestone plan for the factory implementation?](tickets/18-build-order-and-milestones.md): spike project built by hand in Claude Code sessions; Python/FastAPI/SQLite + React/Vite, one `factory` command; spike 0 gates the engine; milestones M1 schema/Run record, M2 engine core, M3 container agent adapter, M4 workspace+GitHub+evidence, M5 web inbox, M6 demo flow, M7 run on demo issue 1 (tickets 19-27); local git repo only.
- [Spike 0: headless run, limit behaviour, resume and needs_input](tickets/19-spike0-headless-run-resume.md): confirmed live `rate_limit_event` utilization (both windows), resume across processes, typed `needs_input` via `--json-schema` (needs 4-6 turns), clean budget-exhausted stop, and a working base-URL model gateway (API-key mode); real subscription limit-hit shape still unobserved; headless runs load global hooks/skills, so containers need a clean Claude home.
- [M1: Flow schema, validation, bundle manifest, Run record](tickets/20-m1-flow-schema-and-run-record.md): built and tested in `factory/` (44 tests incl. crash-at-every-write); cycles must pass through a loop node; `attempt.json` is truth and `run.json.completed` a cache the recovery pass must `reconcile()`.
- [M2: Engine core with a fake agent](tickets/21-m2-engine-core.md): built and tested; frontier replayed from succeeded attempts, ordered implementation fallback on contract mismatch, loop limits, persist-and-exit Gates, lease + recovery, usage hook; crash at every write step and inside every node resumes to the same result (at-least-once node execution).
- [Sandbox spikes](tickets/27-sandbox-spikes.md): proxy-only egress, gateway, Playwright and a filtering socket proxy with Testcontainers (Ryuk off) all verified on baseline Docker Desktop/WSL2; `sbx` unusable here (no `/dev/kvm`), so tier T1 is not available; see `research/sandbox-spikes.md`.
- [M3: Container agent adapter and model gateway](tickets/22-m3-container-agent-adapter.md): built and tested with a fake `claude` in real containers (hardened non-root, no credentials, typed turn result, `needs_input` round trip, limit pause, SIGKILL then same-session resume) plus a key-injecting gateway; real-model check waits on a credential decision.
- [M4: Workspace service, GitHub adapter, evidence bundle](tickets/23-m4-workspace-github-evidence.md): built and tested against local stand-ins (alternates clones, git hygiene, idempotent PR and marker comment, JUnit trace matrix); the real-GitHub check needs a throwaway repo and token from the owner.
- [M5: Web inbox for questions and Gates](tickets/24-m5-web-inbox.md): built; FastAPI inbox/run API plus a worker that resumes answered Runs, a React inbox and run list, and a real-browser Playwright test of question, answer, Gate approval and success; no auth yet (localhost only).
- [M6: Demo flow and catalogue nodes](tickets/25-m6-demo-flow-and-catalogue.md) (PARTIAL): catalogue of 15 nodes, trusted built-ins (red-check, run-tests, guard, open-pr, follow-up, merge), container test runner, 21-node demo flow; runs end to end on a toy repo with scripted agents and a fake GitHub; real agents, Spring Boot runner image and post-merge Playwright proof not done.
- M7 (ticket 26) is prepared (`doctor`, `enqueue`, `start --project`, isolated agent network) and waits for a GitHub token and repo, a model credential decision and a runner image.

## Not yet specified

- Flow bundle lifecycle for colleagues: how a starter bundle is updated, how local adaptations relate to the original, and how learnings (scripts, skills) flow back or not.
- Per-user setup of a factory copy: credentials, billing (API key vs subscription), machine requirements, first-run onboarding.
- Parallel Runs: concurrency limits and per-Run resource isolation (ephemeral environments, ports).
- Skill library structure (shared in factory vs project-specific in repo) and skill-retro evaluation signals.
- Review node model configuration and agent/skill file conventions.
- Tracker write-back implementation (GitHub first, then Jira) once research lands.
- Run logs: retention/disk limits and secret-redaction patterns.
- Intake/usage follow-ups: epic/parent ticket decomposition; multiple machines on one tracker; per-instance Jira transitions; triage cost on large backlogs; console spend reconcile, quiet hours, default usage thresholds.
- Per-user setup and onboarding (billing, model config, caps) once project lifecycle lands.
- Spikes for undocumented `claude -p` limit behaviour and subscription-policy confirmation (see Claude Code research).
- Proof details: non-automatable criteria, mutation testing time/thresholds, frontend test-stack detection, irreversible-migration detection, how `project.json` declares proof (deploy command, health URL, seed data) and checks.
- Evidence renderer and `manifest.json` schema (build task).
- Inbox: remote/phone access (tunnel, auth), multi-user inbox, mobile layout of the review pack.
- Environment definition and stubs format; pre-merge branch-head proof; breaking cross-repo contracts.
- Sandbox follow-ups: spike the five sandbox assumptions (filtered socket proxy, model gateway, proxy-only network, Playwright shm, `sbx` in WSL); a `sandbox` block in the Flow schema; vault providers for secrets; safely replaying retro-generated scripts.
- Retro follow-ups: Replay harness prototype; retro worker, ledger and rollback engine (build); promoting generic lessons into the bundle; measuring "cheaper or better" across different ticket sizes.
- Absorb cross-ticket additions: new fields in the attempt record (Project-home sha, script version, skill digests), extra Project-home folders (`learnings/`, `proposals/`, `skills.local/`, `scripts/registry.json`), inbox item types for proposals and rollback notices, retro queue priority in the scheduler, `budget_usd`/`max_turns` overrides and `paused_usage` state.
- PR follow-up: spike GitHub GraphQL review-thread/mergeability fields and check-run ETags; non-GitHub hosts via a `PrHost` adapter; script Nodes returning `pending` with `retry_after` (schema addition); extra labels `factory:pr-open`, `factory:needs-human`, `factory:proven`.
- Jira intake must include screenshots and Figma files attached to a ticket (often essential): the engine downloads them with its own credentials and mounts them read-only; the agent never fetches them, and text inside images is untrusted like all ticket text.
- Beyond S1: S2 autonomous intake and PR follow-up, S3 retros, S4 live visualisation and conversational composer (tickets to graduate once S1 runs).

## Out of scope

- Selling or multi-tenant hosting of the factory; teams/permissions/onboarding.
- Statistically proving the 5x speedup (needs real usage data).
