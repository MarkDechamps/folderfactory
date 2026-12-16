"""Trackers: where a Project's tickets live (GitHub Issues or Jira) and how a Run reports back to them.

Code, pull requests and merges always stay on GitHub (``github.py``); only the tickets move. Every tracker gives the same small surface:
list the pickable tickets, read one, mark one started, report a pull request with its evidence, and (for the tech-debt scout) list and
create tickets. A ticket is a dict ``{"id", "key", "title", "body", "url"}``: ``id`` names the Run record folder (``gh-12``, ``PROJ-123``),
``key`` is what a person reads (``#12``, ``PROJ-123``).

What a tracker may change on a ticket is the person's choice on the Settings page, read at the moment of writing (``TicketPolicy``):
"Update ticket comments" (the evidence comment, the pull request link) and "Update ticket status". Both are off until switched on. With
comments off, the comment the factory would have posted is still written into the evidence bundle, so a person can see it.
"""

from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from . import settings
from .evidence import plain_evidence
from .github import GitHub, publish_evidence



class TicketPolicy:
    """The two Settings-page switches, read from settings.json each time (no restart needed). Without a settings file (tests, the CLI), both on."""

    def __init__(self, settings_path: Path | None = None):
        self.path = Path(settings_path) if settings_path else None

    def _get(self, key: str) -> bool:
        return True if self.path is None else settings.value(self.path, key)

    @property
    def comments(self) -> bool:
        return self._get("updateTicketComments")

    @property
    def status(self) -> bool:
        return self._get("updateTicketStatus")

    @property
    def pickup(self) -> bool:
        """"On pick-up, assign the ticket to me and move it to its working status": its own switch, on by default."""
        return self._get("assignOnPickup")

DEPENDS = re.compile(r"(?:blocked by|depends on|needs|requires|after|waits for)\s+(?:issue\s+)?#(\d+)", re.I)


class TrackerError(Exception):
    pass


# -- GitHub Issues --------------------------------------------------------------------------------------------------


class GitHubTracker:
    kind = "github"

    def __init__(self, gh: GitHub, policy: TicketPolicy | None = None):
        self.gh, self.policy = gh, policy or TicketPolicy()

    @staticmethod
    def _ticket(i: dict) -> dict:
        return {"id": f"gh-{i['number']}", "key": f"#{i['number']}", "number": i["number"], "title": i["title"], "body": i.get("body") or "",
                "url": i.get("html_url", "")}

    def list_open(self) -> list[dict]:
        return [{**self._ticket(i), "createdAt": i.get("created_at"),
                 "labels": [{"name": l["name"], "color": l.get("color") or "ededed"} for l in i.get("labels", [])],
                 "dependsOn": [f"gh-{n}" for n in DEPENDS.findall(i.get("body") or "")]}
                for i in self.gh.list_open_issues()]

    def get(self, ref: str | int) -> dict:
        return self._ticket(self.gh.get_issue(int(str(ref).removeprefix("gh-").lstrip("#"))))

    def started(self, ticket: dict) -> list[str]:
        """GitHub has no status to move; the issue is assigned to the token's user (when that switch is on). Returns what went wrong."""
        if not self.policy.pickup:
            return []
        try:
            self._login = getattr(self, "_login", None) or self.gh.me()["login"]
            self.gh.add_assignee(ticket["number"], self._login)
        except Exception as e:  # noqa: BLE001 - the pick-up goes on; the person sees the warning
            return [f"could not assign issue {ticket['key']} to you: {e}"]
        return []

    def pr_reference(self, ticket: dict) -> str:
        return f"Closes #{ticket['number']}"

    def pr_title(self, ticket: dict) -> str:
        return ticket["title"]

    def report_pr(self, ticket: dict, evidence: Path, pr_url: str) -> str:
        if not self.policy.comments:
            return "not posted (ticket comments are off in Settings)"
        publish_evidence(self.gh, ticket["number"], evidence)
        return "posted"

    def summaries(self, limit: int = 100) -> list[str]:
        return [f"#{i['number']} {i['title']}" for i in self.gh.list_open_issues()[:limit]]

    def create(self, title: str, body: str, labels: list[str]) -> dict:
        same = next((i for i in self.gh.list_open_issues() if i["title"].strip().lower() == title.strip().lower()), None)
        issue = same or self.gh.create_issue(title, body, labels)
        return {"key": f"#{issue['number']}", "number": issue["number"], "url": issue.get("html_url", "")}

    def preflight(self) -> str:
        self.gh.list_open_issues()
        return f"GitHub issues of {self.gh.repo}"


