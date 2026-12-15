"""What the server's own AI answers cost (Inbox questions, "wait, what?", the retro) is recorded with the Run and counted in its cost."""

import json
import subprocess

from factory.advice import ADVICE_COSTS, Answer, advice_cost, record_cost
from factory.agent import NeedsInput
from factory.container_agent import ContainerAgent
from factory.fakes import FakeAgent
from factory.retro import run_retro, worth_a_retro
from factory.runrecord import Fs, RunRecord
from factory.server import Worker
from factory.usecases.inbox import AskAboutInboxItem
from factory.usecases.overview import summary

from tests.test_server import ask_flow


def _cli_answers(monkeypatch, **result):
    seen = {}

    def run(args, **kw):
        seen["args"] = args
        return subprocess.CompletedProcess(args, 0, json.dumps({"result": "Because.", "is_error": False, **result}), "")
    monkeypatch.setattr(subprocess, "run", run)
    return seen


def test_an_answer_carries_its_cost_and_uses_the_advice_model(monkeypatch):
    seen = _cli_answers(monkeypatch, total_cost_usd=0.042)
    answer = ContainerAgent(image="img", advice_model="haiku").ask("r1", "why?")
    assert answer == "Because." and answer.cost_usd == 0.042
    assert seen["args"][seen["args"].index("--model") + 1] == "haiku"


def test_without_an_advice_model_the_cli_picks_its_default(monkeypatch):
    seen = _cli_answers(monkeypatch)
    answer = ContainerAgent(image="img").ask("r1", "why?")
    assert "--model" not in seen["args"] and answer.cost_usd is None


def test_an_inbox_question_adds_its_cost_to_the_run(tmp_path):
    RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    agent = FakeAgent({"grill": [NeedsInput(["Which?"], session_id="s")]})
    Worker(tmp_path / "runs", lambda: agent).tick()
    run_dir = tmp_path / "runs" / "gh-1" / "r1"
    gate_id = next((run_dir / "gates").glob("*.json")).stem
    agent.ask = lambda run_id, prompt, **kw: Answer("Pick A.", 0.5)
    ask = AskAboutInboxItem(tmp_path / "runs", lambda: agent)
    ask.execute("gh-1", "r1", gate_id, "why?")
    ask.explain("gh-1", "r1", gate_id)
    kinds = [json.loads(line)["kind"] for line in (run_dir / ADVICE_COSTS).read_text().splitlines()]
    assert kinds == ["ask", "explain"]
    assert summary(RunRecord.load(run_dir))["progress"]["costUsd"] == 1.0


def test_an_answer_without_a_cost_records_nothing(tmp_path):
    record_cost(tmp_path, "ask", "plain text from an older adapter")
    assert not (tmp_path / ADVICE_COSTS).exists() and advice_cost(tmp_path) == 0.0


def test_a_run_that_went_straight_through_gets_no_retro_call(tmp_path):
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    rec.set_status("succeeded")
    asked = []
    assert run_retro(rec, lambda *a: asked.append(a) or "{}", tmp_path / "lessons.md", tmp_path / "improvements.md") is None
    assert asked == [] and json.loads((rec.dir / "retro.json").read_text())["lessons"] == []


def test_a_person_choosing_otherwise_or_writing_a_note_is_worth_a_retro(tmp_path):
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    rec.set_status("succeeded")
    gates = rec.dir / "gates"
    gates.mkdir()
    gate = {"id": "g1", "node": "approve", "status": "answered", "answer": {"decision": "approve"}}
    (gates / "g1.json").write_text(json.dumps(gate))
    assert not worth_a_retro(RunRecord.load(rec.dir))
    (gates / "g1.json").write_text(json.dumps({**gate, "answer": {"decision": "approve", "note": "names start with should"}}))
    assert worth_a_retro(RunRecord.load(rec.dir))
    (gates / "g1.json").write_text(json.dumps({**gate, "answer": {"decision": "revise"}}))
    assert worth_a_retro(RunRecord.load(rec.dir))


def test_a_retro_records_what_it_cost(tmp_path):
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    rec.set_status("failed", reason="boom")
    run_retro(rec, lambda *a: Answer('{"lessons": [], "improvements": []}', 0.1), tmp_path / "lessons.md", tmp_path / "improvements.md")
    assert advice_cost(rec.dir) == 0.1
