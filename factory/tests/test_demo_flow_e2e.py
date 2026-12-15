"""The demo flow end to end on a toy repo with scripted fake agents (map ticket 25).

Real engine, real built-ins, real git, real pytest/JUnit; only the agents and GitHub are fakes."""

import json
from pathlib import Path

import pytest

from factory.agent import AgentResult, NeedsInput
from factory.builtins import Builtins, Services, UnsafeLocalRunner
from factory.bundle import instantiate_bundle
from factory.engine import Engine, answer_gate, answer_input
from factory.github import GitHub
from factory.runcontext import PROVIDERS
from factory.runrecord import Fs, RunRecord
from factory.workspace import WorkspaceService

from fake_github import FakeGitHub
from toy import IMPLEMENTATION, PYTEST_CMD, TEST_GREEN_AFTER, commit_all, git, make_remote

DEMO = Path(__file__).parent.parent / "examples" / "demo-bundle"
TICKET = {"id": "gh-12", "number": 12, "title": "Add numbers"}


class ScriptedAgent:
    """Plays every agent node of the demo flow by editing the Workspace like an agent would."""

    def __init__(self, *, implement_fixes_on_retry=True, review_verdicts=("pass",), test_review_verdicts=("pass",), judgments=()):
        self.calls: dict[str, list] = {}
        self.judgments = list(judgments)  # what the senior check decides, in order; when none is left it asks a person
        self.fixes = implement_fixes_on_retry
        self.reviews = list(review_verdicts)
        self.test_reviews = list(test_review_verdicts)

    def run(self, node, impl, inputs, attempt):
        nid = node["id"]
        self.calls.setdefault(nid, []).append(inputs)
        n = len(self.calls[nid])
        repo = Path(inputs["workspace"]["repo"]) if "workspace" in inputs else None
        if nid == "grill":
            if n == 1:
                raise NeedsInput(["Do we need subtraction too?"], session_id="g1")
            return AgentResult({"spec": "add two numbers", "acceptanceCriteria": ["AC-1", "AC-2"]})
        if nid == "plan":
            return AgentResult({"plan": "1. tests for AC-1, AC-2. 2. implement add()."})
        if nid == "test-first":
            (repo / "test_calc.py").write_text(TEST_GREEN_AFTER + ("" if n == 1 else f"\n# rewritten after the review, round {n}\n"))
            commit_all(repo, "test: acceptance tests")
            return AgentResult({"summary": "tests written"})
        if nid == "implement":
            good = n > 1 and self.fixes
            (repo / "calc.py").write_text(IMPLEMENTATION if good else "def add(a, b):\n    return a - b\n")
            commit_all(repo, f"feat: implement add (try {n})")
            return AgentResult({"summary": f"try {n}"})
        if nid == "test-review":
            v = self.test_reviews.pop(0) if self.test_reviews else "pass"
            return AgentResult({"verdict": v, "reason": "" if v == "pass" else "AC-2 has no test that checks it: add one"})
        if nid == "review":
            v = self.reviews.pop(0) if self.reviews else "pass"
            return AgentResult({"verdict": v, "findings": [], "reason": "" if v == "pass" else "fix the thing the reviewer found"})
        if nid.startswith("judge"):
            return AgentResult(self.judgments.pop(0) if self.judgments else {"decision": "ask", "judgment": "A person must decide.", "reason": ""})
        raise AssertionError(f"unexpected agent node {nid}")


@pytest.fixture
def world(tmp_path):
    remote = make_remote(tmp_path)
    fake = FakeGitHub()
    fake.resolve_head = lambda ref: git(remote, "rev-parse", f"refs/heads/{ref}")
    fake.add_issue(12, "Add numbers", labels=["factory:ready"])
    gh = GitHub("o/r", "tok", api=fake.url, backoff=0.0)
    fake.checks["abc1"] = [{"name": "build", "status": "completed", "conclusion": "success"}]
    services = Services(workspaces=WorkspaceService(tmp_path / "data"), runner=UnsafeLocalRunner(), github=gh, token="tok",
                        sleep=lambda s: None, poll_interval=0, max_polls=3)
    project = {"repos": {"toy": {"url": str(remote), "role": "change"}}, "testCommand": PYTEST_CMD,
               "junitGlob": "junit.xml", "baseBranch": "main"}
    flow = instantiate_bundle(DEMO)
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-12", run_id="run-1", flow=flow, fs=Fs(fsync=False),
                           inputs={"ticket": TICKET, "project": project})
    yield rec, services, fake, remote
    fake.stop()