# -- Jira Cloud -----------------------------------------------------------------------------------------------------


def adf_to_text(node: Any, depth: int = 0) -> str:
    """Atlassian Document Format to readable Markdown-ish text, for an agent to read. Unknown nodes keep their text."""
    if node is None:
        return ""
    if isinstance(node, list):
        return "".join(adf_to_text(n, depth) for n in node)
    t, kids = node.get("type"), node.get("content") or []
    inner = lambda: "".join(adf_to_text(k, depth) for k in kids)  # noqa: E731
    if t == "text":
        s = node.get("text", "")
        for m in node.get("marks") or []:
            if m.get("type") == "strong":
                s = f"**{s}**"
            elif m.get("type") == "code":
                s = f"`{s}`"
            elif m.get("type") == "link":
                s = f"[{s}]({(m.get('attrs') or {}).get('href', '')})"
        return s
    if t == "hardBreak":
        return "\n"
    if t == "paragraph":
        return inner() + "\n\n"
    if t == "heading":
        return "#" * int((node.get("attrs") or {}).get("level", 2)) + " " + inner() + "\n\n"
    if t in ("bulletList", "orderedList"):
        out = []
        for n, item in enumerate(kids, 1):
            body = "".join(adf_to_text(k, depth + 1) for k in item.get("content") or []).strip()
            out.append("  " * depth + (f"{n}. " if t == "orderedList" else "* ") + body)
        return "\n".join(out) + "\n\n"
    if t == "codeBlock":
        return "```\n" + inner() + "\n```\n\n"
    if t in ("mention", "emoji"):
        return (node.get("attrs") or {}).get("text", "")
    if t in ("inlineCard", "blockCard"):
        return (node.get("attrs") or {}).get("url", "")
    if t == "mediaSingle" or t == "mediaGroup" or t == "media":
        return "[attachment]\n\n" if t != "media" else ""
    if t == "tableRow":
        return "| " + " | ".join(adf_to_text(c, depth).strip().replace("\n", " ") for c in kids) + " |\n"
    if t == "table":
        return inner() + "\n"
    return inner()


def _text(s: str) -> dict:
    return {"type": "text", "text": s}


def _para(*parts: dict) -> dict:
    return {"type": "paragraph", "content": [p for p in parts if p.get("text") or p.get("type") != "text"]}


def markdown_adf(md: str) -> dict:
    """The scout's Markdown as a Jira description: ``## `` headings, ``-``/``*``/``- [ ]``/``1.`` list items and paragraphs. All text stays plain."""
    content: list[dict] = []
    items: list[dict] = []
    para: list[str] = []

    def flush() -> None:
        if para:
            content.append(_para(_text(" ".join(para))))
            para.clear()
        if items:
            content.append({"type": "bulletList", "content": list(items)})
            items.clear()

    for line in md.splitlines():
        s = line.strip()
        h = re.match(r"^(#{1,6})\s+(.*)$", s)
        li = re.match(r"^(?:[-*]|\d+\.)\s+(?:\[[ xX]\]\s+)?(.*)$", s)
        if not s or h:
            flush()
            if h:
                content.append({"type": "heading", "attrs": {"level": min(len(h[1]) + 1, 6)}, "content": [_text(h[2])]})
        elif li:
            if para:
                content.append(_para(_text(" ".join(para))))
                para.clear()
            items.append({"type": "listItem", "content": [_para(_text(li[1]))]})
        else:
            if items:
                flush()
            para.append(s)
    flush()
    return {"type": "doc", "version": 1, "content": content or [_para(_text(" "))]}


VERDICT = {"pass": "pass", "fail": "FAIL", "unproven": "unproven", "untested": "no test", "review": "code review"}


