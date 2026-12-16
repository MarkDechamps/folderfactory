"""Trackers: Jira as the source of tickets, and the Settings switches that decide what the factory may change on a ticket."""

import json
import threading

import pytest
from fastapi.testclient import TestClient

from factory.fakes import FakeAgent
from factory.runrecord import Fs, RunRecord
from factory.server import Worker, create_app
from factory.tracker import GitHubTracker, JiraTracker, TicketPolicy, TrackerError, adf_to_text, evidence_adf
from factory.usecases.issues import ListIssues, PickIssue

DESC = {"type": "doc", "version": 1, "content": [
    {"type": "paragraph", "content": [{"type": "text", "text": "As a planner I want to see leave."}]},
    {"type": "paragraph", "content": [{"type": "text", "text": "Acceptance criteria:", "marks": [{"type": "strong"}]}]},
    {"type": "bulletList", "content": [
        {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Leave is shown on the calendar."}]}]},
        {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Only approved leave."}]},
                                         {"type": "bulletList", "content": [{"type": "listItem", "content": [
                                             {"type": "paragraph", "content": [{"type": "text", "text": "Requested leave is not shown."}]}]}]}]}]}]}


def issue(key, status="To Do", links=(), summary="Show leave on the calendar"):
    return {"key": key, "fields": {"summary": summary, "description": DESC, "status": {"name": status}, "issuetype": {"name": "Story"},
                                   "labels": [], "created": "2026-12-01", "issuelinks": list(links), "attachment": [{"filename": "screen.png"}]}}


class FakeJira:
    site = "https://example.atlassian.net"

    def __init__(self, issues):
        self.issues = {i["key"]: i for i in issues}
        self.calls, self.comments, self.status = [], {}, {k: i["fields"]["status"]["name"] for k, i in self.issues.items()}

    def search(self, jql, fields, limit=200):
        self.calls.append(("search", jql))
        return list(self.issues.values())

    def call(self, method, path, body=None, query=None, raw=None, headers=None):
        self.calls.append((method, path))
        key = path.split("/")[1] if path.startswith("issue/") else None
        if method == "GET" and path == f"issue/{key}":
            if query and query.get("fields") == "status":
                return {"fields": {"status": {"name": self.status[key]}}}
            if query and query.get("fields") == "attachment":
                return {"fields": {"attachment": []}}
            return self.issues[key]
        if path.endswith("/transitions"):
            if method == "GET":
                return {"transitions": [{"id": "191", "name": "Start work", "to": {"name": "In Progress"}},
                                        {"id": "201", "name": "Ask for review", "to": {"name": "In Review"}}]}
            self.status[key] = {"191": "In Progress", "201": "In Review"}[body["transition"]["id"]]
            return None
        if path.endswith("/comment"):
            if method == "GET":
                return {"comments": [{"id": cid, "body": b} for cid, b in self.comments.get(key, {}).items()]}
            cid = str(len(self.comments.get(key, {})) + 1)
            self.comments.setdefault(key, {})[cid] = body["body"]
            return {"id": cid}
        if "/comment/" in path and method == "PUT":
            self.comments[key][path.rsplit("/", 1)[1]] = body["body"]
            return None
        return {}


def settings(tmp_path, **flags):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps(flags))
    return TicketPolicy(p)


def evidence(tmp_path, run_id="run-1"):
    d = tmp_path / "evidence" / run_id
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps({"runId": run_id}))
    (d / "trace.json").write_text(json.dumps({"summary": {"ok": True, "pass": 1, "fail": 0, "unproven": 0, "untested": 0},
                                              "rows": [{"criterion": "AC-1 Leave is shown on the calendar", "verdict": "pass",
                                                        "tests": [{"name": "AC_1_shows_leave @someone", "status": "passed"}]}]}))
    return d


def test_a_jira_description_reads_as_text_with_its_criteria():
    text = adf_to_text(DESC)
    assert "**Acceptance criteria:**" in text and "* Leave is shown on the calendar." in text and "  * Requested leave is not shown." in text


