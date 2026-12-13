"""A node's newest result decides which of its next steps are live. Found in a real Run: a follow-up said "needs-fix" (so the repair step became pending),
then said "ready" after another pass. The merge went ahead, and then the stale repair step still ran and re-implemented work that was already merged."""

from factory.engine import replay
from factory.runrecord import Fs, RunRecord

from helpers import emit, flow, node


def _flow():
    return flow(
        [node("follow-up", impls=[emit(state="x")], outputs={"state": {"type": "string"}}),
         node("merge-approval", impls=[emit(done="1")]),
         node("merge", impls=[emit(done="1")]),
         node("repair", impls=[emit(done="1")])],
        [{"from": "follow-up", "to": "merge-approval", "when": {"output": "state", "op": "eq", "value": "ready"}},
         {"from": "follow-up", "to": "repair", "when": {"output": "state", "op": "eq", "value": "needs-fix"}},
         {"from": "merge-approval", "to": "merge"}],
    )


def _ran(rec, node_id, **outputs):
    a = rec.start_attempt(node_id, implementation="script")
    rec.finish_attempt(a, "succeeded", outputs=outputs)


def _rec(tmp_path):
    return RunRecord.create(tmp_path / "runs", ticket="gh-5", run_id="r1", flow=_flow(), fs=Fs(fsync=False))


def test_a_newer_result_withdraws_what_the_older_one_asked_for(tmp_path):
    rec = _rec(tmp_path)
    _ran(rec, "follow-up", state="needs-fix")
    assert replay(rec.flow(), rec).pending == ["repair"]
    _ran(rec, "follow-up", state="ready")  # it ran again before the repair step got its turn
    assert replay(rec.flow(), rec).pending == ["merge-approval"]  # the repair step is no longer wanted


def test_after_the_merge_nothing_from_an_older_decision_is_left_to_run(tmp_path):
    rec = _rec(tmp_path)
    _ran(rec, "follow-up", state="needs-fix")
    _ran(rec, "follow-up", state="ready")
    _ran(rec, "merge-approval"); _ran(rec, "merge")
    assert replay(rec.flow(), rec).pending == []


def test_a_step_that_was_asked_for_by_two_nodes_stays_while_one_still_wants_it(tmp_path):
    f = flow([node("a", impls=[emit(v="1")], outputs={"v": {"type": "string"}}), node("b", impls=[emit(v="1")], outputs={"v": {"type": "string"}}),
              node("c", impls=[emit(done="1")]), node("d", impls=[emit(done="1")])],
             [{"from": "a", "to": "c"}, {"from": "a", "to": "b"}, {"from": "b", "to": "c", "when": {"output": "v", "op": "eq", "value": "1"}},
              {"from": "b", "to": "d", "when": {"output": "v", "op": "eq", "value": "2"}}])
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=f, fs=Fs(fsync=False))
    _ran(rec, "a", v="1")
    _ran(rec, "b", v="1")
    assert replay(rec.flow(), rec).pending == ["c"]  # asked for by a and by b
    _ran(rec, "b", v="2")  # b changes its mind; a's request for c is still standing
    assert replay(rec.flow(), rec).pending == ["c", "d"]


def test_a_loop_that_runs_the_same_step_again_keeps_it_pending(tmp_path):
    rec = _rec(tmp_path)
    _ran(rec, "follow-up", state="needs-fix")
    _ran(rec, "follow-up", state="needs-fix")
    assert replay(rec.flow(), rec).pending == ["repair"]
