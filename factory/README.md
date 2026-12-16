# factory

A small engine that takes a ticket through a configurable Flow (grill, plan, red tests first, implement,
verify, review, PR, follow-up, merge) with AI agents in sandboxed containers, proving each step from test
results. Design and decisions live in `../map/` (start with `MAP.md`) and `../GLOSSARY.md`.

## What exists

| Part | Where |
|---|---|
| Flow schema, validation, bundles, catalogue | `src/factory/flow.py`, `bundle.py`, `catalogue/`, `schemas/` |
| Run record (plain files, crash-safe) | `runrecord.py` |
| Engine (replayed frontier, fallback, loops, Gates, needs_input, usage pause, lease, recovery) | `engine.py` |
| Container agent adapter, sandbox profile, stream parser, model gateway, isolated network | `container_agent.py`, `sandbox.py`, `stream.py`, `gateway.py`, `sandboxnet.py` |
| Workspace service, GitHub adapter, evidence bundle | `workspace.py`, `github.py`, `evidence.py` |
| Built-in nodes (setup, red-check, run-tests, guard, open-pr, follow-up, merge, retro stub) | `builtins.py` |
| Proof per criterion, the senior check's inputs (person notes, the Run's history) | `proofkinds.py`, `runcontext.py` |
| Use cases (what a person or the worker can ask: stop, resume, answer, pick an issue, merge sweep...), free of HTTP | `usecases/` |
| Web server (thin HTTP face of the use cases, plus the worker) and React UI | `server.py`, `ui/` |
| CLI | `cli.py` (`factory validate | doctor | enqueue | start`) |
| Demo flow | `examples/demo-bundle/` |

## Tests

    cd factory
    python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
    .venv/bin/python -m pytest            # about 90 s; Docker tests skip when Docker or the images are missing

Docker-dependent tests need these local images (built once):

    docker build -f docker/agent.Dockerfile  -t fx-agent:spike  docker     # Claude Code, non-root
    docker build -f docker/pytest.Dockerfile -t fx-pytest:spike docker     # toy-repo test runner
    docker build -f spikes/sandbox/Dockerfile.runner -t fx-runner:spike spikes/sandbox   # Playwright (UI test)
    ./build_ui.sh                                                          # builds ui/dist in a Node container

## Running it for real (ticket 26)

First run `../setup.sh [project-name]`: it checks Python, `factory/.venv`, Docker, the project file, the project's images and the
web UI, and installs or builds what is missing after asking (`--yes` to skip the questions). A missing, empty or incomplete
`project.json` is written from a few questions (`../scripts/new_project.py`); steps 1 and 3 below are then mostly done.

1. Copy `examples/project.example.json`, fill in the repo, the test command and a runner image that has your build
   tools and warm dependency cache. Optional `adviceModel` (for example `"sonnet"`): the model of the answers the server asks for
   itself (Inbox questions, "wait, what?", the retro after a Run); without it the CLI's default. Their cost counts in the Run's cost.
2. Export credentials (they never enter a Run record or an agent container):
   `FACTORY_GITHUB_TOKEN` (fine-grained: Issues, Pull requests, Contents write on the one repo) and
   `FACTORY_ANTHROPIC_API_KEY` (held by the gateway container only).
3. `factory doctor --project project.json --issue 1` until every line says `ok`.
4. `factory enqueue --project project.json --issue 1`, then `factory start --project project.json`
   and open http://127.0.0.1:8765. The inbox shows the questions and the two Gates (plan, merge).
   When port 8765 (or `--port`) is already in use, the server takes a free port instead and prints its URL; with `--project` it
   also writes that URL to `server_url` next to `project.json`, where `start_server.sh` and the Claude Code mod read it.

The server has no authentication and binds to localhost: do not expose it.

