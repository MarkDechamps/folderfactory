import json
import time
from pathlib import Path

import pytest

from factory.engine import Engine, LeaseHeld, Lease, answer_gate, recover
from factory.fakes import FakeAgent, Fail
from factory.runrecord import Fs, RunRecord

from helpers import PY, agent_impl, emit, flow, node, script_impl, ECHO_INPUTS

S = {"type": "string"}


def make(tmp_path, f, inputs=None, **kw):
    return RunRecord.create(tmp_path, ticket="t1", run_id="r1", flow=f, inputs=inputs, fs=Fs(fsync=False), **kw)


def order(rec):
    """(node, activation) of succeeded attempts in finish order."""
    atts = []
    for nd in (rec.dir / "nodes").iterdir():
        atts += [a for a in rec.attempts(nd.name) if a["status"] == "succeeded"]
    atts.sort(key=lambda a: (a["finishedAt"], a["node"]))
    return [(a["node"], a["activation"]) for a in atts]


def test_linear_script_flow_passes_values_along_edges(tmp_path):
    f = flow(
        [
            node("a", impls=[emit(x="hello")], outputs={"x": S}),
            node("b", impls=[ECHO_INPUTS], inputs={"y": S}, outputs={"seen": {"type": "object"}}),
        ],
        [{"from": "a", "to": "b", "bind": [{"output": "x", "input": "y"}]}],
    )
    rec = make(tmp_path, f)
    assert Engine(FakeAgent()).run(rec) == "succeeded"
    again = RunRecord.load(rec.dir)
    assert again.run["status"] == "succeeded"
    assert again.read_outputs("b", 1)["seen"] == {"y": "hello"}
    assert order(again) == [("a", 1), ("b", 1)]


def test_run_inputs_feed_entry_node(tmp_path):
    f = flow([node("a", impls=[ECHO_INPUTS], inputs={"ticket": {"type": "object"}}, outputs={"seen": {"type": "object"}})], [])
    rec = make(tmp_path, f, inputs={"ticket": {"id": 7}})
    assert Engine(FakeAgent()).run(rec) == "succeeded"
    assert rec.read_outputs("a", 1)["seen"] == {"ticket": {"id": 7}}


def test_unbound_input_is_filled_by_port_name_from_upstream(tmp_path):
    f = flow(
        [
            node("a", impls=[emit(plan="P")], outputs={"plan": S}),
            node("m", impls=[emit(k="1")], outputs={"k": S}),
            node("b", impls=[ECHO_INPUTS], inputs={"plan": S}, outputs={"seen": {"type": "object"}}),
        ],
        [{"from": "a", "to": "m"}, {"from": "m", "to": "b"}],
    )
    rec = make(tmp_path, f)
    Engine(FakeAgent()).run(rec)
    assert rec.read_outputs("b", 1)["seen"] == {"plan": "P"}


def test_invalid_flow_fails_run_before_executing(tmp_path):
    f = flow([node("a", impls=[emit(x="1")])], [{"from": "a", "to": "ghost"}])
    rec = make(tmp_path, f)
    assert Engine(FakeAgent()).run(rec) == "failed"
    assert "ghost" in rec.run["reason"] and rec.attempts("a") == []


def test_missing_input_fails_run(tmp_path):
    f = flow([node("a", impls=[ECHO_INPUTS], inputs={"need": S}, outputs={"seen": {"type": "object"}})], [])
    rec = make(tmp_path, f)
    assert Engine(FakeAgent()).run(rec) == "failed"
    assert "need" in rec.run["reason"]


