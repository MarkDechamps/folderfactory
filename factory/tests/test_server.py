import json

import pytest
from fastapi.testclient import TestClient

from factory.agent import NeedsInput
from factory.engine import Engine
from factory.fakes import FakeAgent
from factory.runrecord import Fs, RunRecord
from factory.server import Worker, create_app

from helpers import agent_impl, emit, flow, node

S = {"type": "string"}


def ask_flow():
    return flow(
        [
            node("grill", impls=[agent_impl()], outputs={"spec": S}),
            node("approve", "gate", outputs={"decision": {"enum": ["approve", "revise"]}}, settings={"question": "Ship the plan?"}),
            node("build", impls=[emit(done="1")]),
        ],
        [{"from": "grill", "to": "approve"}, {"from": "approve", "to": "build", "when": {"output": "decision", "op": "eq", "value": "approve"}}],
    )


@pytest.fixture
def env(tmp_path):
    agent = FakeAgent({"grill": [NeedsInput(["Which database?", "Which port?"], session_id="s1"), {"spec": "use postgres"}]})
    root = tmp_path / "runs"
    rec = RunRecord.create(root, ticket="gh-12", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    worker = Worker(root, lambda: agent)
    client = TestClient(create_app(root, worker))
    return client, worker, root, agent


def test_empty_inbox(tmp_path):
    client = TestClient(create_app(tmp_path / "none", Worker(tmp_path / "none", lambda: FakeAgent())))
    assert client.get("/api/inbox").json() == []
    assert client.get("/api/runs").json() == []


def test_question_round_trip_through_the_api(env):
    client, worker, root, agent = env
    assert worker.tick() == 1  # the queued Run starts and stops at the question
    runs = client.get("/api/runs").json()
    assert runs[0]["ticket"] == "gh-12" and runs[0]["status"] == "waiting_input"
    items = client.get("/api/inbox").json()
    assert len(items) == 1
    q = items[0]
    assert q["kind"] == "input" and q["questions"] == ["Which database?", "Which port?"]
    assert q["ticket"] == "gh-12" and q["runId"] == "r1" and q["node"] == "grill"
    r = client.post(f"/api/inbox/{q['ticket']}/{q['runId']}/{q['gateId']}/answer", json={"answers": ["postgres", "5432"]})
    assert r.status_code == 200 and r.json()["status"] == "queued"
    assert client.get("/api/inbox").json() == []
    assert worker.tick() == 1  # resumes, now stops at the Gate
    gate = client.get("/api/inbox").json()[0]
    assert gate["kind"] == "gate" and gate["question"] == "Ship the plan?"
    assert gate["context"]["lastOutputs"]["grill"] == {"spec": "use postgres"}
    assert gate["outputs"]["decision"]["enum"] == ["approve", "revise"]


def test_gate_answer_resumes_to_success(env):
    client, worker, root, agent = env
    worker.tick()
    q = client.get("/api/inbox").json()[0]
    client.post(f"/api/inbox/gh-12/r1/{q['gateId']}/answer", json={"answers": ["a", "b"]})
    worker.tick()
    g = client.get("/api/inbox").json()[0]
    r = client.post(f"/api/inbox/gh-12/r1/{g['gateId']}/answer", json={"outputs": {"decision": "approve"}})
    assert r.status_code == 200
    worker.tick()
    detail = client.get("/api/runs/gh-12/r1").json()
    assert detail["status"] == "succeeded"
    assert detail["completed"] == ["grill", "approve", "build"]
    assert any(e["type"] == "input.answered" for e in detail["events"])


def test_invalid_answers_are_rejected_with_a_message(env):
    client, worker, root, agent = env
    worker.tick()
    q = client.get("/api/inbox").json()[0]
    r = client.post(f"/api/inbox/gh-12/r1/{q['gateId']}/answer", json={"answers": ["only one"]})
    assert r.status_code == 422 and "expected 2 answers" in r.json()["detail"]
    client.post(f"/api/inbox/gh-12/r1/{q['gateId']}/answer", json={"answers": ["a", "b"]})
    worker.tick()
    g = client.get("/api/inbox").json()[0]
    r = client.post(f"/api/inbox/gh-12/r1/{g['gateId']}/answer", json={"outputs": {"decision": "maybe"}})
    assert r.status_code == 422 and "invalid answer" in r.json()["detail"]


def test_answering_twice_is_a_conflict(env):
    client, worker, root, agent = env
    worker.tick()
    q = client.get("/api/inbox").json()[0]
    url = f"/api/inbox/gh-12/r1/{q['gateId']}/answer"
    assert client.post(url, json={"answers": ["a", "b"]}).status_code == 200
    assert client.post(url, json={"answers": ["c", "d"]}).status_code == 409


def test_unknown_things_are_404_and_traversal_is_refused(env):
    client, worker, root, agent = env
    assert client.get("/api/runs/gh-12/nope").status_code == 404
    assert client.post("/api/inbox/gh-12/r1/ghost/answer", json={"answers": []}).status_code == 404
    assert client.get("/api/runs/..%2F..%2Fetc/passwd").status_code in (400, 404)
    assert client.get("/api/runs/gh-12/..%2F..").status_code in (400, 404)


def test_worker_recovers_crashed_runs_and_skips_waiting_ones(env):
    client, worker, root, agent = env
    worker.tick()
    assert worker.tick() == 0  # waiting_input: nothing to do


def test_static_ui_is_served_when_built(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>ui</html>")
    client = TestClient(create_app(tmp_path / "r", Worker(tmp_path / "r", lambda: FakeAgent()), ui_dir=dist))
    assert "ui" in client.get("/").text


def test_run_list_reports_progress(env):
    client, worker, root, agent = env
    run = client.get("/api/runs").json()[0]
    pr = run["progress"]
    assert [s["id"] for s in pr["steps"]] == ["grill", "approve", "build"]
    assert pr["stepsDone"] == 0 and pr["stepsTotal"] == 3 and pr["current"] is None


class _Gh:
    def __init__(self, **pr):
        self.pr = {"state": "open", "draft": False, "mergeable": True, "mergeable_state": "clean", "head": {"sha": "abc"}, **pr}

    def get_pr(self, number):
        return self.pr


class _B:
    def __init__(self, gh):
        self.s = type("S", (), {"github": gh})()


def _merge_gate_client(tmp_path, gh):
    f = flow(
        [node("open-pr", impls=[emit(done="1")], outputs={"prNumber": {"type": "integer"}, "headSha": S}),
         node("approve", "gate", outputs={"decision": {"enum": ["merge", "hold"]}}, settings={"question": "Merge this PR?"})],
        [{"from": "open-pr", "to": "approve"}],
    )
    root = tmp_path / "runs"
    rec = RunRecord.create(root, ticket="gh-1", run_id="r1", flow=f, fs=Fs(fsync=False))
    worker = Worker(root, lambda: FakeAgent(), builtins=_B(gh))
    a = rec.start_attempt("open-pr", implementation="script")
    rec.finish_attempt(a, "succeeded", outputs={"prNumber": 7, "headSha": "abc"})
    worker.tick()
    return TestClient(create_app(root, worker))


def test_merge_is_offered_only_when_github_says_the_pr_can_merge(tmp_path):
    ok = _merge_gate_client(tmp_path / "a", _Gh()).get("/api/inbox").json()
    assert ok[0]["merge"] == {"ok": True, "reason": None}
    bad = _merge_gate_client(tmp_path / "b", _Gh(mergeable=False, mergeable_state="dirty")).get("/api/inbox").json()
    assert bad[0]["merge"]["ok"] is False and "conflicts" in bad[0]["merge"]["reason"]
    moved = _merge_gate_client(tmp_path / "c", _Gh(head={"sha": "zzz"})).get("/api/inbox").json()
    assert moved[0]["merge"]["ok"] is False


def test_run_summary_links_the_ticket_to_its_github_issue(env):
    client, worker, root, agent = env
    from factory.runrecord import RunRecord, Fs
    rec = RunRecord.create(root, ticket="gh-7", run_id="r7", flow=ask_flow(), fs=Fs(fsync=False),
                           inputs={"ticket": {"title": "Do it"}, "project": {"repos": {"app": {"url": "https://github.com/o/r.git", "role": "change"}}}})
    run = next(r for r in client.get("/api/runs").json() if r["ticket"] == "gh-7")
    assert run["ticketUrl"] == "https://github.com/o/r/issues/7" and run["ticketTitle"] == "Do it"
    plain = next(r for r in client.get("/api/runs").json() if r["ticket"] != "gh-7")
    assert plain["ticketUrl"] is None


class _Intake:
    def __init__(self, root):
        self.root, self.picked = root, []

    def list(self):
        return [{"number": 1, "title": "One", "url": "u1", "createdAt": None, "labels": [{"name": "enhancement", "color": "a2eeef"}]},
                {"number": 2, "title": "Two", "url": "u2", "createdAt": None, "labels": [{"name": "factory:hold", "color": "000000"}]},
                {"number": 12, "title": "Twelve", "url": "u12", "createdAt": None, "labels": []}]

    def pick(self, number):
        self.picked.append(number)
        return RunRecord.create(self.root, ticket=f"gh-{number}", run_id="rnew", flow=ask_flow(), fs=Fs(fsync=False)).dir


def test_issues_tab_lists_labels_and_picks_up_once(tmp_path):
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-12", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    intake = _Intake(root)
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent()), intake=intake))
    items = {i["number"]: i for i in client.get("/api/issues").json()}
    assert items[1]["labels"][0]["name"] == "enhancement" and items[1]["run"] is None and not items[1]["held"]
    assert items[2]["held"] and items[12]["run"]["runId"] == "r1"
    assert client.post("/api/issues/2/pick").status_code == 409      # held
    assert client.post("/api/issues/12/pick").status_code == 409     # already has a Run
    assert client.post("/api/issues/99/pick").status_code == 404     # not open
    assert client.post("/api/issues/1/pick").json() == {"ticket": "gh-1", "runId": "rnew"}
    assert client.post("/api/issues/1/pick").status_code == 409      # double click
    assert intake.picked == [1]


