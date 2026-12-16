"""Ticket status: the tickets of the open sprint whose Jira status does not match the work still to do under them, and the one move that
fixes each.

Which tickets: every ticket of the project's open sprint (``tracker.ticketStatusJql`` in project.json replaces that search), every ticket
the factory started a Run for in the last 60 days (also when it is outside the sprint, for example picked up from the Issues filter), with every
subtask of those tickets (also the ones outside the sprint) and the parent of every subtask in the sprint (also when it is not in the sprint
itself). A ticket in one of the statuses of ``tracker.ticketStatusIgnore`` (for example "Acceptance test", "Afgewezen", "Afgesloten") is left
out, with its subtasks. Their pull requests: those on GitHub that name the ticket's key in their title or head branch (updated in the last 60
days), and those the factory opened for it (any step's ``prNumber``/``prUrl`` output). A pull request closed without merging counts as if it
were not there. With several, the most relevant counts: open (also draft or approved) before merged, then the newest.

What the status should be, from ``tracker.statuses`` (``started``, ``prOpened``, ``merged``: one name or a list, the first is where the fix
moves to; without one, any done status, and the fix takes the first transition Jira offers to one):

- a ticket without subtasks (and that is not a subtask itself): an open pull request means work on it goes on, ``started``; a merged one
  is left to the person (some ticket types, such as LIAP's Tasks, have no review or test status to move to). Without a pull request any
  status is fine, except ``prOpened``: then there is nothing to review, and a person checks it.
- a ticket with subtasks follows them. Each subtask is: under review (its pull request is open, or without one its status is ``prOpened``),
  finished (its pull request is merged, or without one its status is a ``merged``, done or ignored status), planned (no pull request, not
  started) or being worked on. Any subtask being worked on, or planned next to others that are under review or finished, means ``started``;
  else any under review means ``prOpened``; else (all finished) a ``merged`` or done status. Only planned subtasks: any status is fine.
- each subtask is also checked on its own pull request: open means ``prOpened``, merged means a ``merged`` or done status; without one,
  as a ticket without subtasks.

A parent is listed with all its subtasks when it or one of them does not match; a ticket without subtasks when it does not match. Each row
that does not match carries a ``reason``: what made the check expect another status (the subtasks with work left, the pull request's state).

Calls per refresh: Jira, one search (one call per 100 tickets of the sprint), one for the tickets with a recent Run outside the sprint (if
any), one for the parents outside the sprint (if any), one for the
subtasks (one call per 100), plus one per finished ticket that needs a fix while no ``merged`` status is configured; GitHub, one GraphQL call
per 100 pull requests updated in the last 60 days, plus one per 50 older pull requests the factory opened for these tickets. Nothing is
polled: the person presses Refresh. A fix is the person's explicit choice, so it does not depend on the "Update ticket status" switch.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from ..engine import replay
from ..runrecord import RunRecord, list_runs
from .errors import Conflict, NotConfigured, NotFound, Upstream

JIRA_KEY = re.compile(r"^[A-Z][A-Z0-9_]*-\d+$")
KEY_IN_TEXT = re.compile(r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]*-\d+)(?!\d)")  # a ticket key in a title or branch name: PROJ-1, not PROJ-12
OPEN = ("open", "draft", "approved")


def pull_request(outputs: dict) -> tuple[int, str] | None:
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
            pr = pull_request(replay(rec.flow(), rec).outputs)
        except Exception:  # noqa: BLE001 - one unreadable Run must not hide the others
            continue
        if pr is None:
            continue
        at = rec.run.get("createdAt") or ""
        ticket = rec.run["ticket"]
        if ticket not in found or at >= found[ticket][0]:
            found[ticket] = (at, {"runId": rec.run["runId"], "prNumber": pr[0], "prUrl": pr[1]})
    return {t: v for t, (_, v) in found.items()}


def worked_on(root: Path, days: int) -> set[str]:
    """The Jira tickets the factory started a Run for in the last ``days`` days."""
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - days * 86400))
    keys = set()
    for d in list_runs(root):
        if not JIRA_KEY.match(d.parent.name):
            continue
        try:
            at = json.loads((d / "run.json").read_text()).get("createdAt") or ""
        except Exception:  # noqa: BLE001 - one unreadable Run must not hide the others
            continue
        if at >= since:
            keys.add(d.parent.name)
    return keys


def merged_statuses(tracker: Any) -> list[str]:
    """The statuses a ticket may have once its pull request is merged (``tracker.statuses.merged``: one name or a list), first one first."""
    merged = tracker.statuses.get("merged")
    return [m for m in ([merged] if isinstance(merged, str) else merged or []) if isinstance(m, str) and m.strip()]

def ignored_statuses(tracker: Any) -> set[str]:
    """The statuses whose tickets the check leaves out (``tracker.ticketStatusIgnore``), lower case."""
    names = getattr(tracker, "conf", {}).get("ticketStatusIgnore") or []
    return {n.strip().lower() for n in ([names] if isinstance(names, str) else names) if isinstance(n, str) and n.strip()}


class TicketStatus:
    """List the mismatches (``execute``) and fix one (``fix``). ``intake`` gives ``tracker`` (Jira) and ``github``."""

    RANK = {"open": 0, "draft": 0, "approved": 0, "merged": 1}  # a pull request closed without merging counts as not there

    def __init__(self, root: Path, intake: Any, days: int = 60):
        self.root, self.intake, self.days = Path(root), intake, days
        self._found: dict[str, list[dict]] = {}  # per ticket, its pull requests as seen at the last refresh
        self._looked: set[str] = set()  # the tickets whose pull requests the last refresh looked up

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

    def rule(self, tracker: Any) -> str:
        merged, st = merged_statuses(tracker), tracker.statuses
        finished = (f"{' or '.join(repr(m) for m in merged)} (or done)" if merged else "done")
        fix = f"the fix moves it to {merged[0]!r}" if merged else "the fix takes the first move Jira offers to a done status"
        ignored = tracker.conf.get("ticketStatusIgnore") or []
        ignored = [ignored] if isinstance(ignored, str) else ignored
        return (f"A ticket with subtasks follows them: work still to do means {st['started']!r}; only pull requests left to review means "
                f"{st['prOpened']!r}; all merged or closed means {finished}, and {fix}. A subtask follows its own pull request the same way. A "
                f"ticket without subtasks with an open pull request means {st['started']!r}; a merged one is left to you. A pull request "
                f"closed without merging counts as not there."
                + (f" Tickets in {', '.join(repr(i) for i in ignored)} are left out." if ignored else ""))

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
        newest_first = sorted((p for p in prs if p["state"] in self.RANK), key=lambda p: p.get("updatedAt") or "", reverse=True)
        return min(newest_first, key=lambda p: self.RANK[p["state"]]) if newest_first else None

    # -- what each ticket should be ------------------------------------------------------------------------------------------------------

    def _finished_status(self, tracker: Any, t: dict) -> bool:
        status = t["status"].strip().lower()
        return status in (m.lower() for m in merged_statuses(tracker)) or t.get("category") == "done" or status in ignored_statuses(tracker)

    def _work(self, tracker: Any, t: dict, pr: dict | None) -> str:
        """Where a subtask stands: ``review``, ``finished``, ``planned`` or ``working``."""
        if pr is not None:
            return "review" if pr["state"] in OPEN else "finished"
        if self._finished_status(tracker, t):
            return "finished"
        if t["status"].strip().lower() == tracker.statuses["prOpened"].lower():
            return "review"
        return "planned" if t.get("category") == "new" else "working"

    @staticmethod
    def _subtask_reason(want: str | None, subs: list[dict], works: list[str]) -> str | None:
        """Why the subtasks make the parent ``want``: the subtasks that decide it, with their status or pull request."""
        def names(rows: list[dict], what) -> str:
            shown = [f"{r['key']} “{r['title']}” ({what(r)})" for r in rows[:3]]
            return ", ".join(shown) + (f" and {len(rows) - 3} more" if len(rows) > 3 else "")
        if want == "started":
            left = [s for s, w in zip(subs, works) if w in ("working", "planned")]
            return f"Work left in {len(left)} of {len(subs)} subtasks: " + names(left, lambda r: f"is “{r['status']}”") + "."
        if want == "review":
            review = [s for s, w in zip(subs, works) if w == "review"]
            return ("No work left, but pull requests still to review: "
                    + names(review, lambda r: f"pull request #{r['prNumber']} {r['prState']}" if r["prNumber"] else f"is “{r['status']}”") + ".")
        if want == "finished":
            return f"All {len(subs)} subtasks are merged or closed."
        return None

    @staticmethod
    def _want_from_subtasks(works: list[str]) -> str | None:
        if all(w == "planned" for w in works):
            return None
        if any(w in ("working", "planned") for w in works):
            return "started"
        return "review" if "review" in works else "finished"

    def _judge(self, tracker: Any, key: str, row: dict, t: dict, want: str | None, reason: str | None) -> None:
        """Set ``matches``, ``target``, ``note`` and ``reason`` of the row for the status the ticket should have (``want``, because of
        ``reason``)."""
        status = t["status"].strip().lower()
        if status in ignored_statuses(tracker) or want is None:
            return
        if want in ("started", "review"):
            name = tracker.statuses["started" if want == "started" else "prOpened"]
            if status != name.lower():
                row.update(matches=False, target=name, reason=reason)
        elif not self._finished_status(tracker, t):
            merged = merged_statuses(tracker)
            row.update(matches=False, reason=reason)
            if merged:
                row["target"] = merged[0]
            else:
                try:
                    row["target"] = tracker.done_status(key)
                except Exception as e:  # noqa: BLE001
                    row["note"] = f"Cannot ask Jira where this ticket can go: {e}"
                if not row["target"] and not row["note"]:
                    row["note"] = "Jira offers no move to a done status from here: move it by hand."

    def _row(self, tracker: Any, key: str, t: dict, pr: dict | None, run_id: str | None) -> dict:
        """The row of a ticket judged by its own pull request (a ticket without subtasks, or a subtask)."""
        row = {"key": key, "title": t["title"], "url": t["url"], "assignee": t.get("assignee"), "status": t["status"],
               "prState": pr["state"] if pr else None, "prNumber": pr["number"] if pr else None, "prUrl": pr["url"] if pr else None,
               "runId": run_id, "matches": True, "target": None, "note": None, "reason": None, "subtasks": None}
        if pr is None:
            if t["status"].strip().lower() == tracker.statuses["prOpened"].lower() and t["status"].strip().lower() not in ignored_statuses(tracker):
                row.update(matches=False, note="Nothing to move it to: check it by hand.",
                           reason=f"It is “{t['status']}”, but no open or merged pull request names it.")
            return row
        if not t.get("parent"):  # not a subtask: an open pull request means the work goes on; a merged one is left to the person
            if pr["state"] in OPEN:
                self._judge(tracker, key, row, t, "started", f"Its pull request #{pr['number']} is {pr['state']}: work on it goes on.")
            return row
        self._judge(tracker, key, row, t, "review" if pr["state"] in OPEN else "finished", f"Its pull request #{pr['number']} is {pr['state']}.")
        return row

    def _group(self, tracker: Any, key: str, tickets: dict[str, dict], children: list[str], prs: dict[str, list[dict]],
               runs: dict[str, dict]) -> dict:
        """The ticket's row; with subtasks, judged by them and carrying their rows under ``subtasks``."""
        run_id = lambda k: (runs.get(k) or {}).get("runId")  # noqa: E731
        t = tickets[key]
        if not children:
            return self._row(tracker, key, t, self._best(prs.get(key, [])), run_id(key))
        subs = [self._row(tracker, c, tickets[c], self._best(prs.get(c, [])), run_id(c)) for c in children]
        works = [self._work(tracker, tickets[c], self._best(prs.get(c, []))) for c in children]
        row = {"key": key, "title": t["title"], "url": t["url"], "assignee": t.get("assignee"), "status": t["status"], "prState": None,
               "prNumber": None, "prUrl": None, "runId": run_id(key), "matches": True, "target": None, "note": None, "reason": None,
               "subtasks": subs}
        want = self._want_from_subtasks(works)
        self._judge(tracker, key, row, t, want, self._subtask_reason(want, subs, works))
        return row

    @staticmethod
    def _bad(row: dict) -> int:
        return (not row["matches"]) + sum(not s["matches"] for s in row["subtasks"] or [])

    def _tickets(self, tracker: Any, tickets: dict[str, dict]) -> tuple[dict[str, dict], dict[str, list[str]]]:
        """Add the parents outside the sprint and every subtask of the parents; per parent, its subtasks."""
        parents = {k for k, t in tickets.items() if t.get("subtasks")} | {t["parent"] for t in tickets.values() if t.get("parent")}
        try:
            missing = sorted(parents - tickets.keys())
            if missing:
                tickets = {**tickets, **tracker.ticket_states(missing)}
            subs = tracker.subtasks_of(sorted(parents)) if parents else {}
        except Exception as e:  # noqa: BLE001
            raise Upstream(f"cannot read the subtasks from Jira: {e}") from None
        tickets = {**tickets, **subs}
        children: dict[str, list[str]] = {}
        for k, t in tickets.items():
            if t.get("parent") in tickets:
                children.setdefault(t["parent"], []).append(k)
        return tickets, children

    def execute(self) -> dict:
        tracker, github = self._parts()
        try:
            sprint, tickets = tracker.sprint_states()
        except Exception as e:  # noqa: BLE001
            raise Upstream(f"cannot read the sprint from Jira: {e}") from None
        outside = sorted(worked_on(self.root, self.days) - tickets.keys())
        if outside:
            try:
                tickets = {**tickets, **tracker.ticket_states(outside)}
            except Exception as e:  # noqa: BLE001
                raise Upstream(f"cannot read the tickets the factory worked on from Jira: {e}") from None
        tickets, children = self._tickets(tracker, tickets)
        ignored = ignored_statuses(tracker)
        top = sorted(k for k, t in tickets.items() if not (t.get("parent") in tickets) and t["status"].strip().lower() not in ignored)
        keys = set(top) | {c for k in top for c in children.get(k, [])}
        try:
            recent, calls = github.recent_prs(self.days)
        except Exception as e:  # noqa: BLE001
            raise Upstream(f"cannot read the pull requests from GitHub: {e}") from None
        found, more = self._pull_requests(github, keys, recent)
        self._found, self._looked = found, keys
        runs = pull_requests(self.root)
        rows = [self._group(tracker, k, tickets, children.get(k, []), found, runs) for k in top]
        bad = [r for r in rows if self._bad(r)]
        return {"sprint": sprint, "checked": len(keys), "mismatched": sum(self._bad(r) for r in bad), "rows": bad, "rule": self.rule(tracker),
                "githubCalls": calls + more}

    def _current(self, tracker: Any, github: Any, key: str) -> dict:
        """The row of the ticket's parent (or of the ticket, without one), with its subtasks, from what Jira and GitHub say now: the pull
        requests' states are asked again (the list of them comes from the last refresh, or is looked up now when there was none)."""
        try:
            tickets = tracker.ticket_states([key])
            if key not in tickets:
                raise NotFound(f"Jira does not know {key}")
            top = tickets[key].get("parent") or key
            if top not in tickets:
                tickets.update(tracker.ticket_states([top]))
            subs = tracker.subtasks_of([top]) if (tickets[top].get("subtasks") or top != key) else {}
        except NotFound:
            raise
        except Exception as e:  # noqa: BLE001
            raise Upstream(f"cannot read {key} from Jira: {e}") from None
        tickets.update(subs)
        children = [k for k, t in tickets.items() if t.get("parent") == top]
        keys = {top, *children}
        if keys <= self._looked:
            known = {k: self._found.get(k, []) for k in keys}
            numbers = sorted({p["number"] for v in known.values() for p in v})
            try:
                states = github.pr_states(numbers) if numbers else {}
            except Exception as e:  # noqa: BLE001
                raise Upstream(f"cannot read the pull requests from GitHub: {e}") from None
            prs = {k: [{**p, **states[p["number"]]} for p in v if p["number"] in states] for k, v in known.items()}
        else:
            try:
                recent, _ = github.recent_prs(self.days)
            except Exception as e:  # noqa: BLE001
                raise Upstream(f"cannot read the pull requests from GitHub: {e}") from None
            prs = self._pull_requests(github, keys, recent)[0]
        return self._group(tracker, top, tickets, children, prs, pull_requests(self.root))

    @staticmethod
    def _find(group: dict, key: str) -> dict:
        return next((r for r in [group, *(group["subtasks"] or [])] if r["key"] == key), group)

    def fix(self, key: str) -> dict:
        """Move exactly this ticket to where its pull request or its subtasks say it should be, after checking again. Returns the row of its
        parent (or its own, without one), with the subtasks, as it is now."""
        tracker, github = self._parts()
        group = self._current(tracker, github, key)
        row = self._find(group, key)
        if row["matches"]:
            return group
        if not row["target"]:
            raise Conflict(row["note"] or f"there is no move to fix {key}")
        try:
            tracker.move(key, row["target"])
        except Exception as e:  # noqa: BLE001
            raise Upstream(f"Jira refused to move {key} to {row['target']!r}: {e}") from None
        return self._current(tracker, github, key)
