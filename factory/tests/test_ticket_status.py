"""The Ticket status tab: every ticket of the open sprint whose Jira status does not match the state of its pull request, found on GitHub by
the ticket key in the pull request's title or branch, and the one move that fixes each."""

import json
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
    """The sprint search returns every ticket of the sprint (``sprint``, default all), with the sprint field; a ``key in (...)`` search only the
    named ones, a ``parent in (...)`` search the subtasks of the named ones. ``parent`` names the parent of each subtask."""

    def __init__(self, issues, fail=()):
        super().__init__(issues, fail)
        self.parent, self.sprint = {}, None

    def search(self, jql, fields, limit=200):
        self.searches.append(jql)
        if "key in" in jql:
            keys = [k for k in self.issues if f'"{k}"' in jql]
        elif "parent in" in jql:
            keys = [k for k in self.issues if f'"{self.parent.get(k)}"' in jql]
        else:
            keys = [k for k in self.issues if self.sprint is None or k in self.sprint]
        cat = {"To Do": "new", "Done": "done", "Afgesloten": "done"}
        return [{"key": k, "fields": {"summary": self.issues[k]["fields"]["summary"], "customfield_10020": SPRINT,
                                      "status": {"name": self.status[k], "statusCategory": {"key": cat.get(self.status[k], "indeterminate")}},
                                      "assignee": {"displayName": "Mark"} if k in self.assignee else None,
                                      "issuetype": {"subtask": k in self.parent}, "parent": {"key": self.parent[k]} if k in self.parent else None,
                                      "subtasks": [{"key": c} for c, p in self.parent.items() if p == k]}} for k in keys]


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
                        "PROJ-6": "To Do", "PROJ-7": "In Review", "PROJ-8": "In Progress", "PROJ-9": "In Progress"})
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
    assert (got["sprint"], got["checked"], got["mismatched"]) == ("Sprint 42", 9, 4)
    # A ticket that is not a subtask: an open pull request means work goes on ("In Progress"), a merged one is left to the person.
    # PROJ-1 and PROJ-8 in progress with an open one match; PROJ-2 merged is left alone; PROJ-6 To Do is fine; PROJ-9's only pull request
    # was closed without merging: as if there were none
    assert set(rows) == {"PROJ-3", "PROJ-4", "PROJ-5", "PROJ-7"}
    assert (rows["PROJ-3"]["prState"], rows["PROJ-3"]["target"], rows["PROJ-3"]["assignee"]) == ("draft", "In Progress", None)
    assert rows["PROJ-3"]["reason"] == "Its pull request #3 is draft: work on it goes on."
    assert rows["PROJ-5"]["prState"] is None and rows["PROJ-5"]["target"] is None and "by hand" in rows["PROJ-5"]["note"]
    assert "no open or merged pull request" in rows["PROJ-5"]["reason"]
    assert rows["PROJ-7"]["prState"] is None  # PROJ-70's pull request is not PROJ-7's
    # GitHub: 4 pages of the pull request list (2 per page in the fake) up to the first one older than 60 days, 1 for the factory's old one
    assert got["githubCalls"] == 5 == len([r for r in fake.requests if r[1] == "/graphql"])
    assert jira.searches == ['project = "PROJ" AND sprint in openSprints() ORDER BY Rank ASC']  # no subtasks: no search for them


def test_a_ticket_the_factory_worked_on_outside_the_sprint_is_checked_too(board, tmp_path):
    root, jira, gh, _ = board
    jira.sprint = {f"PROJ-{i}" for i in range(1, 10)}
    for key in ("PROJ-20", "PROJ-21"):
        jira.issues[key] = issue(key)
        jira.status[key] = "In Review"  # picked up from outside the sprint
    _run_with_pr(root, "PROJ-20", 1)  # open
    _run_with_pr(root, "PROJ-21", 1)
    old = root / "PROJ-21" / "r1" / "run.json"
    old.write_text(old.read_text().replace(json.loads(old.read_text())["createdAt"], ago(90)))  # older than 60 days: left out
    got = TicketStatus(root, Intake(JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path)), gh)).execute()
    rows = {r["key"]: r for r in got["rows"]}
    assert (rows["PROJ-20"]["prState"], rows["PROJ-20"]["target"], rows["PROJ-20"]["runId"]) == ("open", "In Progress", "r1")
    assert "PROJ-21" not in rows and got["checked"] == 10
    assert jira.searches[:2] == ['project = "PROJ" AND sprint in openSprints() ORDER BY Rank ASC', 'key in ("PROJ-20")']


def test_an_open_pull_request_counts_before_a_closed_one_for_the_same_ticket(board, tmp_path):
    root, jira, gh, _ = board
    rows = {r["key"]: r for r in TicketStatus(root, Intake(JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path)), gh)).execute()["rows"]}
    assert (rows["PROJ-4"]["prNumber"], rows["PROJ-4"]["prState"], rows["PROJ-4"]["target"]) == (5, "open", "In Progress")


