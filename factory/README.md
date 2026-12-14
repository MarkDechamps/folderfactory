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

1. Copy `examples/project.example.json`, fill in the repo, the test command and a runner image that has your build
   tools and warm dependency cache.
2. Export credentials (they never enter a Run record or an agent container):
   `FACTORY_GITHUB_TOKEN` (fine-grained: Issues, Pull requests, Contents write on the one repo) and
   `FACTORY_ANTHROPIC_API_KEY` (held by the gateway container only).
3. `factory doctor --project project.json --issue 1` until every line says `ok`.
4. `factory enqueue --project project.json --issue 1`, then `factory start --project project.json`
   and open http://127.0.0.1:8765. The inbox shows the questions and the two Gates (plan, merge).

The server has no authentication and binds to localhost: do not expose it.

Remarks on the pull request (conversation comments, inline review comments, review texts; not bots, not the factory's own) go back to
the implementing agent as soon as they are seen: while the follow-up step watches the checks, and once a minute while the Run waits at
the merge gate (a new remark also stops an auto-merge). The agent applies the correct remarks, may then change acceptance tests too (the
guard allows it for that round), writes in the commit message which test it changed, why and who asked, and the factory answers on the
pull request with the agent's summary. Each round counts towards the repair or changes loop's limit.

Which tests run (`src/factory/testscope.py`, Settings page): with a Maven test command, the red check, verify and the agents run only the
test classes the branch added or changed (`-Dtest=`); the pull request's CI runs the whole suite and a failure there goes back to the fix loop.
**Run the tests of the touched modules** adds every test of each Spring Modulith module the branch changed; **Run the full test suite** runs
`testCommand` as it is. Other test commands always run in full.

### Tickets in Jira, private Maven repositories

Code, pull requests and merges always stay on GitHub; tickets may live in Jira instead of GitHub issues (`src/factory/tracker.py`):

    "tracker": { "kind": "jira", "site": "https://example.atlassian.net", "project": "KEY",
                 "jql": "(optional; default: Stories and Bugs in the open sprint, status category To Do)",
                 "statuses": { "started": "In Progress", "prOpened": "In Review" },  (defaults; use your workflow's names)
                 "createType": "Story", "createParent": "KEY-1",   (tech-debt tickets: their type, and the epic they go under; optional)
                 "backlogs": [ { "title": "Tech debt backlog (KEY-1)", "parent": "KEY-1" } ] }   (extra lists on the Issues tab; "jql" also works)

Credentials: `FACTORY_JIRA_EMAIL` and `FACTORY_JIRA_TOKEN` (an API token from id.atlassian.com; `start_server.sh` asks for them).
What the factory may change on a ticket is chosen on the Settings page: **Update ticket comments** and **Update ticket status**,
both off until switched on. With comments off, the comment it would have posted is kept as `evidence/<run>/jira-comment.json`.
A tech-debt ticket is created when a person presses "Create the issue" in the Inbox, whatever the two switches say.

Private Maven repositories (needs `"runnerNetwork": "proxy"` and `"buildCaches": {"mvn": "/cache"}`):

    "maven": { "localRepository": "/cache/repository",
               "servers": { "repo-id": { "username": "x", "passwordEnv": "SOME_PACKAGE_TOKEN", "origin": "https://maven.pkg.github.com" } } }

The token is passed to the runner and the agents by name only (`docker run -e NAME`), never by value. `start_server.sh` reads a missing one
from Windows (`scripts/windows_env.sh NAME`). Every host the build downloads from, redirects included, must be in `allowDomains`.
