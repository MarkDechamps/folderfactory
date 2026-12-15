"""The model of each AI step is a setting; it overrides the flow's model when an agent runs."""

import json
import subprocess
from types import SimpleNamespace

from fastapi.testclient import TestClient

from factory import settings
from factory.catalogue import expand_flow
from factory.container_agent import ContainerAgent
from factory.fakes import FakeAgent
from factory.server import Worker, create_app


def step(name):
    return expand_flow({"schemaVersion": 1, "revision": 1, "name": "t", "nodes": [{"id": name, "use": name}], "edges": []})["nodes"][0]


def agent(tmp_path, **saved):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(saved), "utf-8")
    return ContainerAgent(image="img", settings_path=path)


def attempt(n=1):
    return SimpleNamespace(number=n)


def test_every_step_has_the_model_the_defaults_name(tmp_path):
    a = agent(tmp_path)
    want = {"grill": "claude-haiku-5-5", "plan": "claude-sonnet-5-5", "test-first": "claude-sonnet-5-5", "test-review": "claude-sonnet-5-5",
            "implement": "claude-sonnet-5-5", "judge": "claude-sonnet-5-5", "review": "claude-opus-5-5"}
    assert {n: a.model_for(step(n), {}, attempt()) for n in want} == want
    assert settings.DEFAULTS["modelAnswers"] == "claude-haiku-5-5"


def test_a_later_review_of_the_run_uses_the_re_review_model(tmp_path):
    a = agent(tmp_path)
    assert a.model_for(step("review"), {}, attempt(1)) == "claude-opus-5-5"
    assert a.model_for(step("review"), {}, attempt(2)) == "claude-sonnet-5-5"
    assert a.model_for(step("plan"), {}, attempt(2)) == "claude-sonnet-5-5"  # only the review has a second model


def test_the_setting_overrides_the_flow_and_an_empty_one_falls_back_to_it(tmp_path):
    flow_model = {"model": "claude-opus-5-5"}
    assert agent(tmp_path, modelGrill="claude-sonnet-5-5").model_for(step("grill"), flow_model, attempt()) == "claude-sonnet-5-5"
    assert agent(tmp_path, modelReview="").model_for(step("review"), flow_model, attempt()) == "claude-opus-5-5"
    assert agent(tmp_path, modelGrill="").model_for(step("grill"), {}, attempt()) is None  # the CLI's own default


def test_without_a_settings_file_the_flow_decides(tmp_path):
    bare = ContainerAgent(image="img")
    assert bare.model_for(step("review"), {"model": "m"}, attempt()) == "m"
    assert bare.model_for(step("grill"), {}, attempt()) is None


def test_the_command_carries_the_chosen_model(tmp_path):
    a = agent(tmp_path, modelImplement="claude-haiku-5-5")
    seen = {}
    a._exec = lambda args, name, att: seen.update(args=args) or SimpleNamespace()
    run = {"runId": "r1"}
    a._once(step("implement"), {}, run, tmp_path, tmp_path, attempt(), prompt="p", resume=None)
    assert seen["args"][seen["args"].index("--model") + 1] == "claude-haiku-5-5"


def _cli_answers(monkeypatch):
    seen = {}

    def run(args, **kw):
        seen["args"] = args
        return subprocess.CompletedProcess(args, 0, json.dumps({"result": "ok", "is_error": False}), "")
    monkeypatch.setattr(subprocess, "run", run)
    return seen


def test_answers_use_their_model_setting_before_the_project_advice_model(tmp_path, monkeypatch):
    seen = _cli_answers(monkeypatch)
    a = agent(tmp_path)
    a.advice_model = "from-project"
    a.ask("r1", "why?")
    assert seen["args"][seen["args"].index("--model") + 1] == "claude-haiku-5-5"
    a = agent(tmp_path, modelAnswers="")
    a.advice_model = "from-project"
    a.ask("r1", "why?")
    assert seen["args"][seen["args"].index("--model") + 1] == "from-project"


def test_the_models_are_read_and_saved_through_the_api(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent(), settings_path=tmp_path / "settings.json")))
    assert client.get("/api/settings").json()["models"]["modelGrill"] == "claude-haiku-5-5"
    got = client.post("/api/settings", json={"models": {"modelGrill": "", "modelReview": "claude-sonnet-5-5"}}).json()
    assert got["models"]["modelGrill"] == "" and got["models"]["modelReview"] == "claude-sonnet-5-5"
    assert settings.load(tmp_path / "settings.json")["modelGrill"] == ""  # remembered
    assert client.post("/api/settings", json={"models": {"maxWorkers": "x"}}).status_code == 422
