---
title: What should the conversational flow composer look and behave like?
type: prototype
status: open
assignee:
blocked_by: []
---
## Question

Direction (user idea): the user does not add nodes and edges by hand. They talk to a Flow-authoring agent, and the diagram changes visually as the conversation proceeds. Decide by prototyping against a fake agent:
- Layout: chat beside a live diagram; how changes are shown (animated add/move, highlighted diff, accept/reject before applying) and how Flow-change confirmation fits.
- What the user can still do directly: select a node to scope the conversation to it (the Process button), drag to rearrange, edit a field, undo/redo, revert to an earlier revision.
- How the agent's clarifying questions, the flow-analysis step and the Gate-plan proposal after grilling appear in the same conversation.
- What the agent can change (nodes, edges, conditions, settings, Gates) and what it must ask about first.
- How it feels for a first-time colleague importing a starter bundle: filling parameters and adapting the Flow by talking.
Builds on the Flow schema ticket (flow.json, flow.decisions.json, Process button) and the inbox/thread model ticket.