def evidence_adf(run_id: str, ticket_key: str, matrix: dict, pr_url: str | None) -> dict:
    """The Run's evidence as one Jira comment: the plain-words part people read (``plain_evidence``, the same text as on GitHub), then the
    engineer's criterion / result / tests table. All text is plain text nodes (an agent wrote the criteria and test names): nothing becomes a
    mention or a link except the pull request URL the engine got from GitHub."""
    p = plain_evidence(matrix, pr_url)
    strong = lambda t: {"type": "text", "text": t, "marks": [{"type": "strong"}]}  # noqa: E731
    happening = [strong("What is happening: "), _text(p["happening"])]
    if pr_url:
        happening += [_text(" Pull request: "), {"type": "text", "text": pr_url, "marks": [{"type": "link", "attrs": {"href": pr_url}}]}]
    items = [[strong(f"{c}, {w}:"), _text(f" {x}")] if x else [strong(c), _text(f": {w}")] for c, w, x in p["proven"]] + ([[_text(p["more"])]] if p["more"] else [])
    content: list[dict] = [_para(*happening), _para(strong("How it is proven:")),
                           {"type": "bulletList", "content": [{"type": "listItem", "content": [_para(*i)]} for i in items]},
                           _para(strong("What you can do: "), _text(p["can"])),
                           {"type": "heading", "attrs": {"level": 4}, "content": [_text("For the engineer")]}]
    cell = lambda s, header=False: {"type": "tableHeader" if header else "tableCell", "content": [_para(_text(str(s)[:300] or "-"))]}  # noqa: E731
    rows = [{"type": "tableRow", "content": [cell("Criterion", True), cell("Result", True), cell("Tests", True)]}]
    for r in matrix["rows"][:60]:
        tests = ", ".join(f"{t['name']} ({t['status']})" for t in r["tests"]) or "-"
        rows.append({"type": "tableRow", "content": [cell(r["criterion"]), cell(VERDICT.get(r["verdict"], r["verdict"])), cell(tests)]})
    content.append({"type": "table", "content": rows})
    if len(matrix["rows"]) > 60:
        content.append(_para(_text(f"{len(matrix['rows']) - 60} more criteria in the attached trace.json.")))
    content.append(_para(_text(f"factory-run: {run_id}")))
    return {"type": "doc", "version": 1, "content": content}


class Jira:
    """Jira Cloud REST v3 over urllib, with an API token (basic auth: email + token). The engine holds it; agents never see it."""

    def __init__(self, site: str, email: str, token: str, retries: int = 3, backoff: float = 1.0):
        self.site = site.rstrip("/")
        self.auth = "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode()
        self.retries, self.backoff = retries, backoff

    def call(self, method: str, path: str, body: Any = None, query: dict | None = None, raw: bytes | None = None,
             headers: dict | None = None) -> Any:
        url = f"{self.site}/rest/api/3/{path}" + ("?" + urllib.parse.urlencode(query) if query else "")
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        hdrs = {"Authorization": self.auth, "Accept": "application/json", "User-Agent": "factory-engine"}
        if raw is None:
            hdrs["Content-Type"] = "application/json"
        hdrs.update(headers or {})
        last: TrackerError | None = None
        for attempt in range(self.retries + 1):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=hdrs), timeout=30) as resp:
                    out = resp.read()
                    return json.loads(out) if out else None
            except urllib.error.HTTPError as e:
                msg = e.read().decode("utf-8", "replace")[:300]
                last = TrackerError(f"Jira {e.code} on {method} {path}: {msg}")
                if e.code not in (429, 500, 502, 503, 504):
                    raise last from None
            except (urllib.error.URLError, TimeoutError) as e:
                last = TrackerError(f"Jira network error on {method} {path}: {e}")
            if attempt < self.retries:
                time.sleep(self.backoff * (2 ** attempt))
        raise last  # type: ignore[misc]

    def search(self, jql: str, fields: list[str], limit: int = 200) -> list[dict]:
        out, token = [], None
        while len(out) < limit:
            q = {"jql": jql, "fields": ",".join(fields), "maxResults": min(100, limit - len(out))}
            if token:
                q["nextPageToken"] = token
            page = self.call("GET", "search/jql", query=q)
            out += page.get("issues", [])
            token = page.get("nextPageToken")
            if not token or page.get("isLast"):
                return out
        return out


STATE_FIELDS = ["summary", "status", "assignee", "issuetype", "parent", "subtasks"]  # what the ticket status check reads
FIELDS = ["summary", "description", "status", "issuetype", "labels", "created", "issuelinks", "parent", "attachment"]


