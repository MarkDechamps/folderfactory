import json
import subprocess
from pathlib import Path

import pytest

from factory.builtins import Builtins, Services, UnsafeLocalRunner
from factory.github import GitHub
from factory.runrecord import Fs, RunRecord
from factory.workspace import WorkspaceService, git

from fake_github import FakeGitHub
from helpers import flow, node
from toy import IMPLEMENTATION, PYTEST_CMD, TEST_GREEN_AFTER, commit_all, git, make_remote

PROJECT = lambda remote: {"repos": {"toy": {"url": str(remote), "role": "change"}}, "testCommand": PYTEST_CMD,
                          "junitGlob": "junit.xml", "baseBranch": "main"}
TICKET = {"id": "gh-12", "number": 12, "title": "Add numbers"}


@pytest.fixture
def env(tmp_path):
    remote = make_remote(tmp_path)
    fake = FakeGitHub()
    fake.resolve_head = lambda ref: git(remote, "rev-parse", f"refs/heads/{ref}")
    fake.add_issue(12, "Add numbers", labels=["factory:ready"])
    gh = GitHub("o/r", "tok", api=fake.url, backoff=0.0)
    sleeps = []
    services = Services(workspaces=WorkspaceService(tmp_path / "data"), runner=UnsafeLocalRunner(), github=gh, token="tok",
                        sleep=sleeps.append, poll_interval=1, max_polls=3)
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-12", run_id="r1", flow=flow([node("a", impls=[])], []), fs=Fs(fsync=False),
                           inputs={"ticket": TICKET, "project": PROJECT(remote)})
    b = Builtins(services)

    def call(name, inputs=None, params=None):
        att = rec.start_attempt("n", implementation="builtin")
        out = b.run(name, rec, att, inputs or {}, params or {})
        rec.finish_attempt(att, "succeeded", outputs=out)
        return out

    yield call, rec, remote, fake, sleeps, services
    fake.stop()


def setup(call, rec):
    out = call("setup-workspace", {"ticket": TICKET, "project": rec.run["inputs"]["project"]})
    return out["workspace"]


def test_setup_workspace_creates_branch_and_records_it_on_the_run(env):
    call, rec, remote, *_ = env
    ws = setup(call, rec)
    assert ws["branch"] == "factory/gh-12-add-numbers" and Path(ws["repo"], "calc.py").exists()
    assert RunRecord.load(rec.dir).run["workspace"] == ws["repo"]  # the agent container will mount this


def test_setup_workspace_adds_the_extra_repositories_of_the_settings(env, tmp_path, monkeypatch):
    from factory import settings
    call, rec, remote, _, _, services = env
    monkeypatch.setattr(settings, "repo_problem", lambda r: None)  # the test's "remote" is a folder, not an https URL
    (tmp_path / "lib").mkdir()
    lib = make_remote(tmp_path / "lib")
    services.settings_path = tmp_path / "settings.json"
    settings.save(services.settings_path, {**settings.DEFAULTS, "extraRepos": [{"name": "lib", "url": str(lib)},
                                                                                {"name": "toy", "url": "https://x/other.git"},
                                                                                {"name": "again", "url": str(remote) + "/"}]})
    setup(call, rec)
    run = RunRecord.load(rec.dir).run
    # "toy" has the name of the project's own repository and "again" is that repository: neither gets a context copy
    assert list(run["contextRepos"]) == ["lib"]
    assert Path(run["contextRepos"]["lib"], "calc.py").exists()


def test_red_check_passes_only_when_ac_tests_fail_by_assertion(env):
    call, rec, *_ = env
    ws = setup(call, rec)
    repo = Path(ws["repo"])
    (repo / "test_calc.py").write_text(TEST_GREEN_AFTER)
    commit_all(repo, "test: acceptance tests")
    out = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"]})
    assert out["verdict"] == "pass" and len(out["redSha"]) == 40
    red = json.loads((rec.dir / "artifacts" / "red.json").read_text())
    assert {r["criterion"] for r in red["rows"]} == {"AC-1", "AC-2"}


