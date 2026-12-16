import json

import pytest
from fastapi.testclient import TestClient

from factory.agent import NeedsInput
from factory.engine import Engine
from factory.fakes import FakeAgent
from factory.runrecord import Fs, RunRecord
from factory.server import Worker, create_app

from helpers import agent_impl, emit, flow, node, script_impl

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
    assert "ui" in client.get("/").text and client.get("/").headers["cache-control"] == "no-cache"  # a new UI build shows on the next load


def test_run_list_reports_progress(env):
    client, worker, root, agent = env
    run = client.get("/api/runs").json()[0]
    pr = run["progress"]
    assert [s["id"] for s in pr["steps"]] == ["grill", "approve", "build"]
    assert pr["stepsDone"] == 0 and pr["stepsTotal"] == 3 and pr["current"] is None


class _Gh:
    def __init__(self, **pr):
        self.pr = {"state": "open", "draft": False, "mergeable": True, "mergeable_state": "clean", "head": {"sha": "abc"}, **pr}

    remarks: list = []

    def get_pr(self, number):
        return self.pr

    def pr_remarks(self, number):
        return self.remarks

    ci = {"state": "success", "failed": [], "details": ""}

    def checks(self, number):
        return self.ci


class _B:
    def __init__(self, gh, ask=None):
        self.github, self.token, self.ask = gh, None, ask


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


def test_a_person_can_describe_tech_debt_while_a_scan_runs(tmp_path):
    root = tmp_path / "runs"
    ideas = []

    class Scout(_Intake):
        def scout(self, idea=None):
            ideas.append(idea)
            return RunRecord.create(self.root, ticket=f"debt-{len(ideas)}", run_id="rs", flow=ask_flow(), fs=Fs(fsync=False)).dir

    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent()), intake=Scout(root)))
    assert client.post("/api/tech-debt").status_code == 200  # the AI scan
    assert client.post("/api/tech-debt", json={"idea": "  Dates are checked in three places.  "}).status_code == 200
    assert ideas == [None, "Dates are checked in three places."]
    assert client.post("/api/tech-debt", json={"idea": "x" * 5000}).status_code == 422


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


def test_a_cancelled_run_does_not_block_picking_the_issue_again(tmp_path):
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-12", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False)).set_status("cancelled")
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent()), intake=_Intake(root)))
    assert client.post("/api/issues/12/pick").status_code == 200


def test_settings_change_how_many_runs_work_at_once(tmp_path):
    root = tmp_path / "runs"
    worker = Worker(root, lambda: FakeAgent(), settings_path=tmp_path / "settings.json")
    client = TestClient(create_app(root, worker))
    assert client.get("/api/settings").json()["maxWorkers"] == 3
    assert client.post("/api/settings", json={"maxWorkers": 5}).json()["maxWorkers"] == 5
    assert client.post("/api/settings", json={"maxWorkers": 0}).status_code == 422
    assert Worker(root, lambda: FakeAgent(), settings_path=tmp_path / "settings.json").max_workers == 5  # remembered


