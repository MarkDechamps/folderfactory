"""The Maintenance tab's clean-up: done tickets on the board, and the clones (Workspaces) that tickets leave on disk.

Cleaning up a ticket does two things. Its finished Run leaves the board: only hidden, the Run record stays (the Runs tab still lists it, and
retros learn from it); the hidden Runs are named in ``board-removed.json`` in the data folder, next to ``settings.json``. And its Workspace
(``<data>/workspaces/<ticket>``) is deleted for real: the pull request and its branch live on GitHub, and a new Run of the ticket clones again.
A ticket whose Run failed or was stopped keeps its Workspace: continuing that Run needs the work in it."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..runrecord import RunNotFound, RunView, list_runs
from ..workspace import remove_workspace
from .errors import Conflict, NotFound
from .handled import Dismissals
from .overview import ticket_link
from .runs import check_identifier

REMOVED_FILE = "board-removed.json"
FINISHED = ("succeeded", "aborted")  # the board's Done column
STOPPED = ("failed", "cancelled")


def _when(iso: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None


def key_of(ticket: str, run_id: str) -> str:
    return f"{ticket}/{run_id}"


def folder_size(top: Path) -> int:
    """Bytes of the files under a folder, without following links. 0 when it cannot be read."""
    total, todo = 0, [top]
    while todo:
        try:
            with os.scandir(todo.pop()) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            todo.append(Path(e.path))
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


class Cleanup:
    def __init__(self, root: Path, removed: Dismissals, data_dir: Path):
        self.root, self.removed, self.data_dir = Path(root), removed, Path(data_dir)

    def _latest_runs(self) -> dict[str, dict]:
        """Each ticket's newest Run (its run.json)."""
        out: dict[str, dict] = {}
        for d in list_runs(self.root):
            try:
                run = RunView.load(d).run
            except RunNotFound:
                continue
            t = d.parent.name
            if t not in out or run["runId"] > out[t]["runId"]:
                out[t] = run
        return out

    def _blocker(self, latest: dict | None) -> str | None:
        """Why the ticket cannot be cleaned up now, in plain words; None when it can."""
        if latest is None or latest["status"] in FINISHED:
            return None
        if latest["status"] in STOPPED:
            return "Its Run stopped. Retrying it needs these files: continue it, or start it over, first."
        return "The factory is still working on it."

    def list(self) -> list[dict]:
        """Every ticket that is done and still on the board, or that has a Workspace on disk, newest first."""
        hidden = self.removed.read()
        ws_dir = self.data_dir / "workspaces"
        with_ws = {p.name for p in ws_dir.iterdir() if p.is_dir()} if ws_dir.is_dir() else set()
        latest_runs = self._latest_runs()
        rows = []
        for t in sorted(with_ws | set(latest_runs)):
            latest = latest_runs.get(t)
            on_board = latest is not None and key_of(t, latest["runId"]) not in hidden
            done = latest is not None and latest["status"] in FINISHED
            if t not in with_ws and not (done and on_board):
                continue
            title, url = ticket_link(latest) if latest else (None, None)
            rows.append({"ticket": t, "ticketTitle": title, "ticketUrl": url, "runId": latest and latest["runId"],
                         "status": latest and latest["status"], "updatedAt": latest and (latest.get("updatedAt") or latest.get("createdAt")),
                         "onBoard": on_board and done, "workspaceBytes": folder_size(ws_dir / t) if t in with_ws else None,
                         "blocked": self._blocker(latest)})
        return sorted(rows, key=lambda r: r["updatedAt"] or "", reverse=True)

    def one(self, ticket: str) -> dict:
        ticket = check_identifier(ticket)
        latest = self._latest_runs().get(ticket)
        if latest is None and not (self.data_dir / "workspaces" / ticket).exists():
            raise NotFound("no such ticket")
        why = self._blocker(latest)
        if why:
            raise Conflict(f"{ticket} cannot be cleaned up: {why}")
        if latest is not None:
            self.removed.add([key_of(ticket, latest["runId"])])
        return {"ticket": ticket, "workspaceDeleted": remove_workspace(self.data_dir, ticket)}

    def all_done(self, older_than_days: int | None = None) -> dict:
        """Clean up every ticket that can be; the rest stay as they are. With ``older_than_days`` (the automatic clean-up), only tickets
        whose Run ended longer ago than that, and never a Workspace without a Run."""
        rows = [r for r in self.list() if not r["blocked"]]
        if older_than_days is not None:
            cutoff = datetime.now(timezone.utc) - timedelta(days=older_than_days)
            rows = [r for r in rows if r["runId"] and (_when(r["updatedAt"]) or cutoff) < cutoff]
        done = []
        for r in rows:
            try:
                done.append(self.one(r["ticket"]))
            except (Conflict, NotFound):  # it changed since the list was read (picked up again): leave it
                continue
        return {"cleaned": len(done), "workspacesDeleted": sum(1 for d in done if d["workspaceDeleted"])}

    def hidden(self) -> set[str]:
        """``<ticket>/<run>`` of the Runs taken off the board."""
        return set(self.removed.read())
