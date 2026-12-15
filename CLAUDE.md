# Working in this repo

## Keep sessions short: say when it is safe to clear the context

A long conversation is re-read on every turn, and that is most of what a session costs. When a piece of work is finished and nothing depends on this conversation any more, end your answer with a short line asking the person to clear the context (`/clear`), so the next task starts fresh.

It is safe when:
- the work is committed and pushed (or the person decided to drop it), and
- no subagent or background job you started is still running, and
- no question to the person is waiting for an answer.

When it is not safe yet, do not ask. If something has to survive the clear (a follow-up, a decision), say what it is in that line, so the person can carry it over.
