---
title: How do GitHub Issues and Jira accept automated comments and test evidence?
type: research
status: closed
assignee:
blocked_by: []
---
## Question

Document APIs, auth and permission models, attachment/comment limits for posting acceptance-criteria test results and evidence (reports, traces, videos), and what to fall back to when write access is denied. Findings: research/tracker-writeback.md

## Resolution

Research findings (not yet confirmed by the user): GitHub comments take images/video via `gh issue comment --attach` (no documented REST/GraphQL endpoint), so traces/reports go via release assets or an orphan branch; fine-grained PAT/App with Issues/PR write (+Contents write for assets), ~80 content creations/min; 65,536-char comment limit UNVERIFIED. Jira: multipart attachments (`file` part, `X-Atlassian-Token: no-check`), 1 GB/file default, 60 files/request, comments in ADF, ~32,767-char limit from migration docs only; inline-linking attachments UNVERIFIED; API token + basic auth suffices single-user. Both trackers return 404 for missing permission. Fallback chain: full write -> comment-only -> local Markdown evidence bundle -> copy-paste via web inbox. Recommended design: write the evidence bundle first, adapters only publish it (`preflight` + `publish`), one marker-based comment per Run updated in place with a row per Acceptance criterion, capped at 90% of size limit with overflow to attachments/follow-ups. Full findings: ../research/tracker-writeback.md