def test_the_project_can_name_its_own_search_and_merged_status(board, tmp_path):
    root, jira, gh, _ = board
    tracker = JiraTracker(jira, {"project": "PROJ", "ticketStatusJql": "filter = 123 AND openSprints()", "statuses": {"merged": "In Review"}},
                          settings(tmp_path))
    got = TicketStatus(root, Intake(tracker, gh)).execute()
    assert "PROJ-2" not in {r["key"] for r in got["rows"]} and "'In Review'" in got["rule"]
    assert jira.searches == ["filter = 123 AND openSprints()"]


def test_fixing_a_ticket_moves_exactly_that_ticket_and_returns_its_new_row(board, tmp_path):
    root, jira, gh, _ = board
    tracker = JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path))  # "Update ticket status" is off: the button is the person's choice
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent()), intake=Intake(tracker, gh)))
    assert client.get("/api/ticket-status").json()["mismatched"] == 4
    row = client.post("/api/ticket-status/PROJ-4/fix").json()
    assert row["status"] == "In Progress" and row["matches"] is True
    assert [c for c in jira.calls if c[0] == "POST"] == [("POST", "issue/PROJ-4/transitions")]
    assert client.post("/api/ticket-status/PROJ-2/fix").json()["matches"] is True  # merged: left alone, nothing to move
    assert client.post("/api/ticket-status/PROJ-9/fix").json()["matches"] is True  # closed without merging, in progress: nothing to move
    assert client.post("/api/ticket-status/PROJ-5/fix").status_code == 409  # no pull request
    assert client.post("/api/ticket-status/PROJ-99/fix").status_code == 404


def test_a_fix_before_any_refresh_finds_the_pull_request_itself(board, tmp_path):
    root, jira, gh, _ = board
    row = TicketStatus(root, Intake(JiraTracker(jira, {"project": "PROJ"}, settings(tmp_path)), gh)).fix("PROJ-3")
    assert row["status"] == "In Progress" and row["matches"] and row["prNumber"] == 3


def test_ticket_status_is_for_jira_projects(tmp_path):
    tracker = GitHubTracker(None, TicketPolicy(tmp_path / "s.json"))
    with pytest.raises(errors.NotConfigured, match="Jira"):
        TicketStatus(tmp_path, Intake(tracker, None)).execute()


def test_a_deleted_pull_request_does_not_hide_the_others(board):
    _, _, gh, _ = board
    got = gh.pr_states([1, 99, 2])
    assert set(got) == {1, 2} and got[2]["state"] == "merged"


# -- a ticket with subtasks follows them ---------------------------------------------------------------------------------------------


@pytest.fixture
def story(tmp_path):
    """PROJ-10 with subtasks PROJ-11 and PROJ-12; a pull request per subtask as each test sets them."""
    fake = FakeGitHub()
    jira = SprintJira([issue(f"PROJ-{i}") for i in (10, 11, 12)])
    jira.parent.update({"PROJ-11": "PROJ-10", "PROJ-12": "PROJ-10"})

    def pr(number, key, **extra):
        fake.prs[number] = {"number": number, "html_url": f"https://github.com/o/r/pull/{number}", "title": f"{key} part", "head": {"ref": f"b{number}"},
                            "state": "open", "merged": False, "updatedAt": ago(1), **extra}

    def check(**conf):
        tracker = JiraTracker(jira, {"project": "PROJ", **conf}, settings(tmp_path))
        return TicketStatus(tmp_path / "runs", Intake(tracker, GitHub("o/r", "tok", api=fake.url, backoff=0.0)))

    yield jira, pr, check
    fake.stop()


MERGED = {"merged": True, "state": "closed"}


def test_all_subtasks_merged_or_closed_means_the_parent_is_finished_and_the_fix_moves_it_there(story):
    jira, pr, check = story
    jira.status.update({"PROJ-10": "In Progress", "PROJ-11": "Done", "PROJ-12": "Afgesloten"})
    pr(1, "PROJ-11", **MERGED)  # PROJ-12 has no pull request: closed is finished too
    ts = check(statuses={"merged": ["Done", "Tested"]})
    got = ts.execute()
    [row] = got["rows"]
    assert (row["key"], row["target"], row["prState"], got["checked"], got["mismatched"]) == ("PROJ-10", "Done", None, 3, 1)
    assert row["reason"] == "All 2 subtasks are merged or closed."
    assert [(s["key"], s["prState"], s["matches"]) for s in row["subtasks"]] == [("PROJ-11", "merged", True), ("PROJ-12", None, True)]
    now = ts.fix("PROJ-10")
    assert now["status"] == "Done" and now["matches"] and len(now["subtasks"]) == 2
    jira.status["PROJ-10"] = "Tested"  # any merged status will do
    assert check(statuses={"merged": ["Done", "Tested"]}).execute()["rows"] == []


def test_one_subtask_still_in_review_means_the_parent_is_in_review(story):
    jira, pr, check = story
    jira.status.update({"PROJ-10": "In Progress", "PROJ-11": "In Review", "PROJ-12": "Done"})
    pr(1, "PROJ-11")
    pr(2, "PROJ-12", **MERGED)
    [row] = check().execute()["rows"]
    assert (row["target"], [s["matches"] for s in row["subtasks"]]) == ("In Review", [True, True])
    assert row["reason"] == "No work left, but pull requests still to review: PROJ-11 “Show leave on the calendar” (pull request #1 open)."


