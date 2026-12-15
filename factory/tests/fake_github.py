"""A tiny in-memory GitHub REST API for adapter tests."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeGitHub:
    def __init__(self):
        self.issues = {}  # number -> {title, body, labels:[names], state, comments:[{id, body}]}
        self.prs = {}
        self.checks = {}  # sha -> list of check-run dicts
        self.review_comments = {}  # pr number -> inline review comments
        self.reviews = {}  # pr number -> reviews
        self.resolved = set()  # ids of the inline comments whose review thread is resolved
        self.pr_files = {}  # pr number -> paths the pull request changes
        self.annotations = {}  # check-run id -> annotations
        self.job_logs = {}  # Actions job id -> plain-text log (served the way GitHub does: a redirect to storage, fetched without the token)
        self.reruns = []  # Actions job ids asked to run again
        self.on_rerun = None  # called with the job id when a re-run is asked
        self.blob_auth = []  # the authorization header each log download carried
        self.next_id = 1000
        self.requests = []
        self.fail_next: list[int] = []
        self.resolve_head = None  # ref -> the commit that branch really points to (set by tests that push real branches)
        fake = self

        class H(BaseHTTPRequestHandler):
            def _do(self):
                n = int(self.headers.get("content-length", 0))
                body = json.loads(self.rfile.read(n) or b"null")
                fake.requests.append((self.command, self.path, body, self.headers.get("authorization")))
                if fake.fail_next:
                    code = fake.fail_next.pop(0)
                    return self._send(code, {"message": "boom"})
                status, out = fake.route(self.command, self.path, body)
                self._send(status, out)

            do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = _do

            def _send(self, status, out):
                if isinstance(out, dict) and "__location__" in out:
                    self.send_response(status)
                    self.send_header("location", out["__location__"])
                    self.send_header("content-length", "0")
                    self.end_headers()
                    return
                if isinstance(out, dict) and "__text__" in out:
                    data = out["__text__"].encode()
                    self.send_response(status)
                    self.send_header("content-type", "text/plain")
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                data = json.dumps(out).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()

    def add_issue(self, number, title="t", body="", labels=()):
        self.issues[number] = {"number": number, "title": title, "body": body, "state": "open",
                               "labels": [{"name": l} for l in labels], "comments": [],
                               "html_url": f"https://github.com/o/r/issues/{number}"}

    def _fresh(self, pr):
        if self.resolve_head:
            pr["head"]["sha"] = self.resolve_head(pr["head"]["ref"])
        return pr

    def _graphql(self, body):
        """Just enough of GitHub's GraphQL API for review threads: one thread per top-level inline comment."""
        v = body.get("variables") or {}
        if "pullRequests(" in body["query"]:  # the repository's pull requests, newest update first, two per page
            prs = sorted(self.prs.values(), key=lambda p: p.get("updatedAt", ""), reverse=True)
            start = int(v.get("c") or 0)
            nodes = [{"number": p["number"], "url": p["html_url"], "title": p.get("title", ""), "headRefName": p.get("head", {}).get("ref", ""),
                      "isDraft": bool(p.get("draft")), "merged": bool(p.get("merged")), "updatedAt": p.get("updatedAt", ""),
                      "state": "MERGED" if p.get("merged") else "CLOSED" if p["state"] == "closed" else "OPEN",
                      "latestReviews": {"nodes": [{"state": r["state"]} for r in self.reviews.get(p["number"], [])]}} for p in prs[start:start + 2]]
            more = start + 2 < len(prs)
            return 200, {"data": {"repository": {"pullRequests": {"pageInfo": {"hasNextPage": more, "endCursor": str(start + 2) if more else None},
                                                                  "nodes": nodes}}}}
        if "isDraft" in body["query"]:  # pull request states, several per query (aliases p<number>)
            out = {}
            for n in map(int, re.findall(r"p(\d+):pullRequest", body["query"])):
                pr = self.prs.get(n)
                if pr:
                    out[f"p{n}"] = {"number": n, "url": pr["html_url"], "isDraft": bool(pr.get("draft")), "merged": bool(pr.get("merged")),
                                    "state": "MERGED" if pr.get("merged") else "CLOSED" if pr["state"] == "closed" else "OPEN",
                                    "latestReviews": {"nodes": [{"state": r["state"]} for r in self.reviews.get(n, [])]}}
            missing = [n for n in map(int, re.findall(r"p(\d+):pullRequest", body["query"])) if n not in self.prs]
            if missing:
                return 200, {"data": {"repository": out}, "errors": [{"message": f"Could not resolve to a PullRequest with the number of {missing[0]}."}]}
            return 200, {"data": {"repository": out}}
        if body["query"].startswith("mutation"):
            self.resolved.add(int(v["t"][1:]))
            return 200, {"data": {"resolveReviewThread": {"thread": {"isResolved": True}}}}
        tops = [c for c in self.review_comments.get(v["p"], []) if not c.get("in_reply_to_id")]
        nodes = [{"id": f"T{c['id']}", "isResolved": c["id"] in self.resolved, "comments": {"nodes": [{"databaseId": c["id"]}]}} for c in tops]
        return 200, {"data": {"repository": {"pullRequest": {"reviewThreads": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}}}}

    def route(self, method, path, body):
        path, _, query = path.partition("?")
        q = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
        if path == "/graphql":
            return self._graphql(body)
        m = re.fullmatch(r"/blob/(\d+)", path)
        if m and method == "GET":
            self.blob_auth.append(self.requests[-1][3])
            return 200, {"__text__": self.job_logs[int(m.group(1))]}
        if path == "/user" and method == "GET":
            return 200, {"login": "factory-user"}
        m = re.fullmatch(r"/repos/([^/]+)/([^/]+)/(.*)", path)
        if not m:
            return 404, {"message": "no"}
        rest = m.group(3)
        if method == "GET" and rest == "issues":
            want = q.get("labels", "").split(",") if q.get("labels") else []
            items = [i for i in self.issues.values() if i["state"] == q.get("state", "open")
                     and all(w in [l["name"] for l in i["labels"]] for w in want)]
            page = int(q.get("page", "1"))
            per = int(q.get("per_page", "30"))
            return 200, [{k: v for k, v in i.items() if k != "comments"} for i in items[(page - 1) * per: page * per]]
        if method == "POST" and rest == "issues":
            n = max(self.issues, default=0) + 1
            self.add_issue(n, body["title"], body.get("body", ""), body.get("labels", []))
            return 201, {**{k: v for k, v in self.issues[n].items() if k != "comments"}, "html_url": f"https://example/issues/{n}"}
        m2 = re.fullmatch(r"issues/(\d+)", rest)
        if m2 and method == "GET":
            i = self.issues.get(int(m2.group(1)))
            return (200, {k: v for k, v in i.items() if k != "comments"}) if i else (404, {"message": "Not Found"})
        m2 = re.fullmatch(r"issues/(\d+)/comments", rest)
        if m2:
            i = self.issues.get(int(m2.group(1)))
            if not i:
                return 404, {"message": "Not Found"}
            if method == "GET":
                page = int(q.get("page", "1")); per = int(q.get("per_page", "30"))
                return 200, i["comments"][(page - 1) * per: page * per]
            if method == "POST":
                self.next_id += 1
                c = {"id": self.next_id, "body": body["body"]}
                i["comments"].append(c)
                return 201, c
        m2 = re.fullmatch(r"issues/comments/(\d+)", rest)
        if m2 and method == "PATCH":
            for i in self.issues.values():
                for c in i["comments"]:
                    if c["id"] == int(m2.group(1)):
                        c["body"] = body["body"]
                        return 200, c
            return 404, {"message": "Not Found"}
        m2 = re.fullmatch(r"issues/(\d+)/assignees", rest)
        if m2 and method == "POST":
            i = self.issues[int(m2.group(1))]
            i.setdefault("assignees", []).extend({"login": a} for a in body["assignees"])
            return 201, {k: v for k, v in i.items() if k != "comments"}
        m2 = re.fullmatch(r"issues/(\d+)/labels", rest)
        if m2 and method == "POST":
            i = self.issues[int(m2.group(1))]
            for l in body["labels"]:
                if l not in [x["name"] for x in i["labels"]]:
                    i["labels"].append({"name": l})
            return 200, i["labels"]
        m2 = re.fullmatch(r"issues/(\d+)/labels/([^/]+)", rest)
        if m2 and method == "DELETE":
            i = self.issues[int(m2.group(1))]
            i["labels"] = [x for x in i["labels"] if x["name"] != m2.group(2)]
            return 200, i["labels"]
        if rest == "pulls" and method == "POST":
            self.next_id += 1
            n = len(self.prs) + 1
            pr = {"number": n, "html_url": f"https://example/pr/{n}", "title": body["title"], "body": body["body"],
                  "head": {"ref": body["head"], "sha": self.resolve_head(body["head"]) if self.resolve_head else "abc" + str(n)}, "base": {"ref": body["base"]}, "state": "open",
                  "mergeable": True, "mergeable_state": "clean", "merged": False}
            self.prs[n] = pr
            self.issues.setdefault(n, {"number": n, "title": pr["title"], "body": "", "state": "open", "labels": [], "comments": []})
            return 201, pr
        if rest == "pulls" and method == "GET":
            head = q.get("head", "").split(":")[-1]
            return 200, [self._fresh(p) for p in self.prs.values() if not head or p["head"]["ref"] == head]
        m2 = re.fullmatch(r"pulls/(\d+)", rest)
        if m2 and method == "GET":
            p = self.prs.get(int(m2.group(1)))
            return (200, self._fresh(p)) if p else (404, {"message": "Not Found"})
        if m2 and method == "PATCH":  # like GitHub right after a push: the reply can still show the old head commit
            self.prs[int(m2.group(1))].update(body)
            return 200, self.prs[int(m2.group(1))]
        m2 = re.fullmatch(r"pulls/(\d+)/files", rest)
        if m2 and method == "GET":
            return 200, [{"filename": f} for f in self.pr_files.get(int(m2.group(1)), [])]
        m2 = re.fullmatch(r"pulls/(\d+)/(comments|reviews)", rest)
        if m2 and method == "GET":
            items = (self.review_comments if m2.group(2) == "comments" else self.reviews).get(int(m2.group(1)), [])
            page = int(q.get("page", "1")); per = int(q.get("per_page", "30"))
            return 200, items[(page - 1) * per: page * per]
        m2 = re.fullmatch(r"pulls/(\d+)/comments/(\d+)/replies", rest)
        if m2 and method == "POST":
            self.next_id += 1
            c = {"id": self.next_id, "body": body["body"], "in_reply_to_id": int(m2.group(2)), "user": {"login": "factory", "type": "User"},
                 "created_at": "2026-12-15T10:00:00Z"}
            self.review_comments.setdefault(int(m2.group(1)), []).append(c)
            return 201, c
        m2 = re.fullmatch(r"pulls/comments/(\d+)", rest)
        if m2 and method == "PATCH":
            for c in (c for cs in self.review_comments.values() for c in cs if c["id"] == int(m2.group(1))):
                c.update(body)
                return 200, c
            return 404, {"message": "Not Found"}
        m2 = re.fullmatch(r"pulls/(\d+)/merge", rest)
        if m2 and method == "PUT":
            pr = self.prs[int(m2.group(1))]
            if body.get("sha") != pr["head"]["sha"]:
                return 409, {"message": "Head branch was modified"}
            pr.update(merged=True, state="closed")
            return 200, {"merged": True}
        m2 = re.fullmatch(r"check-runs/(\d+)/annotations", rest)
        if m2 and method == "GET":
            return 200, self.annotations.get(int(m2.group(1)), [])
        m2 = re.fullmatch(r"actions/jobs/(\d+)/logs", rest)
        if m2 and method == "GET":
            job = int(m2.group(1))
            return (302, {"__location__": f"{self.url}/blob/{job}"}) if job in self.job_logs else (404, {"message": "Not Found"})
        m2 = re.fullmatch(r"actions/jobs/(\d+)/rerun", rest)
        if m2 and method == "POST":
            self.reruns.append(int(m2.group(1)))
            if self.on_rerun:
                self.on_rerun(int(m2.group(1)))
            return 201, {}
        m2 = re.fullmatch(r"commits/([^/]+)/check-runs", rest)
        if m2 and method == "GET":
            runs = self.checks.get(m2.group(1), [])
            return 200, {"total_count": len(runs), "check_runs": runs}
        return 404, {"message": f"unhandled {method} {path}"}
