"""The use cases on their own: no web server, errors as types, time and GitHub injected."""

import json
import threading

import pytest

from factory.runrecord import Fs, RunRecord
from factory.usecases import errors
from factory.usecases.inbox import AnswerInboxItem, AskAboutInboxItem
from factory.usecases.issues import ListIssues, PickIssue, ScoutTechDebt
from factory.usecases.merge import CheckApproval, CheckMerge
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


def test_approval_check_asks_github_once_a_minute_and_survives_github_being_down():
    now, asked = [0.0], []

    class Gh(_Gh):
        def pr_approval(self, n):
            asked.append(n)
            return {"state": "approved", "approvedBy": ["ann"], "changesBy": []}

    check = CheckApproval(lambda: _B(Gh()), ttl=60, clock=lambda: now[0])
    outputs = {"open-pr": {"prNumber": 7, "headSha": "abc"}}
    assert check.execute(outputs)["approvedBy"] == ["ann"]
    now[0] = 59
    check.execute(outputs)
    assert asked == [7]
    assert check.execute({}) is None and CheckApproval(lambda: None).execute(outputs) is None

    class Down(_Gh):
        def pr_approval(self, n):
            raise OSError("no network")

    assert CheckApproval(lambda: _B(Down())).execute(outputs)["state"] == "unknown"


def test_settings_reject_a_worker_count_outside_the_limits(tmp_path):
    from factory.fakes import FakeAgent
    from factory.server import Worker
    worker = Worker(tmp_path / "runs", lambda: FakeAgent())
    change = ChangeSettings(worker, GetSettings(tmp_path / "runs", worker))
    with pytest.raises(errors.Invalid, match="between 1 and 8"):
        change.execute(max_workers=9)
    assert change.execute(max_workers=2, auto_merge=True)["maxWorkers"] == 2 and worker.auto_merge is True
    assert change.execute()["maxWorkers"] == 2  # nothing given, nothing changed


def test_settings_add_and_remove_extra_repositories(tmp_path):
    from factory.fakes import FakeAgent
    from factory.server import Worker
    worker = Worker(tmp_path / "runs", lambda: FakeAgent(), settings_path=tmp_path / "settings.json")
    worker.project_repos = {"app": "https://github.com/o/app.git"}
    change = ChangeSettings(worker, GetSettings(tmp_path / "runs", worker))
    lib = {"name": "lib", "url": "https://github.com/o/lib.git"}
    ui = {"name": "ui", "url": "https://github.com/o/ui.git"}
    assert change.execute(extra_repos=[lib, ui])["extraRepos"] == [lib, ui]
    assert change.execute(extra_repos=[ui])["extraRepos"] == [ui]  # removed
    assert Worker(tmp_path / "runs", lambda: FakeAgent(), settings_path=tmp_path / "settings.json").settings["extraRepos"] == [ui]  # remembered
    for bad, why in (([ui, ui], "used twice"), ([{"name": "app", "url": "https://github.com/o/a.git"}], "project's own"),
                     ([ui, {"name": "ui2", "url": "https://github.com/O/UI/"}], "same repository as ui"),
                     ([{"name": "app2", "url": "https://github.com/o/app"}], "same repository as app, one of the project's own"),
                     ([{"name": "x", "url": "http://github.com/o/x.git"}], "https://"), ([{"name": "a/b", "url": "https://h/x"}], "folder name")):
        with pytest.raises(errors.Invalid, match=why):
            change.execute(extra_repos=bad)
    assert change.execute()["extraRepos"] == [ui]  # a refused change leaves the list as it was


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
    seen = {}
    agent.ask = lambda run_id, prompt, **kw: seen.update(kw) or "Pick A.\n\nTASK: write it down"
    assert ask.execute("gh-1", "r1", gate_id, "why?") == {"answer": "Pick A.", "task": "write it down"}
    assert "workspace" in seen  # the AI is handed the ticket's code to read (None while the Run has no workspace yet)



