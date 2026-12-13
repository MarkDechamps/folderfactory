"""Characterization tests for built-in branches that had none: PR follow-up edge cases, warm-up, builds without results, the local runner."""

from pathlib import Path

from factory.builtins import RunnerResult, UnsafeLocalRunner

from test_builtins import TICKET, env, make_green, setup  # noqa: F401  (env is a fixture)


def _open_pr(call, rec, fake):
    ws, repo, red = make_green(call, rec)
    ver = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET})
    call("open-pr", {"workspace": ws, "ticket": TICKET, "evidence": ver["evidence"]}, {"base": "main"})
    sha = fake.prs[1]["head"]["sha"]
    fake.checks[sha] = [{"name": "ci", "status": "completed", "conclusion": "success"}]
    return ws


def test_follow_up_waits_while_github_works_out_mergeability(env):
    call, rec, remote, fake, sleeps, services = env
    _open_pr(call, rec, fake)
    fake.prs[1]["mergeable"] = None

    def settle(seconds):
        sleeps.append(seconds)
        fake.prs[1]["mergeable"] = True

    services.sleep = settle
    assert call("follow-up", {"prNumber": 1})["state"] == "ready" and sleeps == [1]


def test_follow_up_gives_up_waiting_for_mergeability_on_the_last_poll(env):
    call, rec, remote, fake, sleeps, services = env
    _open_pr(call, rec, fake)
    fake.prs[1]["mergeable"] = None
    assert call("follow-up", {"prNumber": 1})["state"] == "ready" and len(sleeps) == 2  # max_polls is 3: the last answer is taken as it is


def test_follow_up_conflict_without_a_workspace_uses_the_pr_base_and_adds_no_note(env):
    call, rec, remote, fake, sleeps, services = env
    _open_pr(call, rec, fake)
    fake.prs[1]["mergeable"], fake.prs[1]["mergeable_state"] = False, "dirty"
    out = call("follow-up", {"prNumber": 1})
    assert out["state"] == "needs-fix" and "git merge origin/main" in out["reason"] and "could not refresh" not in out["reason"]


def test_follow_up_conflict_still_goes_to_the_fix_loop_when_the_base_cannot_be_refreshed(env):
    call, rec, remote, fake, sleeps, services = env
    _open_pr(call, rec, fake)
    fake.prs[1]["mergeable"], fake.prs[1]["mergeable_state"] = False, "dirty"
    out = call("follow-up", {"prNumber": 1, "workspace": {"repo": "/nowhere/at/all", "base": "main"}})
    assert out["state"] == "needs-fix" and "(The factory could not refresh origin/main:" in out["reason"]


class _NoResults:
    def run(self, repo, command, junit_glob, timeout=900):
        return RunnerResult(1, [], "COMPILATION ERROR in App.java")


def test_a_build_without_test_results_fails_red_check_and_verify_with_the_build_output(env):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    services.runner = _NoResults()
    red = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1"]})
    assert red["verdict"] == "fail" and "no test results" in red["reason"] and "COMPILATION ERROR" in red["reason"]
    ver = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1"], "ticket": TICKET})
    assert ver["verdict"] == "fail" and "AC-1: untested" in ver["reason"] and "no test results were produced" in ver["reason"]
    # "exited with N" is only added when nothing more specific explains the failure
    assert "exited with" not in ver["reason"]


def test_a_repeated_red_check_with_the_same_complaint_is_marked_stalled(env):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    services.runner = _NoResults()
    first = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1"]})
    att = rec.start_attempt("red-check", implementation="builtin")  # the engine records each result under the node's own name
    rec.finish_attempt(att, "succeeded", outputs=first)
    again = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1"]})
    assert first["stalled"] is False and again["stalled"] is True and again["redSha"] == first["redSha"]


def test_warm_up_runs_in_the_runner_and_its_log_is_kept(env):
    call, rec, remote, fake, sleeps, services = env
    rec.run["inputs"]["project"]["warmCommand"] = ["python3", "-c", "print('warmed')"]
    setup(call, rec)
    log = (rec.dir / "artifacts" / "warm.log").read_text()
    assert log.startswith("exit 0") and "warmed" in log


def test_a_failing_warm_up_never_fails_the_run(env):
    call, rec, remote, fake, sleeps, services = env
    rec.run["inputs"]["project"]["warmCommand"] = ["x"]

    class Broken:
        def run(self, *a, **k):
            raise RuntimeError("no docker")

    services.runner = Broken()
    assert "workspace" in call("setup-workspace", {"ticket": TICKET, "project": rec.run["inputs"]["project"]})
    assert (rec.dir / "artifacts" / "warm.log").read_text() == "warm-up failed: no docker\n"


def test_the_local_runner_clears_old_results_and_returns_the_output_tail(tmp_path):
    (tmp_path / "junit.xml").write_text("old")
    res = UnsafeLocalRunner().run(tmp_path, ["python3", "-c", "import sys; print('out'); sys.stderr.write('err'); sys.exit(3)"], "junit.xml")
    assert res.exit_code == 3 and res.junit_files == [] and "out" in res.output and "err" in res.output


# ---- tests marked with @Tag only (the report shows plain method names) ------------------------------------------------------------------

