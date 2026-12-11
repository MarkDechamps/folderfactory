---
title: M4: Workspace service, GitHub adapter, evidence bundle
type: task
status: closed
assignee: claude-session
blocked_by: [21]
---
## Question

Workspace service (cache clone, alternates-clone per ticket, reference repos read-only, cleanup), GitHub adapter (read issues, claim, branch, push, open PR, update one marker-based evidence comment, poll PR/CI), and the evidence bundle writer (manifest, comment.md, trace matrix). Done when: a Workspace is created for the demo repo; a PR is opened and the evidence comment updated idempotently against a throwaway test repo.

## Resolution

Built offline in `factory/src/factory/` (`workspace.py`, `github.py`, `evidence.py`); 32 new tests, 149 in total, all passing. The ticket's "done" scenario passes against local stand-ins (`tests/test_m4_flow.py`): a bare repo plays GitHub (clone, push) and `tests/fake_github.py` is an in-memory REST API.

- **Workspace service**: engine-owned bare mirror per repo (`cache/<name>.git`, refreshed before each Workspace), per-ticket alternates clone (`git clone --reference <cache>`, objects shared, `origin` pointed back at the real remote, branch `factory/<ticket>-<slug>`), one shared read-only checkout per reference repo (permissions stripped, refs outlive a Workspace), refusal of any data dir under `/mnt`, reuse of an existing Workspace so a resumed Run keeps work in progress, cleanup that restores write permission first.
- **Git hygiene**: `sanitize_git` deletes planted hooks and removes config keys that run code or redirect traffic (`core.hooksPath`, `credential.*`, `alias.*`, `filter.*`, `http.*`, `url.*`, ...) while keeping legitimate config; `git_push` runs sanitized, with a clean config and `--no-verify`, the token only in a one-shot `http.extraheader` (never written to `.git/config`; a planted pre-push hook is proven not to run); `changed_protected_paths` flags CI config, Dockerfiles, `.env`, keys, `.gitmodules`, registry settings for the security Review.
- **GitHub adapter**: urllib only; list ready issues (paginated), idempotent claim (label swap), one marker-based evidence comment per Run found across comment pages and updated in place, idempotent `open_pr` (an existing PR for the branch is refreshed, not duplicated), check-run summary (`success|pending|failure`), retry with backoff on 429/5xx/rate limit, clear errors (404 means no access or not found), `preflight`.
- **Evidence bundle**: JUnit parser (tags `AC-n` in names or properties), trace matrix per Acceptance criterion with verdicts `pass|fail|unproven|untested` computed only from test results, `comment.md` with the run marker and a 90% size cap with a truncation note, `manifest.json`, raw JUnit copied in, byte-identical on rewrite.
- **Not verified**: a real push, PR and comment against a real GitHub repo (needs a throwaway repo and a scoped token from the owner; the comment size limit is still the unverified 65,536). Not built: PR follow-up polling (S2, ticket 14), baseline check/`known_red`, multi-repo PR tables, `gh --attach` for traces, the Jira adapter.
