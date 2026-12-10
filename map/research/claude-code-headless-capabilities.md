---
ticket: tickets/02-claude-code-headless-capabilities.md
researched: 2026-12-10
sources: official Anthropic docs (code.claude.com, support.claude.com) only
---
# Claude Code headless / Agent SDK capabilities for the Factory

Terms follow GLOSSARY.md (Run, Node, Gate, Review, Skill file, Memory file). Doc pages are cited as `[page]`; base URL `https://code.claude.com/docs/en/` unless noted. Version numbers are as stated in the docs (current CLI is around v2.1.3xx).

## TL;DR for design

1. `claude -p` (a.k.a. Agent SDK via CLI) is a fully scriptable, non-interactive agent loop. Use `--output-format stream-json` or `json`; every `result` carries `session_id`, `total_cost_usd`, `modelUsage`, `permission_denials`. [headless]
2. Model is chosen per invocation (`--model`), so each Node = one `claude -p` process with its own model, effort, tool allowlist, budget and turn cap. Review Nodes get a different `--model` plus `--agents`/skill files. [cli-reference]
3. Sessions are resumable by ID (`--resume`) across processes and directories; this is the mechanism behind "pause, write Memory file, resume". [headless]
4. Subscription usage windows (5-hour, 7-day) are readable programmatically only via (a) the `rate_limit_event` stream message (status/resetsAt/utilization) and (b) the status line JSON `rate_limits`. There is no documented standalone usage API for subscriptions. [typescript SDK, statusline]
5. Biggest risk: subscription auth in a "factory" is policy-grey (see Auth section), and `--bare` (recommended for scripts) refuses OAuth/subscription credentials.

## 1. Non-interactive runs

- `claude -p "<prompt>"` runs once and exits; exit code 0 on success, non-zero on failure. Failures inside the run (e.g. missing auth) print as the result on stdout. SIGTERM gives exit 143 and records no result for the in-flight turn; SIGINT ends the turn cleanly. [headless]
- Stdin piping works (cap 10 MB). [headless]
- Output formats (`--output-format`): `text` (default), `json` (single object with `result`, `session_id`, usage/cost metadata), `stream-json` (NDJSON events; needs `--verbose`; add `--include-partial-messages` for token deltas). `--input-format stream-json` allows multi-turn input over stdin in one process. [headless, cli-reference]
- Structured output: `--json-schema '<schema>'` with `--output-format json` yields a `structured_output` field; field absent if Claude declined/failed, so check presence. Useful for Gate/branch Nodes that must emit machine-readable verdicts. [headless]
- Stream events relevant to the engine: `system/init` (model, tools, MCP servers, plugins, `plugin_errors`, `mcp_server_errors`), `system/api_retry` (retry attempts, error category incl. `rate_limit`), `permission_denied`, `rate_limit_event`, final `result`. Subagent messages carry `parent_tool_use_id`. [headless, agent-sdk/typescript]
- Guards: `--max-turns N` and `--max-budget-usd X` (print mode only). Budget is checked against a client-side estimate and "spend can pass the cap, so leave headroom"; subagent spend counts. Result subtypes on stop: `error_max_turns`, `error_max_budget_usd`, `error_during_execution`, `error_max_structured_output_retries`. [cli-reference, agent-sdk/typescript SDKResultMessage]
- Background work: a `-p` run waits for background commands/subagents/Monitor watches before exiting (default 10 min idle cap, `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS`). A subagent's long command can move to background at its timeout and the run may exit 0 before it finishes; raise `BASH_DEFAULT_TIMEOUT_MS`. [headless] Design implication: long test/build commands in a Node should be foreground with a raised timeout, or run by the engine as script Nodes instead.
- Prompts can start with `/skill-name` (user-invoked skills and custom commands work in `-p`). Only the first skill in a line runs; terminal-only built-ins (`/login`) are unavailable. `/model x`, `/effort x`, `/config k=v` accept arguments. [headless, skills]
- SDK alternative: Python (`claude-agent-sdk`) and TypeScript packages wrap the same Claude Code binary and add callbacks (`canUseTool`, hooks, `getContextUsage()`), native message objects, `abortController`. For a Python engine, the Python SDK is the natural fit; the CLI is the fallback for other languages. [agent-sdk/overview]

## 2. Per-run (per-Node) model selection

