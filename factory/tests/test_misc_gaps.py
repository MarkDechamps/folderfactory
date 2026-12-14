"""Characterization tests: what the retro digest tells the model, which files a ticket is expected to touch, the overlap setting."""

import json
import subprocess

from factory import overlap
from factory.retro import _clean, digest, lessons_for_prompt, parse
from factory.runrecord import Fs, RunRecord

from helpers import emit, flow, node
from test_server import ask_flow


def _run(tmp_path, f=None, **inputs):
    return RunRecord.create(tmp_path / "runs", ticket="gh-5", run_id="r1", flow=f or ask_flow(), fs=Fs(fsync=False),
                            inputs={"ticket": {"title": "Add pairing"}, **inputs})


# ---- retro digest and lessons ------------------------------------------------------------------------------------------------------

def test_digest_tells_where_the_run_struggled_and_what_a_person_decided(tmp_path):
    rec = _run(tmp_path)
    a = rec.start_attempt("grill", implementation="agent")
    rec.finish_attempt(a, "failed", error="tests did not compile")
    b = rec.start_attempt("grill", implementation="agent")
    rec.finish_attempt(b, "succeeded", outputs={"spec": "x"})
    (rec.dir / "gates").mkdir(exist_ok=True)
    (rec.dir / "gates" / "g1.json").write_text(json.dumps({"status": "answered", "node": "approve", "answer": {"decision": "revise"}}))
    (rec.dir / "gates" / "g2.json").write_text(json.dumps({"status": "answered", "node": "grill", "answer": {"x": 1}}))  # grilling answers are not decisions
    rec.set_status("failed", reason="out of budget")
    text = digest(rec)
    assert text.splitlines()[0] == "Ticket gh-5: Add pairing" and "Final status: failed. out of budget" in text
    assert "step grill: 2 attempts, 1 failed. tests did not compile" in text
    assert 'a person decided at approve: {"decision": "revise"}' in text and "decided at grill" not in text


def test_digest_of_a_smooth_run_is_just_the_headline(tmp_path):
    assert len(digest(_run(tmp_path)).splitlines()) == 2


def test_lessons_are_cleaned_capped_and_tolerate_noise():
    out = parse('noise {"lessons": ["use `mvn -q`  <b>now</b>", 7, "", "' + "x" * 400 + '"], "improvements": ["a"]} trailing')
    assert out["lessons"][0] == "use mvn -q b now /b" and len(out["lessons"]) == 2 and len(out["lessons"][1]) == 300
    assert out["improvements"] == ["a"] and parse("no json at all") == {"lessons": [], "improvements": []}
    assert _clean("a\x00b\n\nc") == "a b c"


def test_only_the_newest_lessons_reach_the_prompt(tmp_path):
    assert lessons_for_prompt(None) == "" and lessons_for_prompt(tmp_path / "missing.md") == ""
    p = tmp_path / "lessons.md"
    p.write_text("\n".join(f"- lesson {i}" for i in range(60)) + "\n")
    got = lessons_for_prompt(p).splitlines()
    assert len(got) == 40 and got[0] == "- lesson 20" and got[-1] == "- lesson 59"


# ---- overlap -----------------------------------------------------------------------------------------------------------------------

def _git(cwd, *a):
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=cwd, check=True, capture_output=True)


def test_expected_files_are_the_plan_plus_what_the_branch_really_changed(tmp_path):
    origin, repo = tmp_path / "origin", tmp_path / "work"
    origin.mkdir()
    _git(origin, "init", "-b", "main")
    (origin / "a.txt").write_text("a")
    _git(origin, "add", "."); _git(origin, "commit", "-m", "base")
    subprocess.run(["git", "clone", str(origin), str(repo)], check=True, capture_output=True)
    (repo / "b.txt").write_text("b")
    _git(repo, "add", "."); _git(repo, "commit", "-m", "work")
    f = flow([node("setup", impls=[emit(workspace={"repo": str(repo), "base": "main"})], outputs={"workspace": {"type": "object"}}),
              node("plan", impls=[emit(files=["planned.java"])], outputs={"files": {"type": "array"}}),
              node("implement", impls=[emit(done="1")])],
             [{"from": "setup", "to": "plan"}, {"from": "plan", "to": "implement"}])
    rec = _run(tmp_path, f)
    from factory.fakes import FakeAgent
    from factory.server import Worker
    Worker(tmp_path / "runs", lambda: FakeAgent()).tick()
    files, from_changes = overlap.expected_files(RunRecord.load(rec.dir))
    assert files == ["b.txt", "planned.java"] and from_changes is True


def test_expected_files_without_a_branch_are_only_the_plan(tmp_path):
    f = flow([node("plan", impls=[emit(files=["x.java", 3])], outputs={"files": {"type": "array"}})], [])
    rec = _run(tmp_path, f)
    from factory.fakes import FakeAgent
    from factory.server import Worker
    Worker(tmp_path / "runs", lambda: FakeAgent()).tick()
    assert overlap.expected_files(RunRecord.load(rec.dir)) == (["x.java"], False)  # a non-text entry is ignored


def test_waiting_is_off_unless_the_settings_file_next_to_the_runs_says_so(tmp_path):
    rec = _run(tmp_path)
    assert overlap.wait_enabled(rec) is False  # no settings file
    (tmp_path / "settings.json").write_text(json.dumps({"waitOnOverlap": True}))
    assert overlap.wait_enabled(rec) is True
    (tmp_path / "settings.json").write_text("{broken")
    assert overlap.wait_enabled(rec) is False


def test_a_step_that_writes_for_people_gets_the_plain_words_rules():
    from factory.container_agent import ContainerAgent
    from factory.plainwords import RULES
    a = ContainerAgent(image="x")
    assert RULES in a._fresh_prompt({}, {"prompt": "Write the ticket.", "writesForPeople": True}, {})
    assert RULES not in a._fresh_prompt({}, {"prompt": "Write the code."}, {})
