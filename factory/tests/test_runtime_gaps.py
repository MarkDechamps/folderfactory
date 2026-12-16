"""Characterization tests for project configuration, intake, doctor and the start commands (no Docker needed)."""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from factory import runtime
from factory.cli import main
from factory.fakes import FakeAgent
from factory.runrecord import RunRecord, list_runs
from factory.runtime import GithubIntake, enqueue_tech_debt, load_project, maven_proxy_settings, model_credential
from factory.server import Worker

from fake_github import FakeGitHub
from test_runtime import write_project


@pytest.fixture
def fake():
    f = FakeGitHub()
    f.add_issue(1, "Walking skeleton", body="Boot it.", labels=["factory:ready"])
    yield f
    f.stop()


# ---- project -----------------------------------------------------------------------------------------------------------------------

def test_project_paths_come_from_the_file_or_from_the_factory_defaults(tmp_path, fake):
    proj = load_project(write_project(tmp_path, fake))
    assert proj.bundle_dir.name == "demo-bundle"
    assert proj.tech_debt_bundle_dir.name == "tech-debt-bundle"
    assert proj.glossary_path.name == "GLOSSARY.md"
    own = load_project(write_project(tmp_path, fake, techDebtBundle="mine", glossary="docs/G.md"))
    assert own.tech_debt_bundle_dir == (tmp_path / "mine").resolve()
    assert own.glossary_path == (tmp_path / "docs" / "G.md").resolve()


def test_only_project_facts_enter_a_run_record(tmp_path, fake):
    proj = load_project(write_project(tmp_path, fake, warmCommand=["mvn", "-q", "dependency:go-offline"], secretThing="shh"))
    inputs = proj.public_inputs()
    assert set(inputs) == {"repos", "testCommand", "junitGlob", "baseBranch", "warmCommand"}
    assert "shh" not in json.dumps(inputs)


def test_a_project_glossary_holds_the_projects_words_not_the_factorys(tmp_path, fake):
    assert load_project(write_project(tmp_path, fake)).glossary_entries() == []  # no repo glossary yet, no project file: nothing
    (tmp_path / "words.md").write_text("**Shift**:\nA period of work.\n", "utf-8")
    entries = load_project(write_project(tmp_path, fake, glossary="words.md")).glossary_entries()
    assert [e["term"] for e in entries] == ["Shift"]


# ---- intake ------------------------------------------------------------------------------------------------------------------------

def test_tech_debt_scout_queues_a_run_of_its_own_flow(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "tok")
    proj = load_project(write_project(tmp_path, fake))
    rec = RunRecord.load(enqueue_tech_debt(proj))
    assert rec.run["status"] == "queued" and rec.run["ticket"].startswith("debt-")
    assert rec.run["inputs"]["ticket"]["title"] == "Tech debt scan"


def test_github_intake_lists_open_issues_and_queues_the_picked_one(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "tok")
    proj = load_project(write_project(tmp_path, fake))
    intake = GithubIntake(proj)
    [item] = intake.list()
    assert item["number"] == 1 and item["title"] == "Walking skeleton" and item["body"] == "Boot it."
    assert item["labels"] == [{"name": "factory:ready", "color": "ededed"}]
    assert RunRecord.load(intake.pick(1)).run["ticket"] == "gh-1"
    assert RunRecord.load(intake.scout()).run["ticket"].startswith("debt-")
    assert len(list_runs(proj.runs_dir)) == 2