- `--model <alias|full-id>` (aliases `sonnet`, `opus`, `haiku`, `fable`, or full name). Overrides the `model` setting and `ANTHROPIC_MODEL`. `--effort low|medium|high|xhigh|max|ultracode` sets reasoning effort. `--fallback-model a,b` gives an ordered chain when the primary is overloaded/unavailable (note: this is for availability, not for limit exhaustion; see section 6 for the Factory rule of waiting). [cli-reference]
- SDK equivalent: `options.model`. [agent-sdk/typescript]
- Subagent model resolution order: per-call `model` param > subagent definition `model` field > `CLAUDE_CODE_SUBAGENT_MODEL` env > parent's model. `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1` forces one model for all subagents. [sub-agents]
- Provider-agnostic claim in MAP: Claude Code itself targets Anthropic, Bedrock, Vertex ("Agent Platform"), Foundry and LLM gateways via `ANTHROPIC_BASE_URL`/provider env vars. Non-Claude providers are not covered by these docs; a different-vendor Review Node would need a different runner (out of scope of this ticket). [authentication, cli-reference]

## 3. Loading Skill files and agent files

- Skill = directory with `SKILL.md` (YAML frontmatter + markdown). Locations: enterprise managed, `~/.claude/skills/`, project `.claude/skills/`, nested `<subdir>/.claude/skills/`, `--add-dir` directories, plugins. Precedence enterprise > personal > project. Frontmatter: `name`, `description`, `disable-model-invocation`, `user-invocable`, `allowed-tools`, `disallowed-tools`, `model`, `effort`, `context: fork`, `agent`, `paths`, `hooks`. [skills]
- Headless loading: without `--bare`, `claude -p` auto-discovers skills, subagents, hooks, MCP servers, CLAUDE.md and auto memory from the working directory and `~/.claude`, same as interactive. [headless]
- `--bare`: skips all auto-discovery for fast, deterministic starts; you then inject context explicitly: `--append-system-prompt[-file]`, `--settings`, `--mcp-config`, `--agents <json-or-file>`, `--plugin-dir`. Skills in `--add-dir` still load. Claude gets only Bash, file read and file edit tools. Docs say `--bare` will become the default for `-p`. [headless, cli-reference]
- Subagent (agent file) format: Markdown with frontmatter, required `name`, `description`; optional `tools`, `disallowedTools`, `model`, `skills` (preloads skill content), `permissionMode`, `mcpServers`, `hooks`, `maxTurns`, `memory`, `effort`, `isolation: worktree`. Locations by precedence: managed > `--agents` CLI (session only) > `.claude/agents/` > `~/.claude/agents/` > plugin. In `-p`, `--agents` can be a JSON file path (v2.1.281+). [sub-agents, cli-reference]
- Factory implication: a Review Node can be `claude -p --bare --model <other> --agents reviewer.json --append-system-prompt-file review-skill.md` so the reviewer's skill/agent files are exactly what the flow specifies, independent of the target repo's `.claude/`. Lesson/Skill retros edit those files in git; `skills` frontmatter and `/skill-name` prompts give deterministic loading. Unrecognised frontmatter fields are silently ignored, so lint them. [skills, sub-agents]
- Security note: without `--bare`, `-p` runs the target repo's `.claude/settings.json` hooks and `.mcp.json` servers with no trust dialog, and applies a project skill's `allowed-tools`. A Factory pointed at arbitrary repos should use `--bare` or `--setting-sources` to restrict what repo config executes. [headless, skills]

## 4. Permissions and sandboxing