ANSWERS = {"plan-approval": {"decision": "approve"}, "merge-approval": {"decision": "merge"},
           "escalate": {"decision": "abort"}}


def drive(rec, agent, services, answers=ANSWERS, max_rounds=20):
    """Run, answering every question and Gate like a patient human, until the Run stops for good."""
    for _ in range(max_rounds):
        rec = RunRecord.load(rec.dir, fs=Fs(fsync=False))
        status = Engine(agent, builtins=Builtins(services), computed=PROVIDERS).run(rec)
        rec = RunRecord.load(rec.dir, fs=Fs(fsync=False))
        if status in ("succeeded", "failed", "aborted"):
            return rec
        for p in sorted((rec.dir / "gates").glob("*.json")):
            g = json.loads(p.read_text())
            if g["status"] != "open":
                continue
            if g.get("kind") == "input":
                answer_input(rec, g["id"], ["No, addition only."] * len(g["questions"]))
            else:
                a = answers[g["node"]]
                answer_gate(rec, g["id"], a.pop(0) if isinstance(a, list) else a)
    raise AssertionError("Run did not finish")


def names(rec):
    out = []
    for nd in (rec.dir / "nodes").iterdir():
        out += [(a["finishedAt"], a["node"]) for a in rec.attempts(nd.name) if a["status"] == "succeeded"]
    return [n for _, n in sorted(out)]


def test_ticket_to_merged_pr_with_a_fix_loop(world):
    rec, services, fake, remote = world
    agent = ScriptedAgent()
    rec = drive(rec, agent, services)
    assert rec.run["status"] == "succeeded", (rec.run.get("reason"), names(rec))
    seq = names(rec)
    # the first implementation was wrong: verify failed, the loop sent the Run back, the second try passed
    assert seq.count("implement") == 2 and seq.count("verify") == 2 and seq.count("fix-loop") == 1
    assert seq[:6] == ["setup", "grill", "plan", "plan-approval", "overlap-check", "test-first"]
    assert seq[-3:] == ["merge-approval", "merge", "retro"]
    # the failure reason reached the agent on the retry
    assert "AC-1" in agent.calls["implement"][1]["reason"]
    assert not agent.calls["implement"][0].get("reason")
    # the human's answer reached the agent via --resume semantics (second grill call happened after the answer)
    assert len(agent.calls["grill"]) == 2
    # tracker: claimed ticket, one PR, one evidence comment showing everything proven, PR merged
    assert fake.prs[1]["merged"] is True
    comments = fake.issues[12]["comments"]
    assert len(comments) == 1 and "All 2 acceptance criteria are proven" in comments[0]["body"] and "https://example/pr/1" in comments[0]["body"]
    assert git(remote, "branch", "--list", "factory/gh-12-add-numbers")
    # artifacts exist: red proof and the retro queue
    assert json.loads((rec.dir / "artifacts" / "red.json").read_text())["problems"] == []
    assert len(json.loads((rec.dir / "retro-queue.json").read_text())) == 4
    # no agent attempt held a git or tracker credential: agents only ever see Workspace paths and text
    assert all("token" not in json.dumps(a) for calls in agent.calls.values() for a in calls)


def test_stuck_run_escalates_and_stops_when_the_human_aborts(world):
    rec, services, fake, remote = world
    agent = ScriptedAgent(implement_fixes_on_retry=False)  # implement never gets it right
    rec = drive(rec, agent, services)
    assert rec.run["status"] == "aborted"  # the human chose abort: that is not a failure
    assert "escalate" in rec.run["reason"] and "Aborted by you" in rec.run["reason"]
    seq = names(rec)
    assert seq.index("judge-code") < seq.index("escalate")  # a senior check looked at it first, and asked a person
    assert 2 <= seq.count("implement") <= 4  # first try + loop retries; a round that changed nothing ends the loop early
    assert "open-pr" not in seq and not fake.prs  # nothing was published
    gate = json.loads((rec.dir / "gates" / "escalate-1.json").read_text())
    assert "A person must decide." in gate["question"]  # the person sees the senior check's assessment with the question


