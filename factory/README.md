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