def test_a_follow_up_question_sees_the_earlier_turns_and_the_thread_is_kept_as_markdown(tmp_path):
    from factory.agent import NeedsInput
    from factory.fakes import FakeAgent
    from factory.server import Worker
    from factory.usecases.handled import Dismissals, ListHandled
    make_run(tmp_path)
    agent = FakeAgent({"grill": [NeedsInput(["Which?"], session_id="s")]})
    Worker(tmp_path / "runs", lambda: agent).tick()
    gates = tmp_path / "runs" / "gh-1" / "r1" / "gates"
    gate_id = next(gates.glob("*.json")).stem
    prompts = []
    agent.ask = lambda run_id, prompt, **_: prompts.append(prompt) or f"answer {len(prompts)}" + ("\n\nTASK: do B" if len(prompts) == 3 else "")
    ask = AskAboutInboxItem(tmp_path / "runs", lambda: agent)
    ask.explain("gh-1", "r1", gate_id)  # the plain-words answer the person sees first: not a turn of the thread
    ask.execute("gh-1", "r1", gate_id, "What are the options?")
    assert ask.execute("gh-1", "r1", gate_id, "And the second one?") == {"answer": "answer 3", "task": "do B"}
    assert "The person asked:" not in prompts[1] and "You explained the item in plain words: answer 1" in prompts[1]
    assert "The person asked: What are the options?\nYou answered: answer 2" in prompts[2]
    assert prompts[2].index("<earlier-turns>") < prompts[2].index("The person asks: And the second one?")
    turns = ask.thread("gh-1", "r1", gate_id)["turns"]
    assert [(t["question"], t["answer"], t["task"]) for t in turns] == [("What are the options?", "answer 2", None), ("And the second one?", "answer 3", "do B")]
    md = (gates / f"{gate_id}.thread.md").read_text("utf-8")
    assert "The factory asked: Which?" in md and md.index("What are the options?") < md.index("And the second one?") and "do B" in md
    assert [p.name for p in gates.glob("*.json")] == [f"{gate_id}.json"]  # the inbox lists *.json: the thread must not become an item
    AnswerInboxItem(tmp_path / "runs", type("S", (), {"wake": lambda self: None})()).execute("gh-1", "r1", gate_id, answers=["A"])
    handled = ListHandled(tmp_path / "runs", Dismissals(tmp_path / "dismissed.json")).execute()
    assert [t["question"] for t in handled[0]["thread"]] == ["What are the options?", "And the second one?"]


def test_the_earlier_turns_in_the_prompt_are_the_newest_that_fit(tmp_path):
    from factory.agent import NeedsInput
    from factory.fakes import FakeAgent
    from factory.server import Worker
    make_run(tmp_path)
    agent = FakeAgent({"grill": [NeedsInput(["Which?"], session_id="s")]})
    Worker(tmp_path / "runs", lambda: agent).tick()
    gate_id = next((tmp_path / "runs" / "gh-1" / "r1" / "gates").glob("*.json")).stem
    prompts = []
    agent.ask = lambda run_id, prompt, **_: prompts.append(prompt) or "x" * 5000
    ask = AskAboutInboxItem(tmp_path / "runs", lambda: agent)
    for q in ("first?", "second?", "third?", "fourth?"):
        ask.execute("gh-1", "r1", gate_id, q)
    assert "first?" not in prompts[3] and "second?" in prompts[3] and "third?" in prompts[3]

def test_wait_what_explains_an_item_once_and_reads_it_back_after(tmp_path):
    from factory.agent import NeedsInput
    from factory.fakes import FakeAgent
    from factory.server import Worker
    make_run(tmp_path)
    agent = FakeAgent({"grill": [NeedsInput(["Which?"], session_id="s")]})
    Worker(tmp_path / "runs", lambda: agent).tick()
    gates = tmp_path / "runs" / "gh-1" / "r1" / "gates"
    gate_id = next(gates.glob("*.json")).stem
    prompts = []
    agent.ask = lambda run_id, prompt, **_: prompts.append(prompt) or "**What is happening:** it waits for you."
    ask = AskAboutInboxItem(tmp_path / "runs", lambda: agent)
    assert ask.explain("gh-1", "r1", gate_id)["answer"] == "**What is happening:** it waits for you."
    assert ask.explain("gh-1", "r1", gate_id)["answer"] == "**What is happening:** it waits for you."
    assert len(prompts) == 1 and "plain words" in prompts[0]
    assert [p.name for p in gates.glob("*.json")] == [f"{gate_id}.json"]  # the inbox lists *.json: the answer must not become an item