def test_red_check_rejects_tests_that_already_pass(env):
    call, rec, *_ = env
    ws = setup(call, rec)
    repo = Path(ws["repo"])
    (repo / "calc.py").write_text(IMPLEMENTATION)
    (repo / "test_calc.py").write_text(TEST_GREEN_AFTER)
    commit_all(repo, "tests that were never red")
    out = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"]})
    assert out["verdict"] == "fail" and "did not fail" in out["reason"]


def test_red_check_rejects_a_broken_test_setup(env):
    call, rec, *_ = env
    ws = setup(call, rec)
    repo = Path(ws["repo"])
    (repo / "test_calc.py").write_text("from nothing import missing\n")
    commit_all(repo, "broken")
    out = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1"]})
    assert out["verdict"] == "fail"


def test_red_check_requires_a_test_per_criterion(env):
    call, rec, *_ = env
    ws = setup(call, rec)
    repo = Path(ws["repo"])
    (repo / "test_calc.py").write_text(TEST_GREEN_AFTER)
    commit_all(repo, "t")
    out = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2", "AC-3"]})
    assert out["verdict"] == "fail" and "AC-3" in out["reason"]


def make_green(call, rec):
    ws = setup(call, rec)
    repo = Path(ws["repo"])
    (repo / "test_calc.py").write_text(TEST_GREEN_AFTER)
    commit_all(repo, "tests")
    red = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"]})
    (repo / "calc.py").write_text(IMPLEMENTATION)
    commit_all(repo, "implement")
    return ws, repo, red["redSha"]


def test_verify_runs_tests_and_writes_the_evidence_bundle(env):
    call, rec, *_ = env
    ws, repo, red = make_green(call, rec)
    out = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET})
    assert out["verdict"] == "pass" and out["report"]["failed"] == 0
    bundle = Path(out["evidence"])
    assert json.loads((bundle / "manifest.json").read_text())["ok"] is True
    assert (bundle / "comment.md").exists()


class _WithBuildOutput(UnsafeLocalRunner):
    """The local runner, with the lines a Maven build would print added to its output."""

    def __init__(self, extra: str):
        self.extra = extra

    def run(self, repo, command, junit_glob, timeout=900):
        res = super().run(repo, command, junit_glob, timeout)
        res.output = self.extra + res.output
        return res


DEPRECATED = "[WARNING] /work/src/main/java/be/x/WithClockProcessor.java:[37,9] BeanOverrideHandler(...) in BeanOverrideHandler has been deprecated and marked for removal\n"
OTHER_FILE = "[WARNING] /work/src/main/java/be/x/OldCode.java:[5,1] Thing() in Thing has been deprecated and marked for removal\n"
UNCHECKED = "[WARNING] /work/src/main/java/be/x/WithClockProcessor.java:[12,3] unchecked call to add(E) as a member of the raw type List\n"


def _verify_with_java(env, build_output):
    call, rec, remote, fake, sleeps, services = env
    ws, repo, red = make_green(call, rec)
    java = repo / "src/main/java/be/x"
    java.mkdir(parents=True)
    (java / "WithClockProcessor.java").write_text("class WithClockProcessor {}\n")
    commit_all(repo, "java")
    services.runner = _WithBuildOutput(build_output)
    return call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET})


def test_verify_fails_on_a_deprecation_warning_in_a_file_the_branch_changed(env):
    out = _verify_with_java(env, DEPRECATED)
    assert out["verdict"] == "fail"
    assert "WithClockProcessor.java:37" in out["reason"] and "deprecated and marked for removal" in out["reason"]


def test_verify_ignores_a_deprecation_warning_in_a_file_the_branch_did_not_change(env):
    out = _verify_with_java(env, OTHER_FILE)
    assert out["verdict"] == "pass" and "OldCode" not in out["reason"]


def test_verify_reports_other_warnings_in_changed_files_without_failing(env):
    out = _verify_with_java(env, UNCHECKED)
    assert out["verdict"] == "pass" and "WithClockProcessor.java:12" in out["reason"] and "unchecked" in out["reason"]