def test_branch_follows_matching_condition(tmp_path):
    f = flow(
        [
            node("a", impls=[emit(verdict="fail")], outputs={"verdict": S}),
            node("ok", impls=[emit(done="1")]),
            node("bad", impls=[emit(done="1")]),
        ],
        [
            {"from": "a", "to": "ok", "when": {"output": "verdict", "op": "eq", "value": "pass"}},
            {"from": "a", "to": "bad", "when": {"output": "verdict", "op": "eq", "value": "fail"}},
        ],
    )
    rec = make(tmp_path, f)
    assert Engine(FakeAgent()).run(rec) == "succeeded"
    assert [n for n, _ in order(rec)] == ["a", "bad"]


def test_no_matching_edge_fails_run(tmp_path):
    f = flow(
        [node("a", impls=[emit(verdict="maybe")], outputs={"verdict": S}), node("b", impls=[emit(x="1")])],
        [{"from": "a", "to": "b", "when": {"output": "verdict", "op": "eq", "value": "pass"}}],
    )
    rec = make(tmp_path, f)
    assert Engine(FakeAgent()).run(rec) == "failed"
    assert "no edge" in rec.run["reason"]


def test_route_output_selects_edge(tmp_path):
    f = flow(
        [node("a", impls=[emit(route="left")]), node("l", impls=[emit(x="1")]), node("r", impls=[emit(x="1")])],
        [{"from": "a", "to": "l", "when": {"route": "left"}}, {"from": "a", "to": "r", "when": {"route": "right"}}],
    )
    rec = make(tmp_path, f)
    Engine(FakeAgent()).run(rec)
    assert [n for n, _ in order(rec)] == ["a", "l"]


def loop_flow(limit=2):
    return flow(
        [
            node("start", impls=[emit(x="1")]),
            node("work", impls=[emit(verdict="fail")], outputs={"verdict": S}),
            node("loop", "loop", maxAttempts=limit),
            node("giveup", impls=[emit(x="1")]),
        ],
        [
            {"from": "start", "to": "work"},
            {"from": "work", "to": "loop", "when": {"output": "verdict", "op": "eq", "value": "fail"}},
            {"from": "loop", "to": "work", "when": {"route": "retry"}},
            {"from": "loop", "to": "giveup", "when": {"route": "exhausted"}},
        ],
    )


def test_loop_terminates_at_its_limit(tmp_path):
    rec = make(tmp_path, loop_flow(2))
    assert Engine(FakeAgent()).run(rec) == "succeeded"
    names = [n for n, _ in order(rec)]
    assert names == ["start", "work", "loop", "work", "loop", "work", "loop", "giveup"]
    assert names.count("work") == 3  # first pass plus two retries
    assert rec.read_outputs("loop", 3)["route"] == "exhausted"


def test_loop_with_agent_that_eventually_passes(tmp_path):
    f = flow(
        [
            node("start", impls=[emit(x="1")]),
            node("work", impls=[agent_impl()], outputs={"verdict": S}),
            node("loop", "loop", maxAttempts=5),
            node("done", impls=[emit(x="1")]),
        ],
        [
            {"from": "start", "to": "work"},
            {"from": "work", "to": "loop", "when": {"output": "verdict", "op": "eq", "value": "fail"}},
            {"from": "loop", "to": "work", "when": {"route": "retry"}},
            {"from": "work", "to": "done", "when": {"output": "verdict", "op": "eq", "value": "pass"}},
        ],
    )
    agent = FakeAgent({"work": [{"verdict": "fail"}, {"verdict": "fail"}, {"verdict": "pass"}]})
    rec = make(tmp_path, f)
    assert Engine(agent).run(rec) == "succeeded"
    assert agent.calls("work") == 3


def test_script_falls_back_to_agent_on_contract_mismatch(tmp_path):
    f = flow(
        [node("a", impls=[emit(wrong="1"), agent_impl()], outputs={"x": S})],
        [],
    )
    agent = FakeAgent({"a": [{"x": "from-agent"}]})
    rec = make(tmp_path, f)
    assert Engine(agent).run(rec) == "succeeded"
    atts = rec.attempts("a")
    assert [(a["implementation"], a["status"]) for a in atts] == [("script", "failed"), ("agent", "succeeded")]
    assert "contract" in atts[0]["error"]
    assert rec.read_outputs("a", 2) == {"x": "from-agent"}