- Permission modes (`--permission-mode`): `default`/`manual`, `acceptEdits`, `plan`, `auto` (classifier reviews actions), `dontAsk` (deny anything that would prompt), `bypassPermissions` (= `--dangerously-skip-permissions`). Since v2.1.302, `-p` starts in Manual mode if nothing sets a mode, and calls needing approval are denied unless a `PermissionRequest` hook or `--permission-prompt-tool` approves. [headless, cli-reference]
- `--allowedTools` / `--disallowedTools` (permission-rule syntax, e.g. `Bash(git commit *)`); `--tools` restricts the available built-in set; `--permission-prompts none` (v2.1.259+) denies anything unresolved so unattended runs never hang. Denials are reported in stream `permission_denied` events and `result.permission_denials`. [headless, cli-reference]
- Unattended guidance: `--dangerously-skip-permissions` must be run inside a container, VM or the sandbox runtime; refuses to start as root on Linux/macOS. Auto mode is a per-action classifier, not an isolation boundary, so isolation still adds defense in depth. [sandbox-environments]
- Built-in Bash sandbox: opt-in; Linux/WSL2 use bubblewrap + socat (`apt install bubblewrap socat`), macOS Seatbelt; off by default; native Windows unsupported (WSL2 is fine, matching the MAP's "WSL"). Default writes: working dir + temp; reads: most of machine except credential dirs (`~/.ssh`, `~/.aws`, ...); network via proxy with `allowedDomains` (empty by default). It wraps only shell commands, not Read/Edit/WebFetch, hooks or local MCP servers. Key settings: `sandbox.enabled`, `failIfUnavailable`, `allowUnsandboxedCommands: false`, `filesystem.allowWrite/denyRead`, `network.allowedDomains`, `strictAllowlist`. Settable via `--settings` or SDK `sandbox` option. [sandboxing, agent-sdk/typescript]
- Sandbox in `-p`: credential locations are hidden by default (v2.1.341+); the unsandboxed-retry escape hatch is denied when nobody can approve. Add paths via `sandbox.filesystem.allowRead`. [headless]
- Containers: bubblewrap fails in unprivileged containers (`Can't mount proc`); `enableWeakerNestedSandbox: true` works around it but only when the outer container already isolates. Docker-in-sandbox, rootless Podman and Chromium need `excludedCommands`/`allowNestedUserNamespaces` (weakens boundary). Ubuntu AppArmor may block user namespaces. [sandboxing]
- Container options: Anthropic's reference dev container (default-deny iptables firewall), custom Docker/OCI image, VM/microVM (Docker Sandboxes), or `srt claude` (`@anthropic-ai/sandbox-runtime`, beta) which wraps the whole process. The docs call the Bash sandbox alone "not sufficient for fully unattended runs"; put the whole Claude Code process in the container. [sandbox-environments, devcontainer]
- Factory implication: one container per Run (git worktree mounted writable, default-deny egress with allowlist for the Anthropic API, package registries, GitHub), `--permission-mode` per Node (`dontAsk` + explicit allowlist for Review Nodes, `acceptEdits`/`auto` for implement), Bash sandbox optionally layered with `enableWeakerNestedSandbox`.

## 5. Session resume and state

- `--continue` (most recent in cwd) and `--resume <id|name|path-to-.jsonl>`; `--session-id <uuid>` lets the engine pick the ID up front; `--fork-session` branches; `--name` names sessions; `--no-session-persistence` disables saving (print mode). Session lookup spans all projects and git worktrees on the machine; transcripts are `.jsonl` files on disk. [cli-reference, headless]
- Resumed runs report the whole conversation's cumulative cost; `--max-budget-usd` counts only the new call's own spend. A SIGTERM-interrupted turn is left unfinished on resume unless `CLAUDE_CODE_RESUME_INTERRUPTED_TURN=1`. [cost-tracking, headless]
- Compaction in `-p` uses an `auto` window tuned per model. [headless]
- Factory implication: session resume restores model context, but the Factory's Memory file (state, decisions, next steps) remains the durable, model-agnostic record; it also survives a model switch between Nodes, which a session transcript does not cleanly do. Persist `session_id` per Node in run state. Transcripts live under `~/.claude/projects/`, so the container must mount/persist `~/.claude` (or `CLAUDE_CONFIG_DIR`) to resume across container restarts. [sessions, authentication]

## 6. Reading usage and limit windows programmatically

What is documented:

| Signal | Where | Content |
|---|---|---|
| `result.total_cost_usd`, `modelUsage{model: tokens, costUSD, costBasis}`, `usage` | `json`/`stream-json` result | Per-run spend estimate and per-model tokens; `usage` excludes subagents, use `modelUsage`. Client-side estimate, "not a billing statement". [cost-tracking, agent-sdk/typescript] |
| `rate_limit_event` | stream message (`SDKRateLimitEvent`) | `rate_limit_info.status` = `allowed` / `allowed_warning` / `rejected`; `resetsAt` (number); `utilization` (number); `errorCode: "credits_required"` when a subscription's included usage is exhausted; `canUserPurchaseCredits`, `hasChargeableSavedPaymentMethod`, `overageEnabled` (v2.1.181 / v2.1.295+). [agent-sdk/typescript] |
| status line stdin JSON `rate_limits.five_hour` / `seven_day` | status line command | `used_percentage` (0-100) and `resets_at` (Unix epoch seconds). Present only for claude.ai Pro/Max/Ultra, only after the first API response, each window independently optional. [statusline] |
| `system/api_retry` | stream | `error` category incl. `rate_limit`, `retry_delay_ms`. [headless] |
| `/usage` (as prompt in `-p`) | slash command | Plan usage bars (5h/weekly) plus session cost; computed from local history for attribution, so other devices/claude.ai excluded; may be rate limited ("Showing last-known usage"). Sending `/usage` or `/context` as a prompt returns output as an assistant message. [costs, agent-sdk/typescript] |
| `Query.getContextUsage()` | SDK | Context-window tokens, not plan limits. [agent-sdk/typescript] |
| OpenTelemetry metrics | env config | Token/cost metrics for any setup. [costs -> monitoring-usage] |
| Console Cost page / Claude Code Analytics API (Admin key) | API orgs | Authoritative API spend. [costs] |

Facts about the limits themselves: Pro and Max have a five-hour session limit and a weekly limit (Max also a separate weekly limit for Fable); shared across claude.ai and Claude Code; wrap-up allowance lets the current step finish ("Usage limit reached · wrapping up"); extra usage credits are opt-in. Hitting a limit is shared across all models in the window, except model-family-specific messages (Opus/Sonnet) where another family still works. Interactive Claude Code (v2.1.234+) can wait for the reset and auto-continue (`autoContinueAtUsageLimit`); behavior of this in `-p` is not documented in the pages read. [support.claude.com article 11145838, costs, errors]

What is NOT documented (gaps, treat as unverified):
- No official REST endpoint for subscription window usage. `/usage` fetches it internally and can itself be rate limited.
- The exact exit code / `is_error` / `api_error_status` shape of a `claude -p` run that hits a subscription limit. The errors page lists the messages ("You've hit your session limit", "weekly limit", "Opus limit", "Sonnet limit") but the section body was not retrievable in this pass. Verify empirically (run near a limit, inspect `result` JSON and exit code).
- Whether `rate_limit_event` fires proactively at all utilisation levels or only on warning/rejection ("emitted when the session encounters a rate limit" per the doc). Plan the usage script to poll via a cheap `claude -p "/usage"` or parse stream events, and record both.

Factory implications:
- The usage script can combine: per-Run `modelUsage` cost (API-key mode spend tracking), `rate_limit_event.resetsAt` to know when a blocked strong-model Node may retry (supports the MAP rule "wait for the limit reset, never downgrade"), and a status-line command sink that writes `rate_limits` to a file for the engine to read.
- On `status: rejected`, pause the Run: write the Memory file, schedule a resume at `resetsAt`, resume with `--resume <session_id>`.
- Do not use `--fallback-model` for limit exhaustion; it is documented for overload/unavailable models, and the MAP forbids silent downgrades for strong-model nodes.

## 7. Subscription vs API implications

- Auth precedence (highest first): cloud-provider env, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_API_KEY` (in `-p` always used if present), `apiKeyHelper`, `CLAUDE_CODE_OAUTH_TOKEN`, Anthropic profile/federation, then `/login` subscription OAuth. A stray `ANTHROPIC_API_KEY` silently switches billing from subscription to API charges. [authentication, support article]
- Headless subscription auth: `claude setup-token` prints a one-year OAuth token for `CLAUDE_CODE_OAUTH_TOKEN` (needs Pro/Max/Ultra/Team/Enterprise; cannot do Remote Control or claude.ai connectors). Credentials otherwise live in `~/.claude/.credentials.json` (Linux, mode 0600) or `CLAUDE_CONFIG_DIR`. In containers, inject the token via env or mount the config dir. [authentication]
- `--bare` does not read OAuth tokens, keychain or `CLAUDE_CODE_OAUTH_TOKEN`; it needs `ANTHROPIC_API_KEY` or `apiKeyHelper`. So the recommended deterministic script mode and subscription billing are mutually exclusive; with a subscription, omit `--bare` and instead constrain with `--setting-sources`, `--settings`, `--tools`, explicit `--agents`. [headless, authentication]
- Cost visibility differs: API/Console mode gives per-token billing and the Console Cost page; subscription mode has no dollar metering (usage inside the seat allowance isn't metered in dollars), only window utilisation. `total_cost_usd` is a list-price estimate in both. [costs, cost-tracking]
- Limits shared with chat: Factory Runs and the user's interactive Claude/Claude Code use draw from the same 5-hour/weekly windows (and a long AFK Run can starve interactive work). Parallel Runs multiply burn; agent teams ~7x tokens. [support article, costs]
- Policy flag: the Agent SDK page states "Unless previously approved, Anthropic does not allow third party developers to offer claude.ai login or rate limits for their products, including agents built on the Claude Agent SDK. Use the API key authentication methods." The Factory is single-user (the user running their own Claude Code), which is not offering login to others, but the docs do not explicitly bless automating a personal subscription from a custom orchestrator. Treat subscription-driven automation as supported-by-CLI but ambiguous-by-policy; confirm against the Consumer/Commercial terms (not read here) or plan for API-key billing as the compliant path. Agent SDK use is governed by Commercial Terms. [agent-sdk/overview]
- Branding rule if ever shown to others: do not label the product "Claude Code". [agent-sdk/overview]
- API key rate limits: Console workspace and org TPM/RPM apply; docs give per-user TPM recommendations for teams (e.g. 1-5 users: 200k-300k TPM, 5-7 RPM). Prompt caching is on automatically; `ENABLE_PROMPT_CACHING_1H` extends TTL for API-key users (5 min default), while subscription users get 1h TTL within included usage. [costs, cost-tracking]

## 8. Other facts useful to the Factory design

- Worktrees: `--worktree/-w <name>` starts a session in `.claude/worktrees/<name>`; subagent frontmatter `isolation: worktree`. Resume search covers git worktrees. [cli-reference, sub-agents]
- Hooks (PreToolUse, PermissionRequest, SessionStart, SessionEnd, etc.) run in `-p` unless `--bare`; SDK hook callbacks give engine-side interception (e.g. enforce TDD red-first, log tool use). [headless, agent-sdk/overview]
- MCP: `--mcp-config` file/JSON; in `-p` it waits up to `MCP_TIMEOUT` (30 s) for servers; check `mcp_server_errors` in `system/init` to fail fast. [headless]
- Prompt-injection/data note: prompts and files read are sent to the API regardless of sandbox. [sandbox-environments]

## 9. Open questions to close empirically (cheap spikes)

1. `claude -p` at/after a subscription limit: exit code, `is_error`, `result` text, presence of `rate_limit_event` with `resetsAt`.
2. Does `claude -p "/usage"` work headless and what is its parseable shape; how often is it rate limited.
3. Status-line command in `-p` runs: does it fire (it is documented as a TUI feature) or must the engine rely on `rate_limit_event` only.
4. bubblewrap inside the chosen WSL2 container (needs `enableWeakerNestedSandbox`?) and cold-start cost of container + `--bare` vs not.
5. Cost of one `claude -p` Node start (skills/CLAUDE.md load) with and without `--bare`.
6. Policy confirmation for personal-subscription automation.

## Sources (all fetched 2026-12-10)

- headless: https://code.claude.com/docs/en/headless
- cli-reference: https://code.claude.com/docs/en/cli-reference
- sandboxing: https://code.claude.com/docs/en/sandboxing
- sandbox-environments: https://code.claude.com/docs/en/sandbox-environments
- sub-agents: https://code.claude.com/docs/en/sub-agents
- skills: https://code.claude.com/docs/en/skills
- authentication: https://code.claude.com/docs/en/authentication
- costs: https://code.claude.com/docs/en/costs
- statusline: https://code.claude.com/docs/en/statusline
- agent-sdk/overview: https://code.claude.com/docs/en/agent-sdk/overview
- agent-sdk/typescript: https://code.claude.com/docs/en/agent-sdk/typescript
- agent-sdk/cost-tracking: https://code.claude.com/docs/en/agent-sdk/cost-tracking
- Pro/Max usage limits: https://support.claude.com/en/articles/11145838-using-claude-code-with-your-pro-or-max-plan
- errors (index only, section body not read): https://code.claude.com/docs/en/errors
