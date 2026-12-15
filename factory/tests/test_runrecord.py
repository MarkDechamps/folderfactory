import json
from pathlib import Path

import pytest

from factory.runrecord import (
    Fs,
    RunNotFound,
    RunRecord,
    read_memory,
    write_memory,
)

FLOW = {"schemaVersion": 1, "revision": 3, "name": "t", "nodes": [], "edges": []}


def new(tmp_path, **kw):
    return RunRecord.create(tmp_path, ticket="gh-12", run_id="r1", flow=FLOW, **kw)


def test_create_writes_layout(tmp_path):
    rec = new(tmp_path)
    d = tmp_path / "gh-12" / "r1"
    assert rec.dir == d
    assert json.loads((d / "run.json").read_text())["status"] == "queued"
    assert json.loads((d / "flow.snapshot.json").read_text()) == FLOW
    assert (d / "events.jsonl").exists()


def test_round_trip(tmp_path):
    rec = new(tmp_path)
    rec.set_status("running")
    a = rec.start_attempt("grill", implementation="agent", model="m", session_id="s1")
    assert a.number == 1
    rec.finish_attempt(a, "succeeded", outputs={"spec": {"x": 1}}, cost_usd=0.5)
    rec.write_run_memory({"goal": "g"}, "# body")
    again = RunRecord.load(rec.dir)
    assert again.run["status"] == "running"
    assert again.run["flowRevision"] == 3
    assert again.run["completed"] == ["grill"]
    att = again.attempts("grill")
    assert [x["status"] for x in att] == ["succeeded"]
    assert att[0]["sessionId"] == "s1" and att[0]["costUsd"] == 0.5
    assert again.read_outputs("grill", 1) == {"spec": {"x": 1}}
    fm, body = read_memory(again.dir / "memory.md")
    assert fm == {"goal": "g"} and body.strip() == "# body"
    types = [e["type"] for e in again.events()]
    assert types == ["run.created", "run.status", "attempt.started", "attempt.finished"]
    assert [e["seq"] for e in again.events()] == [1, 2, 3, 4]


def test_invalid_status_rejected(tmp_path):
    rec = new(tmp_path)
    with pytest.raises(ValueError):
        rec.set_status("flying")
    a = rec.start_attempt("n", implementation="script")
    with pytest.raises(ValueError):
        rec.finish_attempt(a, "banana")


def test_failed_attempts_get_new_numbers(tmp_path):
    rec = new(tmp_path)
    a1 = rec.start_attempt("n", implementation="script")
    rec.finish_attempt(a1, "failed", error="boom")
    a2 = rec.start_attempt("n", implementation="agent")
    assert (a1.number, a2.number) == (1, 2)
    assert "n" not in rec.run["completed"]
    assert (rec.dir / "nodes/n/1/attempt.json").exists()
    assert (rec.dir / "nodes/n/2/attempt.json").exists()


def test_load_missing_run(tmp_path):
    with pytest.raises(RunNotFound):
        RunRecord.load(tmp_path / "nope")


def test_torn_trailing_event_is_ignored_and_repaired(tmp_path):
    rec = new(tmp_path)
    rec.set_status("running")
    ev = rec.dir / "events.jsonl"
    with ev.open("ab") as f:
        f.write(b'{"seq": 3, "type": "run.sta')
    again = RunRecord.load(rec.dir)
    assert [e["seq"] for e in again.events()] == [1, 2]
    again.set_status("paused_limit", resumeAt="2026-01-01T00:00:00Z")
    seqs = [e["seq"] for e in RunRecord.load(rec.dir).events()]
    assert seqs == [1, 2, 3]


def test_corrupt_middle_event_is_reported(tmp_path):
    rec = new(tmp_path)
    rec.set_status("running")
    ev = rec.dir / "events.jsonl"
    lines = ev.read_text().splitlines()
    ev.write_text(lines[0] + "\n{garbage\n" + lines[1] + "\n")
    with pytest.raises(ValueError, match="events.jsonl"):
        RunRecord.load(rec.dir).events()


def test_interrupted_attempts_found_after_crash(tmp_path):
    rec = new(tmp_path)
    a = rec.start_attempt("n", implementation="agent")
    again = RunRecord.load(rec.dir)
    assert [x.number for x in again.running_attempts()] == [a.number]
    again.mark_interrupted(a)
    assert again.attempts("n")[0]["status"] == "interrupted"
    assert again.running_attempts() == []


