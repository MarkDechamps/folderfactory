"""Characterization tests for built-in branches that had none: PR follow-up edge cases, warm-up, builds without results, the local runner."""

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from factory.builtins import ContainerRunner, RunnerResult, UnsafeLocalRunner
from factory.sandbox import Profile
from factory.evidence import Case, build_trace_matrix, render_comment, render_pr_body
from factory.github import GitHubError

from test_builtins import TICKET, env, make_green, setup  # noqa: F401  (env is a fixture)
from toy import commit_all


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


def test_follow_up_keeps_watching_when_github_is_briefly_down(env):
    call, rec, remote, fake, sleeps, services = env
    _open_pr(call, rec, fake)
    fake.fail_next = [503] * 4  # more than the client's own retries: the step itself sees the error
    assert call("follow-up", {"prNumber": 1})["state"] == "ready" and sleeps == [1]


def test_follow_up_gives_up_when_github_is_still_down_on_the_last_look(env):
    call, rec, remote, fake, sleeps, services = env
    _open_pr(call, rec, fake)
    fake.fail_next = [503] * 12  # every look of the three
    with pytest.raises(GitHubError) as e:
        call("follow-up", {"prNumber": 1})
    assert e.value.status == 503 and len(sleeps) == 2


def test_follow_up_does_not_wait_out_an_error_that_will_not_go_away(env):
    call, rec, remote, fake, sleeps, services = env
    _open_pr(call, rec, fake)
    fake.fail_next = [404]
    with pytest.raises(GitHubError) as e:
        call("follow-up", {"prNumber": 1})
    assert e.value.status == 404 and sleeps == []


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
    assert red["verdict"] == "fail" and "AC-1 has no test linked to it" in red["reason"]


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
    assert out["verdict"] == "fail" and "the plan says this behaviour already works" in out["reason"] and "dispute" in out["reason"] and "rejectsZeroRounds (failed)" in out["reason"]


def test_a_characterization_criterion_still_needs_a_test(env, tmp_path):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    _commit_java_test(ws)
    services.runner = _java_report(tmp_path, "")
    out = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "characterization": True})
    assert out["verdict"] == "fail" and out["reason"].startswith("AC-2 has no test linked to it") and "AC-1 has" not in out["reason"]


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
    (Path(ws["repo"]) / "fix.txt").write_text("the fix\n")
    commit_all(Path(ws["repo"]), "fix the old rule")  # a new commit: results of the same commit would be reused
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


# ---- remarks people write on the pull request ------------------------------------------------------------------------------------------

def _person(login="alice"):
    return {"login": login, "type": "User"}


def _inline(cid, body, review, at, login="alice", path="calc.py", commit="c0", **extra):
    return {"id": cid, "body": body, "user": _person(login), "html_url": f"https://gh/l{cid}", "path": path, "line": 3,
            "pull_request_review_id": review, "original_commit_id": commit, "created_at": at, **extra}


def _review(rid, state, at, body="", login="alice"):
    return {"id": rid, "body": body, "state": state, "user": _person(login), "html_url": f"https://gh/r{rid}", "submitted_at": at}