def test_wrong_output_type_is_a_contract_mismatch(tmp_path):
    f = flow([node("a", impls=[emit(x=5), agent_impl()], outputs={"x": S})], [])
    agent = FakeAgent({"a": [{"x": "ok"}]})
    rec = make(tmp_path, f)
    assert Engine(agent).run(rec) == "succeeded"
    assert rec.attempts("a")[0]["status"] == "failed"


def test_script_failure_and_timeout_fall_back(tmp_path):
    crash = script_impl("import sys; sys.exit(3)")
    slow = script_impl("import time; time.sleep(5)", timeoutSeconds=1)
    f = flow([node("a", impls=[crash, slow, agent_impl()], outputs={"x": S})], [])
    agent = FakeAgent({"a": [{"x": "ok"}]})
    rec = make(tmp_path, f)
    t = time.time()
    assert Engine(agent).run(rec) == "succeeded"
    assert time.time() - t < 4
    errs = [a["error"] for a in rec.attempts("a")[:2]]
    assert "exit code 3" in errs[0] and "timed out" in errs[1]


def test_agent_exception_counts_as_failed_attempt(tmp_path):
    f = flow([node("a", impls=[agent_impl(), agent_impl()], outputs={"x": S})], [])
    agent = FakeAgent({"a": [Fail("model overloaded"), {"x": "ok"}]})
    rec = make(tmp_path, f)
    assert Engine(agent).run(rec) == "succeeded"
    assert rec.attempts("a")[0]["error"] == "model overloaded"


def test_all_implementations_failing_fails_the_run(tmp_path):
    f = flow([node("a", impls=[emit(wrong="1")], outputs={"x": S}), node("b", impls=[emit(x="1")])], [{"from": "a", "to": "b"}])
    rec = make(tmp_path, f)
    assert Engine(FakeAgent()).run(rec) == "failed"
    assert RunRecord.load(rec.dir).run["status"] == "failed"
    assert "a" in rec.run["reason"]
    assert [n for n, _ in order(rec)] == []


def test_a_failed_run_says_what_went_wrong_not_only_which_step(tmp_path):
    f = flow([node("a", impls=[agent_impl()], outputs={"x": S}, title="Build it")], [])
    rec = make(tmp_path, f)
    assert Engine(FakeAgent({"a": [Fail("the compiler crashed")]})).run(rec) == "failed"
    assert rec.run["reason"] == "the step 'Build it' failed: the compiler crashed"


def test_a_run_that_failed_because_github_was_down_says_so_and_that_retry_carries_on(tmp_path):
    f = flow([node("watch", impls=[agent_impl()], outputs={"x": S})], [])
    rec = make(tmp_path, f)
    down = "GitHub 503 on GET issues/153/comments?per_page=100&page=1: No server is currently available to service your request."
    assert Engine(FakeAgent({"watch": [Fail(down)]})).run(rec) == "failed"
    reason = rec.run["reason"]
    assert reason.startswith("GitHub could not be reached during the step 'watch' (error 503: No server is currently available")
    assert "Retry carries on from this step" in reason and "issues/153" not in reason


def gate_flow():
    return flow(
        [
            node("a", impls=[emit(x="1")]),
            node("g", "gate", outputs={"decision": {"enum": ["approve", "revise"]}}, settings={"question": "ok?"}),
            node("b", impls=[emit(y="1")]),
        ],
        [{"from": "a", "to": "g"}, {"from": "g", "to": "b", "when": {"output": "decision", "op": "eq", "value": "approve"}}],
    )