def test_review_failure_loops_back_to_implement(world):
    rec, services, fake, remote = world
    agent = ScriptedAgent(review_verdicts=("fail", "pass"))
    rec = drive(rec, agent, services)
    assert rec.run["status"] == "succeeded"
    assert names(rec).count("review") == 2
    assert agent.calls["implement"][-1]["reason"] == "fix the thing the reviewer found"  # the reviewer's brief reaches the fixer


def test_merge_gate_can_send_the_run_back_with_changes(world):
    rec, services, fake, remote = world
    agent = ScriptedAgent()
    answers = {**ANSWERS, "merge-approval": [{"decision": "changes", "reason": "Add a CHANGELOG entry."}, {"decision": "merge"}]}
    rec = drive(rec, agent, services, answers)
    assert rec.run["status"] == "succeeded", (rec.run.get("reason"), names(rec))
    # the person's instruction reached the implement step, and the Run came back to the merge gate
    assert any("CHANGELOG" in (c.get("reason") or "") for c in agent.calls["implement"])
    assert names(rec).count("merge-approval") == 2


def test_failed_checks_go_back_to_the_fix_loop_without_a_human(world):
    rec, services, fake, remote = world
    agent = ScriptedAgent()
    gh = services.github
    real = gh.checks
    state = {"n": 0}

    def checks(n):  # the first look at the PR finds a red check, the next one finds green
        state["n"] += 1
        return {"state": "failure", "total": 1, "failed": ["webapp-ci"], "pending": []} if state["n"] == 1 else real(n)
    gh.checks = checks
    rec = drive(rec, agent, services)
    assert rec.run["status"] == "succeeded", (rec.run.get("reason"), names(rec))
    assert "webapp-ci" in agent.calls["implement"][-1]["reason"]
    assert names(rec).count("follow-up") == 2


def test_auto_merge_approves_only_when_everything_is_proven(world, tmp_path):
    from factory.server import Worker
    rec, services, fake, remote = world
    agent = ScriptedAgent()
    answers = {**ANSWERS, "merge-approval": []}  # stop at the merge gate: drive pops from an empty list -> IndexError
    try:
        drive(rec, agent, services, answers)
    except IndexError:
        pass
    rec = RunRecord.load(rec.dir, fs=Fs(fsync=False))
    assert rec.run["status"] == "waiting_gate"
    worker = Worker(rec.dir.parent.parent, lambda: agent, builtins=Builtins(services), settings_path=tmp_path / "settings.json")
    assert worker.auto_merge_ready() == 0  # off by default
    worker.set_auto_merge(True)
    assert Worker(rec.dir.parent.parent, lambda: agent, settings_path=tmp_path / "settings.json").auto_merge is True  # remembered
    fake.prs[1]["mergeable_state"] = "blocked"
    assert worker.auto_merge_ready() == 0  # GitHub blocks it: not merged
    fake.prs[1]["mergeable_state"] = "clean"
    assert worker.auto_merge_ready() == 1
    rec = drive(rec, agent, services, ANSWERS)
    assert rec.run["status"] == "succeeded" and fake.prs[1]["merged"] is True


def test_a_pull_request_that_starts_conflicting_at_the_merge_gate_goes_back_to_be_fixed(world, tmp_path):
    from factory.server import Worker
    rec, services, fake, remote = world
    agent = ScriptedAgent()
    try:
        drive(rec, agent, services, {**ANSWERS, "merge-approval": []})
    except IndexError:
        pass
    worker = Worker(rec.dir.parent.parent, lambda: agent, builtins=Builtins(services), settings_path=tmp_path / "s.json")  # auto-merge stays off
    fake.prs[1]["mergeable"], fake.prs[1]["mergeable_state"] = False, "dirty"  # another ticket merged first
    assert worker.auto_merge_ready() == 1
    fake.prs[1]["mergeable"], fake.prs[1]["mergeable_state"] = True, "clean"
    rec = drive(RunRecord.load(rec.dir, fs=Fs(fsync=False)), agent, services, ANSWERS)
    assert rec.run["status"] == "succeeded"
    assert any("merge conflicts" in (c.get("reason") or "") for c in agent.calls["implement"])