class _Ask:
    """A read-only AI that answers PR remarks: records what it was asked, answers what the test gives it."""

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def __call__(self, run_id, prompt, workspace=None):
        self.calls.append((prompt, workspace))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_a_review_that_asks_for_changes_hands_the_whole_conversation_to_the_agent(env):
    call, rec, remote, fake, sleeps, services = env
    _open_pr(call, rec, fake)
    fake.reviews[1] = [_review(40, "COMMENTED", "2026-12-14T10:00:00Z"),
                       _review(41, "CHANGES_REQUESTED", "2026-12-14T10:02:00Z", "Please rename it.", login="bob")]
    fake.review_comments[1] = [_inline(4, "Is this name right?", 40, "2026-12-14T10:00:00Z")]
    fake.issues[1]["comments"].append({"id": 7, "body": "I think rounds is better.", "user": _person("bob"), "html_url": "https://gh/c7",
                                       "created_at": "2026-12-14T10:01:00Z"})
    out = call("follow-up", {"prNumber": 1, "seenRemarks": ["l4"]})  # l4 was answered before: it is still part of the conversation
    assert out["state"] == "needs-fix" and [r["id"] for r in out["reviewRemarks"]] == ["c7", "r41"]
    assert out["seenRemarks"] == ["l4", "c7", "r41"]
    assert "@bob asked for changes" in out["reason"] and "Is this name right?" in out["reason"] and "id l4," in out["reason"]
    assert "id c7 NEW" in out["reason"] and "id r41 NEW" in out["reason"] and "Please rename it." in out["reason"]
    assert "needs_input" in out["reason"] and "who asked for it" in out["reason"] and "remarkAnswers" in out["reason"]

    after = {"prNumber": 1, "seenRemarks": out["seenRemarks"], "reviewRemarks": out["reviewRemarks"], "summary": "Renamed it.", "headSha": "abcdef123"}
    again = call("follow-up", after)
    assert again["state"] == "ready" and again["reviewRemarks"] == []  # a handled review does not start a second round
    call("follow-up", after)  # the step repeated (a crash, a retry): still one answer
    [answer] = [c["body"] for c in fake.issues[1]["comments"] if "<!-- factory:" in c["body"]]
    assert "@bob: https://gh/c7" in answer and "Renamed it." in answer and "abcdef1" in answer and "Request changes" in answer


def test_a_remark_without_a_change_request_gets_an_answer_and_changes_no_code(env):
    call, rec, remote, fake, sleeps, services = env
    ws = _open_pr(call, rec, fake)
    services.ask = _Ask('Here: [{"id": "l5", "answer": "The name follows the glossary."}, {"id": "c7", "answer": "Yes, it is tested."}, '
                        '{"id": "c8", "answer": ""}]')
    fake.reviews[1] = [_review(50, "COMMENTED", "2026-12-14T10:00:00Z")]
    fake.review_comments[1] = [_inline(5, "Why this name?", 50, "2026-12-14T10:00:00Z")]
    fake.issues[1]["comments"] += [{"id": 7, "body": "Is the empty case tested?", "user": _person("bob"), "html_url": "https://gh/c7",
                                    "created_at": "2026-12-14T10:01:00Z"},
                                   {"id": 8, "body": "@bob let's talk about it tomorrow.", "user": _person(), "html_url": "https://gh/c8",
                                    "created_at": "2026-12-14T10:02:00Z"}]
    out = call("follow-up", {"prNumber": 1, "workspace": ws})
    assert out["state"] == "ready" and out["reviewRemarks"] == [] and set(out["seenRemarks"]) == {"l5", "c7", "c8"}
    [(prompt, workspace)] = services.ask.calls
    assert workspace == ws["repo"] and "Why this name?" in prompt and "Request changes" in prompt and "leave its answer empty" in prompt
    [thread] = [c["body"] for c in fake.review_comments[1] if c.get("in_reply_to_id") == 5]
    assert "The name follows the glossary." in thread and "changed no code" in thread and "*Request changes*" in thread
    [loose] = [c["body"] for c in fake.issues[1]["comments"] if "<!-- factory:answers" in c["body"]]
    assert "@bob (https://gh/c7): Yes, it is tested." in loose and "c8)" not in loose  # nothing to answer: no answer
    assert fake.resolved == set()  # an answer never closes a thread
    assert call("follow-up", {"prNumber": 1})["state"] == "ready" and len(services.ask.calls) == 1  # answered once, also without seenRemarks