def test_jira_tickets_are_listed_with_their_key_url_and_open_blockers(tmp_path):
    blocker = {"type": {"inward": "is blocked by"}, "inwardIssue": {"key": "PROJ-1", "fields": {"status": {"statusCategory": {"key": "new"}}}}}
    done = {"type": {"inward": "is blocked by"}, "inwardIssue": {"key": "PROJ-2", "fields": {"status": {"statusCategory": {"key": "done"}}}}}
    t = JiraTracker(FakeJira([issue("PROJ-123", links=[blocker, done])]), {"project": "PROJ"}, settings(tmp_path))
    [i] = t.list_open()
    assert (i["id"], i["key"], i["url"]) == ("PROJ-123", "PROJ-123", "https://example.atlassian.net/browse/PROJ-123")
    assert i["dependsOn"] == ["PROJ-1"] and "Acceptance criteria" in i["body"] and "screen.png" in i["body"]
    assert 'project = "PROJ"' in t.jql and "openSprints()" in t.jql and "Story, Bug" in t.jql


def test_with_every_switch_off_the_factory_changes_nothing_on_jira(tmp_path):
    jira = FakeJira([issue("PROJ-123")])
    t = JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path, assignOnPickup=False))
    ticket = t.get("PROJ-123")
    t.started(ticket)
    ev = evidence(tmp_path)
    assert t.report_pr(ticket, ev, "https://github.com/o/r/pull/7").startswith("not posted")
    assert not [c for c in jira.calls if c[0] in ("POST", "PUT")]
    doc = json.loads((ev / "jira-comment.json").read_text())  # what it would have posted, for a person to see
    assert "proven by tests that pass" in json.dumps(doc) and "factory-run: run-1" in adf_to_text(doc)


def test_an_approved_tech_debt_ticket_is_created_as_the_configured_type_under_its_parent(tmp_path):
    jira = FakeJira([])
    posted = []
    plain = jira.call
    jira.call = lambda method, path, body=None, **kw: posted.append(body) or {"key": "PROJ-900"} if (method, path) == ("POST", "issue") else plain(method, path, body, **kw)
    t = JiraTracker(jira, {"project": "PROJ", "createType": "Task", "createParent": "PROJ-262"}, settings(tmp_path))  # both switches off
    assert t.create("A debt", "Why.\n\nHow.", ["tech debt"]) == {"key": "PROJ-900", "url": "https://example.atlassian.net/browse/PROJ-900"}
    [f] = [b["fields"] for b in posted]
    assert f["issuetype"] == {"name": "Task"} and f["parent"] == {"key": "PROJ-262"} and "labels" not in f


def test_comments_switch_posts_one_comment_per_run_and_links_the_pr_without_moving_status(tmp_path):
    jira = FakeJira([issue("PROJ-123")])
    t = JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path, updateTicketComments=True))
    ticket, ev = t.get("PROJ-123"), evidence(tmp_path)
    assert t.report_pr(ticket, ev, "https://github.com/o/r/pull/7") == "posted"
    t.report_pr(ticket, ev, "https://github.com/o/r/pull/7")  # a retry updates the same comment
    assert len(jira.comments["PROJ-123"]) == 1
    assert ("POST", "issue/PROJ-123/remotelink") in jira.calls and ("POST", "issue/PROJ-123/attachments") in jira.calls
    assert jira.status["PROJ-123"] == "To Do"


def test_status_switch_moves_the_ticket_when_the_pr_opens_and_not_when_picked(tmp_path):
    jira = FakeJira([issue("PROJ-123")])
    t = JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path, updateTicketStatus=True, assignOnPickup=False))
    ticket = t.get("PROJ-123")
    assert t.started(ticket) == []
    assert jira.status["PROJ-123"] == "To Do"
    t.report_pr(ticket, evidence(tmp_path), "https://github.com/o/r/pull/7")
    assert jira.status["PROJ-123"] == "In Review" and "PROJ-123" not in jira.comments


def test_a_status_the_workflow_does_not_offer_is_explained_as_a_pickup_warning(tmp_path):
    jira = FakeJira([issue("PROJ-123")])
    t = JiraTracker(jira, {"project": "PROJ", "statuses": {"started": "Done"}}, settings(tmp_path))
    warnings = t.started(t.get("PROJ-123"))
    assert any("cannot move from 'To Do' to 'Done'" in w for w in warnings)