def test_memory_roundtrip_and_atomic(tmp_path):
    p = tmp_path / "m.md"
    write_memory(p, {"a": "1", "b": "two words"}, "text\nmore")
    fm, body = read_memory(p)
    assert fm == {"a": "1", "b": "two words"} and body.strip() == "text\nmore"


# --- kill at every write -------------------------------------------------


class Crash(Exception):
    pass


class Killer:
    """Fs hook that counts steps and raises at a chosen one."""

    def __init__(self, at=None):
        self.at = at
        self.n = 0

    def __call__(self, step, path):
        if self.at is not None and self.n == self.at:
            self.n += 1
            raise Crash(f"{step} {path}")
        self.n += 1


def scenario(root, killer):
    fs = Fs(hook=killer)
    rec = RunRecord.create(root, ticket="t", run_id="r", flow=FLOW, fs=fs)
    rec.set_status("running")
    a = rec.start_attempt("grill", implementation="agent", session_id="s")
    rec.write_node_memory(a, {"done": "half"}, "half done")
    rec.finish_attempt(a, "succeeded", outputs={"spec": {"k": "v" * 50}})
    rec.write_run_memory({"next": "plan"}, "memory")
    b = rec.start_attempt("plan", implementation="script")
    rec.finish_attempt(b, "failed", error="x")
    b2 = rec.start_attempt("plan", implementation="script")
    rec.finish_attempt(b2, "succeeded", outputs={"plan": [1, 2, 3]})
    rec.set_status("waiting_gate", gate="g1")


def check_invariants(dirpath: Path):
    try:
        rec = RunRecord.load(dirpath)
    except RunNotFound:
        return None  # creation never finished: acceptable, and clearly detectable
    events = rec.events()
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    done = set(rec.run["completed"])
    for node in ["grill", "plan"]:
        for att in rec.attempts(node):
            assert att["status"] in {"running", "succeeded", "failed", "interrupted"}
            if att["status"] == "succeeded":
                assert rec.read_outputs(node, att["number"]) is not None
    for node in done:
        assert any(a["status"] == "succeeded" for a in rec.attempts(node)), node
    for path in rec.dir.rglob("*.json"):
        json.loads(path.read_text())
    return rec


def count_steps(tmp_path):
    k = Killer()
    scenario(tmp_path / "count", k)
    return k.n


def test_kill_at_every_write_leaves_readable_record(tmp_path):
    total = count_steps(tmp_path)
    assert total > 40  # the harness really covers many steps
    seen_incomplete = 0
    stale_seen: list[bool] = []
    for at in range(total):
        root = tmp_path / f"k{at}"
        with pytest.raises(Crash):
            scenario(root, Killer(at))
        rec = check_invariants(root / "t" / "r")
        if rec is None:
            seen_incomplete += 1
            continue
        # recovery: the record accepts more work and stays consistent
        rec.mark_all_interrupted()
        stale = sorted(rec.run["completed"]) != rec.completed_nodes()
        stale_seen.append(stale)
        rec.reconcile()
        assert sorted(rec.run["completed"]) == rec.completed_nodes()
        rec.set_status("queued")
        a = rec.start_attempt("after-crash", implementation="script")
        rec.finish_attempt(a, "succeeded", outputs={"ok": True})
        check_invariants(root / "t" / "r")
    assert seen_incomplete >= 1  # crashes during creation are exercised
    assert any(stale_seen)  # a crash between attempt.json and run.json really happens


def test_completed_scenario_passes_invariants(tmp_path):
    scenario(tmp_path, Killer())
    rec = check_invariants(tmp_path / "t" / "r")
    assert rec.run["status"] == "waiting_gate"
    assert rec.run["completed"] == ["grill", "plan"]


def test_two_records_of_one_run_number_their_events_without_gaps_or_repeats(tmp_path):
    from tests.test_server import ask_flow
    a = RunRecord.create(tmp_path, ticket="gh-1", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    b = RunRecord.load(a.dir, fs=Fs(fsync=False))
    for i in range(3):
        a.set_status("running", note="x" * 5000 * i)  # a long event does not fit in one read of the file's end
        b.set_status("queued")
    assert [e["seq"] for e in a.events()] == list(range(1, 8))


def test_an_event_after_a_torn_last_line_starts_on_its_own_line(tmp_path):
    from tests.test_server import ask_flow
    rec = RunRecord.create(tmp_path, ticket="gh-1", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    with open(rec.dir / "events.jsonl", "ab") as f:
        f.write(b'{"seq": 2, "ty')
    rec.set_status("running")
    assert [e["seq"] for e in rec.events()] == [1, 2]
