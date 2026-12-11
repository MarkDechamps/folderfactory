import json
import os
from pathlib import Path

import pytest

from factory.runtime import Project, doctor, enqueue, load_project
from factory.runrecord import RunRecord, list_runs

from fake_github import FakeGitHub

DEMO = Path(__file__).parent.parent / "examples" / "demo-bundle"


@pytest.fixture
def fake():
    f = FakeGitHub()
    f.add_issue(1, "Walking skeleton", body="Boot the app.\n\nAC: it starts.", labels=["factory:ready"])
    yield f
    f.stop()


def write_project(tmp_path, fake, **over):
    doc = {"name": "arbiter", "github": "o/r", "githubApi": fake.url, "bundle": str(DEMO), "baseBranch": "main",
           "repos": {"app": {"url": "https://example.invalid/o/r.git", "role": "change"}},
           "testCommand": ["mvn", "-B", "verify"], "junitGlob": "target/surefire-reports/TEST-*.xml",
           "agentImage": "fx-agent:spike", "runnerImage": "fx-pytest:spike", "dataDir": str(tmp_path / "data")}
    doc.update(over)
    p = tmp_path / "project.json"
    p.write_text(json.dumps(doc))
    return p


def test_load_project_validates_required_fields(tmp_path, fake):
    p = write_project(tmp_path, fake)
    proj = load_project(p)
    assert proj.name == "arbiter" and proj.runs_dir == tmp_path / "data" / "runs"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"name": "x"}))
    with pytest.raises(ValueError, match="github"):
        load_project(bad)


def test_data_dir_on_a_windows_drive_is_refused(tmp_path, fake):
    p = write_project(tmp_path, fake, dataDir="/mnt/c/factory")
    with pytest.raises(ValueError, match="/mnt"):
        load_project(p)


def test_enqueue_creates_a_queued_run_from_the_issue(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "tok")
    proj = load_project(write_project(tmp_path, fake))
    d = enqueue(proj, 1)
    rec = RunRecord.load(d)
    assert rec.run["status"] == "queued" and rec.run["ticket"] == "gh-1"
    ticket = rec.run["inputs"]["ticket"]
    assert ticket["title"] == "Walking skeleton" and ticket["number"] == 1 and "Boot the app" in ticket["body"]
    assert rec.run["inputs"]["project"]["testCommand"] == ["mvn", "-B", "verify"]
    assert "secret" not in json.dumps(rec.run).lower() and "tok" not in json.dumps(rec.run["inputs"])
    assert rec.flow()["nodes"][0]["origin"] == "catalogue/setup"  # the frozen flow is the expanded bundle
    assert len(list_runs(proj.runs_dir)) == 1


def test_enqueue_without_a_token_or_unknown_issue_is_a_clear_error(tmp_path, fake, monkeypatch):
    proj = load_project(write_project(tmp_path, fake))
    monkeypatch.delenv("FACTORY_GITHUB_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="FACTORY_GITHUB_TOKEN"):
        enqueue(proj, 1)
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "tok")
    with pytest.raises(RuntimeError, match="404"):
        enqueue(proj, 99)


def test_doctor_reports_each_prerequisite(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "tok")
    monkeypatch.delenv("FACTORY_ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("FACTORY_CLAUDE_OAUTH_TOKEN", raising=False)
    proj = load_project(write_project(tmp_path, fake))
    checks = {c.name: c for c in doctor(proj, issue=1)}
    assert checks["bundle"].ok and checks["github token"].ok and checks["github issue 1"].ok
    assert not checks["model credential"].ok and "FACTORY_ANTHROPIC_API_KEY" in checks["model credential"].detail
    assert checks["docker"].ok  # this machine has Docker running during the test run, or the check says why not
    monkeypatch.setenv("FACTORY_ANTHROPIC_API_KEY", "sk-x")
    assert {c.name: c for c in doctor(proj, issue=1)}["model credential"].ok
    monkeypatch.delenv("FACTORY_ANTHROPIC_API_KEY")
    monkeypatch.setenv("FACTORY_CLAUDE_OAUTH_TOKEN", "oat-x")
    c = {c.name: c for c in doctor(proj, issue=1)}["model credential"]
    assert c.ok and "exposed to the agent" in c.detail


def test_build_worker_assembles_the_sandbox_and_tears_it_down(tmp_path, fake, monkeypatch):
    import subprocess

    from factory.runtime import build_worker

    if subprocess.run(["docker", "image", "inspect", "fx-agent:spike"], capture_output=True).returncode != 0:
        pytest.skip("needs Docker and the fx-agent image")
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "tok")
    monkeypatch.setenv("FACTORY_ANTHROPIC_API_KEY", "sk-test-not-real")
    monkeypatch.delenv("FACTORY_CLAUDE_OAUTH_TOKEN", raising=False)
    proj = load_project(write_project(tmp_path, fake, name="smoke"))
    worker, teardown = build_worker(proj)
    try:
        nets = subprocess.run(["docker", "network", "ls", "--format", "{{.Name}}"], capture_output=True, text=True).stdout.split()
        assert "fx-smoke" in nets and worker.builtins is not None
        assert worker.make_agent().profile.gateway == "http://fx-smoke-gateway:8080"
        assert "sk-test-not-real" not in repr(worker.make_agent().profile)
    finally:
        teardown()
    nets = subprocess.run(["docker", "network", "ls", "--format", "{{.Name}}"], capture_output=True, text=True).stdout.split()
    assert "fx-smoke" not in nets


def test_oauth_mode_has_no_gateway_and_passes_the_token_to_the_agent_only(tmp_path, fake, monkeypatch):
    import subprocess

    from factory.runtime import build_worker

    if subprocess.run(["docker", "image", "inspect", "fx-agent:spike"], capture_output=True).returncode != 0:
        pytest.skip("needs Docker and the fx-agent image")
    monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "tok")
    monkeypatch.delenv("FACTORY_ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("FACTORY_CLAUDE_OAUTH_TOKEN", "oat-test-not-real")
    proj = load_project(write_project(tmp_path, fake, name="smokeo", runnerNetwork="proxy", buildCaches={"m2": "/cache/m2"}))
    worker, teardown = build_worker(proj)
    try:
        agent = worker.make_agent()
        assert agent.profile.gateway is None and agent.profile.proxy.endswith(":3128")
        assert agent.extra_env["CLAUDE_CODE_OAUTH_TOKEN"] == "oat-test-not-real" and "MAVEN_OPTS" in agent.extra_env
        assert [m.container for m in agent.extra_mounts] == ["/cache/m2"]
        runner = worker.builtins.s.runner
        assert runner.profile.network == "fx-smokeo" and "oat-test" not in repr(runner.env)  # the runner never sees the model token
        assert runner.env["MAVEN_ARGS"] == "-s /cache/mavenhome/settings.xml" and "fx-smokeo-proxy" in (proj.data_dir / "cache/mvn/mavenhome/settings.xml").read_text() and (proj.data_dir / "cache" / "m2").is_dir()
        names = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True).stdout.split()
        assert "fx-smokeo-proxy" in names and "fx-smokeo-gateway" not in names
    finally:
        teardown()
