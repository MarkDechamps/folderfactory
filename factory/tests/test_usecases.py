"""The use cases on their own: no web server, errors as types, time and GitHub injected."""

import json
import threading

import pytest

from factory.runrecord import Fs, RunRecord
from factory.usecases import errors
from factory.usecases.inbox import AnswerInboxItem, AskAboutInboxItem
from factory.usecases.issues import ListIssues, PickIssue, ScoutTechDebt
from factory.usecases.merge import CheckMerge
from factory.usecases.runs import ResumeRun, StopRun, check_identifier, find_run
from factory.usecases.settings import ChangeSettings, GetSettings

from test_server import _B, _Gh, _Intake, ask_flow


class Scheduler:
    def __init__(self, active=()):
        self.woken, self.cancelled, self.active = 0, [], set(active)

    def wake(self):
        self.woken += 1

    def is_active(self, d):
        return str(d) in self.active

    def cancel(self, d, run_id):
        self.cancelled.append(run_id)


def make_run(tmp_path, ticket="gh-1", run_id="r1"):
    return RunRecord.create(tmp_path / "runs", ticket=ticket, run_id=run_id, flow=ask_flow(), fs=Fs(fsync=False))


def test_identifiers_cannot_leave_the_runs_folder(tmp_path):
    for bad in ("..", "../x", "a/b", ".hidden", ""):
        with pytest.raises(errors.Malformed):
            check_identifier(bad)
    with pytest.raises(errors.NotFound):
        find_run(tmp_path / "runs", "gh-1", "nope")


def test_stop_and_resume_follow_the_state_of_the_run(tmp_path):
    rec = make_run(tmp_path)
    sched = Scheduler()
    with pytest.raises(errors.Conflict):
        ResumeRun(tmp_path / "runs", sched).execute("gh-1", "r1")  # a queued Run cannot be continued
    assert StopRun(tmp_path / "runs", sched).execute("gh-1", "r1") == {"status": "cancelled"}
    with pytest.raises(errors.Conflict):
        StopRun(tmp_path / "runs", sched).execute("gh-1", "r1")
    assert ResumeRun(tmp_path / "runs", sched).execute("gh-1", "r1") == {"status": "queued"} and sched.woken == 1
    busy = Scheduler(active=[str(rec.dir)])
    assert StopRun(tmp_path / "runs", busy).execute("gh-1", "r1") == {"status": "stopping"} and busy.cancelled == ["r1"]


def test_merge_check_remembers_an_answer_only_until_it_expires():
    now = [0.0]
    asked = []

    class Gh(_Gh):
        def get_pr(self, n):
            asked.append(n)
            return super().get_pr(n)

    check = CheckMerge(lambda: _B(Gh()), ttl=15, clock=lambda: now[0])
    outputs = {"open-pr": {"prNumber": 7, "headSha": "abc"}}
    assert check.execute(outputs) == {"ok": True, "reason": None}
    now[0] = 14
    check.execute(outputs)
    assert asked == [7]
    now[0] = 16
    check.execute(outputs)
    assert asked == [7, 7]
    assert check.execute({}) is None and CheckMerge(lambda: None).execute(outputs) is None


def test_settings_reject_a_worker_count_outside_the_limits(tmp_path):
    from factory.fakes import FakeAgent
    from factory.server import Worker
    worker = Worker(tmp_path / "runs", lambda: FakeAgent())
    change = ChangeSettings(worker, GetSettings(tmp_path / "runs", worker))
    with pytest.raises(errors.Invalid, match="between 1 and 8"):
        change.execute(max_workers=9)
    assert change.execute(max_workers=2, auto_merge=True)["maxWorkers"] == 2 and worker.auto_merge is True
    assert change.execute()["maxWorkers"] == 2  # nothing given, nothing changed


def test_issue_listing_uses_its_cache_until_it_is_old_or_refreshed(tmp_path):
    now, calls = [100.0], []

    class Intake(_Intake):
        def list(self):
            calls.append(1)
            return [{"number": 1, "title": "t", "body": "", "labels": []}]

    issues = ListIssues(tmp_path / "runs", Intake(tmp_path / "runs"), ttl=15, clock=lambda: now[0])
    issues.execute(); issues.execute()
    assert len(calls) == 1
    issues.execute(refresh=True)
    now[0] = 200
    issues.execute()
    assert len(calls) == 3


def test_issue_use_cases_say_when_there_is_no_github_project(tmp_path):
    root = tmp_path / "runs"
    for use_case in (lambda: ListIssues(root, None).execute(), lambda: ScoutTechDebt(root, None, threading.Lock()).execute(),
                     lambda: PickIssue(None, ListIssues(root, None), threading.Lock()).execute(1)):
        with pytest.raises(errors.NotConfigured):
            use_case()


def test_answering_distinguishes_missing_answered_and_wrong_kind(tmp_path):
    from factory.agent import NeedsInput
    from factory.fakes import FakeAgent
    from factory.server import Worker
    make_run(tmp_path)
    agent = FakeAgent({"grill": [NeedsInput(["Which?"], session_id="s")]})
    Worker(tmp_path / "runs", lambda: agent).tick()
    sched = Scheduler()
    answer = AnswerInboxItem(tmp_path / "runs", sched)
    gate_id = next((tmp_path / "runs" / "gh-1" / "r1" / "gates").glob("*.json")).stem
    with pytest.raises(errors.NotFound):
        answer.execute("gh-1", "r1", "nope", answers=["a"])
    with pytest.raises(errors.Invalid, match="answers"):
        answer.execute("gh-1", "r1", gate_id, outputs={})
    with pytest.raises(errors.Invalid, match="expected 1 answers"):
        answer.execute("gh-1", "r1", gate_id, answers=["a", "b"])
    assert answer.execute("gh-1", "r1", gate_id, answers=["a"]) == "queued" and sched.woken == 1
    with pytest.raises(errors.Conflict):
        answer.execute("gh-1", "r1", gate_id, answers=["a"])


