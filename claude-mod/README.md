# Folderfactory status mod for Claude Code

`factory-status/` is a Claude Code mod (plugin). It reads the plain files that Runs write and adds:

- `/factory`: a table of every Run (ticket, status, current node and attempt, steps done, cost, last update, failure reason).
- a status-line entry that refreshes every 5 s, for example `factory gh-1 ▶ implement#2 running`.

Use it from the zip: `claude --plugin-dir ./claude-mod/factory-status`

Where it looks for Runs: `$FACTORY_RUNS_DIR`, then `./runs`, then `~/.factory/<project>/runs`. It needs no server and never writes anything.