def test_verify_fails_on_a_failing_test_and_on_missing_coverage(env):
    call, rec, *_ = env
    ws = setup(call, rec)
    repo = Path(ws["repo"])
    (repo / "test_calc.py").write_text(TEST_GREEN_AFTER)
    commit_all(repo, "tests")  # implementation still the stub
    out = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET})
    assert out["verdict"] == "fail" and out["report"]["failed"] == 2
    (repo / "calc.py").write_text(IMPLEMENTATION)
    commit_all(repo, "impl")
    out = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2", "AC-9"], "ticket": TICKET})
    assert out["verdict"] == "fail" and "AC-9" in out["reason"]


def test_guard_blocks_edits_to_acceptance_tests(env):
    call, rec, *_ = env
    ws, repo, red = make_green(call, rec)
    assert call("test-guard", {"workspace": ws, "redSha": red})["verdict"] == "pass"
    (repo / "test_calc.py").write_text(TEST_GREEN_AFTER.replace("== 5", "== 5 or True"))
    commit_all(repo, "weaken test")
    out = call("test-guard", {"workspace": ws, "redSha": red})
    assert out["verdict"] == "fail" and "test_calc.py" in out["reason"]


def test_guard_blocks_skipping_and_deleting_tests(env):
    call, rec, *_ = env
    ws, repo, red = make_green(call, rec)
    (repo / "test_calc.py").unlink()
    commit_all(repo, "delete")
    assert call("test-guard", {"workspace": ws, "redSha": red})["verdict"] == "fail"


def test_open_pr_pushes_opens_and_publishes_evidence(env):
    call, rec, remote, fake, *_ = env
    ws, repo, red = make_green(call, rec)
    ver = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET})
    out = call("open-pr", {"workspace": ws, "ticket": TICKET, "evidence": ver["evidence"]}, {"base": "main"})
    assert out["prNumber"] == 1 and out["prUrl"].endswith("/1") and len(out["headSha"]) > 0
    assert ws["branch"] in git(remote, "branch", "--list")
    comment = fake.issues[12]["comments"][0]["body"]
    assert "✅ pass" in comment and "factory:evidence run=r1" in comment
    again = call("open-pr", {"workspace": ws, "ticket": TICKET, "evidence": ver["evidence"]}, {"base": "main"})
    assert again["prNumber"] == 1 and len(fake.prs) == 1 and len(fake.issues[12]["comments"]) == 1


def test_follow_up_waits_for_checks_then_reports_ready(env):
    call, rec, remote, fake, sleeps, _ = env
    pr = fake.prs  # open one directly
    ws, repo, red = make_green(call, rec)
    ver = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET})
    opened = call("open-pr", {"workspace": ws, "ticket": TICKET, "evidence": ver["evidence"]}, {"base": "main"})
    sha = fake.prs[1]["head"]["sha"]
    fake.checks[sha] = [{"name": "build", "status": "in_progress", "conclusion": None}]
    import threading
    def finish(_seconds):
        sleeps.append(_seconds)
        fake.checks[sha][0].update(status="completed", conclusion="success")
    call_services = env[5]
    call_services.sleep = finish
    out = call("follow-up", {"prNumber": 1})
    assert out["state"] == "ready" and sleeps == [1]


def test_follow_up_reports_failures_and_timeouts(env):
    call, rec, remote, fake, sleeps, services = env
    ws, repo, red = make_green(call, rec)
    ver = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET})
    call("open-pr", {"workspace": ws, "ticket": TICKET, "evidence": ver["evidence"]}, {"base": "main"})
    sha = fake.prs[1]["head"]["sha"]
    fake.checks[sha] = [{"name": "lint", "status": "completed", "conclusion": "failure"}]
    out = call("follow-up", {"prNumber": 1})
    assert out["state"] == "needs-fix" and out["failed"] == ["lint"] and "lint" in out["reason"]  # the factory fixes it, no person needed
    fake.checks[sha] = [{"name": "slow", "status": "in_progress", "conclusion": None}]
    out = call("follow-up", {"prNumber": 1})
    assert out["state"] == "needs-human" and "timed out" in out["reason"] and len(sleeps) == 2