def test_asking_needs_a_question_and_an_ai(tmp_path):
    from factory.agent import NeedsInput
    from factory.fakes import FakeAgent
    from factory.server import Worker
    make_run(tmp_path)
    agent = FakeAgent({"grill": [NeedsInput(["Which?"], session_id="s")]})
    Worker(tmp_path / "runs", lambda: agent).tick()
    gate_id = next((tmp_path / "runs" / "gh-1" / "r1" / "gates").glob("*.json")).stem
    ask = AskAboutInboxItem(tmp_path / "runs", lambda: agent)
    with pytest.raises(errors.Invalid):
        ask.execute("gh-1", "r1", gate_id, "   ")
    with pytest.raises(errors.Unavailable):
        ask.execute("gh-1", "r1", gate_id, "why?")
    agent.ask = lambda run_id, prompt: "Pick A.\n\nTASK: write it down"
    assert ask.execute("gh-1", "r1", gate_id, "why?") == {"answer": "Pick A.", "task": "write it down"}


# ---- the run overview: pure functions of the record and the agent log -----------------------------------------------------------------

def test_last_activity_describes_the_newest_tool_call_or_sentence(tmp_path):
    import json
    from factory.usecases.overview import last_activity
    assert last_activity(tmp_path / "missing.jsonl") is None
    log = tmp_path / "log.jsonl"
    lines = [{"type": "assistant", "message": {"content": [{"type": "text", "text": "Reading the pom.\nthen more"}]}},
             "not json",
             {"type": "user"},
             {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": "src/A.java"}}]}}]
    log.write_text("\n".join(l if isinstance(l, str) else json.dumps(l) for l in lines))
    assert last_activity(log) == "Edit src/A.java"
    log.write_text(json.dumps(lines[0]))
    assert last_activity(log) == "Reading the pom."
    log.write_text("not json\n")
    assert last_activity(log) is None


def test_a_step_is_described_by_its_kind_prompt_or_name():
    from factory.usecases.overview import describe_step
    assert describe_step({"kind": "gate", "settings": {"question": "Ship?"}}) == "Ship?"
    assert describe_step({"kind": "gate"}) == "Waits for a human decision."
    assert "up to 3 times" in describe_step({"kind": "loop", "maxAttempts": 3})
    assert describe_step({"implementations": [{"prompt": "Write the test. Then stop."}]}) == "Write the test."
    assert describe_step({"implementations": [{"prompt": "x" * 200}]}).endswith("...")
    assert describe_step({"implementations": [{"name": "run-tests"}]}) == "Runs run-tests." and describe_step({}) == ""


def test_ticket_link_needs_a_github_issue_ticket_and_a_github_change_repo():
    from factory.usecases.overview import ticket_link
    run = {"ticket": "gh-7", "inputs": {"ticket": {"title": "T"}, "project": {"repos": {
        "ref": {"url": "https://github.com/o/ref.git", "role": "reference"}, "app": {"url": "https://github.com/o/app.git", "role": "change"}}}}}
    assert ticket_link(run) == ("T", "https://github.com/o/app/issues/7")
    assert ticket_link({**run, "ticket": "debt-1"}) == ("T", None)
    assert ticket_link({"ticket": "gh-7"}) == (None, None)


def test_progress_of_a_running_step_shows_what_the_agent_did_last(tmp_path):
    import json
    from factory.usecases.overview import progress
    rec = make_run(tmp_path)
    a = rec.start_attempt("grill", implementation="agent")
    log = rec.dir / "nodes" / "grill" / str(a.number) / "log.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "mvn -q test"}}]}}))
    p = progress(rec)
    assert p["current"]["node"] == "grill" and p["current"]["lastActivityAt"].endswith("Z") and p["lastActivity"] == "Bash mvn -q test"
    assert [s["state"] for s in p["steps"]] == ["running", "pending", "pending"] and p["at"] == "grill"


def test_a_step_that_runs_again_is_marked_as_fixing(tmp_path):
    from factory.usecases.overview import progress
    from helpers import agent_impl, flow, node
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=flow([node("implement", impls=[agent_impl()])], []), fs=Fs(fsync=False))
    assert progress(rec)["fixing"] is False
    first = rec.start_attempt("implement", implementation="agent")
    assert progress(rec)["fixing"] is False  # the first attempt builds, it fixes nothing
    rec.finish_attempt(first, "failed")
    rec.start_attempt("implement", implementation="agent")
    assert progress(rec)["fixing"] is True


def test_progress_tells_since_when_the_step_waits_and_when_the_plan_was_approved(tmp_path):
    from factory.usecases.overview import progress
    rec = make_run(tmp_path)
    assert progress(rec)["planApprovedAt"] is None
    gates = rec.dir / "gates"
    gates.mkdir(exist_ok=True)
    (gates / "plan-approval-1.json").write_text(json.dumps({"id": "plan-approval-1", "node": "plan-approval", "status": "answered", "createdAt": "2026-01-01T10:00:00Z",
                                                            "answeredAt": "2026-01-01T10:05:00Z", "answer": {"decision": "approve"}}), "utf-8")
    (gates / "merge-approval-1.json").write_text(json.dumps({"id": "merge-approval-1", "node": "merge-approval", "status": "open", "createdAt": "2026-01-01T11:00:00Z"}), "utf-8")
    p = progress(rec)
    assert p["planApprovedAt"] == "2026-01-01T10:05:00Z" and p["stepSince"] == "2026-01-01T11:00:00Z"