def test_wait_what_at_the_merge_gate_knows_the_pull_request_now_and_asks_again_once_it_is_approved(tmp_path):
    from factory.fakes import FakeAgent
    from factory.server import Worker
    from helpers import emit, flow, node
    merge_flow = flow([node("open-pr", impls=[emit(prNumber=7, headSha="abc")], outputs={"prNumber": {"type": "integer"}, "headSha": {"type": "string"}}),
                       node("merge-approval", "gate", outputs={"decision": {"enum": ["merge", "hold"]}}, settings={"question": "Merge this PR?"})],
                      [{"from": "open-pr", "to": "merge-approval"}])
    RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=merge_flow, fs=Fs(fsync=False))
    agent = FakeAgent({})
    Worker(tmp_path / "runs", lambda: agent).tick()
    gate_id = next((tmp_path / "runs" / "gh-1" / "r1" / "gates").glob("*.json")).stem
    state = ["waiting"]

    class Approval:
        def execute(self, outputs):
            return {"state": state[0], "approvedBy": ["ann"] if state[0] == "approved" else [], "changesBy": []}

    prompts = []
    agent.ask = lambda run_id, prompt, **_: prompts.append(prompt) or f"answer {len(prompts)}"
    ask = AskAboutInboxItem(tmp_path / "runs", lambda: agent, Approval())
    assert ask.explain("gh-1", "r1", gate_id)["answer"] == "answer 1"
    assert '"pullRequestNow"' in prompts[0] and '"state": "waiting"' in prompts[0] and "waits for a colleague's approval" in prompts[0]
    assert prompts[0].index('"pullRequestNow"') < prompts[0].index('"resultsSoFar"')  # never the part cut off when the context is long
    assert ask.explain("gh-1", "r1", gate_id)["answer"] == "answer 1" and len(prompts) == 1
    state[0] = "approved"
    assert ask.explain("gh-1", "r1", gate_id)["answer"] == "answer 2"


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


def test_progress_leaves_out_retry_loops_and_escalations_that_were_not_reached(tmp_path):
    from factory.usecases.overview import progress
    from helpers import agent_impl, flow, node
    f = flow([node("setup"), node("build", impls=[agent_impl()]), node("check"), node("loop", kind="loop", maxAttempts=3), node("escalate", kind="gate")],
             [{"from": "setup", "to": "build"}, {"from": "build", "to": "check"}, {"from": "check", "to": "loop", "when": {"op": "eq", "output": "ok", "value": False}},
              {"from": "loop", "to": "build", "when": {"route": "retry"}}, {"from": "loop", "to": "escalate", "when": {"route": "exhausted"}}])
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=f, fs=Fs(fsync=False))
    p = progress(rec)
    assert [s["id"] for s in p["steps"]] == ["setup", "build", "check"] and p["stepsTotal"] == 3
    att = rec.start_attempt("escalate", implementation="gate")
    rec.finish_attempt(att, "succeeded", outputs={"decision": "retry"})
    assert [s["id"] for s in progress(rec)["steps"]] == ["setup", "build", "check", "escalate"]  # reached: shown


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


def test_a_tech_debt_run_links_to_the_ticket_it_created_and_says_it_created_it(tmp_path):
    from factory.usecases.overview import summary
    from helpers import flow, node
    f = flow([node("scout", kind="agent", outputs={"title": {"type": "string"}}),
              node("create-issue", impls=[{"kind": "builtin", "name": "create-issue"}])], [{"from": "scout", "to": "create-issue"}])
    rec = RunRecord.create(tmp_path / "runs", ticket="debt-1", run_id="r1", flow=f, fs=Fs(fsync=False),
                           inputs={"ticket": {"id": "debt-1", "title": "Tech debt scan"}})
    assert summary(rec)["ticketKey"] is None and summary(rec)["ticketTitle"] == "Write a tech-debt ticket"
    a = rec.start_attempt("scout", implementation="agent")
    rec.finish_attempt(a, "succeeded", outputs={"title": "Extract the helper"})
    a = rec.start_attempt("create-issue", implementation="builtin")
    rec.finish_attempt(a, "succeeded", outputs={"issueKey": "PROJ-9", "issueNumber": 0, "issueUrl": "https://x.atlassian.net/browse/PROJ-9"})
    s = summary(rec)
    assert (s["ticketKey"], s["ticketUrl"], s["ticketTitle"]) == ("PROJ-9", "https://x.atlassian.net/browse/PROJ-9", "Created PROJ-9: Extract the helper")


# ---- what the board says a ticket is doing ---------------------------------------------------------------------------------------------