def test_merge_uses_the_approved_head(env):
    call, rec, remote, fake, *_ = env
    ws, repo, red = make_green(call, rec)
    ver = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET})
    opened = call("open-pr", {"workspace": ws, "ticket": TICKET, "evidence": ver["evidence"]}, {"base": "main"})
    out = call("merge", {"prNumber": 1, "headSha": opened["headSha"]})
    assert out["merged"] is True and fake.prs[1]["merged"] is True
    with pytest.raises(Exception, match="head moved"):
        call("merge", {"prNumber": 1, "headSha": "stale"})


def test_unknown_builtin_is_a_clear_error(env):
    call, *_ = env
    with pytest.raises(KeyError, match="no-such"):
        call("no-such-builtin")


def test_is_test_path_guards_tests_but_not_build_files():
    from factory.builtins import is_test_path

    for p in ["test_calc.py", "tests/helpers.py", "webapp/src/test/java/a/FooTest.java", "web/HomePageIT.java", "ui/e2e/inbox.js", "src/a.spec.ts", "conftest.py"]:
        assert is_test_path(p), p
    for p in ["webapp/pom.xml", "package.json", "src/main/java/a/Foo.java", "calc.py", "src/Contest.java", "README.md"]:
        assert not is_test_path(p), p


def test_guard_ignores_build_file_changes(env):
    call, rec, *_ = env
    ws, repo, red = make_green(call, rec)
    (repo / "pom.xml").write_text("<project/>")
    commit_all(repo, "build file")
    assert call("test-guard", {"workspace": ws, "redSha": red})["verdict"] == "pass"


def test_follow_up_sends_merge_conflicts_back_to_be_fixed(env):
    call, rec, remote, fake, sleeps, services = env
    ws, repo, red = make_green(call, rec)
    ver = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET})
    call("open-pr", {"workspace": ws, "ticket": TICKET, "evidence": ver["evidence"]}, {"base": "main"})
    sha = fake.prs[1]["head"]["sha"]
    fake.checks[sha] = [{"name": "ci", "status": "completed", "conclusion": "success"}]
    fake.prs[1]["mergeable"], fake.prs[1]["mergeable_state"] = False, "dirty"
    out = call("follow-up", {"prNumber": 1, "workspace": ws})
    assert out["state"] == "needs-fix" and "git merge origin/main" in out["reason"]
    alt = Path(ws["repo"]) / ".git" / "objects" / "info" / "alternates"  # the agent's container cannot see the engine's cache
    if alt.exists():
        alt.rename(alt.with_name("alternates.off"))
    git(Path(ws["repo"]), "rev-list", "--objects", "origin/main")  # every object of the new base must be readable without it
    fake.prs[1]["mergeable"], fake.prs[1]["mergeable_state"] = True, "clean"
    assert call("follow-up", {"prNumber": 1, "workspace": ws})["state"] == "ready"


def test_guard_ignores_tests_that_arrived_with_a_merge_of_the_base_branch(env):
    call, rec, remote, fake, sleeps, services = env
    ws, repo, red = make_green(call, rec)
    # another ticket lands a new test on the base branch, and this branch merges the base in
    other = remote.parent / "other"
    subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True)
    (other / "test_other.py").write_text("def test_other():\\n    assert True\\n")
    for cmd in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "other ticket test"], ["push", "-q", "origin", "HEAD"]):
        subprocess.run(["git", *cmd], cwd=other, check=True)
    git(Path(ws["repo"]), "fetch", "-q", "origin")
    git(Path(ws["repo"]), "-c", "user.name=t", "-c", "user.email=t@t", "merge", "-q", "--no-edit", f"origin/{ws['base']}")
    assert call("test-guard", {"workspace": ws, "redSha": red})["verdict"] == "pass"
    # the base moves on again after the merge: the branch still contains only the older base, and that must not matter
    (other / "test_third.py").write_text("def test_third():\n    assert True\n")
    for cmd in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "third"], ["push", "-q", "origin", "HEAD"]):
        subprocess.run(["git", *cmd], cwd=other, check=True)
    git(Path(ws["repo"]), "fetch", "-q", "origin")
    assert call("test-guard", {"workspace": ws, "redSha": red})["verdict"] == "pass"