def test_gate_persists_and_exits_then_resumes_on_answer(tmp_path):
    rec = make(tmp_path, gate_flow())
    eng = Engine(FakeAgent())
    assert eng.run(rec) == "waiting_gate"
    gate = json.loads((rec.dir / "gates" / "g-1.json").read_text())
    assert gate["status"] == "open" and gate["question"] == "ok?"
    assert not (rec.dir / "run.lock").exists()  # no process, no lease while waiting
    # running again without an answer just waits again
    assert Engine(FakeAgent()).run(RunRecord.load(rec.dir)) == "waiting_gate"
    again = RunRecord.load(rec.dir)
    with pytest.raises(ValueError):
        answer_gate(again, "g-1", {"decision": "maybe"})
    answer_gate(again, "g-1", {"decision": "approve"})
    assert RunRecord.load(rec.dir).run["status"] == "queued"
    assert Engine(FakeAgent()).run(RunRecord.load(rec.dir)) == "succeeded"
    assert [n for n, _ in order(RunRecord.load(rec.dir))] == ["a", "g", "b"]


def test_usage_hook_pauses_then_resumes(tmp_path):
    f = flow([node("a", impls=[agent_impl()], outputs={"x": S})], [])
    rec = make(tmp_path, f)
    agent = FakeAgent({"a": [{"x": "ok"}]})
    eng = Engine(agent, can_start=lambda n, i: "2099-01-01T00:00:00Z")
    assert eng.run(rec) == "paused_limit"
    assert rec.run["resumeAt"] == "2099-01-01T00:00:00Z"
    assert agent.calls("a") == 0 and rec.attempts("a") == []
    assert Engine(agent, can_start=lambda n, i: None).run(RunRecord.load(rec.dir)) == "succeeded"


def test_usage_hook_not_consulted_for_scripts(tmp_path):
    f = flow([node("a", impls=[emit(x="1")])], [])
    rec = make(tmp_path, f)
    assert Engine(FakeAgent(), can_start=lambda n, i: "2099-01-01T00:00:00Z").run(rec) == "succeeded"


def test_cost_and_session_recorded(tmp_path):
    f = flow([node("a", impls=[agent_impl(model="m1")], outputs={"x": S})], [])
    rec = make(tmp_path, f)
    Engine(FakeAgent({"a": [{"x": "1"}]}, cost=0.25)).run(rec)
    att = rec.attempts("a")[0]
    assert att["costUsd"] == 0.25 and att["model"] == "m1" and att["sessionId"]


# -- lease and recovery ----------------------------------------------------


def test_lease_blocks_second_engine_until_stale(tmp_path):
    now = [1000.0]
    p = tmp_path / "run.lock"
    a = Lease(p, ttl=60, clock=lambda: now[0])
    a.acquire()
    with pytest.raises(LeaseHeld):
        Lease(p, ttl=60, clock=lambda: now[0]).acquire()
    now[0] += 61
    b = Lease(p, ttl=60, clock=lambda: now[0])
    b.acquire()  # stale: taken over
    a.release()  # not ours any more: must not remove b's lock
    assert p.exists()
    b.release()
    assert not p.exists()


def test_lease_of_dead_process_is_stale_immediately(tmp_path):
    p = tmp_path / "run.lock"
    p.write_text(json.dumps({"pid": 2**22 + 12345, "heartbeat": time.time()}))
    Lease(p, ttl=60).acquire()


def test_engine_refuses_run_held_by_another_engine(tmp_path):
    rec = make(tmp_path, flow([node("a", impls=[emit(x="1")])], []))
    held = Lease(rec.dir / "run.lock")
    held.acquire()
    with pytest.raises(LeaseHeld):
        Engine(FakeAgent()).run(rec)
    held.release()