def test_the_board_says_in_plain_words_why_work_was_sent_back():
    from factory.usecases.doing import sent_back
    follow, verify = {"id": "follow-up", "implementations": [{"type": "builtin", "name": "follow-up"}]}, \
        {"id": "verify", "implementations": [{"type": "builtin", "name": "run-tests"}]}
    assert sent_back(follow, {"state": "needs-fix", "reviewRemarks": [{"id": "c1"}]}, "main") == "Fixing the PR review remarks"
    assert sent_back(follow, {"state": "needs-fix", "failed": ["Test results"]}, "main") == "Fixing the build: a test failed on the pull request"
    assert sent_back(follow, {"state": "needs-fix", "failed": ["lint"]}, "main") == "Fixing the build: lint failed on the pull request"
    assert sent_back(follow, {"state": "needs-fix", "failed": [], "reason": "The branch has merge conflicts with `main`."}, "master") == "Fixing a merge conflict with master"
    assert sent_back({"id": "merge-approval", "kind": "gate"}, {"decision": "changes", "reason": "Rename it."}, "main") == "Making the changes you asked for"
    assert sent_back(verify, {"verdict": "fail", "reason": "AC-1: fail"}, "main") == "Fixing failing tests"
    assert sent_back(verify, {"verdict": "fail", "reason": "2 tests that passed before this change now fail"}, "main") == "Fixing tests that this change broke"
    assert sent_back({"id": "review"}, {"verdict": "fail"}, "main") == "Fixing the remarks of the code review"
    assert sent_back(verify, {"verdict": "pass"}, "main") is None and sent_back(follow, {"state": "ready"}, "main") is None


def test_a_ticket_in_progress_says_what_it_is_doing_not_which_node_runs(tmp_path):
    from factory.usecases.overview import progress
    from helpers import agent_impl, flow, node
    f = flow([node("test-first", impls=[agent_impl()]), node("implement", impls=[agent_impl()]),
              node("follow-up", impls=[{"type": "builtin", "name": "follow-up"}]), node("repair-loop", kind="loop", maxAttempts=3),
              node("merge-approval", kind="gate", settings={"question": "Merge this PR?"})],
             [{"from": "test-first", "to": "implement"}, {"from": "implement", "to": "follow-up"},
              {"from": "follow-up", "to": "repair-loop", "when": {"output": "state", "op": "eq", "value": "needs-fix"}},
              {"from": "repair-loop", "to": "implement", "when": {"route": "retry"}},
              {"from": "follow-up", "to": "merge-approval", "when": {"output": "state", "op": "eq", "value": "ready"}}])
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=f, fs=Fs(fsync=False))
    rec.set_status("running")
    assert progress(rec)["doing"] == "Adding tests"
    for nid, out in (("test-first", {}), ("implement", {})):
        rec.finish_attempt(rec.start_attempt(nid, implementation="agent"), "succeeded", outputs=out)
    assert progress(rec)["doing"] == "Waiting for the build on the pull request"
    rec.finish_attempt(rec.start_attempt("follow-up", implementation="builtin"), "succeeded",
                       outputs={"state": "needs-fix", "failed": [], "reason": "The branch has merge conflicts with `main`."})
    rec.finish_attempt(rec.start_attempt("repair-loop", implementation="builtin"), "succeeded", outputs={"route": "retry"})
    rec.start_attempt("implement", implementation="agent")
    assert progress(rec)["doing"] == "Fixing a merge conflict with main"


def test_a_queued_ticket_says_it_waits_for_a_free_place(tmp_path):
    from factory.usecases.overview import progress
    from helpers import agent_impl, flow, node
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=flow([node("setup", impls=[agent_impl()])], []), fs=Fs(fsync=False))
    rec.set_status("queued")
    assert progress(rec)["doing"].startswith("Queued: waiting for a free place")


