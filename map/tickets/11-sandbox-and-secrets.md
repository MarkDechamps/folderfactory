---
title: How are AFK agents sandboxed and given secrets?
type: grilling
status: closed
assignee: claude-session
blocked_by: [02, 16]
---
## Question

Container boundaries, worktree mounts, network allowlist, per-project secret injection, what agents may never touch.


## Resolution

PROVISIONAL: resolved on recommended answers while the user was AFK; user review pending.

Principle: an AFK agent is untrusted code with a model attached. Nothing derived from a Workspace ever executes outside a container, the agent holds no credential worth stealing, and everything privileged (git push, tracker, secrets, Docker daemon) is done by the engine, which is the only trusted component and runs in WSL.

**D1. Isolation unit.** One ephemeral container (`docker run --rm`) per agent Node execution, from a per-Project image built in project setup (stack-detected JDK/Maven/Node plus `claude`, git; non-root user with the WSL user's uid; image pinned by digest; agents never build images). Session continuity across Nodes/Gates via a per-Run `CLAUDE_CONFIG_DIR` volume kept in the Run records, never the host `~/.claude`. Hardening: `--cap-drop ALL`, `no-new-privileges`, read-only root fs plus tmpfs, `--memory/--cpus/--pids-limit`, wall-clock timeout from the Node budget. `--dangerously-skip-permissions` is used, but only inside this container. Containers/networks carry label `factory.run=<id>`; a janitor removes leftovers at engine start.

**D2. Mounts (allowlist, nothing else).** Read-write: the ticket's Workspace change repos and a Run scratch/output dir (Memory file, evidence). Read-only: reference repos, the Node's selected skill/agent files. Workspace change repos in the sandbox are self-contained local clones (hardlinked from the cache), not worktrees, so no shared gitdir is mounted. Workspaces live on the WSL ext4 filesystem; the engine refuses `/mnt/c`. Never mounted: host home, `~/.ssh`, `~/.claude`, `.git` credentials, Project home secrets/DB/Run records of other Runs, the Docker socket, any Windows drive.

**D3. Git and tracker belong to the engine.** The agent has no git push token and no tracker token. The engine fetches ticket text, pushes the branch, opens the PR and publishes evidence (tickets 03/14). It pushes with a clean config (`GIT_CONFIG_GLOBAL/SYSTEM=/dev/null`, `core.hooksPath` empty) and resets `.git/hooks` and `.git/config` after every agent Node, because `.git/hooks` do not show in diffs. Ticket text, PR comments and repo content are untrusted input (prompt injection); the missing credentials and the egress allowlist are the mitigation.

**D4. Network.** Agent containers sit on a Docker `--internal` network whose only peer is an engine-managed allowlisting forward proxy (CONNECT by domain; no `NET_ADMIN`/iptables). Allowlist is per Node profile: agent = model provider + the Project's package registries; Review = model provider only; runner = none at test time (dependencies are warmed into a shared cache volume by workspace setup, which the engine runs with registry access). WebFetch/WebSearch tools are disabled unless a Node opts in with a domain list. Tracker and git hosts are never on an agent allowlist. The proxy logs every request to the Run log. A denied domain that makes a Node fail raises a batched Gate question ("allow X for profile Y?"); approval is recorded in `flow.decisions.json`. Registries remain a theoretical exfil channel; accepted and logged.

**D5. Model credential via a gateway, not an env var.** Default (API-key billing, the compliant path from ticket 02): an engine-run model gateway on the internal network holds the key and injects the auth header; containers get `ANTHROPIC_BASE_URL=http://gateway` and a dummy key. No TLS interception needed, and the gateway is also the metering point for ticket 10 (cost per Node/Run). Subscription OAuth (user's explicit choice, grey area): the token is passed to agent containers as env only, flagged "exposed to agent" in the UI. Other providers for Review nodes get the same gateway treatment. A stray `ANTHROPIC_API_KEY` in the engine environment is stripped unless mode is API-key.

**D6. Project secrets: by reference, resolved late, scoped by profile.**
- `project.json` declares secrets: `{name, kind: test|dev (production credentials unsupported), scope: [profiles], delivery: env|file, agent_visible: false}`. Flow settings, prompts, bundles, Memory files and tracker comments contain only `secret:<name>` references, never values.
- A `SecretProvider` interface in the engine; default provider = per-user file outside Project home and outside any bundle (`~/.config/factory/<project>/secrets`, mode 0600), filled through a write-only web form (values never echoed back); also `env` provider; vault/1Password later. 
- Resolution happens at container start: env var, or tmpfs file `/run/secrets/<name>` for file delivery. Default scope is runner/script Nodes (tests, deploy, smoke); agent Nodes get none unless the declaration sets `agent_visible: true`, shown as a warning.
- Redaction: the engine scrubs exact secret values (and base64/URL-encoded forms) from logs, stream-json, evidence and anything sent to UI/tracker before persistence. A secret/pattern scan of the diff and evidence bundle runs before push; a hit blocks the push and raises a Gate. Bundle export fails if it finds a value; the export carries declarations only, colleagues enter their own values at setup.
- Prefer generated or fake credentials (Testcontainers generates its own DB passwords).

**D7. Testcontainers and Playwright (extends ticket 16 option A/D).** The agent container never sees a Docker daemon. Fast feedback (unit tests, lint, compile) runs inside the agent container. Integration/e2e proof runs in the Flow's Test/e2e Nodes, which are engine-executed script Nodes in a separate non-root *runner* container on a Run-scoped network, so the TDD loop is implement -> test -> loop in the Flow (no extra channel). The runner reaches Docker only through a filtering socket proxy (engine-run) that rejects privileged, host network/pid, host bind mounts, extra caps and devices, forces the `factory.run` label, and restricts images to registries on the Project allowlist; Ryuk is disabled (`TESTCONTAINERS_RYUK_DISABLED=true`, as it needs the raw socket) and the engine removes labelled resources at Run end. Playwright runs in the runner (browsers baked into the image, non-root, `--shm-size`, seccomp profile) against the ephemeral environment on the Run-scoped network. Feasibility of the socket proxy with Testcontainers is UNVERIFIED and gets a spike; if it fails, fall back to the sbx tier below or to engine-run tests for trusted repos only.

**D8. Everything Workspace-derived runs in a container.** Script Nodes (including retro-generated automation scripts, which are AI-written), build, test and deploy steps run in containers by profile; only engine built-ins (git, tracker adapters, proxy/gateway, janitor) are trusted host code. Skill files and scripts are mounted read-only into agent containers; Retro Nodes get a read-write mount of a project-home working copy on a branch, validated by replay tests (ticket 09).

**D9. Protected paths and post-Node checks.** After each agent Node the engine, before anything else: resets `.git/hooks`/`.git/config`; flags changes to `.github/workflows/**`, CI config, Dockerfiles, dependency manifests with new registries, and secret-looking files; flagged changes force the security Review node to look at them and can be configured to open a Gate. Sandbox events (denied egress, flagged path, secret-scan hit, OOM/timeout) are written to the Run log as `sandbox_event` records for the UI and retros.

**D10. Profiles and policy.** The sandbox is a closed set of profiles (`agent`, `review`, `runner`, `script`), each defining network allowlist, mounts, secret scope and limits; a Node references a profile and may only narrow it. Project policy is the ceiling. Any change that widens a profile (new domain, new secret scope, `agent_visible`) is a creator-confirmed change; retros and the Process button may propose it but never apply it silently. Flow node `settings` carry `sandbox: {profile, ...narrowing}` (to be added to ticket 06's schema).

**D11. Tiers and degraded mode.** T0 baseline (every machine): D1-D10 on plain containers, Docker Desktop WSL2 backend, Docker socket never mounted into agent containers. T1 upgrade when IT allows (Windows Hypervisor Platform, `sbx`; WSL cohabitation UNVERIFIED): microVM per Run with its own daemon and proxy-injected credentials, giving agents safe in-loop Testcontainers; the engine's sandbox adapter has the same profile interface. T2 no usable container runtime: AFK Runs are refused (not run on the host); only attended mode with Gates per tool call is offered. Project setup checks the tier and reports precisely what IT must provide (ticket 16 ask list).

**Out of this ticket / follow-ups:** concurrency and port/resource isolation across parallel Runs (map Not-yet-specified); retro-script replay sandboxing details (ticket 09); how the engine surfaces secret entry in the UI (ticket 12/08).

**Spikes needed (before reliance):** (1) Testcontainers through a filtering Docker socket proxy under Docker Desktop WSL2 without Ryuk; (2) Claude Code against a header-injecting `ANTHROPIC_BASE_URL` gateway, including streaming and the OAuth-vs-API-key behaviour; (3) `--internal` network plus CONNECT proxy for Maven/npm/Claude from a container on a locked-down laptop; (4) Playwright `--shm-size` vs `--ipc=host`; (5) `sbx` inside WSL2.
