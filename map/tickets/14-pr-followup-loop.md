---
title: How does a Run follow up on its PR after it is opened?
type: grilling
status: closed
assignee: claude-session
blocked_by: [06, 07]
---
## Question

After a Run pushes a branch and opens a PR, who keeps watching it? Decide:
- Triggers: CI failure on the branch, PR review comments (human and Review-node), merge conflicts, flaky tests, requested changes.
- Detection on a local WSL machine: polling vs webhooks (tunnel), and the poll interval.
- Lifecycle: does the Run stay alive (or resume from its Memory file) until merged and post-merge-proven? A "follow-up" node/loop in the Flow vs a built-in behaviour.
- Fix policy: auto-fix attempts limit, how a human's comment is distinguished from a bot's, when to stop and raise a Gate, and how fix commits are verified (full test pipeline again, red-first for new behaviour).
- Relationship to post-merge failure handling already decided (fix ticket, forward fix, auto-revert after 2 failed attempts) so there is one coherent failure model.
- Precedent: the Claude Code /steward skill already does branch/PR watching; check what to reuse.

## Resolution

PROVISIONAL: resolved on recommended answers while the user was AFK; user review pending.

**Principle.** A Run lives until every PR is merged and post-merge proof is green (or it is reverted/abandoned). Follow-up is a built-in, mandatory catalogue Node (`follow-up`, placed after `open-pr`, not removable), not something each Flow re-draws. It expands inline (ticket 06) into visible Nodes: `pr-watch` (script) -> `triage` (agent, only when there are comments) -> `fix` (agent) -> the SAME verification Nodes as pre-PR (`test-guard`, `green-check`, `trace`, `review`) -> `push` -> back to `pr-watch`; then `merge` and `prove` (ticket 04). Fix commits always re-run the full pipeline; no lighter path exists.

**1. Detection: polling, zero tokens while idle.**
- `pr-watch` is a script Node returning `{event}` or `{pending, retry_after}`; on `pending` the Run is `following_up`, holds no process, and the scheduler re-queues it at `not_before` (same mechanism as Gates and limit pauses, ticket 07). Needs ticket 06 to accept the `pending` result.
- Interval: 60 s while checks are running, 5 min while waiting for review, 15 min after 24 h without activity, 30 min after 72 h. Conditional requests (ETag), shared rate budget with intake (ticket 15). Webhooks are an optional later `PrHost.subscribe` that only triggers an immediate poll.
- `PrHost` adapter (GitHub first): `snapshot(pr)`, `reply`, `rerun_failed_checks`, `request_review`, `merge`. A snapshot normalises to: head sha, mergeable/behind state, check runs with logs, reviews, review threads, comments, merged/closed. Events are derived by diffing against a cursor (`followup.json`: handled comment ids, handled head sha), so handling is idempotent across restarts.
- Reuse from `/steward`: only the design (watch PR, handle conflicts, CI failures, comments, 7-day horizon, never merge on its own authority). The skill itself is user-typed and session-bound, so the engine cannot call it. The horizon becomes `followup_idle_days` (default 7): then a `stalled` item, never an automatic close.

**2. Event classes and author trust.**
- Classes: `ci_failed`, `conflict`/`behind`, `review_comment`, `changes_requested`, `approved`, `merged`, `closed_unmerged`, `foreign_push`.
- Authors: (a) the factory's own identity (marker comments) ignored; (b) humans on the `project.json` `reviewers` allowlist (default: repo collaborators with write access) are instructions; (c) other bots (CI, coverage, code scanning) are signals, never instructions; (d) everyone else is shown as `fyi`, not acted on. Comment bodies reach agents only as quoted untrusted data (injection guard; the sandbox holds no tokens anyway, ticket 17).
- Review-node findings are not PR comments: they are handled inside the pipeline on every fix delta (ticket 04: blocker/major loop to `fix`, max 3 rounds, then Escalation). Surviving minor/nit go into the marker comment.

**3. Comment triage (agent, strong model, `quality: critical`).** Output per comment: `actionable` (clear change; tagged `behaviour` or `non-behaviour`), `question` (answered by a reply), `judgement`, `no_action` (praise, ack). `judgement` = ambiguous, contradicts an Acceptance criterion or the approved plan, widens scope, conflicts with another reviewer, or a `changes_requested` review with no inline comments. Judgement items become one Escalation item (kind `review-judgement`) with the quote, the machine's recommended response and options: do it / decline with reply / reply and wait. Every human comment gets an answer on the PR (`Done in <sha>`, a reply, or `Declined: <reason>` after the user decided); threads are left for the reviewer to resolve.