def test_the_history_tells_the_tickets_path_in_plain_words(tmp_path):
    from factory.usecases.overview import summary
    from helpers import agent_impl, flow, node
    f = flow([node("implement", impls=[agent_impl()]), node("verify", impls=[{"type": "builtin", "name": "run-tests"}]),
              node("fix-loop", kind="loop", maxAttempts=3), node("merge-approval", kind="gate", settings={"question": "Merge this PR?"})],
             [{"from": "implement", "to": "verify"}, {"from": "verify", "to": "fix-loop", "when": {"output": "verdict", "op": "eq", "value": "fail"}},
              {"from": "fix-loop", "to": "implement", "when": {"route": "retry"}},
              {"from": "verify", "to": "merge-approval", "when": {"output": "verdict", "op": "eq", "value": "pass"}}])
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=f, fs=Fs(fsync=False))
    for nid, out in (("implement", {}), ("verify", {"verdict": "fail", "reason": "AC-1: fail"}), ("fix-loop", {"route": "retry"}),
                     ("implement", {}), ("verify", {"verdict": "pass"})):
        rec.finish_attempt(rec.start_attempt(nid, implementation="builtin"), "succeeded", outputs=out)
    gates = rec.dir / "gates"
    gates.mkdir()
    (gates / "merge-approval-1.json").write_text(json.dumps({"id": "merge-approval-1", "node": "merge-approval", "status": "open",
                                                              "createdAt": "2999-01-01T00:00:00Z"}))
    h = [(x["what"], x["result"]) for x in summary(rec)["history"]]
    assert h == [("Adding the implementation", "done"), ("Running the tests", "some tests failed"), ("Fixing failing tests", "done"),
                 ("Running the tests", "passed"), ("Waiting for you: Merge this PR?", "waiting for you")]


def test_the_board_names_the_senior_check_and_what_it_decided(tmp_path):
    from factory.usecases.overview import progress, summary
    from helpers import agent_impl, flow, node
    f = flow([node("verify", impls=[{"type": "builtin", "name": "run-tests"}]), node("fix-loop", kind="loop", maxAttempts=1),
              node("judge-code", impls=[agent_impl()], origin="catalogue/judge"), node("implement", impls=[agent_impl()]),
              node("escalate", kind="gate", settings={"question": "Retry or abort?"})],
             [{"from": "verify", "to": "fix-loop", "when": {"output": "verdict", "op": "eq", "value": "fail"}},
              {"from": "fix-loop", "to": "judge-code", "when": {"route": "exhausted"}},
              {"from": "judge-code", "to": "implement", "when": {"output": "decision", "op": "eq", "value": "retry"}},
              {"from": "judge-code", "to": "escalate", "when": {"output": "decision", "op": "eq", "value": "ask"}}])
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=f, fs=Fs(fsync=False))
    rec.set_status("running")
    for nid, out in (("verify", {"verdict": "fail", "reason": "AC-1: untested"}), ("fix-loop", {"route": "exhausted"})):
        rec.finish_attempt(rec.start_attempt(nid, implementation="builtin"), "succeeded", outputs=out)
    judging = rec.start_attempt("judge-code", implementation="agent")
    assert progress(rec)["doing"] == "A senior check looks at why the work is stuck"  # not "Fixing failing tests": it fixes nothing itself
    rec.finish_attempt(judging, "succeeded", outputs={"decision": "retry", "reason": "Link the test.",
                                                       "judgment": "The tests pass; only the link to AC-1 was missing."})
    assert progress(rec)["doing"] == "Trying again with the senior check's instruction"
    assert ("A senior check looks at why the work is stuck", "The tests pass; only the link to AC-1 was missing.") in \
        [(x["what"], x["result"]) for x in summary(rec)["history"]]


def test_changed_files_link_to_their_diff_in_the_pull_request(monkeypatch):
    import hashlib
    from factory.usecases import inbox
    monkeypatch.setattr(inbox, "diff_summary", lambda repo, base, red: {"total": 1, "files": [{"file": "src/A.java", "added": 1, "removed": 0, "flags": []}]})
    outputs = {"setup": {"workspace": {"repo": "/r", "base": "main"}}, "open-pr": {"prNumber": 7, "prUrl": "https://github.com/o/r/pull/7", "headSha": "abc"}}
    [f] = inbox.changed_files(outputs)["files"]
    assert f["url"] == "https://github.com/o/r/pull/7/files#diff-" + hashlib.sha256(b"src/A.java").hexdigest()
    del outputs["open-pr"]
    assert "url" not in inbox.changed_files(outputs)["files"][0]  # no pull request yet: plain names


def test_a_proven_or_reverted_run_says_nothing_about_what_it_is_doing(tmp_path):
    from factory.usecases.doing import doing
    rec = make_run(tmp_path)
    for status in ("proven", "reverted"):
        rec.set_status(status)
        assert doing(rec, rec.flow(), "grill") is None
