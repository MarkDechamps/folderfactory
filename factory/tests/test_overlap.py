import json
from types import SimpleNamespace

import pytest

from factory import overlap
from factory.agent import Waiting
from factory.builtins import Builtins
from factory.runrecord import Fs, RunRecord

from test_server import ask_flow


def test_only_real_source_overlap_counts():
    mine = ["webapp/src/Foo.java", "webapp/src/web/", "README.md", "docs/guide.html", "pom.xml"]
    theirs = ["webapp/src/Foo.java", "webapp/src/web/Page.java", "README.md", "docs/guide.html"]
    assert overlap.common_files(mine, theirs) == ["webapp/src/Foo.java", "webapp/src/web/"]  # docs and READMEs conflict trivially
    assert overlap.common_files(["a/b.py"], ["a/"]) == ["a/b.py"]  # a directory covers its files
    assert overlap.common_files(["a/b.py"], ["c/d.py"]) == []


@pytest.fixture
def two_runs(tmp_path, monkeypatch):
    root = tmp_path / "runs"
    first = RunRecord.create(root, ticket="gh-1", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    second = RunRecord.create(root, ticket="gh-2", run_id="r2", flow=ask_flow(), fs=Fs(fsync=False))
    first.update_run(createdAt="2026-01-01T00:00:00Z")
    second.update_run(createdAt="2026-01-02T00:00:00Z")
    monkeypatch.setattr(overlap, "expected_files", lambda rec: (["app/A.java", "app/B.java"], False) if rec.run["ticket"] == "gh-1" else ([], False))
    return root, first, second


def test_finds_the_other_unfinished_ticket_that_touches_my_files(two_runs):
    root, first, second = two_runs
    found = overlap.find_overlaps(root, second, ["app/A.java", "lib/Z.java"])
    assert [(o["ticket"], o["files"]) for o in found] == [("gh-1", ["app/A.java"])]
    assert overlap.find_overlaps(root, first, ["app/A.java"], only_earlier=True) == []  # nobody started before gh-1
    assert overlap.find_overlaps(root, second, ["app/A.java"], only_earlier=True)  # gh-1 started before gh-2
    first.set_status("succeeded")
    assert overlap.find_overlaps(root, second, ["app/A.java"]) == []  # a finished ticket no longer collides


def test_a_later_ticket_waits_only_when_the_person_asked_for_it(two_runs, tmp_path):
    root, first, second = two_runs
    builtins = Builtins(SimpleNamespace(overlap_poll=60))
    out = builtins.overlap_check(second, {"files": ["app/A.java"]}, {})
    assert out["overlaps"][0]["ticket"] == "gh-1"  # setting off: only reported
    (tmp_path / "settings.json").write_text(json.dumps({"waitOnOverlap": True}))
    with pytest.raises(Waiting) as e:
        builtins.overlap_check(second, {"files": ["app/A.java"]}, {})
    assert "gh-1" in e.value.reason and "same files" in e.value.reason
    assert builtins.overlap_check(first, {"files": ["app/A.java"]}, {})["overlaps"] == []  # the earlier ticket never waits for the later one
    assert builtins.overlap_check(second, {"files": ["other/X.java"]}, {})["overlaps"] == []


def test_a_waiting_step_pauses_the_run_with_the_reason_and_carries_on_later(tmp_path):
    from factory.engine import Engine
    from factory.fakes import FakeAgent

    class Stub:
        calls = 0

        def run(self, name, rec, attempt, inputs, params):
            Stub.calls += 1
            if Stub.calls == 1:
                raise Waiting("Waiting for gh-1 to be finished: it changes the same files.", "2000-01-01T00:00:00Z")
            return {"x": "done"}

    f = {"schemaVersion": 1, "revision": 1, "name": "t", "description": "t",
         "nodes": [{"id": "w", "kind": "script", "outputs": {"x": {"type": "string"}}, "implementations": [{"type": "builtin", "name": "x"}]}], "edges": []}
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-2", run_id="r", flow=f, fs=Fs(fsync=False))
    assert Engine(FakeAgent(), builtins=Stub()).run(rec) == "paused_limit"
    rec = RunRecord.load(rec.dir)
    assert "gh-1" in rec.run["reason"] and rec.run["resumeAt"] == "2000-01-01T00:00:00Z"
    attempt = rec.attempts("w")[0]
    assert attempt["status"] == "interrupted" and attempt.get("reason") != "failed"  # waiting is not a failure
    rec.set_status("queued", reason=None, resumeAt=None)  # what the worker does when the time has come
    assert Engine(FakeAgent(), builtins=Stub()).run(RunRecord.load(rec.dir)) == "succeeded"
