# Folderfactory

A visual, configurable system in which a developer composes their build cycle as a diagram, and AI agents then execute it autonomously against an existing repository, proving the result with automated tests.

## Language

**Factory**:
The whole system: flow composer, engine, and learning loop.
_Avoid_: Pipeline, platform

**Flow**:
A developer's composed build cycle, stored as JSON, made of connected nodes. Evolves over the life of a project.
_Avoid_: Build cycle, workflow, pipeline

**Node**:
One configurable step in a flow.
_Avoid_: Step, stage, task

**Run**:
One execution of a flow against a target repository for one piece of work.
_Avoid_: Job, build, execution

**Gate**:
A node where a run pauses until the user approves or answers.
_Avoid_: Checkpoint, approval step

**Review**:
A node that critiques work using a different model and dedicated skill or agent files (e.g. code review, security review).
_Avoid_: Check, audit

**Skill file**:
A reusable instruction file that steers an agent's behaviour.
_Avoid_: Prompt, rules file

**Memory file**:
A per-task file recording state, decisions and next steps so a run can resume where it stopped.
_Avoid_: Notes, state dump

**Retro**:
A learning node that runs after work and improves the factory's future runs.
_Avoid_: Post-mortem, reflection

**Automation retro**:
A retro that replaces repeated agent work with free scripts (Python or bash).
_Avoid_: Script generation

**Lesson retro**:
A retro that, after a review, adapts skill files so the same mistakes don't recur.
_Avoid_: Feedback loop

**Skill retro**:
A retro that evaluates existing skill files for continued validity and prunes them so they don't grow unbounded.
_Avoid_: Skill cleanup

**Acceptance criterion**:
A testable condition of a ticket, each of which must have an automated test.
_Avoid_: Requirement, AC

**Project**:
One software effort the factory works on: its tracker, repositories, Flow, glossary, skill files and learnings.
_Avoid_: Workspace (different thing), account

**Project home**:
The versioned folder holding a project's Flow, skill files, scripts, run records and repository list.
_Avoid_: Config repo

**Workspace**:
The per-ticket folder in which a Run checks out the repositories it will change.
_Avoid_: Sandbox, checkout

**Change repository**:
A repository a ticket may modify.
_Avoid_: Target repo

**Reference repository**:
A repository the project integrates with but never modifies, shared read-only by all tickets.
_Avoid_: Dependency repo

**Domain retro**:
A retro that updates the project's glossary and decisions so the factory understands the domain better over tickets.
_Avoid_: Glossary update

**Run record**:
The directory of files holding one Run's state, events, Memory files, logs and artifacts.
_Avoid_: Run state, run folder

**Node attempt**:
One numbered execution of a Node within a Run; the unit of checkpointing and retry.
_Avoid_: Step run, try

**Flow snapshot**:
The frozen copy of a Flow that a Run executes, unaffected by later Flow edits.
_Avoid_: Flow copy

**Replay**:
Re-running a Node from its recorded inputs in a throwaway context to test a change.
_Avoid_: Rerun

**Usage ledger**:
The per-Node record of model, tokens, cost and limit-window state that feeds the scheduler and retros.
_Avoid_: Usage log

**Billing mode**:
A per-installation choice of paying by API key or by subscription.
_Avoid_: Plan

**Quality tier**:
A Node's declaration of `critical` (never downshift or rush) or `trivial` (may use a cheaper model).
_Avoid_: Priority

**Intake**:
The Project-level scheduler that finds pickable tickets and starts Runs.
_Avoid_: Poller, queue

**Triage**:
A readiness check on a candidate ticket ending in ready, needs answers, too big, or rejected.
_Avoid_: Screening

**Autonomy rung**:
A Project's current level of independence: manual, propose, auto, or autonomous.
_Avoid_: Trust level

**Claim**:
The local and tracker marking that a ticket is taken by a Run, with a lease.
_Avoid_: Lock

**Evidence bundle**:
The script-generated per-Run folder (manifest, comment, report, traces) that tracker adapters publish.
_Avoid_: Test report

**Trace matrix**:
The file mapping each Acceptance criterion to its tests and their red, green and proof status.
_Avoid_: Coverage table

**Red-check**:
The scripted step requiring every acceptance-criterion test to fail by assertion on the baseline before implementation starts.
_Avoid_: Red phase

**Proof kind**:
How one acceptance criterion is proven: change (its test fails first), guard (it already works; its test passes before and after) or review (no test can observe it; the code review confirms it).
_Avoid_: Characterization flag

**Senior check**:
The agent step that judges why work keeps coming back and decides (better instruction, recheck, replan, or ask a person) before anyone is escalated to.
_Avoid_: Auto-escalation (the catalogue node is named `judge`)

**Proof**:
Post-merge verification of acceptance criteria against an ephemeral environment.
_Avoid_: Smoke test

**Inbox item**:
A unit needing the user's attention (gate, question, chat or fyi), with its own thread.
_Avoid_: Notification, task

**Thread**:
The append-only message log of an inbox item.
_Avoid_: Conversation

**Turn result**:
The typed end-of-turn output of a conversational Node: done, needs input, or blocked.
_Avoid_: Response

**Gate plan**:
The chosen set of Gates for a Project (careful, balanced or hands-off), proposed after grilling.
_Avoid_: Approval policy

**Escalation item**:
An engine-raised, unplanned inbox item.
_Avoid_: Alert

**Review pack**:
The self-contained summary shown on a Gate card for approving without opening anything else.
_Avoid_: Summary

**Baseline**:
The build and test result of a repository before a Run changes it.
_Avoid_: Initial state

**Known red**:
Tests quarantined at project setup because they already fail; excluded from "must pass" and listed in evidence.
_Avoid_: Ignored tests

**Cache clone**:
The engine-owned read-only bare mirror of a repository that Workspaces borrow objects from.
_Avoid_: Mirror

**Diff bundle**:
The combined per-repository diffs plus contract changes that a Review sees for a multi-repo ticket.
_Avoid_: Patch set

**Sandbox profile**:
A fixed set of network allowlist, mounts, secret scope and limits that a Node references and may only narrow.
_Avoid_: Container config

**Runner container**:
The engine-run container that executes integration and end-to-end proof; the agent never sees a Docker daemon.
_Avoid_: Test container

**Model gateway**:
The engine-run proxy that holds the model credentials and injects them into agent requests.
_Avoid_: Key proxy

**Secret reference**:
A named placeholder for a secret value, declared in the project and resolved only at container start.
_Avoid_: Credential

**Retro ledger**:
The log of every retro change with its commit, evidence, baseline and status.
_Avoid_: Retro log

**Probation**:
The window after a retro change goes live in which its quality metrics are watched for regression.
_Avoid_: Trial period

**Lesson case**:
Recorded Node inputs plus a finding that must not recur, used as a regression test for skill changes.
_Avoid_: Test case

**Flow proposal**:
A retro-written, non-binding Flow change awaiting the creator's decision.
_Avoid_: Suggestion

**Follow-up**:
The Run phase from PR opened until merged and proven.
_Avoid_: PR babysitting

**PR watch**:
The polling script Node that turns PR state into events.
_Avoid_: PR poller

**Failure ladder**:
The shared rerun, fix-forward, stop-or-revert model for failures before and after merge.
_Avoid_: Retry policy
