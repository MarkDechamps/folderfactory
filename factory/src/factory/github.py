"""GitHub adapter (map ticket 03/14): REST over urllib, small and dependency-free.

The engine, not the agent, holds the token. Methods are idempotent where the Run may repeat them
after a crash (claim, upsert comment, open PR).
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any

from . import cilog

MARKER = "<!-- factory:evidence run={run} -->"


class GitHubError(Exception):
    def __init__(self, status: int, message: str, method: str = "", path: str = ""):
        super().__init__(f"GitHub {status} on {method} {path}: {message}")
        self.status = status
        # GitHub is down or busy, or the network is (status 0): asking again later can work. Anything else will fail the same way again.
        self.transient = status in (0, 429, 500, 502, 503, 504) or (status == 403 and "rate limit" in message.lower())


class GitHub:
    def __init__(self, repo: str, token: str, api: str = "https://api.github.com", retries: int = 3,
                 backoff: float = 1.0):
        self.repo, self.token, self.api = repo, token, api.rstrip("/")
        self.retries, self.backoff = retries, backoff

    # -- transport -----------------------------------------------------------

    def _call(self, method: str, path: str, body: Any = None, url: str | None = None) -> Any:
        url = url or f"{self.api}/repos/{self.repo}/{path}"
        data = json.dumps(body).encode() if body is not None else None
        last: GitHubError | None = None
        for attempt in range(self.retries + 1):
            req = urllib.request.Request(url, data=data, method=method, headers={
                "Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json", "User-Agent": "factory-engine"})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                msg = e.read().decode("utf-8", "replace")[:200]
                try:
                    msg = json.loads(msg).get("message", msg)
                except ValueError:
                    pass
                last = GitHubError(e.code, msg, method, path)
                if not last.transient:
                    raise last from None
            except (urllib.error.URLError, TimeoutError) as e:
                last = GitHubError(0, f"network error: {e}", method, path)
            if attempt < self.retries:
                time.sleep(self.backoff * (2 ** attempt))
        raise last  # type: ignore[misc]

    def _paged(self, path: str, per_page: int = 100) -> list:
        out, page = [], 1
        sep = "&" if "?" in path else "?"
        while True:
            chunk = self._call("GET", f"{path}{sep}per_page={per_page}&page={page}")
            out += chunk
            if len(chunk) < per_page:
                return out
            page += 1

    # -- issues --------------------------------------------------------------

    def get_issue(self, number: int) -> dict:
        return self._call("GET", f"issues/{number}")

    def list_issues(self, label: str, per_page: int = 100) -> list[dict]:
        return self._paged(f"issues?state=open&labels={label}", per_page)

    def create_issue(self, title: str, body: str, labels: list[str]) -> dict:
        return self._call("POST", "issues", {"title": title, "body": body, "labels": labels})

    def list_open_issues(self) -> list[dict]:
        """Every open issue (GitHub lists pull requests here too; those are dropped)."""
        return [i for i in self._paged("issues?state=open") if "pull_request" not in i]

    def me(self) -> dict:
        """The user the token belongs to."""
        return self._call("GET", "user", url=f"{self.api}/user")

    def add_assignee(self, number: int, login: str) -> None:
        self._call("POST", f"issues/{number}/assignees", {"assignees": [login]})

    def claim(self, number: int, ready: str = "factory:ready", claimed: str = "factory:claimed") -> None:
        self._call("POST", f"issues/{number}/labels", {"labels": [claimed]})
        try:
            self._call("DELETE", f"issues/{number}/labels/{ready}")
        except GitHubError as e:
            if e.status != 404:
                raise

    def upsert_marker_comment(self, number: int, run_id: str, body: str) -> int:
        return self.upsert_comment(number, MARKER.format(run=run_id), body)

    # -- pull requests -------------------------------------------------------

    def open_pr(self, *, head: str, base: str, title: str, body: str) -> dict:
        owner = self.repo.split("/")[0]
        existing = self._call("GET", f"pulls?state=open&head={owner}:{head}")
        if existing:
            pr = existing[0]
            return self._call("PATCH", f"pulls/{pr['number']}", {"title": title, "body": body})
        return self._call("POST", "pulls", {"title": title, "body": body, "head": head, "base": base})

    def get_pr(self, number: int) -> dict:
        return self._call("GET", f"pulls/{number}")

    def merge_pr(self, number: int, sha: str, method: str = "squash") -> bool:
        """Merge only if the head is still ``sha`` (the approval is pinned to what the human saw)."""
        try:
            self._call("PUT", f"pulls/{number}/merge", {"sha": sha, "merge_method": method})
        except GitHubError as e:
            if e.status == 409:
                raise GitHubError(409, "head moved since approval; merge refused", "PUT", f"pulls/{number}/merge") from None
            raise
        return True

    def pr_remarks(self, number: int) -> list[dict]:
        """The conversation on the pull request: conversation comments, inline review comments and review texts, oldest first. Bots are left
        out. The factory's own comments (they carry a ``<!-- factory:`` marker) are kept with ``byFactory`` set, so an agent that reads the
        conversation sees what the factory already answered. Ids are prefixed by kind, so they never clash.

        ``state`` is the review decision a remark belongs to (``CHANGES_REQUESTED``, ``COMMENTED``, ``APPROVED``, ...; an inline comment
        takes the state of its review), None for a conversation comment. A review that asks for changes is kept even without text, because
        it is what starts a fix round. An inline reply carries ``thread``: the id of the comment that started its thread."""
        reviews = [r for r in self._paged(f"pulls/{number}/reviews") if r.get("state") != "PENDING"]
        state_of = {r["id"]: r.get("state") for r in reviews}

        def remark(kind: str, c: dict, keep_empty: bool = False, **extra) -> dict | None:
            body, user = (c.get("body") or "").strip(), c.get("user") or {}
            if (not body and not keep_empty) or user.get("type") == "Bot":
                return None
            return {"id": f"{kind}{c['id']}", "author": user.get("login", "?"), "url": c.get("html_url", ""), "body": body,
                    "at": c.get("submitted_at") or c.get("created_at") or "", "byFactory": "<!-- factory:" in body, **extra}

        found = [remark("c", c, state=None) for c in self._paged(f"issues/{number}/comments")]
        found += [remark("l", c, state=state_of.get(c.get("pull_request_review_id")), path=c.get("path"), line=c.get("line") or c.get("original_line"),
                         commit=c.get("original_commit_id") or c.get("commit_id"), **({"thread": f"l{c['in_reply_to_id']}"} if c.get("in_reply_to_id") else {}))
                  for c in self._paged(f"pulls/{number}/comments")]
        found += [remark("r", r, keep_empty=r.get("state") == "CHANGES_REQUESTED", state=r.get("state")) for r in reviews]
        return sorted((r for r in found if r), key=lambda r: r["at"])

    def _graphql(self, query: str, variables: dict) -> dict:
        """GitHub's GraphQL API (resolving a review thread has no REST call). On GitHub Enterprise ``.../api/v3`` becomes ``.../api/graphql``."""
        url = self.api[:-3] + "graphql" if self.api.endswith("/v3") else self.api + "/graphql"
        out = self._call("POST", "graphql", {"query": query, "variables": variables}, url=url) or {}
        if out.get("errors"):
            raise GitHubError(200, "; ".join(e.get("message", "?") for e in out["errors"])[:200], "POST", "graphql")
        return out.get("data") or {}

    def reply_to_review_comment(self, number: int, comment_id: int, marker: str, body: str) -> int:
        """A reply in the thread of an inline review comment, one per ``marker``: updated when it exists, so a repeated step never posts twice."""
        for c in self._paged(f"pulls/{number}/comments"):
            if c.get("in_reply_to_id") == comment_id and marker in (c.get("body") or ""):
                if c["body"] != body:
                    self._call("PATCH", f"pulls/comments/{c['id']}", {"body": body})
                return c["id"]
        return self._call("POST", f"pulls/{number}/comments/{comment_id}/replies", {"body": body})["id"]

    def resolve_review_thread(self, number: int, comment_id: int) -> bool:
        """Resolve the review thread that starts with inline comment ``comment_id``. False when there is no such thread."""
        owner, name = self.repo.split("/", 1)
        query = ("query($o:String!,$n:String!,$p:Int!,$c:String){repository(owner:$o,name:$n){pullRequest(number:$p){reviewThreads(first:100,after:$c)"
                 "{pageInfo{hasNextPage endCursor} nodes{id isResolved comments(first:1){nodes{databaseId}}}}}}}")
        cursor = None
        while True:
            threads = self._graphql(query, {"o": owner, "n": name, "p": number, "c": cursor})["repository"]["pullRequest"]["reviewThreads"]
            for t in threads["nodes"]:
                if any(c.get("databaseId") == comment_id for c in t["comments"]["nodes"]):
                    if not t["isResolved"]:
                        self._graphql("mutation($t:ID!){resolveReviewThread(input:{threadId:$t}){thread{isResolved}}}", {"t": t["id"]})
                    return True
            if not threads["pageInfo"]["hasNextPage"]:
                return False
            cursor = threads["pageInfo"]["endCursor"]

    def pr_states(self, numbers: list[int], batch: int = 50) -> dict[int, dict]:
        """Where each pull request stands, in one GraphQL call per ``batch`` pull requests: ``state`` is ``open``, ``draft``, ``approved``
        (open, a colleague's latest review approves it, nobody's asks for changes), ``merged`` or ``closed`` (without merging). A number GitHub
        does not know is left out."""
        owner, name = self.repo.split("/", 1)
        out: dict[int, dict] = {}
        nums = sorted(set(int(n) for n in numbers))
        for start in range(0, len(nums), batch):
            part = nums[start:start + batch]
            fields = "number url state isDraft merged latestReviews(first:50){nodes{state}}"
            query = "query($o:String!,$n:String!){repository(owner:$o,name:$n){" + " ".join(
                f"p{n}:pullRequest(number:{n}){{{fields}}}" for n in part) + "}}"
            try:
                repo = self._graphql(query, {"o": owner, "n": name}).get("repository") or {}
            except GitHubError as e:
                if e.status != 200 or "Could not resolve" not in str(e):
                    raise
                repo = {}  # a deleted pull request: ask one by one so the others still count
                for n in part:
                    try:
                        repo.update(self._graphql("query($o:String!,$n:String!){repository(owner:$o,name:$n){"
                                                  f"p{n}:pullRequest(number:{n}){{{fields}}}}}}}", {"o": owner, "n": name}).get("repository") or {})
                    except GitHubError:
                        pass
            for n in part:
                pr = repo.get(f"p{n}")
                if not pr:
                    continue
                out[n] = {"state": pr_state(pr), "url": pr.get("url") or ""}
        return out

    def recent_prs(self, days: int = 60, now: float | None = None) -> tuple[list[dict], int]:
        """The repository's pull requests updated in the last ``days`` days, newest first, with title, head branch and state (see
        ``pr_state``): one GraphQL call per 100 pull requests. Returns the pull requests and the number of calls it took."""
        owner, name = self.repo.split("/", 1)
        cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime((now if now is not None else time.time()) - days * 86400))
        query = ("query($o:String!,$n:String!,$c:String){repository(owner:$o,name:$n){pullRequests(first:100,after:$c,"
                 "orderBy:{field:UPDATED_AT,direction:DESC}){pageInfo{hasNextPage endCursor} nodes{number url title headRefName state isDraft "
                 "merged updatedAt latestReviews(first:50){nodes{state}}}}}}")
        out, cursor, calls = [], None, 0
        while True:
            calls += 1
            page = self._graphql(query, {"o": owner, "n": name, "c": cursor})["repository"]["pullRequests"]
            for pr in page["nodes"]:
                if (pr.get("updatedAt") or "") < cutoff:
                    return out, calls
                out.append({"number": pr["number"], "url": pr.get("url") or "", "title": pr.get("title") or "", "branch": pr.get("headRefName") or "",
                            "state": pr_state(pr), "updatedAt": pr.get("updatedAt") or ""})
            if not page["pageInfo"]["hasNextPage"]:
                return out, calls
            cursor = page["pageInfo"]["endCursor"]

    def pr_approval(self, number: int) -> dict:
        """Did colleagues approve the pull request? Each reviewer's latest decision counts; a plain comment is no decision.
        ``state``: ``changes_requested`` when anyone's latest decision asks for changes, else ``approved`` when anyone approved, else ``waiting``.
        ``approvedAt``: when the most recent of the approvals that still count was given; None without one."""
        latest: dict[str, tuple[str, str]] = {}
        for r in self._paged(f"pulls/{number}/reviews"):
            state, who = r.get("state"), (r.get("user") or {}).get("login")
            if who and state in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                latest[who] = (state, r.get("submitted_at") or "")
        approved = sorted(w for w, (s, _) in latest.items() if s == "APPROVED")
        changes = sorted(w for w, (s, _) in latest.items() if s == "CHANGES_REQUESTED")
        approved_at = max((at for s, at in latest.values() if s == "APPROVED" and at), default=None)
        return {"state": "changes_requested" if changes else "approved" if approved else "waiting",
                "approvedBy": approved, "approvedAt": approved_at, "changesBy": changes}

    def upsert_comment(self, number: int, marker: str, body: str) -> int:
        """One comment per ``marker`` (an HTML comment in its body): updated when it exists, so a repeated step never posts twice."""
        for c in self._paged(f"issues/{number}/comments"):
            if marker in c["body"]:
                if c["body"] != body:
                    self._call("PATCH", f"issues/comments/{c['id']}", {"body": body})
                return c["id"]
        return self._call("POST", f"issues/{number}/comments", {"body": body})["id"]

    def checks(self, pr_number: int) -> dict:
        """The checks on the pull request's head commit. On a failure, ``details`` says what each failed check reported (its summary, its
        failure annotations, and for a GitHub Actions job the error lines of its log: see ``cilog``), so the agent knows what to fix and
        which tests to run. ``infra`` names the failed checks whose log shows only an infrastructure fault (check name: what broke), and
        ``jobs`` the Actions job behind each failed check (check name: job id), so the caller can run such a job again instead."""
        pr = self.get_pr(pr_number)
        sha = pr["head"]["sha"]
        runs = self._call("GET", f"commits/{sha}/check-runs")["check_runs"]
        bad = [r for r in runs if r["status"] == "completed" and r["conclusion"] not in ("success", "neutral", "skipped")]
        pending = [r["name"] for r in runs if r["status"] != "completed"]
        state = "failure" if bad else "pending" if pending else "success"
        details, infra, jobs = [], {}, {}
        warnings = [w for r in runs if r["status"] == "completed" for w in self._warnings(r)]
        for r in bad:
            job = actions_job(r)
            log = self.job_log(job) if job else None
            if job:
                jobs[r["name"]] = job
            if log is not None and (label := cilog.infrastructure(log)):
                infra[r["name"]] = label
            details.append(self._failure_details(r, log=log))
        return {"state": state, "total": len(runs), "failed": [r["name"] for r in bad], "pending": pending, "sha": sha,
                "details": "\n\n".join(details), "infra": infra, "jobs": jobs, "warnings": warnings}

    def pr_files(self, pr_number: int) -> list[str]:
        """The paths the pull request changes."""
        return [f["filename"] for f in self._call("GET", f"pulls/{pr_number}/files?per_page=100") or []]

    def _annotations(self, run: dict, limit: int) -> list[dict]:
        if not (run.get("output") or {}).get("annotations_count") or run.get("id") is None:
            return []
        try:
            return self._call("GET", f"check-runs/{run['id']}/annotations?per_page={limit}") or []
        except GitHubError:
            return []

    @staticmethod
    def _note(a: dict) -> str:
        where = f"{a.get('path', '')}:{a.get('start_line', '')}".strip(":")
        return f"- {where} {a.get('title') or ''}: {(a.get('message') or '').strip()[:600]}".replace("  ", " ")

    def _warnings(self, run: dict, limit: int = 50) -> list[dict]:
        """The warning annotations of a check ({"path", "note"}): the compiler's warnings about the files of a pull request show up here."""
        return [{"path": a.get("path", ""), "note": self._note(a)} for a in self._annotations(run, limit) if a.get("annotation_level") == "warning"]

    def job_log(self, job_id: int) -> str | None:
        """The plain-text log of a GitHub Actions job, or None when it cannot be read (no "Actions: read" permission, expired, not Actions).
        GitHub answers with a redirect to short-lived storage that must be fetched without the token."""
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        req = urllib.request.Request(f"{self.api}/repos/{self.repo}/actions/jobs/{job_id}/logs", headers={
            "Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "factory-engine"})
        try:
            try:
                with urllib.request.build_opener(NoRedirect).open(req, timeout=30) as resp:
                    return resp.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                if e.code not in (301, 302, 303, 307, 308) or not e.headers.get("Location"):
                    return None
                where = e.headers["Location"]
            with urllib.request.urlopen(urllib.request.Request(where, headers={"User-Agent": "factory-engine"}), timeout=60) as resp:
                return resp.read().decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return None

    def rerun_job(self, job_id: int) -> None:
        """Run one GitHub Actions job again (needs "Actions: write")."""
        self._call("POST", f"actions/jobs/{job_id}/rerun", {})

    def _failure_details(self, run: dict, max_notes: int = 20, room: int = 3000, log: str | None = None) -> str:
        out = run.get("output") or {}
        lines = [f"Check {run['name']!r}: {run.get('conclusion')}" + (f" ({out['title']})" if out.get("title") else "")]
        if out.get("summary"):
            lines.append(out["summary"].strip()[:room])
        found = cilog.excerpt(log) if log else ""
        if found:
            lines.append("The error lines of its log:\n" + found)
        # Notices are other steps talking (a dependency snapshot upload, a cache report): they say nothing about the failure.
        lines += [self._note(a) for a in self._annotations(run, max_notes) if a.get("annotation_level") != "notice"][:max_notes]
        return "\n".join(lines)

    def preflight(self, issue: int) -> dict:
        """Cheap permission probe before publishing: can we read the ticket and comment on it?"""
        try:
            self.get_issue(issue)
        except GitHubError:
            return {"read": False, "comment": None}
        return {"read": True, "comment": None}  # write access is only confirmed by the first write


def pr_state(pr: dict) -> str:
    """A GraphQL pull request in one word: ``merged``, ``closed`` (without merging), ``draft``, ``approved`` (open, a colleague's latest
    review approves it and nobody's asks for changes) or ``open``."""
    reviews = [r.get("state") for r in (pr.get("latestReviews") or {}).get("nodes") or []]
    if pr.get("merged") or pr.get("state") == "MERGED":
        return "merged"
    if pr.get("state") == "CLOSED":
        return "closed"
    if pr.get("isDraft"):
        return "draft"
    if "APPROVED" in reviews and "CHANGES_REQUESTED" not in reviews:
        return "approved"
    return "open"


def publish_evidence(gh: GitHub, issue: int, bundle_dir) -> int:
    """Publish a written evidence bundle as the Run's one updatable comment; returns the comment id."""
    from pathlib import Path

    d = Path(bundle_dir)
    manifest = json.loads((d / "manifest.json").read_text("utf-8"))
    return gh.upsert_marker_comment(issue, manifest["runId"], (d / "comment.md").read_text("utf-8"))


def actions_job(run: dict) -> int | None:
    """The GitHub Actions job behind a check run (its id), or None for checks of other apps."""
    m = re.search(r"/actions/runs/\d+/job(?:s)?/(\d+)", str(run.get("details_url") or run.get("html_url") or ""))
    return int(m.group(1)) if m else None


def checks_reason(c: dict) -> str:
    """What the fix loop's agent is told when the checks on the pull request failed (see ``GitHub.checks``)."""
    details = c.get("details") or ""
    return ("The checks on the pull request failed: " + ", ".join(c["failed"]) + ". "
            + (f"This is what they reported:\n{details}\n\n" if details.strip() else "They reported no details. ")
            + "Find the cause in the code and the tests and fix it. Run the failing tests by name first (they are often older tests that the "
            "factory did not run), then the tests of this branch.")