class Characterizing(ScriptedAgent):
    """A ticket that asks for tests of behaviour that already exists: the plan says so, the tests pass from the start, nothing is built."""

    def run(self, node, impl, inputs, attempt):
        nid = node["id"]
        if nid == "plan":
            self.calls.setdefault(nid, []).append(inputs)
            return AgentResult({"plan": "## In short\nNo new behaviour is built: this adds tests for what already works.",
                                "proofKinds": {"AC-1": "guard", "AC-2": "guard"}})
        if nid == "test-first":
            self.calls.setdefault(nid, []).append(inputs)
            repo = Path(inputs["workspace"]["repo"])
            (repo / "calc.py").write_text(IMPLEMENTATION)  # the behaviour that already exists in the code base
            (repo / "test_calc.py").write_text(TEST_GREEN_AFTER)
            commit_all(repo, "test: pin the existing behaviour")
            return AgentResult({"summary": "the tests pass by design"})
        if nid == "implement":
            self.calls.setdefault(nid, []).append(inputs)
            return AgentResult({"summary": "nothing to build: the behaviour exists"})
        return super().run(node, impl, inputs, attempt)


def test_a_ticket_about_existing_behaviour_goes_from_plan_approval_to_merge_without_a_stuck_gate(world):
    rec, services, fake, remote = world
    # `drive` answers only the plan and merge gates; any escalation would raise KeyError, i.e. a gate the person cannot do anything useful with
    rec = drive(rec, Characterizing(), services)
    assert rec.run["status"] == "succeeded", (rec.run.get("reason"), names(rec))
    seq = names(rec)
    assert not any(n.startswith("escalate") for n in seq) and seq.count("red-check") == 1 and seq.count("red-loop") == 0  # the red loop is only entered when the check fails
    assert fake.prs[1]["merged"] is True


def test_a_ticket_not_marked_as_characterization_still_needs_its_tests_to_fail_first(world):
    rec, services, fake, remote = world

    class PassingTestsWithoutTheMark(Characterizing):
        def run(self, node, impl, inputs, attempt):
            if node["id"] == "plan":
                self.calls.setdefault("plan", []).append(inputs)
                return AgentResult({"plan": "1. tests. 2. implement."})  # does not claim the behaviour exists
            return super().run(node, impl, inputs, attempt)

    with pytest.raises(KeyError):  # the red check refuses passing tests and, after its rounds and a senior check, asks a person: that gate is not in `ANSWERS`
        drive(rec, PassingTestsWithoutTheMark(), services)


def test_the_senior_check_unblocks_a_wrongly_classified_ticket_without_a_person(world):
    rec, services, fake, remote = world

    class PassingTestsWithoutTheMark(Characterizing):
        def run(self, node, impl, inputs, attempt):
            if node["id"] == "plan":
                self.calls.setdefault("plan", []).append(inputs)
                return AgentResult({"plan": "1. tests. 2. implement."})  # says new behaviour, but it already exists
            return super().run(node, impl, inputs, attempt)

    agent = PassingTestsWithoutTheMark(judgments=[{"decision": "recheck", "reason": "", "proofKinds": {"AC-1": "guard", "AC-2": "guard"},
                                                   "judgment": "Both criteria already work today, so their tests pass before the change."}])
    rec = drive(rec, agent, services)
    assert rec.run["status"] == "succeeded", (rec.run.get("reason"), names(rec))
    seq = names(rec)
    assert seq.count("judge-tests") == 1 and not any(n.startswith("escalate") for n in seq)
    assert "red-loop" in seq and seq.count("red-check") >= 2  # the check ran again with the corrected kinds and passed
    assert "caseFile" in agent.calls["judge-tests"][0] and "red-check" in agent.calls["judge-tests"][0]["caseFile"]
    assert "Both criteria already work today" in fake.prs[1]["body"]  # the pull request says what the factory decided by itself