Cost caps (`src/factory/costcap.py`, Settings page): before each AI step the engine adds up what the Run cost (its attempts and the
server's answers about it) and what all Runs cost today (UTC). At **$5 per ticket** or **$20 per day** (defaults; 0 is off) it pauses the Run,
the board says why, and the Inbox asks a person: Retry gives a fresh allowance, abort ends the Run.

A failed check on the pull request (`src/factory/cilog.py`): the follow-up step reads the GitHub Actions job's log and hands the worker its
`[ERROR]` lines, the failing tests and their causes. When only the infrastructure failed (a test container that did not start, a network
error, a runner that stopped) and no test failed on an assertion, it runs the job again once per commit instead of sending a worker; a
second failure goes to the worker. This needs **Actions: read and write** on the GitHub token; without it the worker gets the check's
annotations, as before. When the checks fail on the same commit with the same report as last time, the repair loop hands over at once.
A review keeps its earlier passed verdict when the branch's files, its base and its inputs did not change (`reuseWhenUnchanged`).

Remarks on the pull request (conversation comments, inline review comments, review texts; not bots) are handled by their review
decision, because people also use a pull request to discuss (`src/factory/remarks.py`). The factory looks while the follow-up step watches
the checks, and once a minute while the Run waits at the merge gate.

- **A review with "Request changes"** starts a fix round (a round counts towards the repair or changes loop's limit, and it stops an
  auto-merge). The implementing agent gets the whole conversation, the factory's own earlier answers included, and works out what must
  change. When the conversation gives no clear answer, it asks a person in the inbox. It may change acceptance tests in that round (the
  guard allows it), and writes in the commit message which test it changed, why and who asked. The factory answers on the pull request with
  the agent's summary and in each inline remark's thread. It closes a thread only when the agent applied the remark and the new commits
  changed that remark's file.
- **Any other remark** (a review that only comments, its inline comments, a conversation comment, the text of an approval) gets an answer
  and no code change. An AI reads the code read-only (`ContainerAgent.ask`), may disagree, and skips remarks that ask the factory nothing.
  It never closes a thread. An auto-merge waits until the answer is posted. Answered remarks are kept in `artifacts/replied-remarks.json`;
  an answer that fails three times is given up.

Which test proves which acceptance criterion (`src/factory/testmap.py`): test code carries no criterion ids (no `@Tag`, no prefixes
in method names). The test-writing agent hands over a `testMap` (`{"AC-1": ["ClassName.methodName"]}`), kept in the Run as
`artifacts/test-map.json`; the implementing agent hands over a new one when it renames or moves acceptance tests. Runs that started
with `@Tag` marks get their map once from the tests as they were at the red check.

How each criterion is proven (`src/factory/proofkinds.py`): the plan sets a kind per criterion, and the person approves it with the
plan. `change` is new behaviour (its test fails before the change and passes after), `guard` already works (its test passes before and
after), `review` is something no test can observe (the code review confirms it; the evidence says so). This replaces the ticket-wide
`characterization` flag, which is still read for Runs that started with it.

When the work keeps coming back (`src/factory/engine.py`, `runcontext.py`, catalogue `judge`): a work loop gives up at once when a round
changed nothing (the check fails on the same commit with the same reason: `stalled`) or when the worker says a rule is wrong here
(`dispute`). Before any person is asked, a senior check (`judge-tests`, `judge-code` in the demo flow) reads the Run's whole history
(`caseFile`) and the code, and decides: a better instruction for the worker (`retry`), run the check again after correcting a criterion's
kind or allowing one locked test file to change with a written reason (`recheck`, `proofKinds`, `waivers`), accept the tests (`accept`),
rewrite the plan (`replan`, a person approves it again) or ask a person (`ask`, with its assessment shown in the question). It may never
weaken a test, waive a regression, touch CI or credentials, or change what a criterion means. It has two tries per phase; then a person
decides. Its decisions are listed on the pull request and at the merge gate. Whatever a person writes with a decision at any gate reaches
the next work step once (`personNote`). A person's decision gives the loops fresh rounds.

Which tests run (`src/factory/testscope.py`, Settings page): with a Maven test command, the red check, verify and the agents run only the
test classes the branch added or changed (`-Dtest=`); the pull request's CI runs the whole suite and a failure there goes back to the fix loop.
**Run the tests of the touched modules** adds every test of each Spring Modulith module the branch changed; **Run the full test suite** runs
`testCommand` as it is. Other test commands always run in full.

Reference repositories (`src/factory/workspace.py`, Settings page **Other repositories**): code a ticket reads but never changes. Add and
remove them on the Settings page (`extraRepos` in `settings.json`; https URLs, fetched with the factory's GitHub token), or list them in
`project.json` with `"role": "reference"`. At pick-up each ticket gets a shallow copy of their default branch under its Workspace
(`.context/<name>`), mounted read-only in every agent container at `/repos/<name>`; the agent's prompt names them. One that cannot be
fetched is skipped and the prompt says so. A ticket deletes its copies when it is cleaned up. Each repository is read once: the
Settings page refuses a name or a URL that is already in the list or is one of the project's own repositories (URLs compare without
case and without a trailing `/` or `.git`).

### Tickets in Jira, private Maven repositories

Code, pull requests and merges always stay on GitHub; tickets may live in Jira instead of GitHub issues (`src/factory/tracker.py`):

    "tracker": { "kind": "jira", "site": "https://example.atlassian.net", "project": "KEY",
                 "jql": "(optional; default: Stories and Bugs in the open sprint, status category To Do)",
                 "statuses": { "started": "In Progress", "prOpened": "In Review" },  (defaults; use your workflow's names)
                 "createType": "Story", "createParent": "KEY-1",   (tech-debt tickets: their type, and the epic they go under; optional)
                 "backlogs": [ { "title": "Tech debt backlog (KEY-1)", "parent": "KEY-1" } ] }   (extra lists on the Issues tab; "jql" also works)

Typing in the Issues tab's filter (3 characters or more, or a ticket number) also searches Jira for tickets outside the sprint, by key or by
words of the title, and lists them under **Other tickets in the project**, where they can be picked up like any other. Picking one up does
not add it to the sprint. The search looks at the project's Stories and Bugs still to do; `"searchJql"` (without ORDER BY) replaces that.

Credentials: `FACTORY_JIRA_EMAIL` and `FACTORY_JIRA_TOKEN` (an API token from id.atlassian.com; `start_server.sh` asks for them).
What the factory may change on a ticket is chosen on the Settings page: **Update ticket comments** and **Update ticket status**,
both off until switched on. With comments off, the comment it would have posted is kept as `evidence/<run>/jira-comment.json`.
A tech-debt ticket is created when a person presses "Create ticket" in the Inbox, whatever the two switches say; "Create ticket and pick it
up" also picks the new ticket up once it exists (as the Issues tab does). **On pick-up, assign the ticket to me and move it to its working
status** (on by default) assigns a picked-up ticket to the account of the Jira credentials and moves it to `statuses.started`; a failure is a
warning, never a refused pick-up. **Ticket status** (on the Maintenance tab) checks every ticket of the open sprint (`"ticketStatusJql"` replaces that search; the sprint's
name comes from `"sprintField"`, default `customfield_10020`) and every ticket the factory started a Run for in the last 60 days, also
outside the sprint, with its Jira subtasks, against the pull requests that name a key in their
title or branch, or that the factory opened. A pull request closed without merging counts as not there. A subtask follows its
pull request (open, draft or approved: `prOpened`; merged: `statuses.merged`, one name or a list, else any done status). A ticket without
subtasks that is not a subtask itself goes to `started` while its pull request is open (work on it goes on); a merged one is left to the
person, as some ticket types (LIAP's Tasks) have no review or test status. A ticket in `prOpened` without a pull request is listed to
check by hand. A ticket with subtasks follows them: work left (a subtask without a pull
request that is not finished) means `started`, only open pull requests left means `prOpened`, everything merged or closed means
`statuses.merged`. Tickets in a status of `"ticketStatusIgnore"` (a list, for example `["Acceptance test", "Afgewezen", "Afgesloten"]`) are
left out. A parent is listed with its subtasks under it; a fix moves one ticket, to the first name of `statuses.merged` or Jira's first move
to a done status. One refresh: one paged Jira search, one for the tickets with a recent Run outside the sprint, one for parents outside the sprint and one for the subtasks, one GitHub call per 100
pull requests updated in the last 60 days (`src/factory/usecases/ticketstatus.py`).

Private Maven repositories (needs `"runnerNetwork": "proxy"` and `"buildCaches": {"mvn": "/cache"}`):

    "maven": { "localRepository": "/cache/repository",
               "servers": { "repo-id": { "username": "x", "passwordEnv": "SOME_PACKAGE_TOKEN", "origin": "https://maven.pkg.github.com" } } }

The token is passed to the runner and the agents by name only (`docker run -e NAME`), never by value. `start_server.sh` reads a missing one
from Windows (`scripts/windows_env.sh NAME`). Every host the build downloads from, redirects included, must be in `allowDomains`.