class JiraTracker:
    kind = "jira"

    def __init__(self, jira: Jira, conf: dict, policy: TicketPolicy | None = None):
        self.jira, self.conf, self.policy = jira, conf, policy or TicketPolicy()
        self.project = conf["project"]
        self.jql = conf.get("jql") or (f'project = "{self.project}" AND sprint in openSprints() AND issuetype in (Story, Bug) '
                                       f'AND statusCategory = "To Do" ORDER BY Rank ASC')
        self.statuses = {"started": "In Progress", "prOpened": "In Review", **(conf.get("statuses") or {})}

    def url(self, key: str) -> str:
        return f"{self.jira.site}/browse/{key}"

    def _ticket(self, i: dict) -> dict:
        f = i["fields"]
        body = adf_to_text(f.get("description")).strip()
        parent = f.get("parent") or {}
        if parent:
            body = f"(Part of {parent['key']}: {(parent.get('fields') or {}).get('summary', '')})\n\n" + body
        files = [a.get("filename", "") for a in f.get("attachment") or []]
        if files:
            body += "\n\nAttachments on the Jira ticket (not available to you yet): " + ", ".join(files)
        return {"id": i["key"], "key": i["key"], "title": f.get("summary") or "", "body": body, "url": self.url(i["key"])}

    @staticmethod
    def _blockers(f: dict) -> list[str]:
        out = []
        for link in f.get("issuelinks") or []:
            other = link.get("inwardIssue")
            if other and (link.get("type") or {}).get("inward", "").lower() == "is blocked by":
                if ((other.get("fields") or {}).get("status") or {}).get("statusCategory", {}).get("key") != "done":
                    out.append(other["key"])
        return out

    def _listed(self, i: dict, group: str | None = None) -> dict:
        return {**self._ticket(i), "createdAt": i["fields"].get("created"), "status": (i["fields"].get("status") or {}).get("name"),
                "type": (i["fields"].get("issuetype") or {}).get("name"),
                "labels": [{"name": l, "color": "ededed"} for l in i["fields"].get("labels") or []],
                "dependsOn": self._blockers(i["fields"]), **({"group": group} if group else {})}

    def list_open(self) -> list[dict]:
        """The pickable tickets (``jql``), then those of each extra backlog in project.json (``backlogs``: ``{"title", "jql"}`` or
        ``{"title", "parent"}``), each marked with its ``group``. A ticket shows once, in the first list that has it."""
        out = [self._listed(i) for i in self.jira.search(self.jql, FIELDS)]
        seen = {t["id"] for t in out}
        for b in self.conf.get("backlogs") or []:
            jql = b.get("jql") or f'parent = "{b["parent"]}" AND statusCategory != Done ORDER BY Rank ASC'
            for i in self.jira.search(jql, FIELDS):
                if i["key"] not in seen:
                    seen.add(i["key"])
                    out.append(self._listed(i, b.get("title") or f"Backlog {b.get('parent', '')}".strip()))
        return out

    def search(self, text: str, limit: int = 20) -> list[dict]:
        """Tickets a person looks for by key (``PROJ-12``, or just ``12``) or by words of the title, in a sprint or not. Only the same kind
        of ticket as the sprint list: ``searchJql`` (no ORDER BY), by default the project's Stories and Bugs still to do."""
        scope = "(" + (self.conf.get("searchJql") or f'project = "{self.project}" AND issuetype in (Story, Bug) AND statusCategory = "To Do"') + ")"
        text = text.strip()
        key = f"{self.project}-{text}" if text.isdigit() else text.upper() if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*-\d+", text) else None
        if key:
            try:
                return [self._listed(i) for i in self.jira.search(f'{scope} AND key = "{key}"', FIELDS, 1)]
            except TrackerError as e:
                if str(e).startswith("Jira 400"):  # Jira refuses a key that does not exist instead of finding nothing
                    return []
                raise
        words = re.findall(r"\w+", text)
        if not words:
            return []
        terms = " ".join(f"{w}*" for w in words)
        return [self._listed(i) for i in self.jira.search(f'{scope} AND summary ~ "{terms}" ORDER BY updated DESC', FIELDS, limit)]

    def get(self, ref: str) -> dict:
        return self._ticket(self.jira.call("GET", f"issue/{ref}", query={"fields": ",".join(FIELDS)}))

    def _move(self, key: str, status: str) -> None:
        current = self.jira.call("GET", f"issue/{key}", query={"fields": "status"})["fields"]["status"]["name"]
        if current.lower() == status.lower():
            return
        options = self.jira.call("GET", f"issue/{key}/transitions")["transitions"]
        t = next((t for t in options if t["to"]["name"].lower() == status.lower() or t["name"].lower() == status.lower()), None)
        if t is None:
            raise TrackerError(f"{key} cannot move from {current!r} to {status!r}; possible: " + ", ".join(o["to"]["name"] for o in options))
        self.jira.call("POST", f"issue/{key}/transitions", {"transition": {"id": t["id"]}})

    def move(self, key: str, status: str) -> None:
        self._move(key, status)

    def me(self) -> str:
        """The account id of the person whose credentials the factory uses (asked once)."""
        if not getattr(self, "_me", None):
            self._me = self.jira.call("GET", "myself")["accountId"]
        return self._me

    def started(self, ticket: dict) -> list[str]:
        """A person picked the ticket up: assign it to them and move it to ``statuses.started`` (the "On pick-up" switch). Never raises:
        returns what could not be done, so the pick-up goes on and the person is told."""
        if not self.policy.pickup:
            return []
        key, warnings = ticket["key"], []
        try:
            self.jira.call("PUT", f"issue/{key}/assignee", {"accountId": self.me()})
        except Exception as e:  # noqa: BLE001
            warnings.append(f"could not assign {key} to you: {e}")
        try:
            self._move(key, self.statuses["started"])
        except Exception as e:  # noqa: BLE001
            warnings.append(f"could not move {key} to {self.statuses['started']!r}: {e}")
        return warnings

    def sprint_states(self) -> tuple[str | None, dict[str, dict]]:
        """Every ticket of the project's open sprint (or of ``ticketStatusJql``), in one paged search: the sprint's name (from the sprint
        field, ``sprintField``, default ``customfield_10020``; None when unknown) and per key the same facts as ``ticket_states``."""
        jql = self.conf.get("ticketStatusJql") or f'project = "{self.project}" AND sprint in openSprints() ORDER BY Rank ASC'
        field = self.conf.get("sprintField", "customfield_10020")
        issues = self.jira.search(jql, [*STATE_FIELDS, field], 1000)
        names = [s.get("name") for i in issues for s in ((i.get("fields") or {}).get(field) or []) if isinstance(s, dict) and s.get("state") == "active"]
        sprint = max(set(names), key=names.count) if names else None
        return sprint, {i["key"]: self._state(i) for i in issues}

    def _state(self, i: dict) -> dict:
        f = i.get("fields") or {}
        status = f.get("status") or {}
        subtask = bool((f.get("issuetype") or {}).get("subtask"))
        return {"title": f.get("summary") or "", "status": status.get("name") or "", "category": (status.get("statusCategory") or {}).get("key") or "",
                "assignee": (f.get("assignee") or {}).get("displayName"), "url": self.url(i["key"]),
                "parent": (f.get("parent") or {}).get("key") if subtask else None,
                "subtasks": [s["key"] for s in f.get("subtasks") or [] if isinstance(s, dict) and s.get("key")]}

    def ticket_states(self, keys: list[str]) -> dict[str, dict]:
        """Title, status, status category, assignee, parent (of a subtask) and subtasks of each ticket, in one search. A key Jira does not know
        is left out."""
        if not keys:
            return {}
        jql = "key in (" + ", ".join(f'"{k}"' for k in keys) + ")"
        return {i["key"]: self._state(i) for i in self.jira.search(jql, STATE_FIELDS, len(keys))}

    def subtasks_of(self, parents: list[str]) -> dict[str, dict]:
        """Every subtask of these tickets, in or out of the sprint, in one search (one call per 100 subtasks). Other children are left out."""
        if not parents:
            return {}
        jql = "parent in (" + ", ".join(f'"{k}"' for k in parents) + ") ORDER BY Rank ASC"
        states = {i["key"]: self._state(i) for i in self.jira.search(jql, STATE_FIELDS, 1000)}
        return {k: v for k, v in states.items() if v["parent"]}

    def done_status(self, key: str) -> str | None:
        """Where a merged ticket goes when project.json names no ``statuses.merged``: the first transition whose target is a done status."""
        for t in self.jira.call("GET", f"issue/{key}/transitions")["transitions"]:
            if ((t.get("to") or {}).get("statusCategory") or {}).get("key") == "done":
                return t["to"]["name"]
        return None

    def pr_reference(self, ticket: dict) -> str:
        return f"Jira: [{ticket['key']}]({ticket['url']})"

    def pr_title(self, ticket: dict) -> str:
        # Jira's GitHub integration links a pull request to the ticket by the key in its title or branch
        return f"{ticket['key']} {ticket['title']}"

    def report_pr(self, ticket: dict, evidence: Path, pr_url: str) -> str:
        """Post (or update) the Run's one evidence comment, link the pull request, attach trace.json once. With comments off, only write the
        comment the factory would have posted next to the bundle (jira-comment.json), so a person can see it. The status moves on its own switch."""
        manifest = json.loads((evidence / "manifest.json").read_text("utf-8"))
        run_id, key = manifest["runId"], ticket["key"]
        doc = evidence_adf(run_id, key, json.loads((evidence / "trace.json").read_text("utf-8")), pr_url)
        (evidence / "jira-comment.json").write_text(json.dumps(doc, indent=2))
        result = "not posted (ticket comments are off in Settings)"
        if self.policy.comments:
            self._post(key, run_id, doc, evidence, pr_url)
            result = "posted"
        if self.policy.status:
            self._move(key, self.statuses["prOpened"])
        return result

    def _post(self, key: str, run_id: str, doc: dict, evidence: Path, pr_url: str) -> None:
        marker = f"factory-run: {run_id}"
        existing = self.jira.call("GET", f"issue/{key}/comment", query={"maxResults": 100, "orderBy": "-created"}).get("comments", [])
        mine = next((c for c in existing if marker in adf_to_text(c.get("body"))), None)
        if mine:
            self.jira.call("PUT", f"issue/{key}/comment/{mine['id']}", {"body": doc})
        else:
            self.jira.call("POST", f"issue/{key}/comment", {"body": doc})
        self.jira.call("POST", f"issue/{key}/remotelink", {"globalId": pr_url, "object": {"url": pr_url, "title": f"Pull request ({run_id})"}})
        name = f"factory-{run_id}-trace.json"
        attached = self.jira.call("GET", f"issue/{key}", query={"fields": "attachment"})["fields"].get("attachment") or []
        if not any(a.get("filename") == name for a in attached):
            boundary = "factory" + run_id.replace("-", "")
            payload = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\nContent-Type: application/json\r\n\r\n"
                       ).encode() + (evidence / "trace.json").read_bytes() + f"\r\n--{boundary}--\r\n".encode()
            self.jira.call("POST", f"issue/{key}/attachments", raw=payload,
                           headers={"X-Atlassian-Token": "no-check", "Content-Type": f"multipart/form-data; boundary={boundary}"})

    def summaries(self, limit: int = 100) -> list[str]:
        issues = self.jira.search(f'project = "{self.project}" AND statusCategory != Done ORDER BY created DESC', ["summary"], limit)
        return [f"{i['key']} {i['fields'].get('summary', '')}" for i in issues]

    def create(self, title: str, body: str, labels: list[str]) -> dict:
        """Create the ticket a person approved in the Inbox (the tech-debt scout). That approval is the consent, so the Settings switches,
        which are about updating existing tickets, do not apply. Type and parent come from project.json: ``createType``, ``createParent``.
        ``labels`` is ignored: the team does not want the factory to put labels on Jira tickets."""
        same = self.jira.search(f'project = "{self.project}" AND statusCategory != Done AND summary ~ "\\"{title[:100]}\\""', ["summary"], 20)
        hit = next((i for i in same if i["fields"]["summary"].strip().lower() == title.strip().lower()), None)
        if hit is None:
            doc = markdown_adf(body)
            fields = {"project": {"key": self.project}, "summary": title, "description": doc,
                      "issuetype": {"name": self.conf.get("createType", "Story")}}
            if self.conf.get("createParent"):
                fields["parent"] = {"key": self.conf["createParent"]}
            hit = self.jira.call("POST", "issue", {"fields": fields})
        return {"key": hit["key"], "url": self.url(hit["key"])}

    def preflight(self) -> str:
        n = len(self.jira.search(self.jql, ["summary"], 100))
        return f"Jira {self.project}: {n} pickable ticket{'s' if n != 1 else ''}"