def test_recover_requeues_crashed_runs_only(tmp_path):
    f = flow([node("a", impls=[emit(x="1")])], [])
    crashed = RunRecord.create(tmp_path, ticket="t", run_id="crashed", flow=f, fs=Fs(fsync=False))
    crashed.set_status("running")
    att = crashed.start_attempt("a", implementation="script", activation=1, implIndex=0)
    (crashed.dir / "run.lock").write_text(json.dumps({"pid": 2**22 + 1, "heartbeat": 0}))
    waiting = RunRecord.create(tmp_path, ticket="t", run_id="waiting", flow=f, fs=Fs(fsync=False))
    waiting.set_status("waiting_gate")
    live = RunRecord.create(tmp_path, ticket="t", run_id="live", flow=f, fs=Fs(fsync=False))
    live.set_status("running")
    lease = Lease(live.dir / "run.lock")
    lease.acquire()
    got = recover(tmp_path)
    assert got == ["t/crashed"]
    assert RunRecord.load(crashed.dir).run["status"] == "queued"
    assert RunRecord.load(crashed.dir).attempts("a")[0]["status"] == "interrupted"
    assert RunRecord.load(waiting.dir).run["status"] == "waiting_gate"
    assert RunRecord.load(live.dir).run["status"] == "running"
    lease.release()


# -- needs_input and usage limits (M3) ------------------------------------------

from factory.agent import NeedsInput, UsageLimited
from factory.engine import answer_input


def ask_flow():
    return flow(
        [node("a", impls=[agent_impl()], outputs={"x": S}), node("b", impls=[emit(y="1")])],
        [{"from": "a", "to": "b"}],
    )


def test_needs_input_waits_then_resumes_after_answer(tmp_path):
    agent = FakeAgent({"a": [NeedsInput(["Which db?", "Which port?"], session_id="sess-1"), {"x": "done"}]})
    rec = make(tmp_path, ask_flow())
    assert Engine(agent).run(rec) == "waiting_input"
    rec = RunRecord.load(rec.dir)
    assert rec.run["status"] == "waiting_input"
    gate = json.loads((rec.dir / "gates" / "a-1-in1.json").read_text())
    assert gate["kind"] == "input" and gate["questions"] == ["Which db?", "Which port?"] and gate["status"] == "open"
    att = rec.attempts("a")[0]
    assert att["status"] == "interrupted" and att["sessionId"] == "sess-1" and att["inputGate"] == "a-1-in1"
    # still waiting: running again must not call the agent
    assert Engine(agent).run(rec) == "waiting_input" and agent.calls("a") == 1
    with pytest.raises(ValueError):
        answer_input(rec, "a-1-in1", ["only one"])
    answer_input(rec, "a-1-in1", ["postgres", "5432"])
    assert RunRecord.load(rec.dir).run["status"] == "queued"
    assert Engine(agent).run(RunRecord.load(rec.dir)) == "succeeded"
    assert agent.calls("a") == 2
    # the interrupted attempt did not count as a failure: implementation 0 ran again
    atts = RunRecord.load(rec.dir).attempts("a")
    assert [(x["status"], x["implIndex"]) for x in atts] == [("interrupted", 0), ("succeeded", 0)]


def test_second_round_of_questions_gets_its_own_gate(tmp_path):
    agent = FakeAgent({"a": [NeedsInput(["q1"]), NeedsInput(["q2"]), {"x": "ok"}]})
    rec = make(tmp_path, ask_flow())
    assert Engine(agent).run(rec) == "waiting_input"
    answer_input(RunRecord.load(rec.dir), "a-1-in1", ["a1"])
    assert Engine(agent).run(RunRecord.load(rec.dir)) == "waiting_input"
    assert (rec.dir / "gates" / "a-1-in2.json").exists()
    answer_input(RunRecord.load(rec.dir), "a-1-in2", ["a2"])
    assert Engine(agent).run(RunRecord.load(rec.dir)) == "succeeded"


