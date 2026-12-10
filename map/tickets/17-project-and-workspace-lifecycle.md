---
title: How do Project setup and multi-repo ticket Workspaces work end to end?
type: grilling
status: closed
assignee: claude-session
blocked_by: []
---
## Question

Decided in the flow-schema ticket: a Project has a project home; repos are `change` or `reference`; a Workspace is a folder per ticket. Decide the lifecycle details:
- Project setup first-run questions asked in the web UI; what is detected vs asked; how it handles a red baseline.
- Workspace creation: cached clone + worktree vs full clone per ticket; reference repos shared read-only; cleanup and disk limits.
- Multi-repo tickets (frontend + backend): branch naming, one PR per repo and how they are linked, merge order, how Reviews see a cross-repo change.
- Ephemeral environment and Playwright/API proof spanning several repos; how reference repos and external integrations are run or stubbed.
- How the Workspace maps into the sandbox container (see sandbox research).

## Resolution

PROVISIONAL: resolved on recommended answers while the user was AFK; user review pending.

**1. Project setup (once, re-runnable, web UI; a catalogue Setup node in "project" mode)**
- Detected without asking: stack per repo (build files, Spring Boot version, Node/package manager), test commands (mvn/gradle/npm scripts), existing compose/Dockerfiles, default branch, remote host, whether Docker and WSL2 work, disk free.
- Asked in the web UI (one batched form, answers stored in `project.json`; defaults pre-filled from detection): the repo list with each repo's role (`change` | `reference`), tracker type + token (stored in the engine's secret store, never in the project home), intake filter, merge order of change repos, how to start the system for proof (compose file or command), which external integrations exist and how they are stubbed, and the billing mode.
- Setup ends with a **baseline check** per change repo: build + the existing tests, run by the engine in the sandbox. Result stored as `baseline.json` (commit sha, command, pass/fail, failing test names).
- **Red baseline**: a Gate (inbox item) with three choices: (a) quarantine the named failing tests (recorded in `project.json` as `known_red`, excluded from the "tests must pass" check, listed in every evidence report); (b) let the factory open a fix ticket and block intake until it is green; (c) abort. Default recommendation shown: (a) for pre-existing flaky or environment-dependent tests, (b) for build failures. A Run's own baseline (workspace setup) is compared to `known_red`; only new red is a problem.
- Re-run triggers: a change repo's build files change, repo list edited, or the user presses "Re-detect".

**2. Workspace creation**
- Layout (all on the WSL filesystem, never /mnt/c): `<factory-data>/cache/<repo>.git` (one bare mirror per repo, engine-owned, fetched before each Workspace) and `<factory-data>/workspaces/<ticket>/{<repo>/..., refs/<ref-repo>/}`.
- Change repos: a **local clone using git alternates against the cache** (`git clone --reference <cache> --dissociate=no`), not a `git worktree`. Reason: worktrees write into the cache's metadata and need the cache mounted read-write in the sandbox; an alternates clone has its own `.git`, so the cache can be mounted read-only and one broken Workspace cannot corrupt another or the cache. This revises ticket 06's "worktrees from a cached clone" in mechanism only; full clone is the fallback when alternates are unsuitable (shallow cache, submodules that fail).
- Reference repos: ONE shared checkout per repo at a pinned ref (default branch head as of project setup, refreshed by the engine between Runs, not mid-Run), mounted read-only into each Workspace under `refs/<name>`. A ticket may name a different ref in its Run record.
- Branch: `factory/<ticket-id>-<slug>` created in every change repo the Run touches; repos are checked out lazily (a repo is cloned only if the plan or the user says the ticket touches it; the plan node may add a repo later by calling the Workspace service).
- Cleanup: Workspace is deleted when its Run is `merged+proven` or `abandoned`, after a grace of 7 days (configurable) so retros and follow-up can still read it; Workspaces of Runs waiting at a Gate or in follow-up are never deleted. Disk cap (default 30 GB, configurable): when exceeded, delete oldest finished Workspaces first, then refuse to start new Runs and notify. Run records, Memory files and logs live in the project home and are kept regardless.

