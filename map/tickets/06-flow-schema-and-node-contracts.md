---
title: What is the Flow JSON schema and node I/O contract?
type: grilling
status: closed
assignee: claude-session
blocked_by: [01]
---
## Question

Schema for flows, the four primitives and catalogue nodes, typed inputs/outputs so a script node can replace an agent node, versioning of flows, and how the flow-analysis step records answers.

Also decide portability: the Flow plus its generated scripts and skill files must export as a self-contained zip bundle (flow.json, scripts, skill files, docs, version) that a colleague imports as a starting point. Decide what is generic vs project-specific, that secrets and project-specific lessons are stripped, and bundle versioning/compatibility with the schema.

## Progress (grilling in session, not yet resolved)

Settled (round 1, recommended answers unless noted):
- Q1 Flow = graph of nodes+edges; cycles only via an explicit loop node with attempt limit.
- Q2 Nodes have named ports typed with JSON Schema; small values inline, large data as file paths inside the Run directory.
- Q3 A Node = contract + ordered list of implementations (e.g. script first, agent fallback). Retro adds script as preferred implementation; engine falls back on failure or contract mismatch.
- Q4 (user refinement) Do NOT overwhelm with settings. Everything has sensible defaults. Each node has a "Process" button plus a free-text field: the server spins up a configuration agent that fine-tunes the node's settings in the UI and asks questions if needed. Keep `quality: critical|trivial` as the one explicit setting the usage scheduler reads.
- Q5 Declarative conditions over typed outputs; complex routing via a script node emitting a route name.
- Q6 (user refinement) Catalogue nodes are expanded inline with an `origin` field. Project **setup** is also a catalogue node. Workspace per ticket may be a folder per ticket with one or more repos checked out (multi-repo projects), instead of one worktree per Run: needs deciding (round 2). Projects should build up domain language over tickets (via the grilling + domain-modeling skills: GLOSSARY.md / ADRs): needs deciding (round 2).
- Q7 `schemaVersion` + `revision` in flow.json; analysis Q&A in sibling `flow.decisions.json` keyed by node id, re-asking only for changed nodes.
- Q8 Bundle = manifest + flow.json + scripts/ + skills/ + docs/, parameters declared in manifest, secrets by reference only, lessons/project-specific scripts in an overlay excluded from export. (User addition) Deliverables: a script that creates the zip, and a start script that starts the server.
- Constraint (user): colleagues' laptops are Windows machines with WSL and very little permissions (not the current machine). Docker Desktop IS available (confirmed); see ticket 16 for using it as the sandbox.

## Resolution

Round 1 decisions above stand (Q1-Q8). Round 2:
- **Project** = tracker + repos + Flow + glossary + skills + learnings. Each Project has a **project home** folder (git-versioned) holding `flow.json`, `flow.decisions.json`, skill files, scripts, Run records and `project.json` (repos + tracker). Target repos stay clean. This revises the earlier "flow.json lives in the target repo".
- **Repos have a role**: `change` (may be modified; a ticket can touch several, e.g. frontend + backend) or `reference` (integrated with but never changed). Reference repos are checked out once, read-only, and shared globally by all tickets of the Project.
- **Workspace is per ticket**: a folder `workspaces/<ticket>/` with the change repos checked out for that ticket (worktrees from a cached clone, or full clones where needed) and reference repos mounted read-only.
- **Two setups**: (1) *project setup* runs once (re-runnable): detect stack, fill bundle parameters, check tracker token and Docker, glossary stub, baseline green check; first-time questions are asked in the web UI. (2) *workspace setup* runs per ticket: check out the repos, prove a green baseline. Setup is a catalogue node; it gates only when a human is genuinely needed (credential, red baseline).
- **Domain language**: glossary and ADRs live in the repos they describe (GLOSSARY-MAP for multi-repo), updated by a fourth retro kind, the **domain retro**, on the ticket's own PR so a human reviews them. Grill and Review nodes read them and flag contradictions.
- **Process button**: the configuration agent proposes a settings diff plus questions in the node panel; the user accepts/adjusts; the change and the free-text instruction are recorded in `flow.decisions.json`.
- **Machines**: start script checks prerequisites, installs user-level tooling without sudo (e.g. uv, a Node manager), runs everything else in containers, and reports precisely what IT must provide. Deliverables for `../factory/`: a bundle-export script and a server start script.
- **Web-first** (user insight): users will no longer keep Claude Code open. Every human conversation (grilling, setup questions, flow-analysis, Process button, Gates) happens in the web UI, with the engine driving Claude Code headless and surfacing its questions.