def test_usage_limited_pauses_without_burning_a_retry(tmp_path):
    agent = FakeAgent({"a": [UsageLimited("2099-01-01T00:00:00Z", session_id="s9"), {"x": "ok"}]})
    rec = make(tmp_path, ask_flow())
    assert Engine(agent).run(rec) == "paused_limit"
    rec = RunRecord.load(rec.dir)
    assert rec.run["resumeAt"] == "2099-01-01T00:00:00Z"
    att = rec.attempts("a")[0]
    assert att["status"] == "interrupted" and att["sessionId"] == "s9" and att["reason"] == "usage_limit"
    assert Engine(agent).run(rec) == "succeeded"
    assert [(x["status"], x["implIndex"]) for x in RunRecord.load(rec.dir).attempts("a")] == [("interrupted", 0), ("succeeded", 0)]


def test_builtin_implementation_runs_through_the_engine(tmp_path):
    class B:
        def run(self, name, rec, attempt, inputs, params):
            return {"echo": f"{name}:{params.get('k')}:{inputs.get('x')}"}

    f = flow([node("a", impls=[emit(x="1")], outputs={"x": S}),
              node("b", impls=[{"type": "builtin", "name": "echo-it", "params": {"k": "v"}}], inputs={"x": S}, outputs={"echo": S})],
             [{"from": "a", "to": "b"}])
    rec = make(tmp_path, f)
    assert Engine(FakeAgent(), builtins=B()).run(rec) == "succeeded"
    assert rec.read_outputs("b", 1) == {"echo": "echo-it:v:1"}


def test_builtin_without_a_registry_fails_cleanly(tmp_path):
    f = flow([node("a", impls=[{"type": "builtin", "name": "x"}])], [])
    rec = make(tmp_path, f)
    assert Engine(FakeAgent()).run(rec) == "failed"


def test_optional_input_may_be_absent(tmp_path):
    f = flow([node("a", impls=[ECHO_INPUTS], inputs={"hint": {"type": "string", "x-optional": True}}, outputs={"seen": {"type": "object"}})], [])
    rec = make(tmp_path, f)
    assert Engine(FakeAgent()).run(rec) == "succeeded"
    assert rec.read_outputs("a", 1)["seen"] == {}


def test_optional_output_ports_may_be_left_out_but_are_still_checked():
    from factory.engine import check_outputs
    node = {"outputs": {"decision": {"enum": ["a", "b"]}, "note": {"type": "string", "x-optional": True}}}
    assert check_outputs(node, {"decision": "a"}) is None
    assert check_outputs(node, {"decision": "a", "note": "why"}) is None
    assert "note" in check_outputs(node, {"decision": "a", "note": 3})
    assert "decision" in check_outputs(node, {"note": "x"})


def test_input_remarks_are_stored_and_reach_the_agent_prompt(tmp_path):
    from factory.container_agent import ContainerAgent
    from factory.runrecord import Fs, RunRecord as RR
    rec = RR.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=flow([node("a", impls=[emit(x="1")])], []), fs=Fs(fsync=False))
    g = rec.dir / "gates"; g.mkdir()
    (g / "a-1-in1.json").write_text(json.dumps({"id": "a-1-in1", "kind": "input", "status": "open", "node": "a", "questions": ["Q1?"]}))
    answer_input(rec, "a-1-in1", ["A1"], "Also keep it fast.")
    saved = json.loads((g / "a-1-in1.json").read_text())
    assert saved["remarks"] == "Also keep it fast."
    prompt = ContainerAgent(image="x")._resume_prompt(rec.dir, {"inputGate": "a-1-in1"})
    assert "Q: Q1?\nA: A1" in prompt and "Also keep it fast." in prompt