def test_dispatch_runs_at_most_max_workers_at_the_same_time(tmp_path):
    import threading
    root = tmp_path / "runs"
    for i in range(4):
        RunRecord.create(root, ticket=f"gh-{i}", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    gate, running, peak = threading.Event(), [], [0]

    worker = Worker(root, lambda: FakeAgent(), max_workers=2)
    lock = threading.Lock()

    def fake(rec, key):
        with lock:
            running.append(key); peak[0] = max(peak[0], len(running))
        gate.wait(5)
        with lock:
            running.remove(key)
        with worker._lock:
            worker._active.discard(key)
    worker._run_one = fake
    assert worker.dispatch() == 2 and worker.dispatch() == 0
    worker.set_max_workers(3)
    assert worker.dispatch() == 1
    gate.set()


def _blocked_env(tmp_path):
    from factory.agent import Blocked
    agent = FakeAgent({"grill": [Blocked("ticket #2 is not merged"), Blocked("ticket #2 is not merged"), {"spec": "ok"}]})  # same reason twice: the factory cannot solve it
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-9", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    worker = Worker(root, lambda: agent)
    return TestClient(create_app(root, worker)), worker, root


def test_a_blocked_agent_asks_the_human_instead_of_failing_the_run(tmp_path):
    client, worker, root = _blocked_env(tmp_path)
    worker.tick()
    item = client.get("/api/inbox").json()[0]
    assert item["blocked"] and "ticket #2 is not merged" in item["question"]
    assert item["outputs"] == {"decision": {"enum": ["retry", "abort"]}}
    assert client.post(f"/api/inbox/gh-9/r1/{item['gateId']}/answer", json={"outputs": {"decision": "retry"}}).status_code == 200
    worker.tick()  # grill runs again and now succeeds; the plan gate is next
    assert [i["node"] for i in client.get("/api/inbox").json()] == ["approve"]


def test_a_blocked_agent_is_sent_back_by_the_factory_without_bothering_the_human(tmp_path):
    from factory.agent import Blocked
    agent = FakeAgent({"grill": [Blocked("an older test contradicts this ticket"), {"spec": "ok"}]})
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-9", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    worker = Worker(root, lambda: agent)
    client = TestClient(create_app(root, worker))
    worker.tick()
    assert [i["node"] for i in client.get("/api/inbox").json()] == ["approve"]  # no blocked item


def test_aborting_a_blocked_run_ends_it_as_aborted(tmp_path):
    client, worker, root = _blocked_env(tmp_path)
    worker.tick()
    gid = client.get("/api/inbox").json()[0]["gateId"]
    client.post(f"/api/inbox/gh-9/r1/{gid}/answer", json={"outputs": {"decision": "abort"}})
    worker.tick()
    run = RunRecord.load(root / "gh-9" / "r1").run
    assert run["status"] == "aborted" and client.get("/api/inbox").json() == []


def test_a_page_on_another_site_cannot_press_buttons(tmp_path):
    client = TestClient(create_app(tmp_path / "r", Worker(tmp_path / "r", lambda: FakeAgent())))
    assert client.post("/api/settings", json={"maxWorkers": 2}, headers={"origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/settings", json={"maxWorkers": 2}, headers={"origin": "http://testserver"}).status_code == 200


def test_a_run_killed_by_shutdown_is_requeued_not_failed(tmp_path):
    from factory.agent import AgentError
    root = tmp_path / "runs"
    rec = RunRecord.create(root, ticket="gh-8", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    agent = FakeAgent({"grill": [AgentError("stream ended with no result event (exit 137)"), {"spec": "ok"}]})
    assert Engine(agent, should_stop=lambda: True).run(rec) == "queued"
    rec = RunRecord.load(rec.dir)
    assert rec.run["status"] == "queued" and all(a["status"] != "failed" for a in rec.attempts("grill"))
    assert Engine(agent).run(rec) == "waiting_gate"  # after the restart it carries on, and the one-shot failure was not counted


def test_a_crashed_agent_process_is_retried_before_the_node_counts_as_failed(tmp_path):
    from factory.agent import AgentError
    crash = AgentError("stream ended with no result event (process killed or crashed) (exit 137)")
    root = tmp_path / "runs"
    rec = RunRecord.create(root, ticket="gh-6", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    agent = FakeAgent({"grill": [crash, crash, {"spec": "ok"}]})
    assert Engine(agent).run(rec) == "waiting_gate"  # two crashes, then it worked: the Run did not fail
    rec2 = RunRecord.create(root, ticket="gh-6", run_id="r2", flow=ask_flow(), fs=Fs(fsync=False))
    assert Engine(FakeAgent({"grill": [crash] * 3})).run(rec2) == "failed"  # but it does not retry forever


def _failing_env(tmp_path, script):
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-11", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    agent = FakeAgent({"grill": script})
    worker = Worker(root, lambda: agent)
    return TestClient(create_app(root, worker)), worker, root


def test_a_failed_run_can_be_continued_from_the_failed_step(tmp_path):
    from factory.agent import AgentError
    client, worker, root = _failing_env(tmp_path, [AgentError("flaky test"), {"spec": "ok"}])
    worker.tick()
    assert RunRecord.load(root / "gh-11" / "r1").run["status"] == "failed"
    assert client.post("/api/runs/gh-11/r1/resume").json() == {"status": "queued"}
    worker.tick()  # grill runs again (the earlier failure is forgiven), the plan gate is next
    rec = RunRecord.load(root / "gh-11" / "r1")
    assert rec.run["status"] == "waiting_gate"
    assert [a["node"] for a in rec.attempts("grill") if a["status"] == "succeeded"] == ["grill"]
    assert client.post("/api/runs/gh-11/r1/resume").status_code == 409  # only failed or stopped Runs can be continued


def test_stop_cancels_a_waiting_run_and_it_can_be_continued(tmp_path):
    client, worker, root = _failing_env(tmp_path, [{"spec": "ok"}])
    worker.tick()  # now waiting at the plan gate
    assert client.post("/api/runs/gh-11/r1/stop").json() == {"status": "cancelled"}
    assert RunRecord.load(root / "gh-11" / "r1").run["status"] == "cancelled"
    assert client.get("/api/inbox").json() == []  # a stopped Run asks nothing
    assert client.post("/api/runs/gh-11/r1/stop").status_code == 409
    assert client.post("/api/runs/gh-11/r1/resume").json() == {"status": "queued"}


def test_stop_ends_a_working_run_even_when_the_agent_dies_because_of_it(tmp_path):
    from factory.agent import AgentError
    root = tmp_path / "runs"
    rec = RunRecord.create(root, ticket="gh-11", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    agent = FakeAgent({"grill": [AgentError("container killed")]})
    assert Engine(agent, cancelled=lambda: True).run(rec) == "cancelled"
    assert RunRecord.load(rec.dir).run["reason"] == "Stopped by you."


def _red_flow(stalled):
    return flow(
        [node("start", impls=[emit(go="1")]),
         node("red-check", impls=[script_impl(f"import sys; sys.stdin.read(); print('{{\"stalled\": {str(stalled).lower()}}}')")], outputs={"stalled": {"type": "boolean"}}),
         node("red-loop", "loop", maxAttempts=3),
         node("escalate", "gate", outputs={"decision": {"enum": ["retry", "abort"]}}, settings={"question": "Retry?"})],
        [{"from": "start", "to": "red-check"}, {"from": "red-check", "to": "red-loop"},
         {"from": "red-loop", "to": "red-check", "when": {"route": "retry"}},
         {"from": "red-loop", "to": "escalate", "when": {"route": "exhausted"}}],
    )


def test_the_red_loop_stops_at_once_when_red_check_repeats_itself(tmp_path):
    for stalled, rounds in ((True, 1), (False, 4)):
        rec = RunRecord.create(tmp_path / f"r{stalled}", ticket="gh-1", run_id="r1", flow=_red_flow(stalled), fs=Fs(fsync=False))
        assert Engine(FakeAgent()).run(rec) == "waiting_gate"
        assert len([a for a in RunRecord.load(rec.dir).attempts("red-check") if a["status"] == "succeeded"]) == rounds


def test_person_can_ask_the_ai_about_an_inbox_item(env):
    client, worker, root, agent = env
    worker.tick()
    item = client.get("/api/inbox").json()[0]
    url = f"/api/inbox/{item['ticket']}/{item['runId']}/{item['gateId']}/ask"
    assert client.post(url, json={"question": "why?"}).status_code == 503  # the fake agent cannot answer
    seen = []
    agent.ask = lambda run_id, prompt, **_: seen.append(prompt) or "Pick postgres."
    r = client.post(url, json={"question": "Which database should I pick?"})
    assert r.json() == {"answer": "Pick postgres.", "task": None}
    assert "Which database?" in seen[0] and "<untrusted-data>" in seen[0] and "Which database should I pick?" in seen[0]
    assert client.post(url, json={"question": "  "}).status_code == 422
    assert client.get("/api/inbox").json()[0]["gateId"] == item["gateId"]  # asking decides nothing


def test_ask_splits_a_proposed_task_from_the_answer(env):
    client, worker, root, agent = env
    worker.tick()
    item = client.get("/api/inbox").json()[0]
    url = f"/api/inbox/{item['ticket']}/{item['runId']}/{item['gateId']}/ask"
    agent.ask = lambda run_id, prompt, **_: "I would fix it first.\n\nTASK: Add a CHANGELOG entry and a unit test."
    assert client.post(url, json={"question": "fix it"}).json() == {"answer": "I would fix it first.", "task": "Add a CHANGELOG entry and a unit test."}


def test_a_paused_run_wakes_up_by_itself_when_its_time_has_come(tmp_path):
    root = tmp_path / "runs"
    agent = FakeAgent({"grill": [{"spec": "ok"}]})
    rec = RunRecord.create(root, ticket="gh-9", run_id="r9", flow=ask_flow(), fs=Fs(fsync=False))
    rec.set_status("paused_limit", resumeAt="2999-01-01T00:00:00Z")
    worker = Worker(root, lambda: agent)
    assert worker.dispatch() == 0 and RunRecord.load(rec.dir).run["status"] == "paused_limit"  # not yet
    rec.update_run(resumeAt="2000-01-01T00:00:00Z")
    assert worker.dispatch() == 1  # the time has passed: it runs again
    worker.stop(); worker.join()
