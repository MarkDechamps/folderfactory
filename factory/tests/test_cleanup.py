"""Maintenance, Clean up: done tickets leave the board and their clones are deleted; a stopped or working ticket keeps its files."""

from fastapi.testclient import TestClient

from factory.runrecord import Fs, RunRecord
from factory.server import Worker, create_app
from test_server import ask_flow


def _env(tmp_path, runs):
    """``runs``: (ticket, run id, status). The data folder is ``tmp_path``; each ticket gets a Workspace with a read-only file in it."""
    root = tmp_path / "runs"
    for ticket, run_id, status in runs:
        rec = RunRecord.create(root, ticket=ticket, run_id=run_id, flow=ask_flow(), fs=Fs(fsync=False))
        rec.set_status(status)
        ws = tmp_path / "workspaces" / ticket / "repo"
        if ws.exists():
            continue
        ws.mkdir(parents=True)
        (ws / "a.txt").write_text("hello")
        (ws / "a.txt").chmod(0o444)
        ws.chmod(0o555)
    return TestClient(create_app(root, Worker(root, lambda: None))), tmp_path


def _on_board(client):
    return {(r["ticket"], r["runId"]) for r in client.get("/api/runs").json() if r["onBoard"]}


def test_cleaning_up_a_done_ticket_takes_it_off_the_board_and_deletes_its_clones(tmp_path):
    client, data = _env(tmp_path, [("gh-1", "r1", "succeeded")])
    rows = client.get("/api/cleanup").json()
    assert [(r["ticket"], r["onBoard"], r["workspaceBytes"], r["blocked"]) for r in rows] == [("gh-1", True, 5, None)]
    assert client.post("/api/cleanup/gh-1").json() == {"ticket": "gh-1", "workspaceDeleted": True}
    assert not (data / "workspaces" / "gh-1").exists()
    assert _on_board(client) == set()
    assert [r["runId"] for r in client.get("/api/runs").json()] == ["r1"]  # the Run record stays: the Runs tab still lists it
    assert client.get("/api/cleanup").json() == []


def test_a_stopped_or_working_ticket_keeps_its_clones(tmp_path):
    client, data = _env(tmp_path, [("gh-2", "r1", "failed"), ("gh-3", "r1", "running")])
    rows = {r["ticket"]: r for r in client.get("/api/cleanup").json()}
    assert rows["gh-2"]["blocked"].startswith("Its Run stopped") and rows["gh-3"]["blocked"] == "The factory is still working on it."
    for t in ("gh-2", "gh-3"):
        assert client.post(f"/api/cleanup/{t}").status_code == 409
        assert (data / "workspaces" / t / "repo" / "a.txt").exists()
    assert client.post("/api/cleanup/all").json() == {"cleaned": 0, "workspacesDeleted": 0}


def test_only_the_newest_run_of_a_ticket_counts(tmp_path):
    # An older Run is done, but the ticket was picked up again and is working: its Workspace is in use.
    client, data = _env(tmp_path, [("gh-4", "r1", "succeeded"), ("gh-4", "r2", "running")])
    assert client.post("/api/cleanup/gh-4").status_code == 409
    assert (data / "workspaces" / "gh-4").exists()


def test_clean_up_all_does_every_ticket_it_can_and_a_new_run_shows_again(tmp_path):
    client, data = _env(tmp_path, [("gh-5", "r1", "succeeded"), ("gh-6", "r1", "aborted"), ("gh-7", "r1", "cancelled")])
    assert client.post("/api/cleanup/all").json() == {"cleaned": 2, "workspacesDeleted": 2}
    assert _on_board(client) == {("gh-7", "r1")}
    RunRecord.create(data / "runs", ticket="gh-5", run_id="r2", flow=ask_flow(), fs=Fs(fsync=False))
    assert ("gh-5", "r2") in _on_board(client)  # the ticket was picked up again: its new Run is on the board


def test_a_workspace_without_a_run_can_be_deleted(tmp_path):
    client, data = _env(tmp_path, [])
    (data / "workspaces" / "gh-9").mkdir(parents=True)
    assert [r["ticket"] for r in client.get("/api/cleanup").json()] == ["gh-9"]
    assert client.post("/api/cleanup/gh-9").json()["workspaceDeleted"] is True
    assert client.post("/api/cleanup/gh-9").status_code == 404
    assert client.post("/api/cleanup/..").status_code in (404, 422)


def test_the_automatic_clean_up_takes_only_tickets_done_longer_ago_than_the_setting(tmp_path):
    client, data = _env(tmp_path, [("gh-1", "r1", "succeeded"), ("gh-2", "r1", "succeeded"), ("gh-3", "r1", "failed")])
    old = RunRecord.load(data / "runs" / "gh-1" / "r1")
    old.run["updatedAt"] = "2020-01-01T00:00:00.000000Z"
    (old.dir / "run.json").write_text(__import__("json").dumps(old.run))
    for t in ("gh-3",):  # a stopped Run, however old, keeps its files
        rec = RunRecord.load(data / "runs" / t / "r1")
        rec.run["updatedAt"] = "2020-01-01T00:00:00.000000Z"
        (rec.dir / "run.json").write_text(__import__("json").dumps(rec.run))
    worker = Worker(data / "runs", lambda: None)
    assert worker.auto_cleanup() == 0  # off by default
    s = TestClient(create_app(data / "runs", worker)).post("/api/settings", json={"autoCleanupDone": True, "autoCleanupDoneDays": 3}).json()
    assert (s["autoCleanupDone"], s["autoCleanupDoneDays"]) == (True, 3)
    assert worker.auto_cleanup() == 1
    assert not (data / "workspaces" / "gh-1").exists()
    assert (data / "workspaces" / "gh-2").exists() and (data / "workspaces" / "gh-3").exists()
    assert TestClient(create_app(data / "runs", worker)).post("/api/settings", json={"autoCleanupDoneDays": 0}).status_code == 422
