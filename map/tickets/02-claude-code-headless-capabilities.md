---
title: What can Claude Code headless / Agent SDK do for the factory?
type: research
status: closed
assignee:
blocked_by: []
---
## Question

Document: non-interactive runs, per-run model selection, skills/agent files loading, sandboxing/permissions, session resume, how to read usage/limit windows programmatically, subscription vs API implications, containers. Findings: research/claude-code-headless-capabilities.md

## Resolution

Research findings (not yet confirmed by the user): one `claude -p` process per Node, with per-process model/effort/turn/budget/tool limits and JSON/stream-json output carrying session_id and cost. `--bare` + `--agents` + `--append-system-prompt-file` + `--settings` load exactly the skill/agent files a Review names. Pause/resume via `--resume <session_id>`. Subscription limits are readable only via the stream's `rate_limit_event` and status-line `rate_limits`; no usage API. Unattended runs need a container/VM. `--bare` refuses subscription OAuth; a stray `ANTHROPIC_API_KEY` silently switches billing to API; automating a personal subscription is a grey area, API-key billing is the compliant path. Six spikes listed for undocumented behaviour (limit-hit exit code/JSON, headless /usage, status-line hook in -p). Full findings: ../research/claude-code-headless-capabilities.md