def test_without_the_ai_a_remark_without_a_change_request_is_left_alone(env):
    call, rec, remote, fake, sleeps, services = env
    _open_pr(call, rec, fake)
    fake.issues[1]["comments"].append({"id": 7, "body": "Nice.", "user": _person(), "html_url": "https://gh/c7", "created_at": "2026-12-14T10:01:00Z"})
    assert call("follow-up", {"prNumber": 1})["state"] == "ready"


def test_an_answer_that_fails_is_tried_again_and_given_up_after_three_tries(env):
    call, rec, remote, fake, sleeps, services = env
    _open_pr(call, rec, fake)
    services.ask = _Ask(RuntimeError("the AI took too long to answer"))
    fake.issues[1]["comments"].append({"id": 7, "body": "Why?", "user": _person(), "html_url": "https://gh/c7", "created_at": "2026-12-14T10:01:00Z"})
    for _ in range(4):
        assert call("follow-up", {"prNumber": 1})["state"] == "ready"
    assert len(services.ask.calls) == 3


def _fix_round(call, rec, fake, ws, comments):
    """A review asks for changes on the inline ``comments``; then the fix commit changes calc.py. Returns the follow-up's output and the commit."""
    repo = Path(ws["repo"])
    before = git_head(repo)
    fake.reviews[1] = [_review(60, "CHANGES_REQUESTED", "2026-12-14T10:00:00Z", "See my comments.")]
    fake.review_comments[1] = [{**c, "original_commit_id": before} for c in comments]
    out = call("follow-up", {"prNumber": 1, "workspace": ws})
    assert out["state"] == "needs-fix"
    (repo / "calc.py").write_text((repo / "calc.py").read_text() + "\n# renamed\n")
    return out, commit_all(repo, "rename")


def git_head(repo):
    from factory.workspace import git
    return git(repo, "rev-parse", "HEAD")


def test_a_thread_is_closed_only_when_the_fix_changed_the_remarks_file(env):
    call, rec, remote, fake, sleeps, services = env
    ws = _open_pr(call, rec, fake)
    out, sha = _fix_round(call, rec, fake, ws, [
        _inline(5, "Rename this.", 60, "2026-12-14T10:00:00Z"),
        _inline(6, "Add a note to the README.", 60, "2026-12-14T10:00:01Z", path="README.md"),
        _inline(7, "Use a record here.", 60, "2026-12-14T10:00:02Z"),
        _inline(8, "And the other one too.", 60, "2026-12-14T10:00:03Z", in_reply_to_id=5)])
    answers = [{"id": "l5", "applied": True, "answer": "Renamed."},
               {"id": "l6", "applied": True, "answer": "The README already says it."},
               {"id": "l7", "applied": False, "answer": "A record cannot extend the base class this uses."},
               {"id": "l8", "applied": True, "answer": "Renamed that one as well."},
               {"id": "l99", "applied": True, "answer": "A remark that does not exist."}]
    after = {"prNumber": 1, "workspace": ws, "seenRemarks": out["seenRemarks"], "reviewRemarks": out["reviewRemarks"], "summary": "Done.",
             "remarkAnswers": answers, "headSha": sha}
    assert call("follow-up", after)["state"] == "ready"  # the factory's own replies are not new remarks
    call("follow-up", after)  # repeated step: still one reply per remark
    replies = [(c["in_reply_to_id"], c["body"]) for c in fake.review_comments[1] if c.get("in_reply_to_id") and "factory:" in c["body"]]
    assert len(replies) == 4 and [b for i, b in replies if "remark=l8" in b and i == 5]  # a reply goes into the thread it belongs to
    body = dict((b.split("remark=")[1].split()[0], b) for _, b in replies)
    assert "the thread is closed" in body["l5"] and "stays open" in body["l6"] and "changed nothing" in body["l7"]
    assert fake.resolved == {5}  # README.md did not change: that thread stays open; the rejected one stays open too