def test_guard_still_catches_weakened_tests_after_a_base_merge(env):
    call, rec, remote, fake, sleeps, services = env
    ws, repo, red = make_green(call, rec)
    other = remote.parent / "other2"
    subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True)
    (other / "test_other.py").write_text("def test_other():\n    assert True\n")
    for cmd in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "other"], ["push", "-q", "origin", "HEAD"]):
        subprocess.run(["git", *cmd], cwd=other, check=True)
    git(repo, "fetch", "-q", "origin")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "merge", "-q", "--no-edit", f"origin/{ws['base']}")
    (repo / "test_calc.py").write_text("def test_add():\n    assert True\n")  # the agent weakens an acceptance test after the merge
    commit_all(repo, "weaken")
    out = call("test-guard", {"workspace": ws, "redSha": red})
    assert out["verdict"] == "fail" and "test_calc.py" in out["reason"]


OLD_TEST = "from calc import add\n\n\ndef test_old_behaviour():\n    assert add(0, 0) == 0\n"


def _base_with_an_old_test(call, rec, remote):
    """origin/main already has test_calc.py with an older test; the test-first step appends the acceptance tests to that same file."""
    seed = remote.parent / "seed-old"
    subprocess.run(["git", "clone", "-q", str(remote), str(seed)], check=True)
    (seed / "test_calc.py").write_text(OLD_TEST)
    for cmd in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "old test"], ["push", "-q", "origin", "HEAD"]):
        subprocess.run(["git", *cmd], cwd=seed, check=True)
    ws = setup(call, rec)
    repo = Path(ws["repo"])
    (repo / "test_calc.py").write_text(OLD_TEST + TEST_GREEN_AFTER.replace("from calc import add\n", ""))
    commit_all(repo, "tests")
    red = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"]})["redSha"]
    (repo / "calc.py").write_text(IMPLEMENTATION)
    commit_all(repo, "implement")
    return ws, repo, red


def test_guard_lets_the_agent_adjust_an_older_test_in_the_same_file(env):
    call, rec, remote, *_ = env
    ws, repo, red = _base_with_an_old_test(call, rec, remote)
    text = (repo / "test_calc.py").read_text()
    (repo / "test_calc.py").write_text(text.replace("assert add(0, 0) == 0", "assert add(1, 0) == 1  # the new rule changed this"))
    commit_all(repo, "adjust the old test")
    out = call("test-guard", {"workspace": ws, "redSha": red})
    assert out["verdict"] == "pass" and out["reason"] == ""


def test_guard_catches_a_skip_inserted_right_above_a_new_test(env):
    call, rec, remote, *_ = env
    ws, repo, red = _base_with_an_old_test(call, rec, remote)
    text = (repo / "test_calc.py").read_text()
    (repo / "test_calc.py").write_text(text.replace("def test_adds_two_numbers", "@__import__('pytest').mark.skip\ndef test_adds_two_numbers"))
    commit_all(repo, "skip it")
    out = call("test-guard", {"workspace": ws, "redSha": red})
    assert out["verdict"] == "fail" and "test_calc.py (line" in out["reason"] and "Older tests" in out["reason"]


def test_guard_lets_criterion_marks_be_taken_out_of_acceptance_tests(env):
    # a reviewer asks for the AC ids to leave the test code; the test map links criteria to tests now, so the tests are unchanged
    call, rec, *_ = env
    ws = setup(call, rec)
    repo = Path(ws["repo"])
    (repo / "test_calc.py").write_text(TEST_GREEN_AFTER.replace("def test_adds_two", "def test_AC_1_adds_two"))
    commit_all(repo, "tests")
    red = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"]})["redSha"]
    (repo / "calc.py").write_text(IMPLEMENTATION)
    commit_all(repo, "implement")
    (repo / "test_calc.py").write_text(TEST_GREEN_AFTER)
    commit_all(repo, "drop the AC prefix, as the reviewer asked")
    assert call("test-guard", {"workspace": ws, "redSha": red})["verdict"] == "pass"
    (repo / "test_calc.py").write_text(TEST_GREEN_AFTER.replace("== 5", "== 5 or True"))
    commit_all(repo, "and weaken it")
    assert call("test-guard", {"workspace": ws, "redSha": red})["verdict"] == "fail"


