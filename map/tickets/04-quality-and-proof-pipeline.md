---
title: What exactly is the quality and proof pipeline?
type: grilling
status: closed
assignee: claude-session
blocked_by: []
---
## Question

Define TDD enforcement (red-first), acceptance-criterion-to-test traceability, mandatory/default/configurable gates (static analysis, ArchUnit, mutation testing, Reviews), post-merge deploy + Playwright/API verification, evidence report, and failure handling.

## Resolution

PROVISIONAL: resolved on recommended answers while the user was AFK; user review pending.

### Principles
1. **Verdicts are computed by scripts from machine-readable results** (JUnit XML, Playwright JSON, build exit codes), never from an agent's opinion. Every gate below is a script implementation of a Node contract (per ticket 06); an agent may add narrative, never a pass/fail.
2. **The factory runs the repo's own quality tooling** (`mvn verify`, existing Checkstyle/SpotBugs/ArchUnit/PIT config, frontend `npm test`). It does not add tool dependencies to a target repo unless a ticket asks for it. The detected commands live in `project.json` (`checks`), filled by project setup.
3. Quality is never traded for cost: loop limits end in a Gate, not in a weaker check.

### 1. Acceptance criteria and traceability
- The grill/plan Node emits `criteria.json`: `[{id: "AC-1", text, level: unit|api|ui, automatable: true|false, reason?}]`. Ids are stable; a ticket edit creates a new revision, ids are never reused. A criterion that is not automatable must carry a reason and is surfaced at a Gate (batched with grill questions); it is never silently dropped.
- Every test carries its criterion id: JUnit 5 `@Tag("AC-1")` (or a project `@AcceptanceCriterion("AC-1")` meta-annotation), Playwright/Vitest title tag `@AC-1`. One test may cover several criteria; each criterion needs at least one test.
- Script node `trace` parses results and writes `trace.json` (matrix: criterion -> tests -> red status -> green status -> proof status). **Mandatory gate:** every automatable criterion has at least one tagged test, all pass.

### 2. Red-first TDD enforcement (mechanical)
Flow shape: `test-first` (agent, writes only tests, plus minimal compiling stubs if needed) -> script `red-check` -> `implement` (agent, separate session) -> script `green-check`.
- `test-first` commits tests alone (commit 1). `red-check` runs them on the baseline and requires every AC-tagged test to fail with an assertion/behavioural failure (JUnit `<failure>`), not a compile, infrastructure or setup `<error>`. It records `red.json` (test, failure message, commit sha) as proof.
- A test that is already green is flagged `already-green`: the test is reworked, or the criterion is marked `pre-existing` with a reason shown in the evidence. Bugs: the regression test must be red first. Refactor tickets: characterization tests must be green before and after (red check replaced by `baseline-green`).
- `implement` commits afterwards (commit 2+). `test-guard` script compares the implement diff: AC-tagged tests may not be modified, deleted, disabled or skipped (`@Disabled`, `assume*`, `test.skip`, weakened assertions detected by diff); a violation sends the Run back to `test-first` with the reason. Adding extra tests is allowed. Commit order (tests before code) is visible in the PR.
- Separation: test writer and implementer are different sessions; a Review (different model) judges test adequacy (does the test really assert the criterion, edge cases, mutation survivors).
- Limits: red-check failure -> back to `test-first`, 2 attempts; green loop default 5 attempts (loop node attempt limit); both end in a Gate with evidence and a Memory file, never in a relaxed check.

### 3. Gate tiers
- **Mandatory** (flow validator rejects a Flow missing them; not removable): compile/build, red-check, test-guard, green full suite, trace, at least one Review, evidence report.
- **Default on** (removable only with the creator's confirmation, recorded in `flow.decisions.json`): repo static analysis if configured, ArchUnit if present, code Review plus security Review, post-merge proof.
- **Opt-in:** mutation testing (PIT, only changed classes; advisory at first, surviving mutants feed the test-adequacy Review; blocking only if a threshold is configured), changed-line coverage (advisory), dependency/secret scanning.
- Static-analysis and ArchUnit failures loop to `implement` like test failures.

### 4. Reviews
Read-only agent, different model, dedicated skill file. Output `findings.json`: `[{severity: blocker|major|minor|nit, file, line, criterion?, text}]`. blocker/major loop to `implement` (max 3 review rounds, then Gate). minor/nit are listed in the evidence and PR. Accepted/rejected findings are recorded for the Lesson retro.

### 5. Flakiness
A failing test is re-run in isolation 3 times. Mixed results = `flaky`: it never counts as proof for an AC test, is shown in the evidence, opens a follow-up ticket, and at most one rerun of the whole suite is allowed; persistent flakiness of an AC test sends the Run to a Gate. No silent quarantine.

### 6. Post-merge proof (Node `prove`, catalogue)
- Triggered after merge (merge trigger itself belongs to ticket 14). The **engine** (not the agent; ticket 16) runs it in containers from the merge commit.
- `project.json` `proof` section declares how to deploy: start command (e.g. docker compose), health URL, seed data, teardown. Ephemeral env per Run, unique ports.
- Proof set: all criteria with level `api`/`ui` re-run against the deployed env (REST assertions, Playwright with trace/video on failure), plus a health check; `unit` criteria are proven by a full `verify` on the merge commit in a clean container. If the project has no deployable env: `proof_mode: build-only`, stated explicitly in the evidence.
- Per criterion status: `proven` (post-merge green), `verified` (pre-merge only), `failed`, `manual`, `waived`.

### 7. Evidence report
Per ticket 03: bundle first (`runs/<id>/evidence/`: `manifest.json`, `comment.md`, `report.html`, traces/videos, `red.json`, `trace.json`, `findings.json`), generated by a script from machine data; adapters only publish. One marker-keyed comment per Run, updated in place, a row per criterion (text, test, red sha, status, evidence link); sections `pre-merge` and `post-merge`. Manifest keeps sha256 per file.

### 8. Post-merge failure handling
1. Proof fails -> open a fix ticket in the tracker (links original, failing criteria, evidence). The fix Run uses the same Flow; its first red test is the failing proof (fix-forward).
2. Counter per original ticket. After 2 failed fix attempts -> **auto-revert**: `git revert` of the merge commit as a PR, merged automatically if merge rights allow, then smoke-proof of the reverted state. The original ticket is reopened with `factory:reverted`.
3. Safeguards: if the merge contained irreversible changes (DB migration, detected by path pattern in `project.json`) or the revert conflicts or the reverted state fails smoke -> no auto-revert, urgent Gate notification instead. If revert is blocked by branch protection -> PR plus Gate.

### Outputs later tickets can rely on
`criteria.json`, `red.json`, `trace.json`, `findings.json`, `quality.json`, `evidence/manifest.json`; project.json keys `checks`, `proof`, `migration_paths`; node names `test-first, red-check, implement, test-guard, green-check, review, prove, evidence`.