def test_the_evidence_comment_keeps_agent_text_inert():
    doc = evidence_adf("run-1", "PROJ-1", {"summary": {"ok": False, "pass": 0, "fail": 1, "unproven": 0, "untested": 0},
                                           "rows": [{"criterion": "AC-1 [x](http://evil)", "verdict": "fail", "tests": []}]}, None)
    assert '"link"' not in json.dumps(doc) and '"mention"' not in json.dumps(doc)  # without a PR URL, nothing is a link or a mention


def test_the_evidence_comment_starts_in_plain_words_and_keeps_test_names_for_the_engineer():
    matrix = {"summary": {"ok": True, "pass": 1, "fail": 0, "unproven": 0, "untested": 0},
              "rows": [{"criterion": "AC-1 a zero is refused", "verdict": "pass", "tests": [{"name": "be.x.RoundsTest.rejectsZero", "status": "passed"}]}]}
    text = adf_to_text(evidence_adf("run-1", "PROJ-1", matrix, "https://gh/pr/1")).replace("**", "")
    people, engineer = text.split("For the engineer")
    assert "What is happening: The work on this ticket is done. Its acceptance criterion is proven" in people and "AC-1 a zero is refused: proven (1 test passes)" in people
    assert "What you can do:" in people and "RoundsTest" not in people and "run-1" not in people
    assert "be.x.RoundsTest.rejectsZero" in engineer and "factory-run: run-1" in engineer


def test_github_tracker_follows_the_comments_switch(tmp_path):
    class Gh:
        posted = []

        def upsert_marker_comment(self, number, run_id, body):
            self.posted.append(number)
            return 1

    ev = evidence(tmp_path)
    (ev / "comment.md").write_text("evidence")
    gh = Gh()
    assert GitHubTracker(gh, settings(tmp_path)).report_pr({"number": 3}, ev, "u").startswith("not posted")
    assert GitHubTracker(gh, settings(tmp_path, updateTicketComments=True)).report_pr({"number": 3}, ev, "u") == "posted"
    assert gh.posted == [3]


class JiraIntake:
    kind = "jira"

    def __init__(self, root):
        self.root, self.picked = root, []

    def list(self):
        return [{"id": "PROJ-1", "key": "PROJ-1", "title": "One", "url": "u1", "labels": [], "dependsOn": []},
                {"id": "PROJ-2", "key": "PROJ-2", "title": "Two", "url": "u2", "labels": [], "dependsOn": ["PROJ-1"]}]

    def pick(self, ref):
        self.picked.append(ref)
        return RunRecord.create(self.root, ticket=ref, run_id="rj", flow={"schemaVersion": 1, "id": "f", "nodes": [], "edges": []},
                                fs=Fs(fsync=False)).dir


def test_jira_tickets_are_picked_by_key_once_and_wait_for_their_blockers(tmp_path):
    root = tmp_path / "runs"
    intake = JiraIntake(root)
    pick = PickIssue(intake, ListIssues(root, intake), threading.Lock())
    with pytest.raises(Exception, match="waits for PROJ-1"):
        pick.execute("PROJ-2")
    assert pick.execute("PROJ-1") == {"ticket": "PROJ-1", "runId": "rj"}
    with pytest.raises(Exception, match="already has Run rj"):
        pick.execute("PROJ-1")
    assert intake.picked == ["PROJ-1"]


def test_the_two_ticket_switches_are_settings_that_are_remembered(tmp_path):
    root, path = tmp_path / "runs", tmp_path / "settings.json"
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent(), settings_path=path)))
    s = client.get("/api/settings").json()
    assert s["updateTicketComments"] is False and s["updateTicketStatus"] is False
    client.post("/api/settings", json={"updateTicketComments": True})
    assert json.loads(path.read_text())["updateTicketComments"] is True and TicketPolicy(path).comments and not TicketPolicy(path).status
    again = TestClient(create_app(root, Worker(root, lambda: FakeAgent(), settings_path=path)))
    assert again.get("/api/settings").json()["updateTicketComments"] is True


def test_the_drafted_markdown_becomes_jira_headings_lists_and_paragraphs():
    from factory.tracker import markdown_adf
    doc = markdown_adf("## Context\nWhy it\nmatters.\n\n## Acceptance criteria\n- [ ] AC-1 one\n- [ ] AC-2 two\n")
    assert [n["type"] for n in doc["content"]] == ["heading", "paragraph", "heading", "bulletList"]
    assert adf_to_text(doc).count("AC-") == 2 and "Why it matters." in adf_to_text(doc)


