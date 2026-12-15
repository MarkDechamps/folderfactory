"""Picking a ticket up assigns it and moves it; the Ticket status tab finds tickets whose status does not match their pull request;
a tech-debt draft can be created and picked up in one go, and its Run says what it does instead of repeating the new ticket's title."""

import json
import pathlib
import threading

import pytest
from fastapi.testclient import TestClient

from factory.engine import answer_gate
from factory.fakes import FakeAgent
from factory.github import GitHub
from factory.runrecord import Fs, RunRecord
from factory.runtime import Project, enqueue
from factory.server import Worker, create_app
from factory.tracker import GitHubTracker, JiraTracker, TicketPolicy
from factory.usecases import errors
from factory.usecases.inbox import ListInbox
from factory.usecases.merge import CheckMerge
from factory.usecases.issues import ListIssues, PickCreatedTicket, PickIssue
from factory.usecases.overview import summary
from factory.usecases.ticketstatus import TicketStatus

from fake_github import FakeGitHub
from test_tech_debt_flow import Scout, open_gate, run, world  # noqa: F401  (world is a fixture)
from test_tracker import FakeJira, issue, settings

FLOW = {"schemaVersion": 1, "id": "f", "nodes": [], "edges": []}


class Jira(FakeJira):
    """FakeJira with the account of the credentials, assignees, statuses with their category, and a done transition."""

    def __init__(self, issues, fail=()):
        super().__init__(issues)
        self.assignee, self.fail, self.searches = {}, set(fail), []

    def search(self, jql, fields, limit=200):
        self.searches.append(jql)
        cat = {"To Do": "new", "In Progress": "indeterminate", "In Review": "indeterminate", "Done": "done"}
        return [{"key": k, "fields": {"summary": i["fields"]["summary"], "status": {"name": self.status[k], "statusCategory": {"key": cat[self.status[k]]}},
                                      "assignee": {"displayName": "Mark"} if k in self.assignee else None}}
                for k, i in self.issues.items() if k in jql]

    def call(self, method, path, body=None, query=None, raw=None, headers=None):
        if path == "myself":
            self.calls.append((method, path))
            return {"accountId": "acc-1"}
        if path.endswith("/assignee"):
            self.calls.append((method, path))
            if "assign" in self.fail:
                from factory.tracker import TrackerError
                raise TrackerError("Jira 403 on PUT assignee: not allowed")
            self.assignee[path.split("/")[1]] = body["accountId"]
            return None
        if path.endswith("/transitions") and method == "GET":
            self.calls.append((method, path))
            return {"transitions": [{"id": "191", "name": "Start work", "to": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}}},
                                    {"id": "201", "name": "Ask for review", "to": {"name": "In Review", "statusCategory": {"key": "indeterminate"}}},
                                    {"id": "301", "name": "Finish", "to": {"name": "Done", "statusCategory": {"key": "done"}}}]}
        if path.endswith("/transitions") and method == "POST":
            self.calls.append((method, path))
            self.status[path.split("/")[1]] = {"191": "In Progress", "201": "In Review", "301": "Done"}[body["transition"]["id"]]
            return None
        return super().call(method, path, body, query, raw, headers)


# -- pick-up: assign and move --------------------------------------------------------------------------------------


def test_picking_up_a_jira_ticket_assigns_it_to_the_credentials_owner_and_moves_it_to_started(tmp_path):
    jira = Jira([issue("PROJ-1"), issue("PROJ-2")])
    t = JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path))  # the switch is on by default
    assert t.started(t.get("PROJ-1")) == [] and t.started(t.get("PROJ-2")) == []
    assert jira.assignee == {"PROJ-1": "acc-1", "PROJ-2": "acc-1"} and jira.status["PROJ-1"] == "In Progress"
    assert jira.calls.count(("GET", "myself")) == 1  # asked once


def test_the_pickup_switch_off_leaves_the_ticket_alone_even_with_status_updates_on(tmp_path):
    jira = Jira([issue("PROJ-1")])
    t = JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path, assignOnPickup=False, updateTicketStatus=True))
    assert t.started(t.get("PROJ-1")) == []
    assert jira.assignee == {} and jira.status["PROJ-1"] == "To Do"


def test_a_failed_assignment_is_a_warning_and_the_ticket_still_moves(tmp_path):
    jira = Jira([issue("PROJ-1")], fail={"assign"})
    t = JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path))
    [warning] = t.started(t.get("PROJ-1"))
    assert "could not assign PROJ-1 to you" in warning and jira.status["PROJ-1"] == "In Progress"


def test_a_pickup_warning_does_not_block_the_pickup_and_is_shown_in_its_answer(tmp_path):
    jira = Jira([issue("PROJ-1")], fail={"assign"})
    tracker = JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path))
    examples = pathlib.Path(__file__).parent.parent / "examples"
    project = Project({"name": "p", "dataDir": str(tmp_path / "data"), "bundle": "demo-bundle", "repos": {}}, examples / "project.json")

    class Intake:
        kind = "jira"

        def list(self):
            return [{"id": "PROJ-1", "key": "PROJ-1", "title": "One", "url": "u", "labels": [], "dependsOn": []}]

        def pick(self, ref):
            return enqueue(project, ref, run_id="r1", tracker=tracker)

    root = project.runs_dir
    answer = PickIssue(Intake(), ListIssues(root, Intake()), threading.Lock()).execute("PROJ-1")
    assert answer["runId"] == "r1" and "could not assign PROJ-1 to you" in answer["warnings"][0]
    assert jira.status["PROJ-1"] == "In Progress"


