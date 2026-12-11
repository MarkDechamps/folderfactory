---
title: M3: Container agent adapter and model gateway
type: task
status: closed
assignee: claude-session
blocked_by: [21,27]
---
## Question

Run an agent Node as an ephemeral non-root container executing `claude -p` under a sandbox profile (mounts, egress via proxy), with typed turn results, session resume and the model gateway. Done when: a real tiny Node runs in a container and returns a turn result; killing and resuming works; the agent has no git/tracker/Docker credentials; deterministic tests use the fake `claude` executable.

## Resolution

Built in `factory/src/factory/` (`container_agent.py`, `sandbox.py`, `stream.py`, `gateway.py`, `agent.py`) with 52 new tests (122 in total, all passing; the Docker tests skip when Docker or the `fx-agent:spike` image is missing).

- **Adapter** (`ContainerAgent`): one ephemeral container per agent attempt, built by pure `docker_run_args`: non-root host uid, `--cap-drop ALL`, `no-new-privileges`, read-only root, tmpfs home and `/tmp`, memory/cpu/pids/shm limits, network `none` unless a profile names one, `factory.run` and `factory.node` labels, proxy and gateway env. Mounts are the Workspace (rw), a per-Run `claude-home` config dir (rw), skills (ro); a deny list refuses the Docker socket, `~/.ssh`, `~/.claude`, cloud-credential dirs, `/mnt/*`, and symlinks into them. Credential-looking environment variables (`GITHUB_TOKEN`, `DOCKER_*`, `*_TOKEN`, `ANTHROPIC_*` when a gateway is used, ...) are refused, so the engine's own secrets cannot leak by accident.
- **Typed turn result**: `--json-schema` built from the node's output ports (`done` + `outputs`, `needs_input` + `questions`, `blocked`); `parse_stream` reads the real stream-json shape (fixture captured from a live run), saves the session id the moment the init event arrives (`session.json`), and reports cost, usage windows and a rejected-rate-limit flag with its reset time. Min 6 turns (spike 0).
- **Engine additions**: `NeedsInput` writes `gates/<node>-<n>-in<k>.json`, ends the attempt `interrupted` (no retry burned) and sets `waiting_input`; `answer_input` re-queues. `UsageLimited` pauses as `paused_limit` with `resumeAt`, also without burning a retry. The next attempt of the same activation resumes the saved session with the answers (or a "continue, verify the tree first" prompt after a kill); a lost session falls back to a fresh one.
- **Kill and resume, tested for real**: the engine is SIGKILLed mid-agent; the orphaned container survives (found by label), the janitor `remove_leftovers()` removes it, `recover()` re-queues the Run, and the next attempt resumes the same session id. Timeouts remove the container (`docker rm -f`).
- **Gateway** (`Gateway`): reverse proxy that injects the real key and drops the agent's dummy, forwards SSE incrementally, passes upstream errors, answers 502 when the provider is down, counts requests per Run (token metering for ticket 10 is still to do).
- **Verified without a model**: real Claude Code 2.1.x boots inside the hardened container (read-only root, tmpfs home, non-root), reports `cwd=/work` and a session id, and talks to the gateway. Everything else uses a fake `claude` (`tests/fakeclaude/claude.js`) inside real containers.
- **Not done, needs a decision**: the "real tiny Node against the real model" check. It needs a credential for the model: an API key for the gateway (the compliant path) or an OAuth token passed into the container (grey area, ticket 02/11). I did not copy any credential from this machine. The sandbox network profile (internal network + allowlisting proxy + gateway containers) is built by hand in the spikes; the engine does not yet create those networks and containers itself (M4/M6 setup).