def test_unmarked_drops_only_criterion_marks():
    from factory.builtins import _unmarked
    before = ['import org.junit.jupiter.api.Tag;', '    @Tag("AC-6")', '    @Tag("AC-7")', '    @Test', '    void AC_6_AC_7_rejectsAbove720Hours() {']
    after = ['    @Test', '    void rejectsAbove720Hours() {']
    assert _unmarked(before) == _unmarked(after)
    assert _unmarked(['@Tag("slow")', 'assertThat(x).isEqualTo(5);']) != _unmarked(['assertThat(x).isEqualTo(5);'])


def test_guard_does_not_lock_a_declared_helper_the_ticket_must_build_but_locks_anything_that_checks_something(env):
    call, rec, *_ = env
    ws = setup(call, rec)
    repo = Path(ws["repo"])
    d = repo / "src/test/java/io/x"
    d.mkdir(parents=True)
    (d / "WithClockProcessor.java").write_text("package io.x;\nclass WithClockProcessor {\n    Object handler() { return null; }\n}\n")
    (d / "ShiftAssertions.java").write_text("package io.x;\nclass ShiftAssertions {\n    static void same(Object a, Object b) { assert a.equals(b); }\n}\n")
    (d / "expected.json").write_text('{"hours": 8}\n')
    red = commit_all(repo, "tests, with a stub the implementation fills in")
    (d / "WithClockProcessor.java").write_text("package io.x;\nclass WithClockProcessor {\n    Object handler() { return new Object(); }\n}\n")
    commit_all(repo, "implement the processor")
    assert call("test-guard", {"workspace": ws, "redSha": red})["verdict"] == "fail"  # not declared: locked like any test file
    support = ["src/test/java/io/x/WithClockProcessor.java", "src/test/java/io/x/ShiftAssertions.java", "src/test/java/io/x/expected.json"]
    assert call("test-guard", {"workspace": ws, "redSha": red, "supportFiles": support})["verdict"] == "pass"
    (d / "ShiftAssertions.java").write_text("package io.x;\nclass ShiftAssertions {\n    static void same(Object a, Object b) { }\n}\n")
    (d / "expected.json").write_text('{"hours": 9}\n')
    commit_all(repo, "weaken the checks")
    out = call("test-guard", {"workspace": ws, "redSha": red, "supportFiles": support})  # declared, but a check and test data stay locked
    assert out["verdict"] == "fail" and "ShiftAssertions.java" in out["reason"] and "expected.json" in out["reason"]
    assert "WithClockProcessor" not in out["reason"]


def _failing_ci(env, log):
    call, rec, remote, fake, sleeps, services = env
    ws, repo, red = make_green(call, rec)
    ver = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET})
    call("open-pr", {"workspace": ws, "ticket": TICKET, "evidence": ver["evidence"]}, {"base": "main"})
    sha = fake.prs[1]["head"]["sha"]
    fake.checks[sha] = [{"name": "build", "status": "completed", "conclusion": "failure", "id": 91,
                         "details_url": "https://github.com/o/r/actions/runs/4/job/91"}]
    fake.job_logs[91] = log
    return sha


def test_follow_up_runs_a_job_again_once_when_the_infrastructure_broke_it(env):
    from test_cilog import CONTAINER_LOG

    call, rec, remote, fake, sleeps, services = env
    sha = _failing_ci(env, CONTAINER_LOG)
    fake.on_rerun = lambda job: fake.checks[sha][0].update(status="completed", conclusion="success")
    out = call("follow-up", {"prNumber": 1})
    assert out["state"] == "ready" and fake.reruns == [91]  # no worker sent for a test container that did not start
    reruns = json.loads((rec.dir / "artifacts" / "ci-reruns.json").read_text())
    assert reruns[0]["sha"] == sha and reruns[0]["why"] == "a test container did not start"
    # it fails the same way again on the same commit: now it goes to the worker, with the real error lines
    fake.on_rerun = None
    fake.checks[sha][0].update(conclusion="failure")
    out = call("follow-up", {"prNumber": 1})
    assert out["state"] == "needs-fix" and fake.reruns == [91] and "Container startup failed" in out["reason"]