**3. Multi-repo tickets**
- Same branch name in all change repos (above). **One PR per change repo**, opened by the engine (host side). Each PR body begins with a machine-readable block `factory-run: <run-id>` and a table linking the sibling PRs; the tracker comment (ticket 03's single updatable comment) carries the same table plus per-Acceptance-criterion rows noting which repo's test proves each.
- **Merge order** is declared in `project.json` (`merge_order: [backend, frontend]`; default: change repos listed providers-first, i.e. backend/API before frontend/consumer), with the rule that backend changes in a cross-repo ticket must be backward-compatible with the frontend's current main (the plan node must call out any breaking contract; if breaking, it becomes a Gate). The engine merges only when ALL PRs are green and approved, in order, and re-checks the next PR's checks after each merge. If a later merge fails, the earlier one stays merged and the Run follows ticket 14's fix-forward path (no cross-repo auto-revert beyond the "2 failed attempts" rule applied to the whole set, reverting in reverse order).
- **Reviews see one combined bundle**: the Review node's input is the Workspace diff bundle (per-repo diffs, concatenated with repo headers, plus the plan's contract section and the changed-API/OpenAPI delta), not a single-repo diff. Reviews still write findings tagged with the repo and file. Reference repos are included as read-only context, never in the diff.
- CI/follow-up (ticket 14) operates per PR; the Run is done only when every PR is merged and post-merge proof passes.

**4. Ephemeral environment and proof across repos**
- The environment is defined once in the project home (`env/` compose file or command, set at project setup), parameterised by one image/commit per change repo and a pinned ref per reference repo. Built from the **merged** commits for the settled post-merge proof; the same definition may be run on branch heads by an optional pre-merge Node (ticket 04 decides whether to use it).
- Each Run gets its own compose project name (`ff-<run-id>`) and no fixed host ports (ephemeral ports; Playwright runs as a container on the same compose network, so it addresses services by name). Parallel-Run concurrency limits stay in the map's "Parallel Runs" fog item.
- Reference repos: if they are services the system needs, run them in the environment from the pinned ref (built or pulled image); if too heavy, replace with a stub. External integrations (third-party APIs, payment, mail etc.) are ALWAYS stubbed in the environment (recorded/contract stubs in the project home `env/stubs/`, e.g. WireMock-style), never called for real, unless the user marks a specific sandbox endpoint as allowed. Stubs that fail to match are a proof failure, not a skip.
- Testcontainers-based tests are run by the **engine on the host WSL side** against the Workspace (ticket 16 option D: the agent never gets the docker socket). The agent container runs unit tests and anything not needing the daemon.

**5. Workspace to sandbox mapping**
- The agent container mounts: `workspaces/<ticket>/` read-write, at the same absolute path as on the host (so git alternates and tool paths resolve); the cache read-only at its own absolute path (needed by alternates); `refs/*` read-only (nested mounts); a per-Run scratch/tmp volume. Nothing else from the host: no `~/.ssh`, no docker socket, no tracker/git tokens, no project home write access except via the engine-owned Memory/log files path.
- Container user is non-root with UID 1000 matching the WSL user so bind-mount permissions work.
- **Git push, PR creation, tracker writes happen on the host side by the engine**, not in the container; the agent only commits locally. Network egress is allowlist-only (model API, package registries named in project.json).
- If a restricted laptop forces the fallback (no usable Docker), Workspaces stay the same layout and only the sandbox mechanism changes; ephemeral proof then needs ticket 11 to decide.

**Consequences for later tickets**: 04 consumes the env definition and the combined diff bundle; 07 stores `baseline.json`, `known_red` and per-repo PR list in the Run record; 11 must implement the mount/egress rules above; 14 follows per-PR with set-level revert; 15 reads the intake filter and repo list from `project.json`.
