---
title: What is the demo scenario and first vertical slice?
type: grilling
status: closed
assignee: claude-session
blocked_by: []
---
## Question

Pick the sample Spring Boot repo and task, define success criteria for the end-to-end demo (compose flow, grill, AFK, PR with proof), and the thinnest slice of ../factory/ that achieves it.

## Progress (grilling in session)

Demo target chosen by the user: the public repo `fide-swiss-pairing-engine` (the URL is deliberately not stored in the map; the user supplies it at setup).
Facts found: Java 25 (`.sdkmanrc`), Maven wrapper, multi-module (core, trf, generator, cli, oracle-it), GitHub Actions CI (`./mvnw -B verify -pl '!oracle-it'`), nightly oracle gates, no open issues or PRs, no frontend. Already has its own `.claude/skills` (clean-code, clean-java, java-junit, grilling, test, refactoring, object-calisthenics), a `CONTEXT.md`/`CONTEXT-MAP.md` domain glossary and 9 ADRs, a `.githooks/pre-commit`, and its own `.wayfinder/` maps (including a planned arbiter web app). Implication: setup must detect `CONTEXT.md` as well as `GLOSSARY.md`; agent Nodes should load the repo's own skills; the demo exercises backend proof only (JUnit plus oracle gates), not Playwright.

## Resolution

Resolved with the user: Q1 (corrected scope), Q2, Q3, Q4 answered by the user; Q5 and Q6 on the recommended answers (not objected to).

**Demo = build the arbiter web app's first vertical journey on the real repo.** The repo already has its own plan for it (a `.wayfinder/arbiter-web-app` map: separate Maven build in `webapp/`, Spring Boot 4.1.1 + Thymeleaf + htmx on Java 25, DDD/clean architecture, TDD, local single-user, library used only through its public API; decided: arbiter workflow and lifecycle, domain model, stack, library API fit). The demo tickets are slices of that app. The factory never writes into the repo's `.wayfinder/` (that is the owner's planning); decisions the factory's grilling reaches become ADRs/`CONTEXT.md` changes on the ticket's PR, and the owner closes the matching planning ticket by hand.

**Draft demo tickets** (to be created as GitHub issues by the owner or the intake adapter once ready; not created yet):
- D1 *Walking skeleton* (deliberately underspecified; exercises the question-in-the-inbox path and resolves the open architecture/layout questions): `webapp/` build, package layout enforced by ArchUnit, home page, its own CI workflow, a Playwright smoke test.
- D2 *Create a tournament* (Preparing: name, dates, profile/system/edition, rounds; Tournament Log entry), blocked by D1.
- D3 *Register players* (TRF player data, keyboard-friendly list), blocked by D1; parallel with D2.
- D4 *Pair round 1, check, adjust, publish* (starts Running, freezes settings), blocked by D2 and D3.
- D5 *Enter results and complete the round; standings and TRF export*, blocked by D4.
Library gaps found on the way become tickets on the library, never app workarounds (the repo's own rule).

**Proof**: per ticket, every acceptance criterion tagged to a test (JUnit/MockMvc for domain and web slices); `./mvnw -f webapp/pom.xml verify` green in the runner container; for UI criteria, Playwright for Java runs against the packaged jar started in the runner container with a temporary data folder (no compose needed). Library-affecting tickets also run a targeted oracle subset, not the nightly gate. Final demo check: one Playwright journey (create tournament, register players, pair round 1, enter results, see standings) passes on merged main.

**Reuse**: agent Nodes load the repo's own skills (clean-code, clean-java, java-junit, test, object-calisthenics, grilling) and honour `.githooks/pre-commit`; `CONTEXT.md`/`CONTEXT-MAP.md` is the glossary; lesson and domain retros extend them on ticket PRs. Setup detects `CONTEXT.md` as well as `GLOSSARY.md`.

**Preconditions on the real repo** (owner tasks, since the factory opens real PRs): protect `main` (PR plus required CI, no direct push); provide a fine-grained token with Issues/Pull requests/Contents write scoped to that repo; the Merge Gate stays manual; the repo's existing CI and nightly workflows stay untouched.

**Success criteria**: D1-D5 reach merged PRs with green CI and complete trace matrices; evidence comments on each issue; the owner is needed only at planned Gates (Plan, Merge) and for D1's questions; D2 and D3 run in parallel without manual merge-conflict fixing; after the retros run, a later ticket costs measurably fewer tokens or draws fewer review findings than D1/D2. "5x" stays a design driver.

**First slice of `../factory/`**: S1 = Python engine + CLI executing a hand-written `flow.json` for one ticket (containerised headless agents, Run record, evidence bundle, GitHub adapter, minimal web inbox for Gates/questions; manual intake rung). S2 = autonomous intake and the PR follow-up loop. S3 = the retros. S4 = live visualisation and the conversational composer. Demo flow: setup, triage, grill, Plan Gate, red-check, implement, verify, Reviews (different model; clean-code skill) plus security review, open-pr, follow-up, Merge Gate, proof, retros.

## Follow-up (after resolution)

The user approved creating the demo issues. Created on the demo repo as issues 1-5 (D1-D5), labelled `enhancement` and `webapp`, with native blocking links 2<-1, 3<-2, 4<-3, 5<-4. Correction to the resolution above: D3 (players) needs D2's tournament, so D2 and D3 are sequential, not parallel; the chain is strictly linear, so the demo does not exercise parallel Runs (a later demo can). UI components use Shadleaf with Thymeleaf and htmx. Issue D1 deliberately leaves layout and state-location questions open.
