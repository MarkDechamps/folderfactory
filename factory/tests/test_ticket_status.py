"""The Ticket status tab: every ticket of the open sprint whose Jira status does not match the state of its pull request, found on GitHub by
the ticket key in the pull request's title or branch, and the one move that fixes each."""

import time

import pytest
from fastapi.testclient import TestClient

from factory.fakes import FakeAgent
from factory.github import GitHub
from factory.runrecord import Fs, RunRecord
from factory.server import Worker, create_app
from factory.tracker import GitHubTracker, JiraTracker, TicketPolicy
from factory.usecases import errors
from factory.usecases.ticketstatus import TicketStatus

from fake_github import FakeGitHub
from test_pickup_and_ticket_status import Jira
from test_tracker import issue, settings

SPRINT = [{"name": "Sprint 41", "state": "closed"}, {"name": "Sprint 42", "state": "active"}]


class SprintJira(Jira):
    """The sprint search returns every ticket, with the sprint field; a ``key in (...)`` search only the named ones."""

    def search(self, jql, fields, limit=200):
        if "key in" in jql:
            return super().search(jql, fields, limit)
        self.searches.append(jql)
        cat = {"To Do": "new", "In Progress": "indeterminate", "In Review": "indeterminate", "Done": "done"}
        return [{"key": k, "fields": {"summary": i["fields"]["summary"], "customfield_10020": SPRINT,
                                      "status": {"name": self.status[k], "statusCategory": {"key": cat[self.status[k]]}},
                                      "assignee": {"displayName": "Mark"} if k in self.assignee else None}} for k, i in self.issues.items()]


def ago(days):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400))


def _run_with_pr(root, ticket, number):
    rec = RunRecord.create(root, ticket=ticket, run_id="r1", flow={"schemaVersion": 1, "id": "f", "nodes": [{"id": "open-pr", "kind": "script"}],
                                                                   "edges": []}, fs=Fs(fsync=False))
    att = rec.start_attempt("open-pr", implementation="builtin")
    rec.finish_attempt(att, "succeeded", outputs={"prNumber": number, "prUrl": f"https://github.com/o/r/pull/{number}", "headSha": "abc"})


class Intake:
    def __init__(self, tracker, github):
        self.tracker, self.github, self.kind = tracker, github, tracker.kind


@pytest.fixture
def board(tmp_path):
    fake = FakeGitHub()
    prs = {  # number: (title, branch, extra, days since the last update)
        1: ("PROJ-1 Show leave", "main-1", {}, 1),
        2: ("Fix the totals", "feature/proj-2-totals", {"merged": True, "state": "closed"}, 2),
        3: ("PROJ-3 Draft", "b3", {"draft": True}, 3),
        4: ("PROJ-4 first try", "b4", {"state": "closed"}, 1),
        5: ("PROJ-4 second try", "b5", {}, 4),
        6: ("PROJ-70 another ticket", "b6", {}, 5),
        7: ("Old work", "b7", {}, 90),  # older than 60 days: only known because the factory opened it
        8: ("PROJ-9 abandoned", "b8", {"state": "closed"}, 6),
    }
    for n, (title, branch, extra, days) in prs.items():
        fake.prs[n] = {"number": n, "html_url": f"https://github.com/o/r/pull/{n}", "title": title, "head": {"ref": branch}, "state": "open",
                       "merged": False, "updatedAt": ago(days), **extra}
    jira = SprintJira([issue(f"PROJ-{i}") for i in range(1, 10)])
    jira.status.update({"PROJ-1": "In Progress", "PROJ-2": "In Review", "PROJ-3": "In Review", "PROJ-4": "In Review", "PROJ-5": "In Review",
                        "PROJ-6": "To Do", "PROJ-7": "Done", "PROJ-8": "In Progress", "PROJ-9": "In Progress"})
    jira.assignee["PROJ-1"] = "acc-1"
    root = tmp_path / "runs"
    _run_with_pr(root, "PROJ-8", 7)
    yield root, jira, GitHub("o/r", "tok", api=fake.url, backoff=0.0), fake
    fake.stop()