def test_follow_up_sends_a_code_failure_to_the_worker_without_a_rerun(env):
    from test_cilog import ASSERTION_LOG

    call, rec, remote, fake, sleeps, services = env
    _failing_ci(env, ASSERTION_LOG)
    out = call("follow-up", {"prNumber": 1})
    assert out["state"] == "needs-fix" and fake.reruns == [] and "expected: <400> but was: <500>" in out["reason"]


def _ci_with_warnings(env, conclusion, annotations):
    call, rec, remote, fake, sleeps, services = env
    ws, repo, red = make_green(call, rec)
    ver = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET})
    call("open-pr", {"workspace": ws, "ticket": TICKET, "evidence": ver["evidence"]}, {"base": "main"})
    sha = fake.prs[1]["head"]["sha"]
    fake.checks[sha] = [{"name": "build", "status": "completed", "conclusion": conclusion, "id": 5,
                         "output": {"annotations_count": len(annotations)}}]
    fake.annotations[5] = annotations
    fake.pr_files[1] = ["src/main/java/be/x/WithClockProcessor.java"]


def _warning(path, line, message):
    return {"path": path, "start_line": line, "annotation_level": "warning", "message": message}


MARKED = "BeanOverrideHandler(...) has been deprecated and marked for removal"


def test_follow_up_sends_a_deprecation_warning_on_a_changed_file_back_when_the_checks_passed(env):
    call, *_ = env
    _ci_with_warnings(env, "success", [_warning("src/main/java/be/x/WithClockProcessor.java", 37, MARKED)])
    out = call("follow-up", {"prNumber": 1})
    assert out["state"] == "needs-fix" and "WithClockProcessor.java:37" in out["reason"] and "marked for removal" in out["reason"]


def test_follow_up_lets_warnings_on_other_files_and_other_warnings_pass(env):
    call, *_ = env
    _ci_with_warnings(env, "success", [_warning("src/main/java/be/x/OldCode.java", 5, MARKED),
                                       _warning("src/main/java/be/x/WithClockProcessor.java", 12, "unchecked call")])
    assert call("follow-up", {"prNumber": 1})["state"] == "ready"


def test_follow_up_hands_the_worker_the_warnings_on_changed_files_when_the_checks_failed(env):
    call, rec, remote, fake, *_ = env
    _ci_with_warnings(env, "failure", [])
    sha = fake.prs[1]["head"]["sha"]
    fake.checks[sha].append({"name": "compile", "status": "completed", "conclusion": "success", "id": 6, "output": {"annotations_count": 2}})
    fake.annotations[6] = [_warning("src/main/java/be/x/WithClockProcessor.java", 12, "unchecked call"),
                           _warning("src/main/java/be/x/OldCode.java", 5, "old warning")]
    out = call("follow-up", {"prNumber": 1})
    assert out["state"] == "needs-fix" and "WithClockProcessor.java:12" in out["reason"] and "OldCode" not in out["reason"]


def test_follow_up_says_stalled_when_the_checks_fail_the_same_way_on_the_same_commit(env):
    from test_cilog import ASSERTION_LOG

    call, rec, remote, fake, sleeps, services = env
    sha = _failing_ci(env, ASSERTION_LOG)
    first = call("follow-up", {"prNumber": 1})
    assert first["ciSha"] == sha and first["stalled"] is False
    again = call("follow-up", {"prNumber": 1})  # the worker's round made no commit
    assert again["stalled"] is True
    fake.job_logs[91] = ASSERTION_LOG.replace("<500>", "<501>")  # a different report on the same commit: still progress to look at
    assert call("follow-up", {"prNumber": 1})["stalled"] is False


def test_follow_up_never_reruns_when_github_refuses(env):
    from test_cilog import CONTAINER_LOG

    call, rec, remote, fake, sleeps, services = env
    _failing_ci(env, CONTAINER_LOG)
    services.github.rerun_job = lambda job: (_ for _ in ()).throw(__import__("factory.github").github.GitHubError(403, "Resource not accessible"))
    out = call("follow-up", {"prNumber": 1})
    assert out["state"] == "needs-fix" and "Container startup failed" in out["reason"]
