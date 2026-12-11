"""Kill-and-resume at every checkpoint: crash the engine at each write step and
at each node execution, then recover and finish. The outcome must match an
uninterrupted Run."""

from pathlib import Path

import pytest

from factory.engine import Engine, answer_gate, recover
from factory.fakes import FakeAgent
from factory.runrecord import Fs, RunRecord

from helpers import agent_impl, emit, flow, node, script_impl

S = {"type": "string"}


class Crash(BaseException):  # not an Exception: the engine must not swallow a "kill"
    pass


def kill_flow():
    return flow(
        [
            node("start", impls=[emit(s="1")]),
            node("a", impls=[emit(x="1")], outputs={"x": S}),
            node("b", impls=[agent_impl()], outputs={"verdict": S}),
            node("loop", "loop", maxAttempts=2),
            node("g", "gate", outputs={"decision": {"enum": ["approve"]}}),
            node("z", impls=[emit(bad="1"), agent_impl()], outputs={"final": S}),
        ],
        [
            {"from": "start", "to": "a"},
            {"from": "a", "to": "b"},
            {"from": "b", "to": "loop", "when": {"output": "verdict", "op": "eq", "value": "fail"}},
            {"from": "loop", "to": "a", "when": {"route": "retry"}},
            {"from": "b", "to": "g", "when": {"output": "verdict", "op": "eq", "value": "pass"}},
            {"from": "g", "to": "z"},
        ],
    )


def agent():
    return FakeAgent({"b": [{"verdict": "fail"}, {"verdict": "pass"}], "z": [{"final": "ok"}]}, by_activation=True)


class Killer:
    def __init__(self, at=None):
        self.at, self.n = at, 0

    def __call__(self, step, path):
        if self.at is not None and self.n == self.at:
            self.n += 1
            raise Crash(f"{step} {path}")
        self.n += 1


def order(rec):
    atts = []
    for nd in (rec.dir / "nodes").iterdir():
        atts += [a for a in rec.attempts(nd.name) if a["status"] == "succeeded"]
    atts.sort(key=lambda a: (a["finishedAt"], a["node"]))
    return [(a["node"], a["activation"]) for a in atts]


def drive_to_end(root, ag):
    """Recover, then keep running (answering gates) until terminal."""
    recover(root)
    d = root / "t" / "r"
    for _ in range(10):
        rec = RunRecord.load(d, fs=Fs(fsync=False))
        status = rec.run["status"]
        if status in {"succeeded", "failed"}:
            return rec
        if status == "waiting_gate":
            gates = sorted((d / "gates").glob("*.json"))
            open_gate = [g for g in gates if '"status": "open"' in g.read_text()]
            answer_gate(rec, open_gate[0].stem, {"decision": "approve"})
            continue
        Engine(ag).run(rec)
    raise AssertionError("did not terminate")


def start(root, killer, ag):
    fs = Fs(hook=killer, fsync=False)
    rec = RunRecord.create(root, ticket="t", run_id="r", flow=kill_flow(), fs=fs)
    return rec


def baseline(tmp_path):
    k = Killer()
    root = tmp_path / "base"
    rec = start(root, k, None)
    ag = agent()
    Engine(ag).run(rec)
    final = drive_to_end(root, ag)
    return k.n, order(final), final.run["status"]


def test_baseline_shape(tmp_path):
    steps, seq, status = baseline(tmp_path)
    assert status == "succeeded"
    assert [n for n, _ in seq] == ["start", "a", "b", "loop", "a", "b", "g", "z"]
    assert steps > 100


def test_kill_at_every_write_step_then_resume(tmp_path):
    total, want, _ = baseline(tmp_path)
    for at in range(total):
        root = tmp_path / f"w{at}"
        ag = agent()
        try:
            rec = start(root, Killer(at), ag)
            Engine(ag).run(rec)
        except Crash:
            pass
        d = root / "t" / "r"
        if not (d / "run.json").exists():
            continue  # crashed while creating the Run: nothing to resume
        final = drive_to_end(root, ag)
        assert final.run["status"] == "succeeded", at
        assert order(final) == want, f"crash at step {at}"


def test_kill_inside_every_node_execution_then_resume(tmp_path):
    _, want, _ = baseline(tmp_path)
    for at in range(len(want) + 3):
        root = tmp_path / f"x{at}"
        ag = agent()
        calls = [0]

        def hook(node_id, impl, calls=calls, at=at):
            if calls[0] == at:
                calls[0] += 1
                raise Crash("killed mid-node")
            calls[0] += 1

        rec = RunRecord.create(root, ticket="t", run_id="r", flow=kill_flow(), fs=Fs(fsync=False))
        try:
            Engine(ag, before_execute=hook).run(rec)
        except Crash:
            pass
        final = drive_to_end(root, ag)
        assert final.run["status"] == "succeeded", at
        assert order(final) == want, f"crash inside execution {at}"