def test_a_persons_retry_gives_the_loops_fresh_rounds():
    import json
    from factory.engine import replay
    from factory.runrecord import Fs, RunRecord
    import tempfile
    from pathlib import Path
    from helpers import flow, node
    f = {"schemaVersion": 1, "revision": 1, "name": "t", "description": "t",
         "nodes": [{"id": "a", "kind": "script", "outputs": {}}, {"id": "lp", "kind": "loop", "maxAttempts": 3}, {"id": "esc", "kind": "gate", "outputs": {"decision": {"enum": ["retry"]}}}],
         "edges": [{"from": "a", "to": "lp"}, {"from": "lp", "to": "esc"}]}
    with tempfile.TemporaryDirectory() as tmp:
        rec = RunRecord.create(Path(tmp), ticket="t-1", run_id="r", flow=f, fs=Fs(fsync=False))

        def done(nid, outputs):
            att = rec.start_attempt(nid, implementation="builtin", activation=1)
            rec.finish_attempt(att, "succeeded", outputs=outputs)
        for _ in range(3):
            done("lp", {"route": "retry"})
        assert replay(f, rec).succeeded["lp"] == 3 and replay(f, rec).loop_base == {}
        done("esc", {"decision": "retry"})
        st = replay(f, rec)
        assert st.loop_base == {"lp": 3}  # from here the loop counts from zero again


# ---- common sense when work comes back: no pointless rounds, notes reach the worker, the gate says why --------------------------------------

DISPUTE = {"type": "string", "x-optional": True}


def _work_check_loop(check="check"):
    """work -> check (a failing script, or a person's gate) -> loop -> work again, or stop when the loop gives up."""
    checker = node(check, "gate", outputs={"decision": {"enum": ["go"]}}) if check == "ask" else node(check, impls=[emit(verdict="fail")], outputs={"verdict": S})
    return flow(
        [node("start", impls=[emit()]), node("work", "agent", impls=[agent_impl()], outputs={"dispute": DISPUTE}), checker,
         node("loop", "loop", maxAttempts=3), node("stop", "gate", outputs={"decision": {"enum": ["abort"]}})],
        [{"from": "start", "to": "work"}, {"from": "work", "to": check}, {"from": check, "to": "loop"},
         {"from": "loop", "to": "work", "when": {"route": "retry"}}, {"from": "loop", "to": "stop", "when": {"route": "exhausted"}}],
    )


def test_a_worker_that_disputes_a_rule_ends_its_loop_at_once(tmp_path):
    rec = make(tmp_path, _work_check_loop())
    assert Engine(FakeAgent({"work": [{"dispute": "AC-1 already works today"}]})).run(rec) == "waiting_gate"
    assert [a["status"] for a in rec.attempts("check")] == ["succeeded"]  # no second round of the same work
    assert rec.read_outputs("loop", 1)["route"] == "exhausted"


def test_a_persons_answer_is_never_cut_short_by_an_old_dispute(tmp_path):
    rec = make(tmp_path, _work_check_loop(check="ask"))
    assert Engine(FakeAgent({"work": [{"dispute": "AC-1 already works today"}]})).run(rec) == "waiting_gate"
    answer_gate(rec, "ask-1", {"decision": "go"})
    Engine(FakeAgent()).run(RunRecord.load(rec.dir))
    assert RunRecord.load(rec.dir).read_outputs("loop", 1)["route"] == "retry"


def test_the_note_of_any_decision_reaches_the_next_worker_once(tmp_path):
    seen = []
    f = flow([node("ask", "gate", outputs={"decision": {"enum": ["retry"]}, "note": DISPUTE}),
              node("work", "agent", impls=[agent_impl()], inputs={"personNote": DISPUTE}),
              node("again", "agent", impls=[agent_impl()], inputs={"personNote": DISPUTE})],
             [{"from": "ask", "to": "work"}, {"from": "work", "to": "again"}])
    rec = make(tmp_path, f)
    agent = FakeAgent({"work": [lambda i: seen.append(i) or {}], "again": [lambda i: seen.append(i) or {}]})
    from factory.runcontext import PROVIDERS
    assert Engine(agent, computed=PROVIDERS).run(rec) == "waiting_gate"
    answer_gate(rec, "ask-1", {"decision": "retry", "note": "Keep the old test."})
    assert Engine(agent, computed=PROVIDERS).run(RunRecord.load(rec.dir)) == "succeeded"
    assert seen[0]["personNote"] == "A person answered 'retry' at 'ask' and wrote this for you: Keep the old test."
    assert "personNote" not in seen[1]  # the first worker read it


