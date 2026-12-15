"""Ticket status: the tickets of the open sprint whose Jira status does not match the state of their pull request, and the one move that
fixes each.

Which tickets: every ticket of the project's open sprint (``tracker.ticketStatusJql`` in project.json replaces that search). Their pull
requests: those on GitHub that name the ticket's key in their title or head branch (updated in the last 60 days), and those the factory
opened for it (any step's ``prNumber``/``prUrl`` output). With several, the most relevant counts: open (also draft or approved) before
merged before closed, then the newest. What the status should be, from ``tracker.statuses``:

- pull request open, draft or approved: ``prOpened``;
- merged: any status in ``merged`` (one name, or a list such as ``["Acceptance test", "Ready For Production"]``) or in Jira's done
  category counts; the fix moves to the first name in ``merged``, or without one, takes the first transition Jira offers whose target is a
  done status;
- closed without merging: shown while the ticket is still in progress, without a fix (a person decides);
- no pull request: shown, without a fix, when the ticket is in ``prOpened``, a ``merged`` status or a done status (To Do or in progress
  without one is normal).

Calls per refresh: Jira, one search (one call per 100 tickets of the sprint), plus one per merged ticket that needs a fix while no
``merged`` status is configured; GitHub, one GraphQL call per 100 pull requests updated in the last 60 days, plus one per 50 older pull
requests the factory opened for sprint tickets. Nothing is polled: the person presses Refresh. A fix is the person's explicit choice, so it
does not depend on the "Update ticket status" switch.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..engine import replay
from ..runrecord import RunRecord, list_runs
from .errors import Conflict, NotConfigured, NotFound, Upstream

JIRA_KEY = re.compile(r"^[A-Z][A-Z0-9_]*-\d+$")
KEY_IN_TEXT = re.compile(r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]*-\d+)(?!\d)")  # a ticket key in a title or branch name: PROJ-1, not PROJ-12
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



def merged_statuses(tracker: Any) -> list[str]:
    """The statuses a ticket may have once its pull request is merged (``tracker.statuses.merged``: one name or a list), first one first."""
    merged = tracker.statuses.get("merged")
    return [m for m in ([merged] if isinstance(merged, str) else merged or []) if isinstance(m, str) and m.strip()]

class TicketStatus:
    """List the mismatches (``execute``) and fix one (``fix``). ``intake`` gives ``tracker`` (Jira) and ``github``."""

    RANK = {"open": 0, "draft": 0, "approved": 0, "merged": 1, "closed": 2}

    def __init__(self, root: Path, intake: Any, days: int = 60):
        self.root, self.intake, self.days = Path(root), intake, days
        self._found: dict[str, list[dict]] = {}  # per ticket, its pull requests as seen at the last refresh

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
        merged = merged_statuses(tracker)
        return (f"A merged pull request means the ticket is {' or '.join(repr(m) for m in merged)}, or done. The fix moves it to "
                f"{merged[0]!r}." if merged else
                "A merged pull request means the ticket is done (any done status). The fix moves it with the first move Jira offers to a done "
                "status. Set \"merged\" under tracker.statuses in project.json to choose one.")

    def _pull_requests(self, github: Any, keys: set[str], recent: list[dict] | None) -> tuple[dict[str, list[dict]], int]:
        """Per key, its pull requests: those in ``recent`` (GitHub's recently updated ones) that name the key, plus the factory's own."""
        found: dict[str, dict[int, dict]] = {}
        for pr in recent or []:
            for key in {m.upper() for m in KEY_IN_TEXT.findall(f"{pr['title']} {pr['branch']}")} & keys:
                found.setdefault(key, {})[pr["number"]] = pr
        known = {k: v for k, v in pull_requests(self.root).items() if k in keys}
        missing = sorted({v["prNumber"] for k, v in known.items() if v["prNumber"] not in found.get(k, {})})
        calls = 0
        if missing:
            try:
                states = github.pr_states(missing)
            except Exception as e:  # noqa: BLE001
                raise Upstream(f"cannot read the pull requests from GitHub: {e}") from None
            calls = -(-len(missing) // 50)
            for k, v in known.items():
                if v["prNumber"] in states and v["prNumber"] not in found.get(k, {}):
                    found.setdefault(k, {})[v["prNumber"]] = {"number": v["prNumber"], "updatedAt": "", **states[v["prNumber"]]}
        return {k: list(v.values()) for k, v in found.items()}, calls

    def _best(self, prs: list[dict]) -> dict | None:
        newest_first = sorted(prs, key=lambda p: p.get("updatedAt") or "", reverse=True)
        return min(newest_first, key=lambda p: self.RANK.get(p["state"], 3)) if newest_first else None

    def _row(self, tracker: Any, key: str, t: dict, pr: dict | None, run_id: str | None) -> dict | None:
        """The ticket's row; None when it is fine to leave out (no pull request and not yet in review or done)."""
        row = {"key": key, "title": t["title"], "url": t["url"], "assignee": t.get("assignee"), "status": t["status"],
               "prState": pr["state"] if pr else None, "prNumber": pr["number"] if pr else None, "prUrl": pr["url"] if pr else None,
               "runId": run_id, "matches": True, "target": None, "note": None}
        status, category = t["status"].strip().lower(), t.get("category")
        merged = merged_statuses(tracker)
        if pr is None:
            if status == tracker.statuses["prOpened"].lower() or status in (m.lower() for m in merged) or category == "done":
                row.update(matches=False, note="No pull request names this ticket: check it by hand.")
            return row
        if pr["state"] in OPEN:
            want = tracker.statuses["prOpened"]
            if status != want.lower():
                row.update(matches=False, target=want)
        elif pr["state"] == "merged":
            if merged and status not in (m.lower() for m in merged) and category != "done":
                row.update(matches=False, target=merged[0])
            elif not merged and category != "done":
                row["matches"] = False
                try:
                    row["target"] = tracker.done_status(key)
                except Exception as e:  # noqa: BLE001
                    row["note"] = f"Cannot ask Jira where this ticket can go: {e}"
                if not row["target"] and not row["note"]:
                    row["note"] = "Jira offers no move to a done status from here: move it by hand."
        elif pr["state"] == "closed" and category == "indeterminate":
            row.update(matches=False, note="The pull request was closed without merging: decide by hand what happens to the ticket.")
        return row

    def execute(self) -> dict:
        tracker, github = self._parts()
        try:
            sprint, tickets = tracker.sprint_states()
        except Exception as e:  # noqa: BLE001
            raise Upstream(f"cannot read the sprint from Jira: {e}") from None
        try:
            recent, calls = github.recent_prs(self.days)
        except Exception as e:  # noqa: BLE001
            raise Upstream(f"cannot read the pull requests from GitHub: {e}") from None
        found, more = self._pull_requests(github, set(tickets), recent)
        self._found = found
        runs = pull_requests(self.root)
        rows = [self._row(tracker, k, t, self._best(found.get(k, [])), (runs.get(k) or {}).get("runId")) for k, t in sorted(tickets.items())]
        bad = [r for r in rows if r and not r["matches"]]
        return {"sprint": sprint, "checked": len(tickets), "mismatched": len(bad), "rows": bad, "mergedRule": self.merged_rule(tracker),
                "githubCalls": calls + more}

    def _current(self, tracker: Any, github: Any, key: str) -> dict:
        """The ticket's row from what Jira and GitHub say now: its pull requests' states are asked again (the list of them comes from the
        last refresh, or is looked up now when there was none)."""
        try:
            tickets = tracker.ticket_states([key])
        except Exception as e:  # noqa: BLE001
            raise Upstream(f"cannot read {key} from Jira: {e}") from None
        if key not in tickets:
            raise NotFound(f"Jira does not know {key}")
        if key in self._found:
            prs = self._found[key]
            try:
                states = github.pr_states([p["number"] for p in prs]) if prs else {}
            except Exception as e:  # noqa: BLE001
                raise Upstream(f"cannot read the pull requests from GitHub: {e}") from None
            prs = [{**p, **states[p["number"]]} for p in prs if p["number"] in states]
        else:
            try:
                recent, _ = github.recent_prs(self.days)
            except Exception as e:  # noqa: BLE001
                raise Upstream(f"cannot read the pull requests from GitHub: {e}") from None
            prs = self._pull_requests(github, {key}, recent)[0].get(key, [])
        return self._row(tracker, key, tickets[key], self._best(prs), (pull_requests(self.root).get(key) or {}).get("runId"))

    def fix(self, key: str) -> dict:
        """Move exactly this ticket to where its pull request says it should be, after checking again. Returns its new row."""
        tracker, github = self._parts()
        row = self._current(tracker, github, key)
        if row["matches"]:
            return row
        if not row["target"]:
            raise Conflict(row["note"] or f"there is no move to fix {key}")
        try:
            tracker.move(key, row["target"])
        except Exception as e:  # noqa: BLE001
            raise Upstream(f"Jira refused to move {key} to {row['target']!r}: {e}") from None
        return self._current(tracker, github, key)
