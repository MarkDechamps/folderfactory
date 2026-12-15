"""The cost caps: a Run (or all Runs today) that spent its cap pauses before its next AI step, and a person decides."""

import json

from factory import costcap, settings
from factory.engine import Engine, answer_gate
from factory.fakes import FakeAgent
from factory.runrecord import Fs, RunRecord
from factory.usecases.doing import doing

from helpers import agent_impl, flow, node

STEPS = ["a", "b", "c", "d"]


def _flow():
    return flow([node(s, "agent", impls=[agent_impl()]) for s in STEPS], [{"from": x, "to": y} for x, y in zip(STEPS, STEPS[1:])])


def _engine(root, run_cap=0.0, day_cap=0.0, cost=2.0):
    return Engine(FakeAgent(cost=cost), budget=lambda rec: costcap.over(rec, root, run_cap, day_cap))


def test_a_run_pauses_at_its_cap_and_goes_on_with_a_fresh_allowance(tmp_path):
    root = tmp_path / "runs"
    rec = RunRecord.create(root, ticket="t", run_id="r1", flow=_flow(), fs=Fs(fsync=False))
    assert _engine(root, run_cap=3.0).run(rec) == "waiting_gate"  # a ($2) and b ($2) ran: $4 spent, at least the $3 cap
    rec = RunRecord.load(rec.dir)
    assert [n for n in STEPS if rec.attempts(n)] == ["a", "b"]
    gate = json.loads((rec.dir / "gates" / f"{rec.run['gate']}.json").read_text())
    assert gate["budget"] and gate["cap"] == "run" and gate["runSpentUsd"] == 4.0 and "$4.00" in gate["question"]
    assert "cost ($4.00) reached its cap of $3.00" in doing(rec, rec.flow(), "c")
    assert _engine(root, run_cap=3.0).run(rec) == "waiting_gate"  # unanswered: still waiting, nothing ran
    answer_gate(rec, gate["id"], {"decision": "retry"})
    assert _engine(root, run_cap=1.0).run(RunRecord.load(rec.dir)) == "waiting_gate"  # the cap counts from $4: c ran ($6), d waits
    rec = RunRecord.load(rec.dir)
    assert rec.attempts("c") and not rec.attempts("d") and len(list((rec.dir / "gates").glob("*-budget*.json"))) == 2


def test_abort_at_the_cap_ends_the_run(tmp_path):
    root = tmp_path / "runs"
    rec = RunRecord.create(root, ticket="t", run_id="r1", flow=_flow(), fs=Fs(fsync=False))
    _engine(root, run_cap=1.0).run(rec)
    rec = RunRecord.load(rec.dir)
    answer_gate(rec, rec.run["gate"], {"decision": "abort"})
    assert _engine(root, run_cap=1.0).run(RunRecord.load(rec.dir)) == "aborted"


def test_the_daily_cap_counts_every_run_of_the_day(tmp_path):
    root = tmp_path / "runs"
    first = RunRecord.create(root, ticket="t1", run_id="r1", flow=_flow(), fs=Fs(fsync=False))
    assert _engine(root).run(first) == "succeeded"  # no caps: $8
    second = RunRecord.create(root, ticket="t2", run_id="r2", flow=_flow(), fs=Fs(fsync=False))
    assert _engine(root, day_cap=10.0).run(second) == "waiting_gate"  # $8 + a $2 = $10
    second = RunRecord.load(second.dir)
    gate = json.loads((second.dir / "gates" / f"{second.run['gate']}.json").read_text())
    assert gate["cap"] == "day" and gate["daySpentUsd"] == 10.0
    assert "daily cap of $10.00" in doing(second, second.flow(), "b")
    answer_gate(second, gate["id"], {"decision": "retry"})
    assert _engine(root, day_cap=10.0).run(RunRecord.load(second.dir)) == "succeeded"  # $6 more stays under a fresh $10


def test_no_cap_no_pause(tmp_path):
    root = tmp_path / "runs"
    rec = RunRecord.create(root, ticket="t", run_id="r1", flow=_flow(), fs=Fs(fsync=False))
    assert _engine(root, cost=100.0).run(rec) == "succeeded"


def test_costs_count_the_server_answers_and_only_the_given_day(tmp_path):
    root = tmp_path / "runs"
    rec = RunRecord.create(root, ticket="t", run_id="r1", flow=_flow(), fs=Fs(fsync=False))
    (rec.dir / "artifacts").mkdir(exist_ok=True)
    (rec.dir / "artifacts" / "advice-costs.jsonl").write_text(
        json.dumps({"at": "2026-12-15T10:00:00Z", "kind": "explain", "costUsd": 0.25}) + "\n"
        + json.dumps({"at": "2026-12-14T10:00:00Z", "kind": "explain", "costUsd": 1.0}) + "\n")
    assert costcap.run_cost(rec) == 1.25
    assert costcap.day_cost(root, "2026-12-15") == 0.25


def test_the_caps_are_settings_with_defaults(tmp_path):
    path = tmp_path / "settings.json"
    assert settings.load(path)["runCostCapUsd"] == 5.0 and settings.load(path)["dailyCostCapUsd"] == 20.0
    path.write_text(json.dumps({"runCostCapUsd": "7.5", "dailyCostCapUsd": -3}))
    assert settings.load(path)["runCostCapUsd"] == 7.5 and settings.load(path)["dailyCostCapUsd"] == 0.0


def test_the_settings_page_reads_and_changes_the_caps_and_the_worker_uses_them(tmp_path):
    from fastapi.testclient import TestClient

    from factory.server import Worker, create_app

    path = tmp_path / "settings.json"
    root = tmp_path / "r"
    worker = Worker(root, lambda: FakeAgent(cost=2.0), settings_path=path)
    client = TestClient(create_app(root, worker))
    s = client.get("/api/settings").json()
    assert s["runCostCapUsd"] == 5.0 and s["dailyCostCapUsd"] == 20.0
    s = client.post("/api/settings", json={"runCostCapUsd": 3, "dailyCostCapUsd": 0}).json()
    assert s["runCostCapUsd"] == 3.0 and s["dailyCostCapUsd"] == 0.0 and settings.load(path)["runCostCapUsd"] == 3.0
    assert client.post("/api/settings", json={"runCostCapUsd": -1}).status_code == 422
    RunRecord.create(root, ticket="t", run_id="r1", flow=_flow(), fs=Fs(fsync=False))
    worker.tick()
    rec = RunRecord.load(root / "t" / "r1")
    assert rec.run["status"] == "waiting_gate" and "-budget" in rec.run["gate"]
    item = next(i for i in client.get("/api/inbox").json() if i["gateId"] == rec.run["gate"])
    assert item["budget"] is True and item["blocked"] is True and "cap per ticket is $3.00" in item["question"]
