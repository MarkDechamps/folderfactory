import subprocess

from factory.evidence import _md, render_comment
from factory.workspace import _git, _git_env, changed_protected_paths, diff_summary


def test_evidence_text_from_agents_is_inert():
    out = _md("@org/team [click](http://x) <img src=x> a|b")
    assert "@​" in out and "<" not in out and "|" not in out.replace("\\|", "")
    matrix = {"summary": {"ok": False, "pass": 0, "fail": 1, "unproven": 0, "untested": 0},
              "rows": [{"criterion": "AC-1 @everyone", "verdict": "fail", "tests": [{"name": "T <b>x</b>", "status": "failed"}]}]}
    comment = render_comment("r1", "gh-1", matrix)
    assert "@everyone" not in comment and "<b>" not in comment


def test_git_calls_never_see_engine_credentials(monkeypatch):
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "secret")
    monkeypatch.setenv("SOME_API_KEY", "secret")
    env = _git_env()
    assert "FACTORY_GITHUB_TOKEN" not in env and "SOME_API_KEY" not in env


def _repo(tmp_path):
    def g(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True, env={"GIT_CONFIG_GLOBAL": "/dev/null", "PATH": "/usr/bin:/bin"})
    g("init", "-q", "-b", "main"); g("config", "user.email", "a@b"); g("config", "user.name", "a")
    (tmp_path / "a.txt").write_text("1"); g("add", "."); g("commit", "-qm", "base")
    g("checkout", "-qb", "feat")
    return g


def test_ci_and_build_changes_are_found_and_flagged(tmp_path):
    g = _repo(tmp_path)
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / ".github/workflows/ci.yml").write_text("x")
    (tmp_path / "pom.xml").write_text("<p/>")
    (tmp_path / "src").mkdir(); (tmp_path / "src/FooTest.java").write_text("t")
    g("add", "."); g("commit", "-qm", "work")
    assert changed_protected_paths(tmp_path, "main") == [".github/workflows/ci.yml"]
    d = diff_summary(tmp_path, "main", red_sha="main")
    flags = {r["file"]: r["flags"] for r in d["files"]}
    assert flags[".github/workflows/ci.yml"] == ["ci"] and flags["pom.xml"] == ["build"] and flags["src/FooTest.java"] == ["new-test"]
    assert d["flagged"] == 3
    # the split for the merge screen: one test file of one line, the rest is production (a binary file would count as a file without lines)
    assert d["tests"] == {"files": 1, "added": 1, "removed": 0}
    assert d["production"]["files"] == 2 and d["production"]["added"] == 2 and d["production"]["removed"] == 0


def test_only_tests_changed_on_the_branch_count_as_evidence(tmp_path):
    from factory.builtins import branch_test_filter
    from factory.evidence import Case
    g = _repo(tmp_path)
    g("update-ref", "refs/remotes/origin/main", "main")
    (tmp_path / "src/test").mkdir(parents=True)
    (tmp_path / "src/test/NewFeatureTest.java").write_text("t")
    g("add", "."); g("commit", "-qm", "tests")
    keep = branch_test_filter(tmp_path, "main")
    assert keep(Case("io.x.NewFeatureTest", "AC_1_works", "passed"))
    assert keep(Case("io.x.NewFeatureTest$Nested", "AC_1_works", "passed"))
    assert not keep(Case("io.x.OldTicketTest", "AC_1_other_ticket", "passed"))  # same criterion id, older ticket: not this ticket's proof



def test_retro_writes_capped_deduplicated_lessons_and_does_not_touch_the_run(tmp_path):
    import json
    from factory.retro import lessons_for_prompt, run_retro
    from factory.runrecord import Fs, RunRecord
    from tests.test_server import ask_flow
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    rec.set_status("failed", reason="boom")
    answer = json.dumps({"lessons": ["Run `./mvnw -pl cli test` for the cli module " + "x" * 400, "Second lesson", 7],
                         "improvements": ["Escalate sooner"]})
    seen = []
    out = run_retro(rec, lambda rid, prompt: seen.append(prompt) or "Sure: " + answer, tmp_path / "lessons.md", tmp_path / "improvements.md")
    assert "<untrusted-data>" in seen[0] and "boom" in seen[0]
    assert len(out["lessons"]) == 2 and all(len(x) <= 300 for x in out["lessons"]) and "`" not in out["lessons"][0]
    assert RunRecord.load(rec.dir).run["status"] == "failed"
    assert run_retro(rec, lambda *_: answer, tmp_path / "lessons.md", tmp_path / "improvements.md") is None  # once per Run
    assert lessons_for_prompt(tmp_path / "lessons.md").count("\n") == 1 and "Escalate sooner" in (tmp_path / "improvements.md").read_text()