**4. Fix policy and attempt limits** (counters in `followup.json`; usage pauses and infrastructure reruns do not count, ticket 07).
- CI failure: 3 fix attempts per failure signature (check + failing test set), 5 CI fix pushes per PR.
- Review comments: 3 rounds per PR (a round = all pending actionable comments in one push); a 4th round means ping-pong, so it escalates.
- Conflict/behind: 2 resolution attempts per base move.
- Overall cap: 8 fix pushes per PR. Exhausting any limit raises an Escalation item, never relaxes a check (ticket 04 principle 3).
- Escalation content: attempts so far, logs, recommended action. Choices: "N more attempts" (recorded), "I will handle it" (Run `paused_manual`, factory stops pushing, keeps watching for merge), "Abandon" (close PR, comment, release the Claim), plus free-text hint fed to the next attempt. Kinds: `ci-stuck`, `review-judgement`, `conflict-stuck`, `closed-unmerged`, `base-red`, `foreign-push`, `stalled`.

**5. Verification of fixes.** Every fix commit, whatever its source, runs `test-guard` (AC tests stay protected), full-suite `green-check`, `trace`, and `review` on the fix delta with full-diff context, then pushes. `behaviour` comments additionally go through red-first: the plan owner adds a new criterion revision (ids never reused), `test-first` writes the test, `red-check` must fail by assertion on the current PR head, then `fix`. A CI failure of an existing test needs a local reproduction first (that failing test is the red). Non-behaviour changes skip red-check only. The evidence comment is updated in place; any approval is per head sha, so a new push after the Merge Gate invalidates it and raises a delta-only Merge Gate (when the Gate plan includes one).

**6. Flaky tests and CI infrastructure.** Reproduce locally first: the failing test is re-run in isolation 3 times (ticket 04 section 5). Consistent failure = real, fix it. Mixed = `flaky`: never counts as proof for an AC test, appears in evidence, one deduplicated `factory:flaky` follow-up ticket per test, CI failed jobs rerun at most 2 times per check per PR; a persistently flaky AC test escalates. Not reproducible locally and no flake signal (runner timeout, cancelled, 5xx, network) = infrastructure: rerun up to 2 times, then `ci-stuck`. If the same check is red on the base branch, it is `base-red`: escalate rather than patching unrelated code. `known_red` tests are ignored.

**7. Conflicts and base moves.** Act only when the PR is conflicting, or behind with "require up to date" set. Default sync is merging base into the branch (no force-push, review positions survive); `project.json` `sync_strategy: merge|rebase` for linear-history repos, then `--force-with-lease`. An agent resolves, then the full pipeline runs. Before any push the engine fetches; foreign commits on the branch (`foreign_push`) are never overwritten: the head is re-verified through the pipeline and, if that fails, it escalates.

**8. Merge.** The engine never bypasses branch protection or approvals. It merges only when, for the exact head sha of every PR: checks green, required approvals met, no open `judgement` items or untriaged comments, pre-merge evidence written, and the Merge Gate approved for that sha if configured. Order and set rules per ticket 17 (providers first, re-check after each merge). Method follows the repo's allowed setting (squash by default). Autonomy rung (ticket 15): `autonomous` merges itself; lower rungs wait for the Merge Gate or a human merge (detected by `merged`, which makes the Gate moot). `closed_unmerged` raises an Escalation (abandon or reopen), never an automatic retry.

**9. One failure model (shared with ticket 04 section 8).** Every failure goes through the same ladder, with counters in the Run record:
1. Rerun (flake, infrastructure): free, capped, never counted as a fix.
2. Fix-forward: pre-merge as a push to the same PR (limits in 4), post-merge as a fix ticket and a new Run of the same Flow, which uses this same follow-up loop for its own PR.
3. Stop: pre-merge there is nothing to undo, so the PR is parked (labelled `factory:needs-human`, Claim and Workspace retained) and an Escalation is raised; post-merge it is auto-revert after 2 failed fix attempts, with ticket 04's safeguards.
Pre-merge limits are looser than post-merge because pre-merge failures harm nothing. A fix attempt on a post-merge defect counts as failed when its proof fails, when its Run is abandoned or closed unmerged, or when it sits stalled beyond `fix_stall_timeout` (default 24 h, with repeated urgent notifications) while main is broken. Reverts of multi-repo sets follow ticket 17 (reverse merge order).

**10. States, labels, learning.** Substates of `following_up`: `watching`, `fixing`, `waiting_ci`, `waiting_review`, `escalated`, `merging`, `proving`; terminal: `proven`, `reverted`, `closed_unmerged`, `abandoned`. Tracker labels (advisory, ticket 15): `factory:claimed` -> `factory:pr-open` -> `factory:proven`, plus `factory:needs-human`. Resumable follow-up Runs outrank new pickups; fix attempts still pass `can_start` (ticket 10). Every human review comment and its outcome is recorded for the Lesson retro (a human comment is a miss by the Reviews). This defines "human correction" for ticket 15's graduation metric: any human `actionable` or `judgement` comment, or a foreign push.

**Defers/spikes (UNVERIFIED):** GitHub GraphQL review-thread and mergeability fields, `gh run rerun --failed` behaviour, and ETag coverage for check runs; GitLab/other hosts via `PrHost` later; pre-merge branch-head env proof stays in ticket 04's fog.
