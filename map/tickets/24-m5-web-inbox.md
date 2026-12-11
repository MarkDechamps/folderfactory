---
title: M5: Web inbox for questions and Gates
type: task
status: closed
assignee: claude-session
blocked_by: [21]
---
## Question

FastAPI + React inbox: inbox items with threads, question cards (needs_input), Gate cards with review packs, answering resumes the Run; minimal Run list. Done when: a Run pauses for a question, the answer in the browser resumes it, and a Playwright test proves the round trip.

## Resolution

Built: `factory/src/factory/server.py` (FastAPI + worker), `factory/ui/` (React + TypeScript + Vite, built inside a Node container by `factory/build_ui.sh`, so the host needs no Node), and a minimal `factory` command (`validate <flow|bundle>`, `start --root --port --agent fake|container`). 162 tests pass, including a Playwright round trip.

- **API**: `GET /api/runs`, `GET /api/runs/{ticket}/{run}` (status, completed nodes, attempts, last 200 events), `GET /api/inbox` (open question and Gate items across all Runs, oldest first, each Gate with a review pack: completed steps and the last outputs), `POST /api/inbox/{ticket}/{run}/{gate}/answer` (`answers` for questions, `outputs` for Gates; 422 with the engine's message on a bad answer, 409 if already answered, 404 unknown; identifiers are validated against path traversal).
- **Worker**: one thread that resumes every `queued` Run (answering wakes it immediately, otherwise it polls every 2 s), runs crash recovery at start, skips Runs whose lease is held. The server reads and writes only Run files; there is no database yet (SQLite index stays deferred).
- **UI**: Inbox tab with a count badge; question cards (one textarea per question, send disabled until all are answered, server errors shown inline); approval cards (buttons for an enum output, JSON box otherwise, collapsible review pack); Runs tab with status pills. It polls; live SSE and animation belong to ticket 13.
- **Done-criterion**: a real Chromium (Playwright image) opens the page, answers two questions, sees the Run resume to the approval Gate, approves it, and sees the Run `succeeded` in the Runs tab; the test then checks the answers and the decision in the Run record. Screenshots are kept in `factory/ui/e2e/screenshots/`.
- **Not built**: push notifications and batching (ticket 08), remote/phone access and auth (the server binds to localhost by default and has no authentication; do not expose it), threads with free-form messages, Flow editing, the "restart from node X" action.
