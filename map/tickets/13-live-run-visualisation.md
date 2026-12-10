---
title: How does the UI show every task's state live and animated?
type: prototype
status: open
assignee:
blocked_by: [06, 07]
---
## Question

The frontend must give a good visual of the state of every task/Run, and we want to see it move (fancy allowed). Decide: the event stream from engine to UI (state changes per node), what states exist (queued, running, waiting at Gate, paused for limits, failed, retrying, proven), the board/overview of all Runs plus drill-down into one Run's flow with tokens/artifacts/logs, and animation approach. Prototype it against fake event data.