def test_a_github_issue_picked_up_is_assigned_to_the_tokens_user(tmp_path):
    fake = FakeGitHub()
    try:
        fake.add_issue(5, "Five")
        t = GitHubTracker(GitHub("o/r", "tok", api=fake.url, backoff=0.0), TicketPolicy(tmp_path / "settings.json"))
        assert t.started(t.get(5)) == []
        assert fake.issues[5]["assignees"] == [{"login": "factory-user"}]
    finally:
        fake.stop()


def test_the_pickup_switch_is_a_remembered_setting_on_by_default(tmp_path):
    root, path = tmp_path / "runs", tmp_path / "settings.json"
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent(), settings_path=path)))
    assert client.get("/api/settings").json()["assignOnPickup"] is True
    assert client.post("/api/settings", json={"assignOnPickup": False}).json()["assignOnPickup"] is False
    assert TicketPolicy(path).pickup is False and json.loads(path.read_text())["assignOnPickup"] is False


# -- Ticket status --------------------------------------------------------------------------------------------------


def _run_with_pr(root, ticket, run_id, number):
    rec = RunRecord.create(root, ticket=ticket, run_id=run_id, flow={"schemaVersion": 1, "id": "f", "nodes": [{"id": "open-pr", "kind": "script"}],
                                                                        "edges": []}, fs=Fs(fsync=False))
    att = rec.start_attempt("open-pr", implementation="builtin")
    rec.finish_attempt(att, "succeeded", outputs={"prNumber": number, "prUrl": f"https://github.com/o/r/pull/{number}", "headSha": "abc"})
    return rec


class Intake:
    def __init__(self, tracker, github):
        self.tracker, self.github, self.kind = tracker, github, tracker.kind


@pytest.fixture
def board(tmp_path):
    fake = FakeGitHub()
    gh = GitHub("o/r", "tok", api=fake.url, backoff=0.0)
    for n, extra in ((1, {}), (2, {"merged": True, "state": "closed"}), (3, {"draft": True}), (4, {"state": "closed"}), (5, {})):
        fake.prs[n] = {"number": n, "html_url": f"https://github.com/o/r/pull/{n}", "state": "open", "merged": False, **extra}
    fake.reviews[5] = [{"state": "APPROVED"}]
    jira = Jira([issue("PROJ-1"), issue("PROJ-2"), issue("PROJ-3"), issue("PROJ-4"), issue("PROJ-5"), issue("PROJ-6")])
    jira.status.update({"PROJ-1": "In Progress", "PROJ-2": "In Review", "PROJ-3": "In Review", "PROJ-4": "In Review", "PROJ-5": "In Progress",
                        "PROJ-6": "In Progress"})
    jira.assignee["PROJ-1"] = "acc-1"
    root = tmp_path / "runs"
    for i in range(1, 6):
        _run_with_pr(root, f"PROJ-{i}", "r1", i)
    RunRecord.create(root, ticket="PROJ-6", run_id="r1", flow=FLOW, fs=Fs(fsync=False))  # no pull request: not listed
    yield root, jira, gh, fake
    fake.stop()


def test_ticket_status_lists_the_tickets_whose_status_does_not_match_their_pull_request(board, tmp_path):
    root, jira, gh, fake = board
    tracker = JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path))
    fake.requests.clear()
    got = TicketStatus(root, Intake(tracker, gh)).execute()
    rows = {r["key"]: r for r in got["rows"]}
    assert set(rows) == {"PROJ-1", "PROJ-2", "PROJ-4", "PROJ-5"}  # PROJ-3: a draft in review matches
    assert (rows["PROJ-1"]["prState"], rows["PROJ-1"]["status"], rows["PROJ-1"]["target"], rows["PROJ-1"]["assignee"]) == ("open", "In Progress", "In Review", "Mark")
    assert (rows["PROJ-2"]["prState"], rows["PROJ-2"]["target"]) == ("merged", "Done")  # Jira's first move to a done status
    assert (rows["PROJ-4"]["prState"], rows["PROJ-4"]["target"]) == ("closed", None) and "closed without merging" in rows["PROJ-4"]["note"]
    assert (rows["PROJ-5"]["prState"], rows["PROJ-5"]["target"]) == ("approved", "In Review")
    assert rows["PROJ-1"]["url"].endswith("/browse/PROJ-1") and rows["PROJ-1"]["prUrl"] == "https://github.com/o/r/pull/1"
    assert len(jira.searches) == 1 and len([r for r in fake.requests if r[1] == "/graphql"]) == 1  # one call each
    assert got["checked"] == 5 and "first move Jira offers to a done status" in got["mergedRule"]


