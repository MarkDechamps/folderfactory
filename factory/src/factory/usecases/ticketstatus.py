"""Ticket status: the Jira tickets whose status does not match the state of their pull request, and the one move that fixes each.

Which tickets: those the factory opened a pull request for (any step's ``prNumber``/``prUrl`` output: open-pr, follow-up, merge), the
latest such Run per ticket. What their status should be, from project.json ``tracker.statuses``:

- pull request open, draft or approved: ``prOpened``;
- merged: ``merged`` when set; else any status in Jira's done category counts, and the fix takes the first transition Jira offers whose
  target is a done status;
- closed without merging: shown while the ticket is still in progress, without a fix (a person decides).

One refresh asks GitHub once per 50 pull requests (GraphQL) and Jira once (``key in (...)``); a merged ticket that needs a fix without a
configured ``merged`` status costs one more Jira call to learn its done status. Nothing is polled: the person presses Refresh. A fix is the
person's explicit choice, so it does not depend on the "Update ticket status" switch.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..engine import replay
from ..runrecord import RunRecord, list_runs
from .errors import Conflict, NotConfigured, NotFound, Upstream

JIRA_KEY = re.compile(r"^[A-Z][A-Z0-9_]*-\d+$")
OPEN = ("open", "draft", "approved")


def _pull_request(outputs: dict) -> tuple[int, str] | None:
    """The pull request a Run's outputs name, if any."""
    for o in outputs.values():
        if isinstance(o, dict) and isinstance(o.get("prNumber"), int):
            return o["prNumber"], o.get("prUrl") if isinstance(o.get("prUrl"), str) else ""
    for o in outputs.values():
        if isinstance(o, dict) and isinstance(o.get("prUrl"), str):
            m = re.search(r"/pull/(\d+)", o["prUrl"])
            if m:
                return int(m.group(1)), o["prUrl"]
    return None


def pull_requests(root: Path) -> dict[str, dict]:
    """Per Jira ticket, the pull request of its latest Run that opened one: ``{"runId", "prNumber", "prUrl"}``."""
    found: dict[str, tuple[str, dict]] = {}
    for d in list_runs(root):
        if not JIRA_KEY.match(d.parent.name):
            continue
        try:
            rec = RunRecord.load(d)
            pr = _pull_request(replay(rec.flow(), rec).outputs)
        except Exception:  # noqa: BLE001 - one unreadable Run must not hide the others
            continue
        if pr is None:
            continue
        at = rec.run.get("createdAt") or ""
        ticket = rec.run["ticket"]
        if ticket not in found or at >= found[ticket][0]:
            found[ticket] = (at, {"runId": rec.run["runId"], "prNumber": pr[0], "prUrl": pr[1]})
    return {t: v for t, (_, v) in found.items()}


class TicketStatus:
    """List the mismatches (``execute``) and fix one (``fix``). ``intake`` gives ``tracker`` (Jira) and ``github``."""

    def __init__(self, root: Path, intake: Any):
        self.root, self.intake = Path(root), intake

    def _parts(self) -> tuple[Any, Any]:
        tracker = getattr(self.intake, "tracker", None)
        if tracker is None:
            raise NotConfigured("this server was started without a project")
        if getattr(tracker, "kind", None) != "jira":
            raise NotConfigured("the ticket status check is for tickets in Jira; this project keeps its tickets on GitHub")
        try:
            return tracker, self.intake.github
        except Exception as e:  # noqa: BLE001
            raise NotConfigured(f"no access to GitHub: {e}") from None

    def merged_rule(self, tracker: Any) -> str:
        merged = tracker.statuses.get("merged")
        return (f"A merged pull request means the ticket is {merged!r}." if merged else
                "A merged pull request means the ticket is done (any done status). The fix moves it with the first move Jira offers to a done "
                "status. Set \"merged\" under tracker.statuses in project.json to choose one.")

    def _rows(self, tracker: Any, github: Any, prs: dict[str, dict]) -> list[dict]:
        try:
            states = github.pr_states([p["prNumber"] for p in prs.values()])
        except Exception as e:  # noqa: BLE001
            raise Upstream(f"cannot read the pull requests from GitHub: {e}") from None
        try:
            tickets = tracker.ticket_states(sorted(prs))
        except Exception as e:  # noqa: BLE001
            raise Upstream(f"cannot read the tickets from Jira: {e}") from None
        rows = []
        for key, pr in sorted(prs.items()):
            if key not in tickets or pr["prNumber"] not in states:
                continue
            rows.append(self._row(tracker, key, tickets[key], pr, states[pr["prNumber"]]))
        return rows

    def _row(self, tracker: Any, key: str, t: dict, pr: dict, st: dict) -> dict:
        row = {"key": key, "title": t["title"], "url": t["url"], "assignee": t.get("assignee"), "status": t["status"],
               "prState": st["state"], "prNumber": pr["prNumber"], "prUrl": st.get("url") or pr["prUrl"], "runId": pr["runId"],
               "matches": True, "target": None, "note": None}
        status, category = t["status"].strip().lower(), t.get("category")
        if st["state"] in OPEN:
            want = tracker.statuses["prOpened"]
            if status != want.lower():
                row.update(matches=False, target=want)
        elif st["state"] == "merged":
            want = tracker.statuses.get("merged")
            if want and status != want.lower():
                row.update(matches=False, target=want)
            elif not want and category != "done":
                row["matches"] = False
                try:
                    row["target"] = tracker.done_status(key)
                except Exception as e:  # noqa: BLE001
                    row["note"] = f"Cannot ask Jira where this ticket can go: {e}"
                if not row["target"] and not row["note"]:
                    row["note"] = "Jira offers no move to a done status from here: move it by hand."
        elif st["state"] == "closed" and category == "indeterminate":
            row.update(matches=False, note="The pull request was closed without merging: decide by hand what happens to the ticket.")
        return row

    def execute(self) -> dict:
        tracker, github = self._parts()
        rows = self._rows(tracker, github, pull_requests(self.root))
        return {"rows": [r for r in rows if not r["matches"]], "checked": len(rows), "mergedRule": self.merged_rule(tracker)}

    def fix(self, key: str) -> dict:
        """Move exactly this ticket to where its pull request says it should be, after checking again. Returns its new row."""
        tracker, github = self._parts()
        prs = pull_requests(self.root)
        if key not in prs:
            raise NotFound(f"the factory knows no pull request for {key}")
        rows = self._rows(tracker, github, {key: prs[key]})
        if not rows:
            raise NotFound(f"cannot read {key} or its pull request")
        row = rows[0]
        if row["matches"]:
            return row
        if not row["target"]:
            raise Conflict(row["note"] or f"there is no move to fix {key}")
        try:
            tracker.move(key, row["target"])
        except Exception as e:  # noqa: BLE001
            raise Upstream(f"Jira refused to move {key} to {row['target']!r}: {e}") from None
        return self._rows(tracker, github, {key: prs[key]})[0]
