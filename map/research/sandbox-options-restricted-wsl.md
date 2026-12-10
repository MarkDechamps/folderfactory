# Sandbox options on restricted Windows + WSL laptops (Docker Desktop)

Ticket: tickets/16-sandbox-options-restricted-wsl.md. Researched 2026-12-10.
Sources are official Docker, Anthropic (Claude Code), Testcontainers, Playwright and Microsoft Learn pages; each claim is tagged with its source. Anything not confirmed on a primary page is marked UNVERIFIED.

Sources (S-keys):
- S1 Docker Sandboxes overview: https://docs.docker.com/ai/sandboxes/
- S2 Sandboxes architecture: https://docs.docker.com/ai/sandboxes/architecture/
- S3 Sandboxes security: https://docs.docker.com/ai/sandboxes/security/
- S4 Sandboxes install: https://docs.docker.com/ai/sandboxes/install/
- S5 Sandboxes + Claude Code: https://docs.docker.com/ai/sandboxes/agents/claude-code/
- S6 Docker Desktop Windows install: https://docs.docker.com/desktop/setup/install/windows-install/
- S7 Enhanced Container Isolation (ECI): https://docs.docker.com/enterprise/security/hardened-desktop/enhanced-container-isolation/
- S8 Settings Management: https://docs.docker.com/enterprise/security/hardened-desktop/settings-management/
- S9 Docker Desktop WSL 2 best practices: https://docs.docker.com/desktop/features/wsl/best-practices/
- S10 Microsoft, .wslconfig / wsl.conf: https://learn.microsoft.com/en-us/windows/wsl/wsl-config
- S11 Microsoft, working across file systems: https://learn.microsoft.com/en-us/windows/wsl/filesystems
- S12 Claude Code, sandbox environments: https://code.claude.com/docs/en/sandbox-environments
- S13 Claude Code, dev containers: https://code.claude.com/docs/en/devcontainer
- S14 Testcontainers Java, supported environments: https://java.testcontainers.org/supported_docker_environment/
- S15 Testcontainers, DinD patterns: https://java.testcontainers.org/supported_docker_environment/continuous_integration/dind_patterns/
- S16 Docker rootless: https://docs.docker.com/engine/security/rootless/
- S17 Playwright Docker: https://playwright.dev/docs/docker
- S18 Docker resource constraints: https://docs.docker.com/engine/containers/resource_constraints/

## Summary / recommendation

1. Primary path for the factory: **a plain Linux container run from inside WSL** (Docker Desktop WSL2 backend), non-root user, repo stored on the WSL ext4 filesystem, `--dangerously-skip-permissions` only inside it, with an egress restriction. This is the Anthropic-documented pattern (S12, S13) and needs no admin beyond what Docker Desktop already required.
2. **Docker Sandboxes (`sbx`)** is a stronger (microVM) option and supports Claude Code, but on Windows it needs Windows 11 plus enabling Windows Hypervisor Platform, which needs an elevated prompt (S4). On a no-admin laptop it is probably blocked unless IT has enabled the feature. Treat it as "ask IT" upgrade, not the baseline.
3. Testcontainers needs a Docker daemon. From an agent container this means either mounting the host socket (sibling pattern, effectively root on the Docker VM) or a nested daemon (DinD, last resort) or a per-sandbox daemon (Docker Sandboxes gives one). Pick deliberately; see section 3.
4. Fallback ask list for IT is in section 5 (minimal: confirm WSL2 >= 2.6, per-user Docker Desktop works, optionally enable Hypervisor Platform).

## 1. Docker Desktop's own sandboxing: Docker Sandboxes (`sbx`)