def test_a_thread_reply_that_github_refuses_does_not_stop_the_follow_up(env):
    call, rec, remote, fake, sleeps, services = env
    ws = _open_pr(call, rec, fake)
    out, sha = _fix_round(call, rec, fake, ws, [_inline(5, "Rename it.", 60, "2026-12-14T10:00:00Z")])
    after = {"prNumber": 1, "workspace": ws, "seenRemarks": out["seenRemarks"], "reviewRemarks": out["reviewRemarks"], "summary": "1. Renamed.",
             "remarkAnswers": [{"id": "l5", "applied": True, "answer": "Renamed."}], "headSha": sha}
    real = fake._graphql
    fake._graphql = lambda body: (200, {"errors": [{"message": "Resource not accessible by integration"}]})
    try:
        assert call("follow-up", after)["state"] == "ready"
    finally:
        fake._graphql = real
    assert fake.resolved == set() and any(c.get("in_reply_to_id") == 5 for c in fake.review_comments[1])


def test_a_run_whose_flow_does_not_pass_seen_remarks_still_hands_a_review_over_only_once(env):
    # flows saved before remark tracking call the PR step with prNumber alone: the step reads what it saw from the Run itself
    call, rec, remote, fake, sleeps, services = env
    _open_pr(call, rec, fake)
    fake.reviews[1] = [_review(60, "CHANGES_REQUESTED", "2026-12-14T10:00:00Z", "Rename it.")]
    out = call("follow-up", {"prNumber": 1})
    assert out["state"] == "needs-fix"
    saved = rec.dir / "nodes" / "follow-up" / "1" / "outputs"
    saved.mkdir(parents=True)
    (saved / "seenRemarks.json").write_text(json.dumps(out["seenRemarks"]))
    assert call("follow-up", {"prNumber": 1})["state"] == "ready"


def test_the_conversation_leaves_out_bots_and_empty_texts_and_marks_the_factorys_own(env):
    call, rec, remote, fake, sleeps, services = env
    _open_pr(call, rec, fake)
    fake.issues[1]["comments"] += [{"id": 1, "body": "Deployed preview.", "user": {"login": "ci", "type": "Bot"}},
                                   {"id": 2, "body": "<!-- factory:remarks run=r1 ids=x -->\nDone.", "user": _person("factory"),
                                    "created_at": "2026-12-14T08:00:00Z"}]
    fake.reviews[1] = [_review(3, "APPROVED", "2026-12-14T08:30:00Z"),
                       {"id": 4, "body": "draft words", "state": "PENDING", "user": _person()},
                       _review(6, "CHANGES_REQUESTED", "2026-12-14T09:00:00Z", login="bob")]  # no text, but it asks for changes
    got = services.github.pr_remarks(1)
    assert [(r["id"], r["byFactory"], r["state"]) for r in got] == [("c2", True, None), ("r6", False, "CHANGES_REQUESTED")]


def test_the_guard_lets_a_reviewer_remark_change_an_acceptance_test(env):
    call, rec, remote, fake, sleeps, services = env
    ws, repo, red = make_green(call, rec)
    test = repo / "test_calc.py"
    test.write_text(test.read_text().replace("assert add(2, 3) == 5", "assert add(2, 3) == 5 and add(3, 2) == 5"))
    commit_all(repo, "test: as asked by @alice in https://gh/r5")
    assert call("test-guard", {"workspace": ws, "redSha": red})["verdict"] == "fail"
    assert call("test-guard", {"workspace": ws, "redSha": red, "reviewRemarks": [{"id": "l5"}]})["verdict"] == "pass"


def test_the_pull_request_description_is_written_for_people(env):
    call, rec, remote, fake, sleeps, services = env
    _open_pr(call, rec, fake)
    body = fake.prs[1]["body"]
    people, engineer = body.split("#### For the engineer")
    assert "**What the ticket asks:** Add numbers." in people and "**How it is proven:**" in people and "submit a review with *Request changes*" in people
    assert "factory-run: r1" in engineer and "r1" not in people


# ---- how each criterion is proven: new behaviour, already works, or only the code review can see it ------------------------------------------

