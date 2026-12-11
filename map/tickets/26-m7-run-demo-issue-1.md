---
title: M7: Run the factory on demo issue 1
type: task
status: open
assignee: claude-session
blocked_by: [25]
---
## Question

Point the factory at the demo repo's first issue (walking skeleton), run it AFK with Plan and Merge Gates, and record what breaks, costs and surprises. Done when a PR with proof exists or the failures are written up as fix tickets.

## Progress (prepared; blocked on inputs only the owner can give)

The factory side is ready: `factory doctor`, `factory enqueue`, `factory start --project` assemble the real components (isolated agent network with allowlisting proxy and key-holding gateway, container agents, container test runner, GitHub adapter, built-ins, web inbox). See `factory/README.md` ("Running it for real") and `factory/examples/project.example.json`. 204 tests pass; the whole flow has been run end to end only with scripted fake agents and a fake GitHub.

Blocked on:
1. A throwaway GitHub repo (or the demo repo with a protected `main`) and a fine-grained token for it, exported as `FACTORY_GITHUB_TOKEN`.
2. A model credential decision: an API key in `FACTORY_ANTHROPIC_API_KEY` (compliant path, held by the gateway container) or an explicit OK to pass a subscription OAuth token into agent containers (grey area, ticket 02/11; not built).
3. A runner image for the target repo (Java 25 + Maven with a warm dependency cache; the toy Python image is `factory/docker/pytest.Dockerfile`). The demo repo's test command and JUnit location go in `project.json`.
4. Issue 1 of the demo repo labelled `factory:ready` (the `grill` node asks questions through the inbox if the ticket is underspecified).