def test_github_intake_needs_a_token(tmp_path, fake, monkeypatch):
    monkeypatch.delenv("FACTORY_GITHUB_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="FACTORY_GITHUB_TOKEN"):
        GithubIntake(load_project(write_project(tmp_path, fake)))


# ---- doctor, without Docker --------------------------------------------------------------------------------------------------------

def _docker(monkeypatch, *, daemon=True, images=True):
    def run(cmd, **kw):
        if cmd[:2] == ["docker", "info"]:
            if not daemon:
                raise FileNotFoundError("docker")
            return SimpleNamespace(returncode=0, stdout="27.0.1\n", stderr="")
        return SimpleNamespace(returncode=0 if images else 1, stdout="", stderr="")
    monkeypatch.setattr(runtime.subprocess, "run", run)


def test_doctor_is_all_green_when_everything_is_in_place(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "tok")
    monkeypatch.setenv("FACTORY_ANTHROPIC_API_KEY", "sk-x")
    _docker(monkeypatch)
    checks = {c.name: c for c in runtime.doctor(load_project(write_project(tmp_path, fake)), issue=1)}
    assert all(c.ok for c in checks.values())
    assert checks["docker"].detail == "27.0.1" and "image fx-agent:spike" in checks and "image fx-pytest:spike" in checks
    assert "held by the gateway" in checks["model credential"].detail


def test_doctor_names_what_is_missing(tmp_path, fake, monkeypatch):
    monkeypatch.delenv("FACTORY_GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("FACTORY_ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("FACTORY_CLAUDE_OAUTH_TOKEN", raising=False)
    _docker(monkeypatch, daemon=False, images=False)
    checks = {c.name: c for c in runtime.doctor(load_project(write_project(tmp_path, fake)), issue=1)}
    assert not checks["docker"].ok and not checks["github token"].ok and not checks["model credential"].ok
    assert checks["image fx-agent:spike"].detail == "not found locally; build it first"
    assert "github issue 1" not in checks  # without a token the issue is not even asked for


def test_doctor_reports_an_unreadable_issue(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "tok")
    _docker(monkeypatch)
    c = {c.name: c for c in runtime.doctor(load_project(write_project(tmp_path, fake)), issue=99)}["github issue 99"]
    assert not c.ok and "404" in c.detail


def test_the_image_check_treats_a_missing_docker_as_no_image(monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("docker")
    monkeypatch.setattr(runtime.subprocess, "run", boom)
    assert runtime._image_exists("anything") is False


# ---- credentials and proxy settings ---------------------------------------------------------------------------------------------------

def test_the_api_key_wins_over_the_subscription_token(monkeypatch):
    monkeypatch.delenv("FACTORY_ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("FACTORY_CLAUDE_OAUTH_TOKEN", raising=False)
    assert model_credential() is None
    monkeypatch.setenv("FACTORY_CLAUDE_OAUTH_TOKEN", "oat")
    assert model_credential() == ("oauth", "oat")
    monkeypatch.setenv("FACTORY_ANTHROPIC_API_KEY", "key")
    assert model_credential() == ("api_key", "key")


def test_maven_proxy_settings_name_both_protocols():
    xml = maven_proxy_settings("fx-x-proxy", 3128)
    assert xml.count("<host>fx-x-proxy</host>") == 2 and xml.count("<port>3128</port>") == 2
    assert "<protocol>http</protocol>" in xml and "<protocol>https</protocol>" in xml


# ---- the start commands -------------------------------------------------------------------------------------------------------------

def serving(sock) -> dict:
    """Stands in for the server: what it was handed to listen on. Closes the socket, so no real server keeps running."""
    host, port = sock.getsockname()[:2]
    sock.close()
    return {"host": host, "port": port}

def test_start_with_a_project_serves_and_shuts_down_in_the_right_order(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "tok")
    proj = write_project(tmp_path, fake)
    order = []
    worker = Worker(tmp_path / "runs", lambda: FakeAgent())
    monkeypatch.setattr(runtime, "build_worker", lambda project: (worker, lambda: order.append("teardown")))
    monkeypatch.setattr(worker, "stop", lambda: order.append("stop"))
    monkeypatch.setattr(worker, "join", lambda *a: order.append("join"))
    served = {}
    monkeypatch.setattr("factory.cli._serve", lambda app, sock: served.update(serving(sock)) or order.append("serve"))
    assert main(["start", "--project", str(proj), "--port", "9999"]) == 0
    assert order == ["serve", "stop", "teardown", "join"]  # agents die only after the worker knows it is shutting down
    assert served["port"] == 9999 and served["host"] == "127.0.0.1"
    worker._stop.set(); worker._wake.set()


def test_start_without_a_project_serves_with_fake_agents(tmp_path, monkeypatch, capsys):
    served = {}
    monkeypatch.setattr("factory.cli._serve", lambda app, sock: served.update(serving(sock)))
    monkeypatch.setattr(Worker, "start", lambda self: None)
    assert main(["start", "--root", str(tmp_path / "runs"), "--port", "9998"]) == 0
    assert served["port"] == 9998 and (tmp_path / "runs").is_dir()
    assert "http://127.0.0.1:9998" in capsys.readouterr().out


def test_start_with_container_agents_cleans_up_leftovers_first(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr("factory.container_agent.remove_leftovers", lambda: seen.append("janitor"))
    monkeypatch.setattr("factory.cli._serve", lambda app, sock: serving(sock) and seen.append("serve"))
    monkeypatch.setattr(Worker, "start", lambda self: None)
    assert main(["start", "--root", str(tmp_path / "runs"), "--agent", "container", "--image", "img:1"]) == 0
    assert seen == ["janitor", "serve"]


def test_doctor_command_exits_zero_only_when_every_check_is_ok(tmp_path, fake, monkeypatch, capsys):
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "tok")
    monkeypatch.setenv("FACTORY_ANTHROPIC_API_KEY", "sk")
    _docker(monkeypatch)
    assert main(["doctor", "--project", str(write_project(tmp_path, fake))]) == 0
    assert "FAIL" not in capsys.readouterr().out


def test_a_described_tech_debt_run_carries_the_persons_words(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "tok")
    proj = load_project(write_project(tmp_path, fake))
    ticket = RunRecord.load(enqueue_tech_debt(proj, "The date checks are copied in three places.\nSee contracts.")).run["inputs"]["ticket"]
    assert ticket["idea"].startswith("The date checks") and ticket["title"] == "Tech debt: The date checks are copied in three places."