def test_a_gate_shows_the_latest_assessment_with_its_question(tmp_path):
    f = flow([node("judge", impls=[emit(judgment="AC-2 is unclear: does it mean minutes or hours? I recommend hours.")], outputs={"judgment": S}),
              node("ask", "gate", outputs={"decision": {"enum": ["retry"]}}, settings={"question": "Retry?", "context": ["judgment"]})],
             [{"from": "judge", "to": "ask"}])
    rec = make(tmp_path, f)
    assert Engine(FakeAgent()).run(rec) == "waiting_gate"
    question = json.loads((rec.dir / "gates" / "ask-1.json").read_text())["question"]
    assert question.startswith("Retry?") and "I recommend hours." in question


def test_a_dispute_of_one_check_survives_another_check_passing(tmp_path):
    """work -> tests (pass) -> guard (fail) -> loop: the worker disputes the guard's rule; the tests passing in between do not answer it."""
    f = flow(
        [node("start", impls=[emit()]), node("work", "agent", impls=[agent_impl()], outputs={"dispute": DISPUTE}),
         node("tests", impls=[emit(verdict="pass")], outputs={"verdict": S}), node("guard", impls=[emit(verdict="fail")], outputs={"verdict": S}),
         node("loop", "loop", maxAttempts=3), node("stop", "gate", outputs={"decision": {"enum": ["abort"]}})],
        [{"from": "start", "to": "work"}, {"from": "work", "to": "tests"},
         {"from": "tests", "to": "guard", "when": {"output": "verdict", "op": "eq", "value": "pass"}},
         {"from": "guard", "to": "loop", "when": {"output": "verdict", "op": "eq", "value": "fail"}},
         {"from": "loop", "to": "work", "when": {"route": "retry"}}, {"from": "loop", "to": "stop", "when": {"route": "exhausted"}}],
    )
    rec = make(tmp_path, f)
    assert Engine(FakeAgent({"work": [{}, {"dispute": "this file is the implementation, not a test"}]})).run(rec) == "waiting_gate"
    assert len(rec.attempts("guard")) == 2  # the second round's dispute ended the loop: no third round
    assert rec.read_outputs("loop", 2)["route"] == "exhausted"


def test_a_dispute_never_cuts_a_senior_checks_budget_short(tmp_path):
    """work -> guard (fail) -> budget -> senior check: the worker's dispute is what the senior check is there to judge."""
    judge = node("judge", "agent", impls=[agent_impl()], outputs={"decision": S})
    judge["origin"] = "catalogue/judge"
    f = flow(
        [node("start", impls=[emit()]), node("work", "agent", impls=[agent_impl()], outputs={"dispute": DISPUTE}),
         node("guard", impls=[emit(verdict="fail")], outputs={"verdict": S}), node("budget", "loop", maxAttempts=2), judge,
         node("stop", "gate", outputs={"decision": {"enum": ["abort"]}})],
        [{"from": "start", "to": "work"}, {"from": "work", "to": "guard"}, {"from": "guard", "to": "budget"},
         {"from": "budget", "to": "judge", "when": {"route": "retry"}}, {"from": "budget", "to": "stop", "when": {"route": "exhausted"}},
         {"from": "judge", "to": "stop"}],
    )
    rec = make(tmp_path, f)
    assert Engine(FakeAgent({"work": [{"dispute": "this file is the implementation"}], "judge": [{"decision": "ask"}]})).run(rec) == "waiting_gate"
    assert rec.read_outputs("budget", 1)["route"] == "retry" and len(rec.attempts("judge")) == 1