def test_every_sprint_ticket_is_checked_against_the_pull_request_that_names_it(board, tmp_path):
    root, jira, gh, fake = board
    tracker = JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path))
    fake.requests.clear()
    got = TicketStatus(root, Intake(tracker, gh)).execute()
    rows = {r["key"]: r for r in got["rows"]}
    assert (got["sprint"], got["checked"], got["mismatched"]) == ("Sprint 42", 9, 6)
    assert set(rows) == {"PROJ-1", "PROJ-2", "PROJ-5", "PROJ-7", "PROJ-8", "PROJ-9"}  # PROJ-3 draft and PROJ-4 open match; PROJ-6 To Do is fine
    assert (rows["PROJ-1"]["prState"], rows["PROJ-1"]["target"], rows["PROJ-1"]["assignee"], rows["PROJ-1"]["runId"]) == ("open", "In Review", "Mark", None)
    assert (rows["PROJ-2"]["prState"], rows["PROJ-2"]["target"]) == ("merged", "Done")  # found by its branch; Jira's first move to done
    assert rows["PROJ-5"]["prState"] is None and rows["PROJ-5"]["target"] is None and "No pull request" in rows["PROJ-5"]["note"]
    assert rows["PROJ-7"]["prState"] is None  # PROJ-70's pull request is not PROJ-7's
    assert (rows["PROJ-8"]["prState"], rows["PROJ-8"]["target"], rows["PROJ-8"]["runId"]) == ("open", "In Review", "r1")  # the factory's own
    assert rows["PROJ-9"]["target"] is None and "closed without merging" in rows["PROJ-9"]["note"]
    # GitHub: 4 pages of the pull request list (2 per page in the fake) up to the first one older than 60 days, 1 for the factory's old one
    assert got["githubCalls"] == 5 == len([r for r in fake.requests if r[1] == "/graphql"])
    assert jira.searches == ['project = "PROJ" AND sprint in openSprints() ORDER BY Rank ASC']


def test_an_open_pull_request_counts_before_a_closed_one_for_the_same_ticket(board, tmp_path):
    root, jira, gh, _ = board
    jira.status["PROJ-4"] = "In Progress"
    rows = {r["key"]: r for r in TicketStatus(root, Intake(JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path)), gh)).execute()["rows"]}
    assert (rows["PROJ-4"]["prNumber"], rows["PROJ-4"]["prState"], rows["PROJ-4"]["target"]) == (5, "open", "In Review")


def test_the_project_can_name_its_own_search_and_merged_status(board, tmp_path):
    root, jira, gh, _ = board
    tracker = JiraTracker(jira, {"project": "PROJ", "ticketStatusJql": "filter = 123 AND openSprints()", "statuses": {"merged": "In Review"}},
                          settings(tmp_path))
    got = TicketStatus(root, Intake(tracker, gh)).execute()
    assert "PROJ-2" not in {r["key"] for r in got["rows"]} and "'In Review'" in got["mergedRule"]
    assert jira.searches == ["filter = 123 AND openSprints()"]


def test_fixing_a_ticket_moves_exactly_that_ticket_and_returns_its_new_row(board, tmp_path):
    root, jira, gh, _ = board
    tracker = JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path))  # "Update ticket status" is off: the button is the person's choice
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent()), intake=Intake(tracker, gh)))
    assert client.get("/api/ticket-status").json()["mismatched"] == 6
    row = client.post("/api/ticket-status/PROJ-2/fix").json()
    assert row["status"] == "Done" and row["matches"] is True
    assert [c for c in jira.calls if c[0] == "POST"] == [("POST", "issue/PROJ-2/transitions")]
    assert client.post("/api/ticket-status/PROJ-9/fix").status_code == 409  # closed without merging: a person decides
    assert client.post("/api/ticket-status/PROJ-5/fix").status_code == 409  # no pull request
    assert client.post("/api/ticket-status/PROJ-99/fix").status_code == 404


def test_a_fix_before_any_refresh_finds_the_pull_request_itself(board, tmp_path):
    root, jira, gh, _ = board
    row = TicketStatus(root, Intake(JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path)), gh)).fix("PROJ-1")
    assert row["status"] == "In Review" and row["matches"] and row["prNumber"] == 1


def test_ticket_status_is_for_jira_projects(tmp_path):
    tracker = GitHubTracker(None, TicketPolicy(tmp_path / "s.json"))
    with pytest.raises(errors.NotConfigured, match="Jira"):
        TicketStatus(tmp_path, Intake(tracker, None)).execute()


def test_a_deleted_pull_request_does_not_hide_the_others(board):
    _, _, gh, _ = board
    got = gh.pr_states([1, 99, 2])
    assert set(got) == {1, 2} and got[2]["state"] == "merged"


def test_a_merged_pull_request_accepts_any_of_several_statuses_and_the_fix_moves_to_the_first(board, tmp_path):
    root, jira, gh, _ = board
    merged = ["Acceptance test", "In Review"]  # as in a workflow with "Acceptance test" and "Ready For Production" after a merge
    tracker = JiraTracker(jira, {"project": "PROJ", "statuses": {"merged": merged}}, settings(tmp_path))
    got = TicketStatus(root, Intake(tracker, gh)).execute()
    assert "PROJ-2" not in {r["key"] for r in got["rows"]}  # merged and "In Review", the second allowed status: fine
    assert "'Acceptance test' or 'In Review'" in got["mergedRule"]
    jira.status["PROJ-2"] = "In Progress"
    rows = {r["key"]: r for r in TicketStatus(root, Intake(tracker, gh)).execute()["rows"]}
    assert rows["PROJ-2"]["target"] == "Acceptance test"