def test_each_criterion_is_checked_by_its_own_proof_kind(env, tmp_path):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    _commit_java_test(ws)
    services.runner = _java_report(tmp_path, "<failure message='boom'/>")  # the AC-1 test fails today: proper red for new behaviour
    both = {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"]}
    assert call("red-check", both)["reason"].startswith("AC-2 has no test linked to it")
    out = call("red-check", {**both, "proofKinds": {"AC-1": "change", "AC-2": "review"}})
    assert out["verdict"] == "pass", out["reason"]  # nothing a test can observe: the code review confirms AC-2
    pinned = call("red-check", {**both, "proofKinds": {"AC-1": "guard", "AC-2": "review"}})
    assert pinned["verdict"] == "fail" and "already works" in pinned["reason"]


def test_verify_counts_a_review_criterion_as_done_and_says_so(env, tmp_path):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    _commit_java_test(ws)
    services.runner = _java_report(tmp_path, "")  # the AC-1 test passes
    out = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET, "proofKinds": {"AC-2": "review"}})
    assert out["verdict"] == "pass", out["reason"]
    trace = json.loads((Path(out["evidence"]) / "trace.json").read_text())
    assert [(r["criterion"], r["verdict"]) for r in trace["rows"]] == [("AC-1", "pass"), ("AC-2", "review")]
    assert "1 by the code review" in render_comment("r1", "LIAP-1", trace) and "code review confirmed it" in render_pr_body("r1", "t", "", trace)


def test_the_pull_request_says_in_words_what_each_criterion_asks():
    trace = build_trace_matrix(["AC-1: A user can add two numbers.", "AC-2"], [Case("T", "t", "passed", ["AC-1"])])
    body = render_pr_body("r1", "Add numbers", "", trace)
    assert "**AC-1, proven (1 test passes):** A user can add two numbers." in body and "**AC-2**: not proven" in body


def test_a_check_that_repeats_itself_on_the_same_commit_is_marked_stalled(env):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    services.runner = _NoResults()
    first = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1"], "ticket": TICKET})
    again = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1"], "ticket": TICKET})
    assert first["stalled"] is False and again["stalled"] is True and again["checkedSha"] == first["checkedSha"]


def test_a_senior_check_can_exempt_one_locked_test_file_with_a_reason(env):
    call, rec, remote, fake, sleeps, services = env
    ws, repo, red = make_green(call, rec)
    test = repo / "test_calc.py"
    test.write_text(test.read_text().replace("assert add(2, 3) == 5", "assert add(2, 3) == 5 and add(3, 2) == 5"))
    commit_all(repo, "test: the criterion needs this")
    waiver = {"rule": "guard", "path": "test_calc.py", "why": "AC-1 makes the old expectation false"}
    assert call("test-guard", {"workspace": ws, "redSha": red, "waivers": [{**waiver, "why": ""}]})["verdict"] == "fail"  # no reason, no waiver
    assert call("test-guard", {"workspace": ws, "redSha": red, "waivers": [waiver]})["verdict"] == "pass"


def test_the_pull_request_lists_what_the_senior_check_decided(env):
    call, rec, *_ = env
    body = render_pr_body("r1", "Add numbers", "", {"rows": [], "summary": {"pass": 0, "review": 0, "ok": False}},
                          ["AC-2 already works, so its test passes before the change."])
    assert "Decisions the factory took" in body and "AC-2 already works" in body