def test_a_configured_merged_status_is_the_target_of_a_merged_pull_request(board, tmp_path):
    root, jira, gh, _ = board
    tracker = JiraTracker(jira, {"project": "PROJ", "statuses": {"merged": "In Review"}}, settings(tmp_path))
    got = TicketStatus(root, Intake(tracker, gh)).execute()
    assert "PROJ-2" not in {r["key"] for r in got["rows"]} and "'In Review'" in got["mergedRule"]


def test_fixing_a_ticket_moves_exactly_that_ticket_and_returns_its_new_row(board, tmp_path):
    root, jira, gh, _ = board
    tracker = JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path))  # "Update ticket status" is off: the button is the person's choice
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent()), intake=Intake(tracker, gh)))
    assert len(client.get("/api/ticket-status").json()["rows"]) == 4
    row = client.post("/api/ticket-status/PROJ-2/fix").json()
    assert row["status"] == "Done" and row["matches"] is True
    assert [c for c in jira.calls if c[0] == "POST"] == [("POST", "issue/PROJ-2/transitions")]
    assert client.post("/api/ticket-status/PROJ-4/fix").status_code == 409  # closed without merging: a person decides
    assert client.post("/api/ticket-status/PROJ-9/fix").status_code == 404


def test_ticket_status_is_for_jira_projects(tmp_path):
    tracker = GitHubTracker(None, TicketPolicy(tmp_path / "s.json"))
    with pytest.raises(errors.NotConfigured, match="Jira"):
        TicketStatus(tmp_path, Intake(tracker, None)).execute()


def test_a_deleted_pull_request_does_not_hide_the_others(board):
    _, _, gh, fake = board
    got = gh.pr_states([1, 99, 2])
    assert set(got) == {1, 2} and got[2]["state"] == "merged"


# -- tech debt: create and pick up ----------------------------------------------------------------------------------


class Picker:
    kind = "github"

    def __init__(self, root):
        self.root, self.picked = root, []

    def list(self):
        return []

    def pick(self, ref):
        self.picked.append(ref)
        return RunRecord.create(self.root, ticket=f"gh-{ref}", run_id="picked", flow=FLOW, fs=Fs(fsync=False)).dir


def test_create_and_pick_up_picks_the_created_ticket_once_after_the_run(world):  # noqa: F811
    rec, services, fake = world
    agent = Scout()
    assert run(rec, agent, services) == "waiting_gate"
    assert set(open_gate(rec)["outputs"]["decision"]["enum"]) == {"create", "create-and-pick", "another"}
    answer_gate(rec, open_gate(rec)["id"], {"decision": "create-and-pick"})
    assert run(rec, agent, services) == "succeeded"
    root = rec.dir.parent.parent
    intake = Picker(root)
    pick = PickCreatedTicket(PickIssue(intake, ListIssues(root, intake), threading.Lock()))
    assert pick.execute(rec.dir) == {"key": "#4", "ticket": "gh-4", "runId": "picked"}
    assert pick.execute(rec.dir) is None and intake.picked == [4]  # never twice


def test_plain_create_does_not_pick_the_ticket_up(world):  # noqa: F811
    rec, services, _ = world
    agent = Scout()
    run(rec, agent, services)
    answer_gate(rec, open_gate(rec)["id"], {"decision": "create"})
    assert run(rec, agent, services) == "succeeded"
    root = rec.dir.parent.parent
    intake = Picker(root)
    assert PickCreatedTicket(PickIssue(intake, ListIssues(root, intake), threading.Lock())).execute(rec.dir) is None and intake.picked == []


def test_the_worker_calls_its_after_run_steps_when_a_run_ends(tmp_path):
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-1", run_id="r1", flow=FLOW, fs=Fs(fsync=False))
    worker = Worker(root, lambda: FakeAgent())
    seen = []
    worker.after_run.append(seen.append)
    worker.tick()
    assert [p.name for p in seen] == ["r1"]


def test_a_tech_debt_run_says_what_it_does_instead_of_repeating_the_new_tickets_title(world):  # noqa: F811
    rec, services, _ = world
    agent = Scout()
    assert summary(rec)["ticketTitle"] == "Write a tech-debt ticket" and summary(rec)["runKind"] == "tech-debt"
    run(rec, agent, services)
    rec = RunRecord.load(rec.dir)
    assert summary(rec)["ticketTitle"] == "Tech-debt ticket drafted: Extract helper 1"
    [item] = ListInbox(rec.dir.parent.parent, CheckMerge(lambda: None)).execute()
    assert item["ticketTitle"] == "Tech-debt ticket drafted: Extract helper 1" and item["runKind"] == "tech-debt"
    answer_gate(rec, open_gate(rec)["id"], {"decision": "create"})
    run(rec, agent, services)
    s = summary(RunRecord.load(rec.dir))
    assert s["ticketTitle"] == "Created #4: Extract helper 1" and s["ticketKey"] == "#4" and s["ticketUrl"].endswith("/issues/4")