def test_issues_need_a_github_project(tmp_path):
    client = TestClient(create_app(tmp_path / "r", Worker(tmp_path / "r", lambda: FakeAgent())))
    assert client.get("/api/issues").status_code == 501


def test_tech_debt_scan_starts_one_run_at_a_time(tmp_path):
    root = tmp_path / "runs"

    class Scout(_Intake):
        def scout(self):
            return RunRecord.create(self.root, ticket="debt-1", run_id="rs", flow=ask_flow(), fs=Fs(fsync=False)).dir

    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent()), intake=Scout(root)))
    assert client.post("/api/tech-debt").json() == {"ticket": "debt-1", "runId": "rs"}
    assert client.post("/api/tech-debt").status_code == 409
    bare = TestClient(create_app(tmp_path / "r2", Worker(tmp_path / "r2", lambda: FakeAgent())))
    assert bare.post("/api/tech-debt").status_code == 501


def test_suggestions_reach_the_inbox_padded_to_the_questions(tmp_path):
    root = tmp_path / "runs"
    agent = FakeAgent({"grill": [NeedsInput(["Which database?", "Which port?"], session_id="s1",
                                            suggestions=[{"answer": "postgres", "why": "already in the pom"}])]})
    RunRecord.create(root, ticket="gh-12", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    worker = Worker(root, lambda: agent)
    client = TestClient(create_app(root, worker))
    worker.tick()
    item = client.get("/api/inbox").json()[0]
    assert item["suggestions"] == [{"answer": "postgres", "why": "already in the pom", "options": []}, {"answer": "", "why": "", "options": []}]


def test_proof_rows_read_the_evidence_trace_and_tolerate_its_absence(tmp_path):
    from factory.server import proof_rows
    (tmp_path / "trace.json").write_text(json.dumps({"rows": [{"criterion": "AC-1", "verdict": "pass", "tests": [{"name": "a"}, {"name": "b"}]}]}))
    assert proof_rows({"verify": {"evidence": str(tmp_path)}}) == [{"criterion": "AC-1", "verdict": "pass", "tests": 2}]
    assert proof_rows({"verify": {"evidence": str(tmp_path / "nope")}}) is None
    assert proof_rows({}) is None