JAVA_TEST = '''package io.x;
class RoundsTest {
    @org.junit.jupiter.api.Test
    @org.junit.jupiter.api.Tag("AC-1")
    void rejectsZeroRounds() { }
}
'''
REPORT = ('<testsuite><testcase name="rejectsZeroRounds" classname="io.x.RoundsTest">%s</testcase></testsuite>')


class _Report:
    """A runner whose Maven report names the test by its method only."""

    def __init__(self, repo_xml, body=""):
        repo_xml.write_text(REPORT % body)
        self.xml, self.body = repo_xml, body

    def run(self, repo, command, junit_glob, timeout=900):
        return RunnerResult(0, [self.xml], "")


def _commit_java_test(ws):
    repo = Path(ws["repo"])
    d = repo / "src/test/java/io/x"
    d.mkdir(parents=True, exist_ok=True)
    (d / "RoundsTest.java").write_text(JAVA_TEST)
    from toy import commit_all
    commit_all(repo, "add Java test")


def test_a_test_marked_only_with_a_tag_counts_for_its_criterion(env, tmp_path):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    _commit_java_test(ws)
    services.runner = _Report(tmp_path / "report.xml", body="<failure message='boom'/>")
    red = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1"]})
    assert red["verdict"] == "pass" and red["reason"] == ""  # AC-1 has a test, and it fails on its assertion: that is a proper red


def test_without_any_mark_the_message_says_what_to_do(env, tmp_path):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    repo = Path(ws["repo"])
    d = repo / "src/test/java/io/x"
    d.mkdir(parents=True)
    (d / "RoundsTest.java").write_text(JAVA_TEST.replace('@org.junit.jupiter.api.Tag("AC-1")', ""))
    from toy import commit_all
    commit_all(repo, "add unmarked Java test")
    services.runner = _Report(tmp_path / "report.xml", body="<failure message='boom'/>")
    red = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1"]})
    assert red["verdict"] == "fail" and "AC-1 has no test marked with its id" in red["reason"]


# ---- characterization tickets: the plan says the behaviour already exists, so the tests are expected to pass ---------------------------------

def _java_report(tmp_path, body):
    return _Report(tmp_path / "report.xml", body=body)


def test_when_the_plan_says_the_behaviour_exists_passing_tests_are_the_proof(env, tmp_path):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    _commit_java_test(ws)
    services.runner = _java_report(tmp_path, "")  # the test passes
    normal = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1"]})
    assert normal["verdict"] == "fail" and "did not fail on the baseline" in normal["reason"]
    pinned = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1"], "characterization": True})
    assert pinned["verdict"] == "pass" and pinned["reason"] == "" and pinned["redSha"] == normal["redSha"]


def test_a_characterization_test_that_fails_means_the_behaviour_is_not_there(env, tmp_path):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    _commit_java_test(ws)
    services.runner = _java_report(tmp_path, "<failure message='boom'/>")
    out = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1"], "characterization": True})
    assert out["verdict"] == "fail" and "the plan says this behaviour already exists" in out["reason"] and "rejectsZeroRounds (failed)" in out["reason"]


def test_a_characterization_criterion_still_needs_a_test(env, tmp_path):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    _commit_java_test(ws)
    services.runner = _java_report(tmp_path, "")
    out = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "characterization": True})
    assert out["verdict"] == "fail" and out["reason"].startswith("AC-2 has no test marked with its id") and "AC-1 has" not in out["reason"]


def test_a_build_without_results_fails_a_characterization_check_too(env):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    services.runner = _NoResults()
    out = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1"], "characterization": True})
    assert out["verdict"] == "fail" and "no test results" in out["reason"]


# ---- a test that passed on the baseline and fails now is a regression, even when the build exits with 0 ---------------------------------------

TWO = ('<testsuite><testcase name="rejectsZeroRounds" classname="io.x.RoundsTest">%s</testcase>'
       '<testcase name="oldRule" classname="io.x.OldTest">%s</testcase></testsuite>')


class _Two:
    def __init__(self, xml):
        self.xml = xml

    def run(self, repo, command, junit_glob, timeout=900):
        return RunnerResult(0, [self.xml], "")  # exit code 0, as with -Dmaven.test.failure.ignore=true


def test_a_test_that_passed_before_and_fails_now_fails_the_verify_step(env, tmp_path):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    _commit_java_test(ws)
    xml = tmp_path / "r.xml"
    services.runner = _Two(xml)
    xml.write_text(TWO % ("<failure message='red'/>", ""))  # red check: the new test fails, the old one passes
    assert call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1"]})["verdict"] == "pass"
    xml.write_text(TWO % ("", "<failure message='broken'/>"))  # after the change: the new test passes, the old one broke
    out = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1"], "ticket": TICKET})
    assert out["verdict"] == "fail" and "1 test that passed before this change now fail: io.x.OldTest.oldRule" in out["reason"]
    xml.write_text(TWO % ("", ""))
    assert call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1"], "ticket": TICKET})["verdict"] == "pass"


def test_a_test_that_already_failed_on_the_baseline_is_not_blamed_on_the_change(env, tmp_path):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    _commit_java_test(ws)
    xml = tmp_path / "r.xml"
    services.runner = _Two(xml)
    xml.write_text(TWO % ("<failure message='red'/>", "<failure message='old'/>"))
    call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1"]})
    xml.write_text(TWO % ("", "<failure message='old'/>"))
    assert call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1"], "ticket": TICKET})["verdict"] == "pass"
