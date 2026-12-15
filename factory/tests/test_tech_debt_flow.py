"""The tech-debt scout flow end to end on a toy repo: scripted scout agent, fake GitHub, real engine and built-ins."""

import json
from pathlib import Path

import pytest

from factory.agent import AgentResult
from factory.builtins import Builtins, Services, UnsafeLocalRunner
from factory.bundle import check_bundle, instantiate_bundle
from factory.engine import Engine, answer_gate
from factory.github import GitHub
from factory.runrecord import Fs, RunRecord
from factory.workspace import WorkspaceService

from fake_github import FakeGitHub
from toy import PYTEST_CMD, make_remote

BUNDLE = Path(__file__).parent.parent / "examples" / "tech-debt-bundle"


class Scout:
    def __init__(self):
        self.seen = []

    def run(self, node, impl, inputs, attempt):
        assert node["id"] == "scout", node["id"]
        self.seen.append(inputs)
        n = len(self.seen)
        return AgentResult({"title": f"Extract helper {n}", "body": "## Context\nx\n## Acceptance criteria\n- AC-1 y", "labels": []})


@pytest.fixture
def world(tmp_path):
    remote = make_remote(tmp_path)
    fake = FakeGitHub()
    fake.add_issue(3, "Already open")
    gh = GitHub("o/r", "tok", api=fake.url, backoff=0.0)
    services = Services(workspaces=WorkspaceService(tmp_path / "data"), runner=UnsafeLocalRunner(), github=gh, token="tok",
                        sleep=lambda s: None, poll_interval=0, max_polls=1)
    project = {"repos": {"toy": {"url": str(remote), "role": "change"}}, "testCommand": PYTEST_CMD, "junitGlob": "junit.xml", "baseBranch": "main"}
    rec = RunRecord.create(tmp_path / "runs", ticket="debt-1", run_id="r1", flow=instantiate_bundle(BUNDLE), fs=Fs(fsync=False),
                           inputs={"ticket": {"id": "debt-1", "number": 0, "title": "Tech debt scan", "body": ""}, "project": project})
    yield rec, services, fake
    fake.stop()


def run(rec, agent, services):
    rec = RunRecord.load(rec.dir, fs=Fs(fsync=False))
    return Engine(agent, builtins=Builtins(services)).run(rec)


def open_gate(rec):
    return next(json.loads(p.read_text()) for p in sorted((rec.dir / "gates").glob("*.json")) if json.loads(p.read_text())["status"] == "open")


def test_bundle_is_valid():
    assert check_bundle(BUNDLE).ok


def test_issue_is_only_created_after_approval_and_carries_the_ai_ready_labels(world):
    rec, services, fake = world
    agent = Scout()
    assert run(rec, agent, services) == "waiting_gate"
    assert agent.seen[0]["existingIssues"] == ["#3 Already open"]
    assert len(fake.issues) == 1  # nothing filed yet
    answer_gate(rec, open_gate(rec)["id"], {"decision": "create"})
    assert run(rec, agent, services) == "succeeded"
    new = fake.issues[4]
    assert new["title"] == "Extract helper 1" and sorted(l["name"] for l in new["labels"]) == ["factory:ready", "tech-debt"]


def test_another_asks_the_scout_again_and_tells_it_what_was_rejected(world):
    rec, services, fake = world
    agent = Scout()
    run(rec, agent, services)
    answer_gate(rec, open_gate(rec)["id"], {"decision": "another"})
    assert run(rec, agent, services) == "waiting_gate"
    assert agent.seen[1]["title"] == "Extract helper 1"
    answer_gate(rec, open_gate(rec)["id"], {"decision": "create"})
    assert run(rec, agent, services) == "succeeded"
    assert fake.issues[4]["title"] == "Extract helper 2" and len(fake.issues) == 2


def test_creating_the_same_title_twice_does_not_duplicate(world):
    rec, services, fake = world
    b = Builtins(services)
    att = rec.start_attempt("create-issue", implementation="builtin")
    a = b.run("create-issue", rec, att, {"title": "Same", "body": "b", "labels": []}, {"labels": ["tech-debt"]})
    c = b.run("create-issue", rec, att, {"title": "same", "body": "b", "labels": []}, {"labels": ["tech-debt"]})
    assert a["issueNumber"] == c["issueNumber"] and len(fake.issues) == 2


def test_a_persons_own_description_reaches_the_scout_which_writes_for_people(world, tmp_path):
    rec, services, fake = world
    rec.update_run(inputs={**rec.run["inputs"], "ticket": {**rec.run["inputs"]["ticket"], "idea": "The date checks are copied in three places."}})
    agent = Scout()
    assert run(rec, agent, services) == "waiting_gate"
    assert agent.seen[0]["ticket"]["idea"] == "The date checks are copied in three places."
    impl = next(n for n in rec.flow()["nodes"] if n["id"] == "scout")["implementations"][0]
    assert impl["writesForPeople"] is True and "ticket.idea" in impl["prompt"] and "## For the engineer" in impl["prompt"]


def test_the_scout_writes_criteria_that_do_not_invite_extra_guard_checks():
    """A drafted criterion "no test in the project uses a label" made the plan add a new guard test that the plan reviewer then
    rejected as more than the ticket asks for. The scout learns how its criteria are used and checks its draft once against that."""
    flow = instantiate_bundle(BUNDLE)
    prompt = next(n for n in flow["nodes"] if n["id"] == "scout")["implementations"][0]["prompt"]
    assert "How the criteria are used" in prompt and "the code review confirms this" in prompt
    assert "Check before you hand over" in prompt and "Do this once" in prompt
    assert "no new checks, guards or tests beyond the criteria" in prompt
