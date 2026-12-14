"""How each acceptance criterion is proven. The plan sets it per criterion; the senior check (``judge``) may correct it.

- ``change``: new behaviour. Its tests fail on the unchanged code and pass after the change.
- ``guard``: behaviour that already works and must keep working. Its tests pass before and after the change.
- ``review``: no test can observe it (for example "the limit is no longer typed in twice"). The code review confirms it; no test is needed.

Before this existed a plan could only say ``characterization`` for the whole ticket, so a ticket that mixed new behaviour with "still works"
criteria, or that had a criterion no test can see, had no legal way through the red check.
"""

from __future__ import annotations

from .evidence import CRITERION, canon

KINDS = ("change", "guard", "review")


def criterion_id(criterion: str) -> str:
    found = CRITERION.findall(criterion)
    return canon(found)[0] if found else criterion


def resolve(criteria: list[str], kinds: object = None, characterization: bool = False) -> dict[str, str]:
    """The kind of every criterion. Missing or unknown kinds fall back to the old ticket-wide flag: ``guard`` when the plan said the
    behaviour already exists, ``change`` otherwise."""
    given = {criterion_id(str(k)): v for k, v in kinds.items()} if isinstance(kinds, dict) else {}
    default = "guard" if characterization else "change"
    out = {}
    for c in criteria:
        cid = criterion_id(c)
        out[cid] = given[cid] if given.get(cid) in KINDS else default
    return out