def test_the_same_commit_is_not_built_twice_unless_a_senior_check_asks_for_it(env, tmp_path):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    _commit_java_test(ws)
    xml = tmp_path / "r.xml"
    runs = []

    class Counting(_Two):
        def run(self, repo, cmd, junit_glob, timeout=900):
            runs.append(cmd)
            return super().run(repo, cmd, junit_glob, timeout)

    services.runner = Counting(xml)
    xml.write_text(TWO % ("<failure message='red'/>", ""))
    inputs = {"workspace": ws, "acceptanceCriteria": ["AC-1"]}
    first = call("red-check", inputs)
    assert call("red-check", inputs) == first and len(runs) == 1  # same commit, same command: the results are read again
    judged = rec.dir / "nodes" / "judge-tests" / "1" / "outputs"
    judged.mkdir(parents=True)
    (judged / "rerunTests.json").write_text("true")  # a flaky failure: the senior check wants a real run
    call("red-check", inputs)
    assert len(runs) == 2
    call("red-check", inputs)
    assert len(runs) == 2  # the request was for one run, made after the results it distrusted
    (Path(ws["repo"]) / "more.txt").write_text("x\n")
    commit_all(Path(ws["repo"]), "another commit")
    call("red-check", inputs)
    assert len(runs) == 3


def test_a_criterion_the_test_map_links_to_no_test_fails_without_a_build(env, tmp_path):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    repo = Path(ws["repo"])
    (repo / "src/test/java/io/x").mkdir(parents=True)
    (repo / "src/test/java/io/x/RoundsTest.java").write_text(JAVA_TEST.replace('    @org.junit.jupiter.api.Tag("AC-1")\n', ""))
    commit_all(repo, "tests without criterion marks, as the test map wants them")
    runs = []

    class Never:
        def run(self, repo, cmd, junit_glob, timeout=900):
            runs.append(cmd)
            raise AssertionError("no build expected")

    services.runner = Never()
    out = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET,
                             "testMap": {"AC-1": ["RoundsTest.rejectsZeroRounds"]}})
    assert out["verdict"] == "fail" and out["reason"].startswith("AC-2 has no test linked to it") and runs == []


KAFKA_DID_NOT_START = ('<testsuite><testcase name="consumes" classname="io.x.ConsumingCustomerUpdatesTest">'
                       '<error message="Container startup failed for image apache/kafka-native:4.2.2" '
                       'type="org.testcontainers.containers.ContainerLaunchException">org.testcontainers.containers.ContainerLaunchException: '
                       'Container startup failed\nCaused by: java.lang.IllegalStateException: Wait strategy failed. Container exited with code 1'
                       '</error></testcase></testsuite>')


class _Scripted:
    """A runner that returns the given results and counts the real runs."""

    def __init__(self, exit_code, files, output=""):
        self.exit_code, self.files, self.output, self.runs = exit_code, files, output, 0

    def run(self, repo, command, junit_glob, timeout=900):
        self.runs += 1
        return RunnerResult(self.exit_code, self.files, self.output)


def _twice(env, runner):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    _commit_java_test(ws)
    services.runner = runner
    inputs = {"workspace": ws, "acceptanceCriteria": ["AC-1"]}
    call("red-check", inputs)
    return call("red-check", inputs)


def test_a_container_that_did_not_start_is_built_again_and_not_replayed(env, tmp_path):
    xml = tmp_path / "r.xml"
    xml.write_text(KAFKA_DID_NOT_START)
    runner = _Scripted(1, [xml], "[ERROR] ConsumingCustomerUpdatesTest » ContainerLaunch Container startup failed")
    _twice(env, runner)
    assert runner.runs == 2


def test_network_trouble_in_the_build_output_is_built_again(env, tmp_path):
    xml = tmp_path / "r.xml"
    xml.write_text(REPORT % "<failure message='red'/>")
    runner = _Scripted(1, [xml], "[ERROR] Could not transfer artifact org.x:y:1.0 from/to central: Connection reset")
    _twice(env, runner)
    assert runner.runs == 2


def test_a_run_that_was_cut_off_is_built_again(env):
    runner = _Scripted(124, [], "timed out after 900s")
    _twice(env, runner)
    assert runner.runs == 2


def test_a_failed_build_without_results_or_a_compile_error_is_built_again(env):
    runner = _Scripted(1, [], "[ERROR] something went wrong before any test ran")
    _twice(env, runner)
    assert runner.runs == 2


