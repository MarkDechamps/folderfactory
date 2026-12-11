# 28 Live run view: where is the container, what is it doing

Status: open (requested by the user during the first real Run, 2026-12-11)

## Why
The web view shows only a status badge ("running", "waiting"). With real agents a Run takes many minutes, so the view must show *where* it is and *what* is happening.

## What the UI should show (all derivable from data we already write)
- Pipeline position: every Flow node with state (pending / running / succeeded / failed / skipped), attempt number, loop counters (e.g. "red-loop 2 of 3").
- For the running node: implementation type (agent/script/builtin), container name and id, image, how long it has been running, session id.
- Live activity feed of the agent: tool calls (edit file X, ran command Y, test run), assistant text, tail of stderr, taken from `log.jsonl`; a stuck/idle indicator (seconds since last event).
- Cost so far per node and per Run, and the subscription windows (five_hour / seven_day utilization) from `rate_limit_event`.
- For builtins (run-tests, red-check): the live build output (`artifacts/test-output.log` is written per run; stream it while running).
- Gate context: why a Run waits, what a human must answer.

## Approach
- API: `GET /api/runs/{t}/{r}/nodes` (state per node), `GET .../nodes/{node}/{n}/tail?after=<offset>` (incremental log), SSE or 2 s polling.
- Container state from `docker ps --filter label=factory.run` (name, status, uptime) plus `docker stats --no-stream` for CPU/memory.
- UI: pipeline strip across the top, detail pane below, feed with collapsed tool calls.
- Tests: API tests on a toy Run; Playwright screenshot like the inbox.

## First slice (user feedback: "Done 8 says not much")
Run list row = current node + phase + attempt + loop counter, segmented phase bar with "step n of ~N", time on node and total, cost, "updated Ns ago", last activity line. Then the Kanban board (phase columns, Runs as cards), then the detail pane with live feed.
