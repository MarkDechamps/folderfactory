---
title: Sandbox spikes: socket proxy, proxy-only network, Playwright container, sbx
type: task
status: closed
assignee: claude-session
blocked_by: []
---
## Question

Timeboxed experiments (parallel to the engine): filtered Docker socket proxy for Testcontainers, proxy-only egress, Playwright in a container (shm settings), Docker Sandboxes (sbx) under WSL. Write results to `../map/research/sandbox-spikes.md`.

## Resolution

All four experiments run on Docker Desktop under WSL2; findings in `../research/sandbox-spikes.md`. Proxy-only egress (internal network + allowlisting CONNECT proxy, DNS closed, Claude Code honours the proxy), the model gateway on the internal network (API-key mode), Playwright in a hardened non-root container (default shm is fine; Chromium sandbox works; use `--shm-size=1g`, not `--ipc=host`) and a filtering Docker socket proxy with Testcontainers (Python, Ryuk off) all work. `sbx` cannot run here: no `/dev/kvm` in WSL, so tier T1 is unavailable. Open items: Java Testcontainers, list-call label filter and forced resource limits in the socket proxy, host-port reachability vs the Run-scoped network (M4).