def test_an_assertion_failure_is_reused_and_a_passing_red_check_says_nothing_about_it(env, tmp_path):
    xml = tmp_path / "r.xml"
    xml.write_text(REPORT % "<failure message='expected 1 but was 2' type='org.opentest4j.AssertionFailedError'/>")
    runner = _Scripted(1, [xml], "[ERROR] Tests run: 1, Failures: 1")
    out = _twice(env, runner)
    assert runner.runs == 1 and out["verdict"] == "pass" and out["reason"] == ""


def test_a_compile_error_is_reused_and_the_reason_says_from_when(env):
    compile_error = _Scripted(1, [], "[ERROR] COMPILATION ERROR : App.java cannot find symbol")
    call, rec, *_ = env
    out = _twice(env, compile_error)
    assert compile_error.runs == 1
    assert "The tests were not run again: these are the results of the run of" in out["reason"] and "UTC" in out["reason"]
    assert "not run again: reused from" in (rec.dir / "artifacts" / "test-output.log").read_text()


def test_a_persons_answer_to_any_question_makes_the_next_check_run_for_real(env, tmp_path):
    call, rec, remote, fake, sleeps, services = env
    ws = setup(call, rec)
    _commit_java_test(ws)
    xml = tmp_path / "r.xml"
    xml.write_text(REPORT % "<failure message='red'/>")
    runner = services.runner = _Scripted(1, [xml])
    inputs = {"workspace": ws, "acceptanceCriteria": ["AC-1"]}
    call("red-check", inputs)
    gates = rec.dir / "gates"
    gates.mkdir(exist_ok=True)
    later = (datetime.now(timezone.utc) + timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    (gates / "verify-1-blocked1.json").write_text(json.dumps({"status": "answered", "auto": True, "answeredAt": later}))
    call("red-check", inputs)
    assert runner.runs == 1  # the factory sending a step back by itself is not a person's decision
    (gates / "escalate-1.json").write_text(json.dumps({"status": "answered", "answer": {"decision": "retry"}, "answeredAt": later}))
    call("red-check", inputs)
    assert runner.runs == 2


def test_test_runs_through_the_shared_test_docker_daemon_take_turns(tmp_path):
    log = tmp_path / "log"
    docker = tmp_path / "docker"
    docker.write_text(f"#!/bin/sh\necho start >> {log}\nsleep 0.3\necho end >> {log}\n")
    docker.chmod(0o755)
    repo = tmp_path / "repo"
    repo.mkdir()
    runner = ContainerRunner("img", profile=Profile(name="runner", network="net", docker_host="fx-net-docker"), docker=str(docker))
    threads = [threading.Thread(target=runner.run, args=(repo, ["true"], "junit.xml")) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert log.read_text().split() == ["start", "end", "start", "end"]


def test_a_decision_the_senior_check_repeats_is_listed_once_with_its_latest_words():
    from factory import runcontext

    class Rec:
        runs = [("judge", 1, "t1", "Flaky test, run again."), ("review", 1, "t2", None), ("judge", 2, "t3", "Flaky again, run again."),
                ("judge", 3, "t4", "Still flaky, a person should look."), ("other-judge", 1, "t5", "AC-2 already works.")]

        def attempts(self, node):
            return [{"node": n, "number": k, "finishedAt": t, "status": "succeeded"} for n, k, t, _ in self.runs if n == node]

        def read_outputs(self, node, number):
            j = next(j for n, k, _, j in self.runs if (n, k) == (node, number))
            return {"decision": "recheck", "judgment": j} if j else {"verdict": "pass"}

    flow = {"nodes": [{"id": "judge"}, {"id": "review"}, {"id": "other-judge"}]}
    assert runcontext.decisions(Rec(), flow) == ["Still flaky, a person should look.", "AC-2 already works."]
