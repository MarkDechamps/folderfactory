"""The Inbox's Handled view: answered items stay readable; deleting one only hides it from that list."""

import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from factory import settings
from factory.agent import NeedsInput
from factory.fakes import FakeAgent
from factory.runrecord import Fs, RunRecord
from factory.server import Worker, create_app

from test_server import ask_flow


def _answered_run(tmp_path, settings_path=None):
    """A Run whose question and plan gate were both answered."""
    agent = FakeAgent({"grill": [NeedsInput(["Which database?"], session_id="s1"), {"spec": "use postgres"}]})
    root = tmp_path / "data" / "runs"
    RunRecord.create(root, ticket="gh-12", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    worker = Worker(root, lambda: agent, settings_path=settings_path)
    client = TestClient(create_app(root, worker))
    worker.tick()
    q = client.get("/api/inbox").json()[0]
    client.post(f"/api/inbox/gh-12/r1/{q['gateId']}/answer", json={"answers": ["postgres"], "remarks": "keep it small"})
    worker.tick()
    g = client.get("/api/inbox").json()[0]
    client.post(f"/api/inbox/gh-12/r1/{g['gateId']}/answer", json={"outputs": {"decision": "approve"}})
    worker.tick()
    return client, worker, root


def _gate_files(root):
    return {p.name: p.read_bytes() for p in sorted((root / "gh-12" / "r1" / "gates").iterdir())}


def _age(root, gate_id, days):
    """Pretend this gate was answered ``days`` ago."""
    p = root / "gh-12" / "r1" / "gates" / f"{gate_id}.json"
    g = json.loads(p.read_text("utf-8"))
    g["answeredAt"] = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    p.write_text(json.dumps(g), "utf-8")


def test_answered_questions_and_decisions_are_listed_as_handled_newest_first(tmp_path):
    client, _, _ = _answered_run(tmp_path)
    assert client.get("/api/inbox").json() == []
    handled = client.get("/api/inbox/handled").json()
    assert [h["kind"] for h in handled] == ["gate", "input"]
    gate, question = handled
    assert gate["question"] == "Ship the plan?" and gate["answer"] == {"decision": "approve"} and gate["answeredAt"]
    assert question["questions"] == ["Which database?"] and question["answers"] == ["postgres"] and question["remarks"] == "keep it small"
    assert gate["context"]["lastOutputs"]["grill"] == {"spec": "use postgres"} and gate["byFactory"] is False


def test_a_handled_item_shows_the_explanation_the_ai_gave_while_it_was_open(tmp_path):
    client, _, root = _answered_run(tmp_path)
    gate = client.get("/api/inbox/handled").json()[0]
    (root / "gh-12" / "r1" / "gates" / f"{gate['gateId']}.explanation.md").write_text("<!-- approval=none -->\nIt asks for the plan.", "utf-8")
    assert client.get("/api/inbox/handled").json()[0]["explanation"] == "It asks for the plan."


def test_deleting_a_handled_item_hides_it_but_never_touches_the_run_record(tmp_path):
    client, _, root = _answered_run(tmp_path)
    before = _gate_files(root)
    gate = client.get("/api/inbox/handled").json()[0]
    r = client.delete(f"/api/inbox/handled/gh-12/r1/{gate['gateId']}")
    assert r.status_code == 200 and r.json() == {"deleted": 1}
    assert gate["gateId"] not in [h["gateId"] for h in client.get("/api/inbox/handled").json()]
    assert _gate_files(root) == before  # the engine replays these files: they stay exactly as they were
    stored = json.loads((tmp_path / "data" / "inbox-dismissed.json").read_text("utf-8"))
    assert list(stored) == [f"gh-12/r1/{gate['gateId']}"]


def test_an_open_item_cannot_be_deleted_and_an_unknown_one_is_not_found(tmp_path):
    agent = FakeAgent({"grill": [NeedsInput(["Which database?"], session_id="s1")]})
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-1", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    worker = Worker(root, lambda: agent)
    client = TestClient(create_app(root, worker))
    worker.tick()
    q = client.get("/api/inbox").json()[0]
    assert client.delete(f"/api/inbox/handled/gh-1/r1/{q['gateId']}").status_code == 409
    assert client.delete("/api/inbox/handled/gh-1/r1/nope-1").status_code == 404
    assert len(client.get("/api/inbox").json()) == 1


def test_delete_older_than_a_month_hides_only_items_answered_before_then(tmp_path):
    client, _, root = _answered_run(tmp_path)
    gate, question = client.get("/api/inbox/handled").json()
    _age(root, question["gateId"], 40)
    before = _gate_files(root)
    assert client.post("/api/inbox/handled/clean", json={"olderThanDays": 30}).json() == {"deleted": 1}
    assert [h["gateId"] for h in client.get("/api/inbox/handled").json()] == [gate["gateId"]]
    assert _gate_files(root) == before
    assert client.post("/api/inbox/handled/clean", json={"olderThanDays": 0}).status_code == 422


def test_automatic_delete_hides_items_older_than_the_chosen_weeks_once_switched_on(tmp_path):
    path = tmp_path / "data" / "settings.json"
    client, _, root = _answered_run(tmp_path, settings_path=path)
    gate, question = client.get("/api/inbox/handled").json()
    _age(root, question["gateId"], 20)
    assert len(client.get("/api/inbox/handled").json()) == 2  # off by default
    s = client.post("/api/settings", json={"autoDeleteHandled": True, "autoDeleteHandledWeeks": 2}).json()
    assert s["autoDeleteHandled"] is True and s["autoDeleteHandledWeeks"] == 2
    assert [h["gateId"] for h in client.get("/api/inbox/handled").json()] == [gate["gateId"]]
    client.post("/api/settings", json={"autoDeleteHandled": False})
    assert len(client.get("/api/inbox/handled").json()) == 1  # deleted stays deleted
    assert settings.load(path)["autoDeleteHandledWeeks"] == 2


def test_the_automatic_delete_setting_defaults_to_off_and_four_weeks_and_refuses_odd_numbers(tmp_path):
    client = TestClient(create_app(tmp_path / "r", Worker(tmp_path / "r", lambda: FakeAgent())))
    s = client.get("/api/settings").json()
    assert s["autoDeleteHandled"] is False and s["autoDeleteHandledWeeks"] == 4
    assert client.post("/api/settings", json={"autoDeleteHandledWeeks": 0}).status_code == 422
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"autoDeleteHandledWeeks": "lots"}), "utf-8")
    assert settings.load(path)["autoDeleteHandledWeeks"] == 4