- What it is: "run AI coding agents in isolated environments on your machine or on Docker-managed cloud infrastructure", managed with the `sbx` CLI; local and cloud sandboxes have separate credentials, network policies and lifecycle (S1).
- Standalone: Anthropic describes it as a free standalone Docker product that "does not require Docker Desktop" and runs Claude Code on any host with it installed (S12). `sbx` CLI and local sandbox compute are free, including commercial use; cloud compute is pay-as-you-go (S1).
- Isolation: each sandbox is a microVM, "Full (hypervisor)" isolation versus "Partial (namespaces)" for containers with a shared socket; each sandbox has its own Docker daemon, image cache and packages (S2). Trade-off: higher overhead, a VM plus its own daemon (S2).
- Claude Code supported: yes. `sbx run claude ~/my-project`; API key via `sbx secret set anthropic`, or `/login` OAuth if no key is set (S5).
- Permission mode: runs Claude with `--dangerously-skip-permissions` by default (S5). Host `~/.claude` is not used; only project-level config applies; conversations are lost when a local sandbox is removed unless the session mixin is added (S5). Parallel background agents each need their own worktree or clone (S5).
- File mounts: direct mount via filesystem passthrough, read-write, same absolute path as the host, changes instant both ways (S2, S3). `--clone` mode mounts the repo read-only at `/run/sandbox/source` and the agent works on a private clone (S2). Mountless mode shares nothing (S3). Avoid network-attached storage as workspace (S2).
- Network policy: outbound TCP is proxied through the host with a deny-by-default policy; default allow list includes broad wildcards such as `*.googleapis.com`, so review with `sbx policy ls` and prune; UDP blocked unless the experimental flag is on, ICMP blocked; sandboxes cannot talk to each other (S3). Central policy management by org admins is a separate paid subscription (S1).
- Credentials: a host-side proxy injects auth headers into outbound HTTP; "raw credential values never enter the VM" (S3).
- Inside the VM the agent has full privileges (sudo, private Docker Engine); outside it has no host filesystem beyond the workspace and shared skills store, no host Docker daemon, no direct host network (S3). Review git hooks, CI configs, Makefile and package.json scripts before running agent-modified code; `.git/hooks` do not show in `git diff` (S3). Local stdio MCP servers run on the host and must be treated as trusted (S3).
- Requirements:
  - Windows: Windows 11, 64-bit Intel/AMD. Local sandboxes need Windows Hypervisor Platform, enabled from an elevated PowerShell (`Enable-WindowsOptionalFeature -Online -FeatureName HypervisorPlatform -All`). Per-user install (`winget install -h Docker.sbx`) needs no admin; machine-wide install and enabling Hypervisor Platform do (S4).
  - Linux: Ubuntu 24.04+, KVM enabled and user in `kvm` group; VMs/VDI must support nested virtualization (S4).
  - Login: `sbx login` opens a browser for Docker OAuth; headless uses a personal access token (S4).
  - Cloud sandboxes need no local virtualization, need `sbx` >= 0.45.0 (S1, S4).
- UNVERIFIED: whether `sbx` runs inside a WSL2 distro (the install page does not mention WSL; WSL2 would need nested virtualization and KVM exposed, S4 says nested virt is required for VMs). Test on a target laptop before relying on it.
- UNVERIFIED: whether Docker Sandboxes is still labelled experimental; the pages fetched do not state a maturity label (only upstream-proxy support is called experimental, S2).
- Fit for the factory: strong isolation and credential-proxying are attractive for unattended Runs; blockers are the admin step on Windows and the Windows-native (not WSL) install path, which conflicts with the "engine in WSL" assumption in MAP.md. Cloud sandboxes avoid local virtualization but send work to Docker-managed infrastructure and are a paid, separate product (S1); data-handling implications not assessed.

## 2. Plain containers on the Docker Desktop WSL2 backend

