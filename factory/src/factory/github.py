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

MARKER = "<!-- factory:evidence run={run} -->"


class GitHubError(Exception):
    def __init__(self, status: int, message: str, method: str = "", path: str = ""):
        super().__init__(f"GitHub {status} on {method} {path}: {message}")
        self.status = status


class GitHub:
    def __init__(self, repo: str, token: str, api: str = "https://api.github.com", retries: int = 3,
                 backoff: float = 1.0):
        self.repo, self.token, self.api = repo, token, api.rstrip("/")
        self.retries, self.backoff = retries, backoff

    # -- transport -----------------------------------------------------------

    def _call(self, method: str, path: str, body: Any = None) -> Any:
        url = f"{self.api}/repos/{self.repo}/{path}"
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
                transient = e.code in (429, 500, 502, 503, 504) or (e.code == 403 and "rate limit" in msg.lower())
                if not transient:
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

    def claim(self, number: int, ready: str = "factory:ready", claimed: str = "factory:claimed") -> None:
        self._call("POST", f"issues/{number}/labels", {"labels": [claimed]})
        try:
            self._call("DELETE", f"issues/{number}/labels/{ready}")
        except GitHubError as e:
            if e.status != 404:
                raise

    def upsert_marker_comment(self, number: int, run_id: str, body: str) -> int:
        marker = MARKER.format(run=run_id)
        for c in self._paged(f"issues/{number}/comments"):
            if marker in c["body"]:
                if c["body"] != body:
                    self._call("PATCH", f"issues/comments/{c['id']}", {"body": body})
                return c["id"]
        return self._call("POST", f"issues/{number}/comments", {"body": body})["id"]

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

    def checks(self, pr_number: int) -> dict:
        pr = self.get_pr(pr_number)
        runs = self._call("GET", f"commits/{pr['head']['sha']}/check-runs")["check_runs"]
        failed = [r["name"] for r in runs if r["status"] == "completed" and r["conclusion"] not in ("success", "neutral", "skipped")]
        pending = [r["name"] for r in runs if r["status"] != "completed"]
        state = "failure" if failed else "pending" if pending else "success"
        return {"state": state, "total": len(runs), "failed": failed, "pending": pending}

    def preflight(self, issue: int) -> dict:
        """Cheap permission probe before publishing: can we read the ticket and comment on it?"""
        try:
            self.get_issue(issue)
        except GitHubError:
            return {"read": False, "comment": None}
        return {"read": True, "comment": None}  # write access is only confirmed by the first write


def publish_evidence(gh: GitHub, issue: int, bundle_dir) -> int:
    """Publish a written evidence bundle as the Run's one updatable comment; returns the comment id."""
    from pathlib import Path

    d = Path(bundle_dir)
    manifest = json.loads((d / "manifest.json").read_text("utf-8"))
    return gh.upsert_marker_comment(issue, manifest["runId"], (d / "comment.md").read_text("utf-8"))
