# Sandbox spikes (ticket 27)

Run on the dev machine: WSL2 + Docker Desktop 29.10.1 (cgroup v2), Claude Code 2.1.341, 2026-12-11. Scripts and images in `factory/spikes/sandbox/` (`egress.sh`, `proxy.py`, `gateway_echo.py`, `Dockerfile.agent`, `playwright_shm.sh`, `Dockerfile.runner`, `socket_proxy.sh`, `sockproxy.py`, `tc_test.py`). Every container, network and image these spikes started was removed afterwards, except the two reusable images `fx-agent:spike` and `fx-runner:spike`. Docker Desktop itself was not running at the start; the spikes started it.

## 1. Proxy-only egress (D4): works

Setup: `docker network create --internal`; an allowlisting CONNECT proxy (`proxy.py`, ~50 lines of asyncio) attached to the internal network and to the default bridge; agent containers only on the internal network with `HTTPS_PROXY` set.

- Direct connection from the internal network: fails (no route). Allowed domain via proxy: 200. Denied domain: the CONNECT gets 403, the client sees a connection failure.
- **DNS**: external names do not resolve from the internal network (`getent hosts example.com` finds nothing). The proxy resolves for the client. This also closes DNS tunnelling as an exfil channel.
- `pip install` as a non-root user works through the proxy (needs only `pypi.org`, `files.pythonhosted.org`).
- **Claude Code in the container**: `npm install -g @anthropic-ai/claude-code` works through the proxy (`registry.npmjs.org`), and `claude` honours `HTTPS_PROXY`: its requests to `api.anthropic.com` appear in the proxy log. It also tries `downloads.claude.ai` (auto-update) and a Datadog intake (telemetry); both were denied without any effect on the run. The agent image sets `DISABLE_AUTOUPDATER=1` and `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` so the allowlist can stay at the model provider only.
- Every request is one log line (ALLOW/DENY host:port), which is the Run log feed for `sandbox_event`s. Domain-level only: no path visibility without TLS interception (accepted in ticket 11).

## 2. Model gateway from the internal network (D5): works, API-key mode

A fake gateway container on the internal network, agent started with `ANTHROPIC_BASE_URL=http://fx-gw:8080` and a dummy key: the agent reached it over plain HTTP with no proxy, `POST /v1/messages?beta=true` with the dummy key in `x-api-key`, retried on the error reply. So the gateway can be an internal-network peer that injects the real key; the agent never holds it and needs no internet route. The agent ran as uid 1001 with a clean home. A real round trip to the provider through a key-injecting gateway was not run (no API key on this machine); spike 0 covered the CLI side and this covers the container side.

## 3. Playwright in a hardened container (D7): works with default settings

Image `mcr.microsoft.com/playwright:v1.49.1-noble` + `playwright@1.49.1`, run as the image's non-root user with `--cap-drop ALL --security-opt no-new-privileges` and Docker's default seccomp profile.

| shm | Chromium sandbox | no-sandbox |
|---|---|---|
| default (64 MB) | OK | OK |
| `--shm-size=1g` | OK | OK |
| `--ipc=host` | OK | OK |

(Load: 8 concurrent pages x 3 rounds, canvases plus 4000 DOM nodes, viewport screenshots, about 1.3 s.) Surprise: **Chromium's own sandbox works** under `--cap-drop ALL` as non-root with the default seccomp profile, so `--no-sandbox` is not needed. An earlier, unrealistic page (twelve 4000x4000 canvases, full-page screenshot) failed or hung in *every* configuration including `--ipc=host`, so that failure is the page's size, not shm. Decision: `--shm-size=1g` as a cheap safety margin, never `--ipc=host` (weaker isolation, no benefit seen). Test runs need a hard wall-clock kill: one run hung for minutes.

## 4. Filtering Docker socket proxy for Testcontainers (D7): works

`sockproxy.py` (~150 lines) is the only thing that mounts `/var/run/docker.sock` (Docker Desktop provides it to containers); the runner gets `DOCKER_HOST=tcp://proxy:2375`. Rules: reads allowed; container and network create are inspected and stamped with `factory.run=<id>`; actions only on containers/networks carrying that label (checked by an inspect); image pulls and creates limited to an allowlist; everything else (build, volumes, swarm, plugins, commit) denied.

- Denied with a clear message: `--privileged`, host bind mounts, `--pid=host`, `--network=host`, `--cap-add`, an image off the allowlist, `docker build`, `docker stop` of a container the run does not own.
- Allowed: a normal run of an allowlisted image; the proxy-added label is visible on the container; its owner can stop and remove it.
- **Testcontainers (Python library) works through it with Ryuk disabled**: container created and started, log-wait strategy, mapped port reachable (`TESTCONTAINERS_HOST_OVERRIDE=host.docker.internal` under Docker Desktop), `exec`, and cleanup on context exit; no labelled container left behind.
- Gotchas found: image names arrive as `docker.io/library/alpine`, so the allowlist must normalise; an `exec` inspect (`GET /exec/<id>/json`) must be allowed; each connection carries one request (`Connection: close`) which clients accept, including streaming/hijacked attach and exec.
- Known gaps: the proxy still lets the runner **list** other containers and images (read leak; fix by forcing a label filter on list calls); Testcontainers *Java* was not run (it uses a different client, docker-java; same API surface, but unverified); containers started by tests publish ports on the Docker Desktop host, so the Run-scoped-network design from ticket 17 needs the runner and its dependencies on one network instead of host ports (to verify in M4); resource limits for containers created through the proxy are not enforced yet (could force `Memory`/`PidsLimit` in the create body).

## 5. Docker Sandboxes `sbx` under WSL (D11 tier T1): not usable here

`sbx` v0.54.1 (update to 0.56.0 available) is installed. `sbx diagnose`: daemon not reachable and **no hypervisor**: `/dev/kvm` does not exist inside this WSL2 distro (nested virtualization is not exposed), so microVM sandboxes cannot start. Two older sandboxes exist for other projects (stopped); untouched. Consequence: on this machine and likely on colleagues' laptops the baseline tier (T0, plain containers) is what runs; T1 needs nested virtualization enabled for WSL (Windows 11, `.wslconfig`, possibly IT policy) or the Windows-native `sbx`, neither tested.

## Consequences for the design

- Tickets 11/16/17 hold as written; D4, D5 and D7 are now verified for the baseline tier on Docker Desktop. Add to D4's agent profile: auto-update and telemetry off, model provider the only allowed domain beyond registries.
- D7: forced resource limits and a label filter on list calls are additions to the socket proxy; Java Testcontainers and the host-port issue stay on the M4 list.
- D11: T1 (`sbx`) is "unavailable until nested virtualization is confirmed"; do not plan on it.
- M3 can proceed on T0: `fx-agent:spike` is the starting image (Claude Code, non-root uid 1001, clean `CLAUDE_CONFIG_DIR`).