### Anthropic's guidance for unattended agents
- With `--dangerously-skip-permissions` always run inside a container, VM or sandbox runtime so file tools, MCP servers and hooks are inside the boundary; the CLI refuses the flag as root, so run as a non-root user (S12, S13).
- Warning (S13): a dev container does not prevent a malicious project from exfiltrating anything reachable inside the container, including `~/.claude` credentials; use only with trusted repositories; avoid mounting host secrets such as `~/.ssh` or cloud credential files; prefer repo-scoped or short-lived tokens.
- Egress: the reference container uses a default-deny iptables script (`init-firewall.sh`) and needs `NET_ADMIN` and `NET_RAW` capabilities; those are not required for Claude Code itself and you can rely on your own network controls instead (S13). Domain list to allow: Claude Code "Network access requirements" page (https://code.claude.com/docs/en/network-config.md, not fetched in full). The runtime default-denies network and needs `api.anthropic.com` (plus `claude.ai`, `platform.claude.com` for OAuth) (S12).
- Alternative inside WSL2 without Docker: built-in sandboxed Bash tool (bubblewrap + socat) or `@anthropic-ai/sandbox-runtime` (`srt claude`), beta research preview; the Bash sandbox alone is "not sufficient for fully unattended runs" (S12). Native Windows is not supported by the Bash sandbox; use WSL2 or a container/VM (S12).
- Persist auth with a named volume at `~/.claude` plus `CLAUDE_CONFIG_DIR` (S13). Unprivileged containers need `enableWeakerNestedSandbox` if layering the Bash sandbox inside (S12).

### Bind mounts: WSL filesystem vs Windows drive
- Docker: keep source and data in the WSL Linux filesystem, not `/mnt/c`: better bind-mount performance, and containers receive inotify events only for files in the Linux filesystem; run `docker run -v ~/my-project:/sources ...` from a Linux shell (S9).
- Microsoft: for fastest performance store files in the WSL filesystem when working from Linux tools; `/mnt/c/...` works but is slower (S11).
- Permission pitfalls: Windows drives are mounted via DrvFs. Without `metadata`, the `uid/gid/umask/fmask/dmask` options do not apply; default `uid`/`gid` are the WSL default user's (1000), `umask=022`, `fmask/dmask=000` (S10). Files on `/mnt/c` therefore look owned by the default WSL user and do not carry real Linux permissions unless `metadata` is enabled; a non-root container user whose UID differs from 1000 may be unable to write (inference from S10; UNVERIFIED for specific container behaviour). Case sensitivity differs between Windows and Linux (S11).
- Recommendation: clone/worktree into `~/` in the WSL distro, run the container with `--user $(id -u):$(id -g)` (UNVERIFIED as a Docker doc claim; standard Docker flag) so files stay user-owned. Also keeps agent writes off the Windows filesystem.
- Isolation consequence: a read-write bind mount means the agent can modify that code and, with network allowed, leak it (S12). Use a git worktree per Run, mount only that, and review hooks/config (S3 makes the same point for sbx).
- WSL interop: by default WSL can launch Windows executables and appends Windows PATH; `interop.enabled=false` / `appendWindowsPath=false` in `/etc/wsl.conf` disable that (S10). This matters only for agents run directly in the distro, not inside the container.

### Resource limits
- `.wslconfig` at `%UserProfile%\.wslconfig`: `[wsl2]` `memory` (default 50% of host RAM), `processors` (default all), `swap` (default 25% of RAM), `defaultVhdSize` (default 1 TB), `[experimental] autoMemoryReclaim` (default `dropCache`), `sparseVhd`; apply after `wsl --shutdown` and wait ~8 seconds (S10). It is a user-profile file, so a standard user can write it without admin (inference; UNVERIFIED that IT does not lock it). Docker also recommends capping WSL2 VM resources via `.wslconfig` (S9). Note: `.wslconfig` does not apply to `wslc.exe` WSL containers; those have separate settings (S10).
- Per-container: `--memory` (min 6m; `--memory-swap` equal to `--memory` to block swap), `--cpus` (S18). `--pids-limit` is a standard `docker run` flag but not confirmed on the page fetched (UNVERIFIED here). Do not use `--oom-kill-disable` without `--memory` (S18).
- Docker Desktop minimums: 8 GB RAM, virtualization enabled in BIOS/UEFI (S6).

### Network allowlisting in plain containers
- Docker does not provide a domain allowlist for plain containers in the pages fetched. Anthropic's reference is an in-container iptables firewall (S13). Alternatives (internal network + allowlisting proxy sidecar) are common but not documented in the sources above: UNVERIFIED as official guidance.
- Docker Sandboxes does provide a proxy-enforced deny-by-default policy (S3), which is its main advantage over a plain container.

### Non-root
- Run as non-root: required for `--dangerously-skip-permissions` (S12, S13). Playwright's image runs as root by default (disables the Chromium sandbox), which is "may be fine" for trusted e2e code; for untrusted sites use `--user pwuser` plus the provided seccomp profile (S17).

## 3. Testcontainers (Java) and Playwright with an agent container

- Testcontainers auto-detects Docker Desktop on Mac/Windows and Docker on Linux; checks `DOCKER_HOST`, `DOCKER_TLS_VERIFY`, `DOCKER_CERT_PATH` first (S14). Run from inside WSL with Docker Desktop WSL integration, the test JVM sees the daemon without extra config (UNVERIFIED for the specific WSL integration wording; S14 links to a Windows support page not fetched).
- Running the tests inside a container (agent container) has two documented patterns (S15):
  1. Sibling containers ("Docker wormhole"): mount `/var/run/docker.sock` into the test container and mount the source directory at the same absolute path so bind mounts resolve; Testcontainers uses the default gateway IP; on Docker Desktop set `TESTCONTAINERS_HOST_OVERRIDE=host.docker.internal` (S15).
  2. Docker-in-Docker: described as a last resort for some CI environments (S15).
- Security implications:
  - Socket mount: Docker's ECI doc states ECI blocks bind-mounting `/var/run/docker.sock` by default because it would let a container control the Docker Engine; admins can allow exceptions for trusted images (S7). Docker's sandbox comparison rates containers with a shared socket as only "Partial (namespaces)" isolation (S2). Docker Desktop's docs also state docker-users membership grants daemon socket access, equivalent to administrative privilege on the host (S6; that sentence is about the group, but the same reasoning applies to the socket inside a container). Inference: an agent with the socket can start privileged containers or mount host paths visible to the Docker VM, defeating the sandbox. UNVERIFIED as a single quoted statement on a Testcontainers page (S15 did not include security warnings).
  - With ECI on, containers run under Sysbox with user namespaces; nested Docker inside such a container is, per Docker, the supported safer path (S7 says Sysbox runtime is used and socket mounts blocked; the explicit "Docker-in-Docker is supported under ECI" claim was not on the page fetched: UNVERIFIED).
  - Rootless Docker (daemon and containers as a non-root user in a user namespace) mitigates daemon/runtime vulnerabilities; needs `uidmap`, 65,536 subuids/gids, systemd lingering, `DOCKER_HOST=unix:///run/user/<UID>/docker.sock` (S16). Setting up inside a WSL distro needs `sudo` in the distro, which may or may not be available (UNVERIFIED). Testcontainers with rootless Podman: `TESTCONTAINERS_RYUK_DISABLED=true` (S14).
  - Docker Sandboxes avoid the problem: the agent gets its own Docker daemon in the microVM, with no access to the host daemon (S2, S3). Best isolation for Testcontainers if available.
- Playwright: use `--init`, `--ipc=host` for Chromium (otherwise OOM crashes); the image is meant for testing and discouraged for untrusted websites (S17). Playwright can run in the same agent container (add browsers) or as a sibling; no first-party guidance on the combination found (UNVERIFIED).
- Design options for the factory (derived, not from a single source):
  - A. Agent container without socket; run test/e2e infrastructure on a Run-scoped docker network launched by the engine (outside the agent container) and expose only ports. Agent cannot start containers itself.
  - B. Agent container with socket (sibling). Simplest for Testcontainers, weakest isolation; only for trusted repos.
  - C. Docker Sandboxes (own daemon). Strongest; admin/Windows constraints (section 1).
  - D. Agent writes code but a separate non-agent script (the engine) runs the Testcontainers test phase. Keeps unattended agent away from the daemon; costs the in-loop fast feedback.

## 4. What a restricted (non-admin) user can and cannot do

- Installation: all-users installs need admin for install and update; after that Docker Desktop can be used without admin, though some actions still need elevation. Per-user install (`"Docker Desktop Installer.exe" install --user`, `%LOCALAPPDATA%\Programs\DockerDesktop`) needs no admin, supports only the WSL 2 or Docker VMM backends, no Windows containers; switching modes means uninstall/reinstall (S6).
- Enabling WSL 2 for the first time on a machine is a one-time operation needing admin (S6). Windows Server service (LanmanServer) must be Automatic; WSL >= 2.1.5; Windows 10 22H2 / 11 23H2+ Pro/Enterprise/Education; 8 GB RAM (S6).
- `docker-users` group: only needed for all-users installs where the admin and user accounts differ, and only for Windows containers or Hyper-V VM management; not required for Linux containers on the WSL2 backend. Adding a user needs an elevated `net localgroup docker-users <user> /add`. Membership grants access to the daemon socket, equivalent to administrative privileges on the host (S6).
- UAC prompts: IT can use `--always-run-service` so elevated actions do not prompt (S6).
- Settings locked by admin: Settings Management enforces settings (proxy, network, container isolation, registry access, resource limits, security) that "override user-defined configurations and can't be modified by developers", shown grayed out; delivered via `admin-settings.json` or Docker Home policies; requires enforced sign-in and a verified organization domain (S8). Registry Access Management can restrict which registries the user can pull from (referenced S7). Consequence for the factory: pulling the base image and `npm`/Maven downloads may be restricted by IT; test on a target laptop.
- Licensing: Docker Desktop is free for small businesses (fewer than 250 employees and under US$10M revenue), personal, education and non-commercial open source use; larger organisations need a paid subscription; the user must accept the Subscription Service Agreement or it will not run (S6). The `sbx` CLI is free including commercial use (S1).
- Enhanced Container Isolation: runs containers with Sysbox and user namespaces (root in container maps to unprivileged user in the VM), blocks privileged containers from changing VM settings, blocks sharing host PID/network namespaces and mounting sensitive VM files, blocks mounting the Docker socket unless admin allows it per trusted image; needs WSL 2.6+ (kernel >= 6.3.0); protection varies by Docker Desktop version (S7, S9). Subscription requirement: not stated on the ECI page (UNVERIFIED; Docker markets it as part of Docker Business hardened features, not confirmed here). Whether a non-admin user can enable ECI themselves: it is controlled via Settings Management in managed setups (S7, S8); UNVERIFIED for unmanaged installs. ECI only affects containers, so it complements but does not replace a non-root agent user and egress control.

## 5. Fallback: what to ask IT for (minimal)

Ordered by value. Each item cites why.
1. Confirm Docker Desktop is installed with the WSL2 backend, WSL >= 2.1.5 (>= 2.6 if ECI wanted); run `wsl --version` and `docker info` (S6, S7). No admin ask if already true.
2. Confirm outbound HTTPS to the domains the agent needs (Anthropic API, and the package registries / Git host / tracker used) is allowed through any corporate proxy or firewall; a domain list is on https://code.claude.com/docs/en/network-config.md (S12, S13).
3. Confirm Docker Desktop Settings Management (S8) does not block: pulling from Docker Hub or the registry hosting the base image, resource limits (so `.wslconfig` and Docker memory settings can be chosen), and bind mounts from the WSL filesystem. If ECI is enforced and blocks the socket, request a documented exception only if socket-sibling Testcontainers is chosen (S7).
4. Optional upgrade: enable Windows Hypervisor Platform (elevated, one time) and allow per-user `winget install Docker.sbx` on Windows 11, so Docker Sandboxes can be used (S4). Ask for this only if the microVM isolation is wanted; verify that WSL cohabitation works first (UNVERIFIED).
5. Optional: permission to `sudo` inside the WSL distro (for apt packages like `bubblewrap`, `socat` if using the built-in sandbox / `srt`, S12) or confirmation that these can be preinstalled.
6. If the daemon socket is a concern and rootless is wanted: `uidmap` plus subuid/subgid ranges inside the distro (S16).
7. If none of the above is possible: fall back to the Anthropic sandbox runtime (`srt claude`) or built-in Bash sandbox inside WSL2, which need no Docker (S12), accepting weaker isolation (no kernel boundary; Bash sandbox alone insufficient for unattended Runs, S12) and no ephemeral container environments; then ephemeral env must be provided another way (e.g. CI) - open question.

## Open questions / UNVERIFIED roll-up

- `sbx` inside WSL2 vs Windows-native only; whether the Windows Hypervisor Platform step is already enabled on target laptops.
- Subscription tier required for ECI and Settings Management (pages fetched do not say).
- Behaviour of a non-root container user on `/mnt/c` bind mounts (derived from DrvFs option docs, not tested).
- Official network-allowlist pattern for plain containers other than the iptables script.
- Whether ECI supports nested Docker/Testcontainers inside an agent container.
- Rootless Docker inside the user's WSL distro without sudo.
- Docker Sandboxes maturity label (experimental vs GA).
- Test everything above on one real target laptop; none of it was executed in this research.
