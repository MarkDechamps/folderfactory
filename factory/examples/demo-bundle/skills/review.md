# Review

Compare the diff with the plan and the glossary; list findings with file and line.

Review the whole body of work on the branch, not only the last commit. Fail for a concrete instance of:

- **Dead code**: code, imports, parameters or files that this change made unused.
- **Leftovers from earlier attempts**: abandoned approaches, commented-out code, debug output, temporary files, TODOs that were added, half-done changes.
- **Duplication**: the same logic in two places where one shared piece makes sense.
- **Shortcuts**: a hard-coded value, a swallowed error, a skipped case, a copy-paste or an unverified workaround, where doing it properly was possible in this ticket.

Missed simplicity that is only a matter of taste goes in `findings`, not in a fail.
