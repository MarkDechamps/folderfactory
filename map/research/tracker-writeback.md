# Research: tracker write-back (GitHub Issues, Jira, Markdown fallback)

Question (ticket 03): how do GitHub Issues and Jira accept automated comments and test evidence (reports, Playwright traces, videos) for a Run's Acceptance criteria, what are the auth/permission models and limits, and what is the fallback when write access is denied?

Researched 2026-12-10, primary sources only. Items marked **UNVERIFIED** were not confirmed on a primary page. Jira REST facts were read from Atlassian's official OpenAPI spec (https://developer.atlassian.com/cloud/jira/platform/swagger-v3.v3.json) because the rendered doc pages are JS-only; the same text underlies https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-comments/ and .../api-group-issue-attachments/.

## 0. Findings that contradict common belief

1. **GitHub now has an official way to upload images/videos into issue comments: `gh ... --attach`** (gh v2.99.0+, changelog 2026-09-01). Works on `gh issue comment`, `gh issue create/edit`, `gh pr comment/create/edit`. Up to 50 files per command. https://cli.github.com/manual/gh_issue_comment , https://docs.github.com/en/github-cli/github-cli/attaching-files-with-github-cli , https://blog.github.com/changelog/2026-09-01-github-cli-media-in-issues-pull-requests-and-comments/
   - Still **no documented REST or GraphQL endpoint** for it (none found in https://docs.github.com/en/rest/issues/comments or the attaching-files page). The changelog does not say. Token support: "the OAuth token from `gh auth login`, or a classic personal access token"; needs write/push access. Fine-grained PAT, GitHub App token and `GITHUB_TOKEN` are **not listed** -> treat as UNVERIFIED/unsupported. GitHub Enterprise Server not supported. Same changelog URL.
   - Only images and media: PNG, JPEG, GIF, WebP, SVG, MP4, MOV, WebM. Images/GIF 10 MB; video 10 MB on Free, 100 MB on paid. A Playwright trace (.zip) or HTML report **cannot** go this route from the CLI ("only supports uploading image and media files"). Browser UI allows 25 MB for other file types (zip, pdf, txt, json, log...) but that is manual drag-and-drop. https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/attaching-files
2. **Jira Cloud's default attachment limit is 1 GB per file (configurable up to 2 GB), not the commonly cited 10 MB.** https://support.atlassian.com/jira-cloud-administration/docs/configure-file-attachments/ . The API rejects with 413 if attachments exceed the max size, **more than 60 files per request**, or per-issue limit breached (OpenAPI addAttachment). Actual limit for a given site: `GET /rest/api/3/attachment/meta` (`enabled`, `uploadLimit`).
3. **Jira, unlike GitHub, has a real attachment API**, so evidence can be attached as files directly. But embedding an attachment *inline in a comment body* via ADF `media` node is poorly documented: the node needs a Media Services `id` + `collection`; the docs do not say a Jira attachment id can be used (https://developer.atlassian.com/cloud/jira/platform/apis/document/nodes/media/). UNVERIFIED -> do not rely on it; attach files, and reference them by filename in the comment.
4. **GitHub Check Runs cannot be created with a PAT or `GITHUB_TOKEN` in a way the docs promise**: "To create a check run, you must use a GitHub App"; "Write permission for the REST API to interact with checks is only available to GitHub Apps." https://docs.github.com/en/rest/checks/runs . Fine-grained PAT endpoint list has no checks section (https://docs.github.com/en/rest/authentication/endpoints-available-for-fine-grained-personal-access-tokens, truncated read, partly UNVERIFIED). The Actions workflow-syntax page does list a `checks` permission for `GITHUB_TOKEN` (https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax) - the two docs are in tension; Check Runs are not a good v1 path for the Factory.
5. **404 is the normal "no permission" answer** on private resources in both systems (see section 3). Do not treat 404 as "ticket does not exist".
6. **Comment size**: GitHub's 65,536-char comment limit is **not stated on docs.github.com** pages read (comments REST page lists no max). It is only evidenced by third-party tool reports ("Body is too long (maximum is 65536 characters)"). UNVERIFIED from primary. Jira Cloud 32,767 chars (description+comments) is only documented in migration docs (https://support.atlassian.com/migration/docs/jira-pre-migration-checklist/ via search; KB https://support.atlassian.com/atlassian-cloud/kb/commentbodycharacterlimitexceededexception-no-message-or-the-entered-text-is-too-long-it-exceeds-the-allowed-limit-of-32-767-characters-error-message-in-jcma/); not stated on the REST reference. Design to the conservative numbers anyway.

## 1. GitHub

### 1.1 Comment endpoints
Issues and PRs share the issue-comments API (https://docs.github.com/en/rest/issues/comments):
- Create `POST /repos/{owner}/{repo}/issues/{issue_number}/comments`
- Update `PATCH /repos/{owner}/{repo}/issues/comments/{comment_id}`
- Delete `DELETE .../issues/comments/{comment_id}`
- List `GET .../issues/{issue_number}/comments`
- Create returns 201/403/404/410/422 (422 = validation failed *or "endpoint has been spammed"*). Create "triggers notifications"; creating too fast may hit secondary limits.
- `gh issue comment N --body-file f.md --edit-last [--create-if-none]` edits the *current user's* last comment (https://cli.github.com/manual/gh_issue_comment). Fine for humans; for the Factory prefer marker lookup (section 4), not "last".

### 1.2 Auth and exact permissions (https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens , .../permissions-required-for-github-apps)
| Action | Fine-grained PAT / GitHub App permission |
|---|---|
| Create/update issue comment | "Issues" write **or** "Pull requests" write |
| Create commit status | "Commit statuses" write |
| Create release | "Contents" write (releases fall under Contents; there is no Releases permission) |
| Upload release asset | "Contents" write (PAT page lists only PATCH asset; the upload endpoint `POST /repos/{o}/{r}/releases/{id}/assets` on `uploads.github.com` names no permission - https://docs.github.com/en/rest/releases/assets) |
| Create gist | "Gists" (user permission, write) - PAT only; GitHub Apps do not get user permissions (inference, UNVERIFIED) |
| Git blobs / contents PUT (branch commit) | "Contents" write |
| List/download Actions artifacts | "Actions" read |
| Create check run | GitHub App, "Checks" write |
- `GITHUB_TOKEN` (inside Actions): scopes set by `permissions:` (`issues: write` for comments, `checks`, `pull-requests`, `contents`, `statuses`). On `pull_request` from forks, write is reduced to read-only unless an admin enables "Send write tokens to workflows from pull requests"; `pull_request_target` gets read/write. Events created with `GITHUB_TOKEN` do not start new workflow runs (except `workflow_dispatch`/`repository_dispatch`). https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax , https://docs.github.com/en/actions/concepts/security/github_token
- The Factory runs on WSL in containers, **outside** Actions, so `GITHUB_TOKEN` is irrelevant for the engine itself; options are fine-grained PAT (simplest, single user) or a GitHub App installation token (separate bot identity, higher limits).
- Debug aid: response header `X-Accepted-GitHub-Permissions` lists permissions an endpoint needs; "Resource not accessible" errors for Apps/fine-grained tokens. https://docs.github.com/en/rest/using-the-rest-api/troubleshooting-the-rest-api

### 1.3 Rate limits (https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)
- Primary: PAT 5,000/h per user; App installation 5,000-12,500/h; `GITHUB_TOKEN` 1,000/h per repo.
- Secondary: 100 concurrent requests; 900 points/min REST (POST/PATCH/PUT/DELETE = 5 points, GET = 1); **content creation about 80/min and 500/h**; CPU-time limit.
- On 403/429: honour `retry-after`; else wait `x-ratelimit-reset` if remaining = 0; else wait >= 1 min; exponential backoff; continued hammering can get the integration banned.
- Consequence: one comment per Run per ticket (edited in place), not one per Acceptance criterion; serialise writes.

### 1.4 How to attach evidence (ranked for the Factory)
| Option | Works with | Limits / caveats | Source |
|---|---|---|---|
| Inline Markdown table in the comment (criterion -> test -> PASS/FAIL, links) | any token with Issues/PR write | comment size cap (65,536, UNVERIFIED primary) | section 1.1 |
| `gh issue comment --attach shot.png` (screenshots, short videos) | gh OAuth login or classic PAT | images 10 MB; video 10/100 MB; media only; no documented API; no fine-grained/App tokens listed | changelog above |
| Release assets (zip trace, HTML report, video) on a per-Run or rolling `evidence` release; link from comment | token with Contents write | asset name collisions -> 422 (delete first); odd names get renamed; 502 may leave empty `starter` asset; size/count limits **not documented** (UNVERIFIED); pollutes Releases; visibility = repo visibility (private repo -> link needs login) | https://docs.github.com/en/rest/releases/assets |
| Commit evidence to an orphan branch (`factory-evidence`) via git push or contents/blobs API; link with blob/raw URL; Markdown can render images from it | Contents write | repo bloat; git/contents size limits not checked here (UNVERIFIED); private repo images in comments may not render for non-viewers | https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens |
| Actions artifacts | **cannot be created via REST** (only list/get/delete/download; zip, download URL redirect expires after 1 minute); only via `actions/upload-artifact` inside a workflow | Only usable if CI (not the Factory container) produced them; link requires login | https://docs.github.com/en/rest/actions/artifacts |
| Secret gist | PAT with Gists write | docs: text `content` only (binary unaddressed); >10 MB must be git-cloned; "secret" = unlisted, not private (inference) | https://docs.github.com/en/rest/gists/gists |
| Commit status (`target_url` -> report) | Commit statuses write / push access | state + short description + link only; max 1,000 statuses per SHA+context | https://docs.github.com/en/rest/commits/statuses |
| Check run with output.summary/text (65,535 chars each), <= 50 annotations/request, `images[{alt,image_url}]` | **GitHub App only** | image_url must be an already-hosted URL; shows on the PR/commit, not the Issue | https://docs.github.com/en/rest/checks/runs |
- Playwright trace specifically: the viewer is a web app (trace.playwright.dev) - not in the GitHub docs read, UNVERIFIED here; practical path is link to the zip asset plus the local `npx playwright show-trace` command in the comment.

### 1.5 Idempotency
- Embed a hidden HTML marker in the body, e.g. `<!-- factory:run=<run_id> ticket=<n> kind=acceptance-evidence v=1 -->`; list comments, find marker, `PATCH` instead of `POST` (comments REST page). No docs claim server-side dedup. (HTML comments in Markdown are not shown; GitHub-specific sanitisation not verified - UNVERIFIED.)
- Minimising old comments: GitHub UI "hide comment" (issues: org moderators or anyone with moderate access; PR/commits/discussions: write access) https://docs.github.com/en/communities/moderating-comments-and-conversations/managing-disruptive-comments . The GraphQL `minimizeComment` mutation exists but I could not read its page: **UNVERIFIED**. Simpler: edit the single comment in place and keep history in the Run log.

## 2. Jira Cloud (v3 REST)

### 2.1 Endpoints (OpenAPI spec, see header)
- Add comment `POST /rest/api/3/issue/{issueIdOrKey}/comment`; body is **ADF** (`{"body":{"type":"doc","version":1,"content":[...]}}`), optional `visibility` (role/group), optional `properties` (entity properties). 201 / 400 / 401 / 404 (issue not found *or no permission to view*) / 413 (per-issue limit on comments or attachments).
- Update `PUT .../comment/{id}` (needs *Edit all comments* or *Edit own comments*); delete `DELETE` (*Delete all/own comments*). Child comments inherit visibility.
- Add attachment `POST /rest/api/3/issue/{issueIdOrKey}/attachments`: `multipart/form-data`, part name **`file`**, header **`X-Atlassian-Token: no-check`** (else blocked). Returns 200 with attachment array; 403 no permission; 404 issue not found/not visible; 413 size/count (>60 files per request)/per-issue limit.
- Limits: max file size per site 1 GB default, up to 2 GB (https://support.atlassian.com/jira-cloud-administration/docs/configure-file-attachments/); read actual via `GET /rest/api/3/attachment/meta`. Comment text ~32,767 chars (migration docs, see 0.6); comment *property* values capped at 32,768 chars (search result summary, UNVERIFIED).

### 2.2 Auth and permissions
- **Basic auth with API token**: `Authorization: Basic base64(email:api_token)`; token from id.atlassian.com; acts with the owning user's permissions; Atlassian says use only for personal scripts/bots, prefer OAuth for apps; repeated failures trigger CAPTCHA lock (`X-Seraph-LoginReason: AUTHENTICATION_DENIED`). https://developer.atlassian.com/cloud/jira/platform/basic-auth-for-rest-apis/ , https://developer.atlassian.com/cloud/jira/platform/security-for-other-integrations/
- **OAuth 2.0 (3LO)**: Atlassian's recommended default; token at `https://auth.atlassian.com/oauth/token`; discover site via `https://api.atlassian.com/oauth/token/accessible-resources`; call `https://api.atlassian.com/ex/jira/{cloudid}/rest/api/3/...`; `offline_access` for rotating refresh tokens (expire after 90 days inactivity); user consent required. https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/ . A user's permissions still cap the app.
- Scopes (OpenAPI): classic `write:jira-work` (comment, attachment add, update, delete) and `read:jira-work`. Granular (marked "Beta" in spec): comment add/update -> `write:comment:jira` plus read:comment:jira, read:comment.property:jira, read:group:jira, read:project:jira, read:project-role:jira, read:user:jira, read:avatar:jira; attachment add -> `write:attachment:jira`, `read:attachment:jira`, `read:user:jira`, `read:avatar:jira`; delete comment -> `delete:comment:jira`.
- Project permissions (not scopes): *Browse projects* + *Add comments* (comment); *Browse projects* + *Create attachments* (attachment); plus issue-level security view permission if configured.
- Scoped API tokens: not mentioned on the basic-auth page (UNVERIFIED).

### 2.3 Rate limits (https://developer.atlassian.com/cloud/jira/platform/rate-limiting/)
Three limits: hourly points quota (writes cost 1 base point), per-second burst per endpoint, **per-issue writes 20 per 2 s and 100 per 30 s**. 429 with `Retry-After` and `RateLimit-Reason` (`jira-quota-global-based`, `jira-quota-tenant-based`, `jira-burst-based`, `jira-per-issue-on-write`); backoff with jitter. Points enforcement starts 2026-03-02 for Forge/Connect/OAuth 3LO apps; **API-token basic-auth traffic is not affected by the points change** and stays under burst limits.

### 2.4 Idempotency
No documented comment dedup. Options: (a) ADF text marker (e.g. first line `factory:run=<id>`), find via list comments and `PUT`; (b) store marker as a **comment entity property** (supported on create via `properties`) - lookup by property needs a separate API; not verified for search (UNVERIFIED). Prefer (a)+local state of comment id.

### 2.5 Jira Data Center (brief)
- Auth: Personal Access Tokens, `Authorization: Bearer <token>`, same permissions as the user, max expiry default 365 days, 10 tokens/user. https://confluence.atlassian.com/enterprise/using-personal-access-tokens-1026032365.html (that page is the Confluence DC doc; Jira DC equivalent is analogous, UNVERIFIED).
- Comment/attachment body format on DC (wiki-markup string via v2 vs ADF), endpoint paths and limits: **UNVERIFIED** (DC reference pages read only gave navigation). DC default text field limit 32,767 chars via `jira.text.field.character.limit` (search result, https://confluence.atlassian.com/adminjiraserver/configuring-advanced-settings-938847828.html).
- Design: adapter must treat body format as a renderer concern (Markdown -> ADF for Cloud; wiki markup for DC).

## 3. When write access is denied

| Signal | Meaning | Factory behaviour |
|---|---|---|
| GitHub 404 on a repo/issue you can read elsewhere | private resource + insufficient auth/scope/permission/expired token (GitHub hides existence) https://docs.github.com/en/rest/using-the-rest-api/troubleshooting-the-rest-api | preflight, then mark "write denied"; do not retry |
| GitHub 403 / "Resource not accessible by integration/personal access token" | missing permission, or rate limit (check `x-ratelimit-remaining`, `retry-after`) | disambiguate via headers: rate limit -> backoff; else denied |
| GitHub 410 | issues disabled / gone | fallback |
| GitHub 422 | validation (e.g. body too long) or "spammed" | split/truncate, or slow down |
| Jira 401 | bad credentials | stop, ask human |
| Jira 403 | lacks *Create attachments* etc. | comment-only or fallback |
| Jira 404 | issue missing **or** no Browse/visibility | treat as denied, not missing |
| Jira 413 | size/count/per-issue limits | drop largest files, link instead |
| Fork / external contributor on GitHub | write token missing; forked-PR Actions tokens are read-only | fallback bundle |

Fallback chain (decide in adapter, never lose evidence):
1. Try full write (comment + attachments).
2. Comment only (links to local/artifact paths), if attach denied.
3. **Local Markdown evidence bundle** in the Run directory, always written first (source of truth), e.g. `runs/<id>/evidence/` with `comment.md` (the exact body that would be posted), `report.html`, `trace.zip`, `video.mp4`, `manifest.json` (criterion -> test id -> status -> file, sha256, size).
4. Surface in the web inbox as a Gate-style item: "write denied - copy/paste this" with one-click copy of `comment.md` and the file list for manual drag-and-drop (browser allows up to 25 MB non-media, https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/attaching-files).
5. PR comment vs issue comment: same endpoint family; if the Issue is not writable but the Factory's PR is (own branch/fork PR), post to the PR. In a fork you do not control, push-access is absent -> bundle only. (Inference; GitHub docs say `gh --attach` and commit status need push access.)
6. Read-only token: preflight with a cheap call (GET issue + inspect `X-Accepted-GitHub-Permissions`/Jira `mypermissions`, the latter UNVERIFIED not read) and cache result per Run so denial is detected before test work finishes.

## 4. Comparison

| | GitHub Issues | Jira Cloud |
|---|---|---|
| Comment API | `POST issues/{n}/comments`, Markdown | `POST /rest/api/3/issue/{key}/comment`, ADF |
| Edit in place | `PATCH issues/comments/{id}` | `PUT .../comment/{id}` |
| Auth for engine | fine-grained PAT (Issues/PR write) or App installation token | API token (basic) for v1; OAuth 3LO for app-style |
| File attach API | **none documented** (gh `--attach`: media only, OAuth/classic PAT) | `POST .../attachments` multipart, `file`, `X-Atlassian-Token: no-check` |
| Non-media evidence | release asset / orphan branch / artifact link | direct attachment |
| Size limits | media 10 MB img, 10/100 MB video; 25 MB other (UI); comment 65,536 (UNVERIFIED primary) | 1 GB default/file (<=2 GB), 60 files/request; comment ~32,767 |
| Write rate limit | ~80 content creations/min, 500/h; 5,000 req/h PAT | per issue 20/2 s, 100/30 s; points hourly quota (not for API-token) |
| Denial signal | 404 (hidden) / 403 | 404 (hidden) / 403 / 401 |
| Rich result surface | Check runs (App only), commit status | none beyond comments/attachments |

## 5. Recommendation for the Factory write-back design

1. **Evidence bundle first, tracker second.** Every Run's test node emits `evidence/` (section 3) plus a rendered `comment.md`. Tracker adapters only publish what already exists on disk; this also is the Markdown copy-paste fallback (same artifact, zero extra code).
2. **Adapter interface (small, deep module):**
   - `preflight(ticket_ref) -> Capabilities{can_comment, can_attach_media, can_attach_files, max_comment_chars, max_file_bytes, body_format}`
   - `publish(ticket_ref, bundle, marker) -> PublishResult{comment_url, attachments[], skipped[{file, reason}], mode: full|comment_only|bundle_only}`
   - Internals hidden: marker lookup, update-vs-create, chunking, retries, rate-limit backoff, format render (Markdown / ADF / wiki).
3. **Idempotent marker:** `<!-- factory:run=<run_id>:ticket=<ref>:v=1 -->` (GitHub, Markdown) or leading marker line in ADF text (Jira). `publish` lists comments, updates matching one, else creates; store comment id in Run state. One comment per Run, not per Acceptance criterion: a table row per criterion (criterion text, test name, status, evidence link). Re-runs edit the same comment.
4. **Size handling:** budget = 90% of limit (GitHub 65,536; Jira 32,767; both UNVERIFIED on primary REST pages, use conservative). Order: summary table (always) > failing criteria details > logs. Overflow goes to `report.md`/HTML as an attached file or release asset, with a truncation notice and link. If the summary alone overflows, split into numbered follow-up comments each carrying the marker plus `part=n`.
5. **GitHub v1:** fine-grained PAT, Issues (or Pull requests) write + Contents write on the target repo. Put heavy evidence (trace zip, report, video) in a `factory-evidence` release or orphan branch; use `gh ... --attach` only optionally for screenshots/short videos (needs classic PAT or gh OAuth login, so keep as an opt-in plugin; do not make it a hard dependency since no API is documented). Skip Check Runs (App-only, not on the Issue).
6. **Jira later:** API token for v1 (Atlassian says tokens suit personal bots; matches "single user"); renderer Markdown -> ADF; attach every evidence file via `attachments`; reference filenames in the comment rather than inline media. Preflight `attachment/meta`. Respect per-issue write limits (serialise, <= ~1 write/s per issue).
7. **Failures:** classify with table in section 3; denial/403/404 -> degrade down the chain, never fail the Run on write-back; log in Memory file; surface in inbox.
8. **Open questions to settle by prototype** (cheap, not blockers): exact GitHub comment byte-vs-char limit; whether Markdown renders `<!-- -->` markers unchanged round-trip; behaviour of `gh --attach` with a fine-grained PAT; Jira entity-property search for markers; Jira DC body format.