def test_a_persons_note_reaches_the_next_step_whatever_they_decided(world):
    rec, services, fake, remote = world
    agent = ScriptedAgent(implement_fixes_on_retry=False)
    answers = {**ANSWERS, "escalate": [{"decision": "retry", "note": "Use addition, not subtraction."}, {"decision": "abort"}]}
    drive(rec, agent, services, answers=answers)
    notes = [c.get("personNote") for c in agent.calls["implement"]]
    assert notes.count("A person answered 'retry' at 'Escalate' and wrote this for you: Use addition, not subtraction.") == 1  # read once, then gone


def test_the_tests_are_reviewed_before_they_are_locked_and_a_defect_sends_them_back_to_be_rewritten(world):
    rec, services, fake, remote = world
    agent = ScriptedAgent(test_review_verdicts=("fail", "pass"))
    rec = drive(rec, agent, services)
    assert rec.run["status"] == "succeeded", (rec.run.get("reason"), names(rec))
    seq = names(rec)
    assert seq.count("test-first") == 2 and seq.count("test-review") == 2 and seq.count("red-loop") == 1
    # the reviewer's reason reached the agent that rewrites the tests, and the order is test review, then red check, then implementation:
    # the tests are reviewed before anything (a senior check included) can let them through to the implementation
    assert "AC-2 has no test" in agent.calls["test-first"][1]["reason"] and not agent.calls["test-first"][0].get("reason")
    first_pass = seq[seq.index("test-first"):]
    assert first_pass.index("test-review") < first_pass.index("red-check") < first_pass.index("implement")


def test_the_final_review_never_sends_a_run_back_to_change_tests(world):
    rec, services, fake, remote = world
    flow = rec.flow()
    review = next(n for n in flow["nodes"] if n["id"] == "review")
    assert "locked" in review["implementations"][0]["prompt"]  # the final reviewer is told that tests can no longer change


def test_a_changed_locked_test_goes_straight_to_the_senior_check_not_another_round(world):
    rec, services, fake, remote = world

    class WeakensATestFirst(ScriptedAgent):
        def run(self, node, impl, inputs, attempt):
            if node["id"] != "implement":
                return super().run(node, impl, inputs, attempt)
            self.calls.setdefault("implement", []).append(inputs)
            repo = Path(inputs["workspace"]["repo"])
            first = len(self.calls["implement"]) == 1
            (repo / "calc.py").write_text(IMPLEMENTATION)
            (repo / "test_calc.py").write_text(TEST_GREEN_AFTER.replace("== 5", "== 5 or True") if first else TEST_GREEN_AFTER)
            commit_all(repo, "implement" if first else "restore the test")
            return AgentResult({"summary": "done"})

    agent = WeakensATestFirst(judgments=[{"decision": "retry", "judgment": "A locked test was loosened.",
                                          "reason": "Restore test_calc.py exactly as the red check left it."}])
    rec = drive(rec, agent, services)
    assert rec.run["status"] == "succeeded", (rec.run.get("reason"), names(rec))
    seq = names(rec)
    after = seq[seq.index("guard"):]
    assert after[:3] == ["guard", "judge-code-budget", "judge-code"]  # no implement round in between
    assert "Restore test_calc.py" in agent.calls["implement"][1]["reason"]


def test_tests_the_senior_check_accepts_still_pass_through_the_red_check_before_the_implementation(world):
    rec, services, fake, remote = world

    class PassingTestsWithoutTheMark(Characterizing):
        def run(self, node, impl, inputs, attempt):
            if node["id"] == "plan":
                self.calls.setdefault("plan", []).append(inputs)
                return AgentResult({"plan": "1. tests. 2. implement."})
            return super().run(node, impl, inputs, attempt)

    agent = PassingTestsWithoutTheMark(judgments=[{"decision": "accept", "reason": "", "judgment": "The tests are right; the rule does not fit."}])
    rec = drive(rec, agent, services)
    assert rec.run["status"] == "succeeded", (rec.run.get("reason"), names(rec))
    seq = names(rec)
    after = seq[seq.index("judge-tests"):]
    assert after[:3] == ["judge-tests", "red-check", "implement"]  # the red check lets the accepted tests through and locks them
    assert RunRecord.load(rec.dir).read_outputs("red-check", seq.count("red-check"))["reason"].startswith("Accepted as they are")
