---
title: How should Docker Desktop on restricted Windows+WSL laptops be used as the agent sandbox?
type: research
status: closed
assignee:
blocked_by: []
---
## Question

Confirmed: target laptops (Windows, WSL, very limited permissions) have Docker Desktop. From official sources, document how to use it to isolate unattended Claude Code agents and run ephemeral test environments:
- Docker Desktop's own sandboxing features for AI coding agents (e.g. "Docker Sandboxes"): what they are, requirements, how they isolate, whether Claude Code is supported, limits (network policy, file mounts, credentials).
- Plain containers with the WSL2 backend: bind-mount choices (WSL filesystem vs Windows drive, performance and permission pitfalls), network allowlisting, running as non-root, resource limits (.wslconfig, memory/CPU).
- Testcontainers (Java) and Playwright inside or alongside containers: docker-socket access from an agent container and its security implications (Docker-in-Docker, socket mounting, rootless alternatives).
- What a restricted user (no admin) can and cannot do with Docker Desktop (docker-users group, settings locked by admin, licensing notes, enhanced container isolation).
- Fallback if some of this is blocked by IT: what to ask IT for, minimal.
Findings: research/sandbox-options-restricted-wsl.md

## Resolution

Research findings (not yet confirmed by the user): baseline = non-root Linux container started from WSL on Docker Desktop's WSL2 backend, repo kept on the WSL filesystem (not /mnt/c), egress restriction added; Anthropic documents running the permission-skipping mode only inside such a container. Docker Sandboxes (`sbx`, microVM with its own daemon, deny-by-default network, proxy-injected credentials) is a stronger "ask IT" upgrade: needs Windows 11 + Windows Hypervisor Platform (admin); behaviour under WSL UNVERIFIED. Testcontainers from an agent container: mounting the host docker socket is effectively host control (Enhanced Container Isolation blocks it by default); safer = per-sandbox daemon or keep the agent off the daemon and let the engine run tests (four options in the file). Non-admin: per-user Docker Desktop install works, first WSL2 enablement needs admin once; admin-enforced settings can lock things; licence free below 250 employees / US$10M revenue. Several items UNVERIFIED (listed in the file). Full findings: ../research/sandbox-options-restricted-wsl.md