def test_a_subtask_still_to_do_next_to_one_in_review_means_the_parent_is_in_progress(story):
    jira, pr, check = story
    jira.status.update({"PROJ-10": "In Review", "PROJ-11": "In Review", "PROJ-12": "To Do"})
    pr(1, "PROJ-11")
    [row] = check().execute()["rows"]
    assert row["target"] == "In Progress"
    assert row["reason"] == "Work left in 1 of 2 subtasks: PROJ-12 “Show leave on the calendar” (is “To Do”)."  # the one still to do is named
    assert [s["reason"] for s in row["subtasks"]] == [None, None]  # both subtasks match
    jira.status["PROJ-10"] = "In Progress"
    assert check().execute()["rows"] == []


def test_only_planned_subtasks_leave_the_parent_alone(story):
    jira, _, check = story
    jira.status.update({"PROJ-10": "In Progress", "PROJ-11": "To Do", "PROJ-12": "To Do"})
    assert check().execute()["rows"] == []
    jira.status["PROJ-10"] = "To Do"
    assert check().execute()["rows"] == []


def test_a_subtask_that_does_not_match_its_pull_request_shows_under_its_parent(story):
    jira, pr, check = story
    jira.status.update({"PROJ-10": "In Review", "PROJ-11": "In Progress", "PROJ-12": "Done"})
    pr(1, "PROJ-11")  # open, while PROJ-11 is still in progress
    ts = check()
    got = ts.execute()
    [row] = got["rows"]
    assert (row["matches"], got["mismatched"]) == (True, 1)  # the parent is right: a pull request in review is all that is left
    assert [(s["key"], s["target"]) for s in row["subtasks"]] == [("PROJ-11", "In Review"), ("PROJ-12", None)]
    assert (row["reason"], row["subtasks"][0]["reason"]) == (None, "Its pull request #1 is open.")
    now = ts.fix("PROJ-11")  # returns the parent's row, with the subtask moved
    assert now["key"] == "PROJ-10" and now["subtasks"][0]["status"] == "In Review" and now["subtasks"][0]["matches"]


def test_a_parent_outside_the_sprint_is_checked_with_all_its_subtasks(story):
    jira, pr, check = story
    jira.sprint = {"PROJ-11"}
    jira.status.update({"PROJ-10": "In Progress", "PROJ-11": "Done", "PROJ-12": "Done"})
    pr(1, "PROJ-11", **MERGED)
    got = check().execute()
    assert [(r["key"], [s["key"] for s in r["subtasks"]]) for r in got["rows"]] == [("PROJ-10", ["PROJ-11", "PROJ-12"])]
    assert jira.searches[1:] == ['key in ("PROJ-10")', 'parent in ("PROJ-10") ORDER BY Rank ASC']


def test_tickets_in_an_ignored_status_are_left_out_with_their_subtasks(story):
    jira, pr, check = story
    jira.status.update({"PROJ-10": "Acceptance test", "PROJ-11": "In Progress", "PROJ-12": "Done"})
    pr(1, "PROJ-11")
    got = check(ticketStatusIgnore=["Acceptance test", "Afgewezen", "Afgesloten"]).execute()
    assert (got["rows"], got["checked"]) == ([], 0)
    assert "'Acceptance test'" in got["rule"]


def test_a_merged_subtask_accepts_any_of_several_statuses_and_the_fix_moves_to_the_first(story):
    jira, pr, check = story
    merged = ["Acceptance test", "In Review"]  # as in a workflow with "Acceptance test" and "Ready For Production" after a merge
    jira.status.update({"PROJ-10": "In Review", "PROJ-11": "In Review", "PROJ-12": "In Review"})
    pr(1, "PROJ-11", **MERGED)
    pr(2, "PROJ-12")
    got = check(statuses={"merged": merged}).execute()
    assert got["rows"] == [] and "'Acceptance test' or 'In Review'" in got["rule"]  # merged and "In Review", the second allowed status
    jira.status["PROJ-11"] = "In Progress"
    [row] = check(statuses={"merged": merged}).execute()["rows"]
    assert [(s["key"], s["target"]) for s in row["subtasks"] if not s["matches"]] == [("PROJ-11", "Acceptance test")]


def test_a_ticket_without_subtasks_in_review_with_an_open_pull_request_goes_back_to_in_progress(story):
    jira, pr, check = story
    jira.parent.clear()
    jira.status.update({"PROJ-10": "In Review", "PROJ-11": "Done", "PROJ-12": "To Do"})
    pr(1, "PROJ-10")
    pr(2, "PROJ-11", **MERGED)  # merged, "Done": left alone
    pr(3, "PROJ-12", **MERGED)  # merged, still "To Do": left alone too, a person moves it
    rows = check(statuses={"merged": "Done"}).execute()["rows"]
    assert [(r["key"], r["target"]) for r in rows] == [("PROJ-10", "In Progress")]
