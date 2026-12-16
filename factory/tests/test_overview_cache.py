"""The board and the Inbox are polled about once a second: a Run that did not change is not worked out again."""

import subprocess

from fastapi.testclient import TestClient

from factory.agent import NeedsInput
from factory.engine import Engine
from factory.fakes import FakeAgent
from factory.runrecord import Fs, RunRecord, RunView
from factory.server import Worker, create_app
from factory.usecases import overview
from factory.usecases.inbox import ListInbox, _workspace_key
from factory.usecases.merge import CheckMerge
from factory.usecases.overview import ListRuns, RunSummaries, ShowRun

from tests.helpers import emit, flow, node
from tests.test_server import ask_flow


def _run(root, ticket="gh-1", run_id="r1"):
    return RunRecord.create(root, ticket=ticket, run_id=run_id, flow=ask_flow(), fs=Fs(fsync=False))


def _count(monkeypatch, module, name):
    calls = []
    real = getattr(module, name)

    def counted(*a, **kw):
        calls.append(1)
        return real(*a, **kw)
    monkeypatch.setattr(module, name, counted)
    return calls


def test_the_run_list_leaves_out_the_history_and_the_run_page_has_it(tmp_path):
    root = tmp_path / "runs"
    _run(root)
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent())))
    assert "history" not in client.get("/api/runs").json()[0]
    detail = client.get("/api/runs/gh-1/r1").json()
    assert detail["history"] == overview.summary(RunRecord.load(root / "gh-1" / "r1"))["history"]


def test_an_unchanged_run_is_not_worked_out_again(tmp_path, monkeypatch):
    root = tmp_path / "runs"
    rec = _run(root)
    calls = _count(monkeypatch, overview, "_summarize")
    runs = ListRuns(root)
    first = runs.execute()
    assert runs.execute() == first and len(calls) == 1
    rec.set_status("waiting_gate")  # any change to the Run's files shows at once
    assert runs.execute()[0]["status"] == "waiting_gate" and len(calls) == 2


def test_an_answered_gate_or_an_advice_cost_shows_at_once(tmp_path):
    from factory.advice import Answer, record_cost
    root = tmp_path / "runs"
    rec = _run(root)
    summaries = RunSummaries()
    assert summaries.get(rec.dir)[0]["progress"]["costUsd"] == 0
    record_cost(rec.dir, "ask", Answer("yes", 0.25))
    assert summaries.get(rec.dir)[0]["progress"]["costUsd"] == 0.25


def test_the_run_page_and_the_board_share_one_cache(tmp_path, monkeypatch):
    root = tmp_path / "runs"
    _run(root)
    summaries = RunSummaries()
    calls = _count(monkeypatch, overview, "_summarize")
    ListRuns(root, summaries=summaries).execute()
    assert ShowRun(root, summaries).execute("gh-1", "r1")["history"] == []
    assert len(calls) == 1


def test_a_view_reads_each_file_once_and_cannot_change_the_run(tmp_path):
    rec = _run(tmp_path)
    view = RunView.load(rec.dir)
    assert view.flow() is view.flow()
    try:
        view.set_status("failed")
    except TypeError:
        pass
    else:
        raise AssertionError("a view must be read-only")
    assert RunRecord.load(rec.dir).run["status"] == "queued"


def test_an_inbox_item_is_kept_until_its_run_or_the_other_runs_change(tmp_path, monkeypatch):
    root = tmp_path / "runs"
    agent = FakeAgent({"grill": [NeedsInput(["Which database?"], session_id="s1")]})
    rec = _run(root)
    Worker(root, lambda: agent).tick()  # stops at the agent's question
    calls = _count(monkeypatch, ListInbox, "_item")
    inbox = ListInbox(root, CheckMerge(lambda: None))
    first = inbox.execute()
    assert inbox.execute() == first and len(calls) == 1
    RunRecord.load(rec.dir).update_run(reason="touched")
    inbox.execute()
    assert len(calls) == 2
    _run(root, "gh-2", "r2")  # another Run only matters to a plan's overlaps
    inbox.execute()
    assert len(calls) == 2


def test_the_workspace_key_moves_with_a_new_commit(tmp_path):
    repo = tmp_path / "repo"
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=repo, check=True, capture_output=True)  # noqa: E731
    repo.mkdir()
    g("init", "-q", "-b", "main")
    g("commit", "-q", "--allow-empty", "-m", "one")
    g("update-ref", "refs/remotes/origin/main", "HEAD")
    outputs = {"setup": {"workspace": {"repo": str(repo), "base": "main"}}}
    before = _workspace_key(outputs)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    assert before == (head, head)
    g("commit", "-q", "--allow-empty", "-m", "two")
    assert _workspace_key(outputs)[0] != head and _workspace_key(outputs)[1] == head
    g("pack-refs", "--all")  # packed refs read the same
    assert _workspace_key(outputs)[1] == head
    assert _workspace_key({}) is None


def test_the_board_names_the_pull_request_of_a_run_that_stopped_after_opening_it(tmp_path):
    # the Inbox only knows the pull request while the Run waits there: a failed Run must still link to it
    url = "https://github.com/o/r/pull/7"
    f = flow([node("open-pr", impls=[emit(prNumber=7, prUrl=url)], outputs={"prNumber": {"type": "integer"}, "prUrl": {"type": "string"}}),
              node("follow-up", impls=[emit(wrong="1")], outputs={"state": {"type": "string"}})], [{"from": "open-pr", "to": "follow-up"}])
    root = tmp_path / "runs"
    rec = RunRecord.create(root, ticket="gh-1", run_id="r1", flow=f, fs=Fs(fsync=False))
    assert Engine(FakeAgent()).run(rec) == "failed"
    assert ListRuns(root).execute()[0]["pr"] == {"number": 7, "url": url}
    _run(root, ticket="gh-2")
    assert next(r for r in ListRuns(root).execute() if r["ticket"] == "gh-2")["pr"] is None