def test_an_extra_backlog_is_listed_as_its_own_group_without_repeating_a_ticket(tmp_path):
    jira = FakeJira([issue("PROJ-123")])
    debt = [issue("PROJ-123"), issue("PROJ-900")]
    jira.search = lambda jql, fields, limit=200: debt if "parent" in jql else [issue("PROJ-123")]
    t = JiraTracker(jira, {"project": "PROJ", "backlogs": [{"title": "Tech debt backlog (PROJ-262)", "parent": "PROJ-262"}]}, settings(tmp_path))
    assert [(i["key"], i.get("group")) for i in t.list_open()] == [("PROJ-123", None), ("PROJ-900", "Tech debt backlog (PROJ-262)")]


# -- searching for a ticket outside the sprint ------------------------------------------------------------------------


def test_a_ticket_outside_the_sprint_is_found_by_key_number_or_title_words_among_the_projects_stories_and_bugs_to_do(tmp_path):
    jira = FakeJira([issue("PROJ-77")])
    t = JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path))
    assert [i["key"] for i in t.search("proj-77")] == ["PROJ-77"]
    t.search("77")
    t.search('leave "calendar"')
    by_key, by_number, by_words = (q for _, q in jira.calls)
    scope = '(project = "PROJ" AND issuetype in (Story, Bug) AND statusCategory = "To Do")'
    assert "openSprints" not in by_key + by_number + by_words
    assert by_key == f'{scope} AND key = "PROJ-77"' and by_number == f'{scope} AND key = "PROJ-77"'
    assert by_words == f'{scope} AND summary ~ "leave* calendar*" ORDER BY updated DESC'
    assert t.search("  ?! ") == []


def test_a_ticket_key_jira_does_not_know_finds_nothing_instead_of_failing(tmp_path):
    jira = FakeJira([])

    def refuse(jql, fields, limit=200):
        raise TrackerError("Jira 400 on GET search/jql: An issue with key 'PROJ-9999' does not exist")
    jira.search = refuse
    assert JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path)).search("PROJ-9999") == []


class SearchingIntake(JiraIntake):
    def search(self, text):
        out = [{"id": "PROJ-1", "key": "PROJ-1", "title": "One", "url": "u1", "labels": [], "dependsOn": []},
               {"id": "PROJ-50", "key": "PROJ-50", "title": "Fifty", "url": "u50", "labels": [], "dependsOn": []},
               {"id": "PROJ-60", "key": "PROJ-60", "title": "Sixty", "url": "u60", "labels": [], "dependsOn": ["PROJ-61"]}]
        return [i for i in out if text in (i["key"], "ticket")]


def test_the_search_lists_only_tickets_outside_the_sprint_list_and_only_from_three_characters(tmp_path):
    root = tmp_path / "runs"
    issues = ListIssues(root, SearchingIntake(root))
    found = issues.search("ticket")
    assert [(i["key"], i["outside"], i["run"]) for i in found] == [("PROJ-50", True, None), ("PROJ-60", True, None)]
    assert issues.search("ti") == [] and ListIssues(root, JiraIntake(root)).search("ticket") == []


def test_a_ticket_found_outside_the_sprint_can_be_picked_up_once_and_waits_for_its_open_blockers(tmp_path):
    root = tmp_path / "runs"
    intake = SearchingIntake(root)
    pick = PickIssue(intake, ListIssues(root, intake), threading.Lock())
    assert pick.execute("PROJ-50") == {"ticket": "PROJ-50", "runId": "rj"}
    with pytest.raises(Exception, match="already has Run rj"):
        pick.execute("PROJ-50")
    with pytest.raises(Exception, match="waits for PROJ-61"):
        pick.execute("PROJ-60")
    with pytest.raises(Exception, match="not open or not pickable"):
        pick.execute("PROJ-404")
    assert intake.picked == ["PROJ-50"]


def test_the_search_route_answers_with_the_tickets_found(tmp_path):
    root = tmp_path / "runs"
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent(), settings_path=tmp_path / "s.json"), intake=SearchingIntake(root)))
    assert [i["key"] for i in client.get("/api/issues/search", params={"q": "ticket"}).json()] == ["PROJ-50", "PROJ-60"]
