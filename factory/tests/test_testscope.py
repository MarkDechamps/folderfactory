"""Which tests the factory runs: by default only the test classes the branch added or changed; the Settings page can widen that to the touched
Spring Modulith modules or to the full suite."""

import json
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from factory.fakes import FakeAgent
from factory.server import Worker, create_app
from factory.testscope import TestScope, agent_note, scoped_command, touched_modules

MVN = ["./mvnw", "-B", "verify"]
APP = "src/main/java/be/x/app"
TESTS = "src/test/java/be/x/app"


def _git(repo, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo, check=True, capture_output=True)


def _write(repo, path, text="class X {}\n"):
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(text)


def _modulith(tmp_path):
    """A Spring Modulith app on origin/main; the branch changes the orders module and adds a test for it, plus a root-level test."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _write(repo, f"{APP}/Application.java", "@SpringBootApplication\npublic class Application {}\n")
    _write(repo, f"{APP}/orders/Order.java")
    _write(repo, f"{APP}/billing/Invoice.java")
    _write(repo, f"{TESTS}/billing/InvoiceTest.java")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _write(repo, f"{APP}/orders/Order.java", "class Order { int n; }\n")
    _write(repo, f"{TESTS}/orders/PlacingAnOrderTest.java")
    _write(repo, f"{TESTS}/ArchitectureTest.java")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "change")
    return repo


def _scope(tmp_path, **switches):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps(switches))
    return TestScope(p)


def test_by_default_only_the_test_classes_of_the_branch_run(tmp_path):
    repo = _modulith(tmp_path)
    cmd, what = scoped_command(MVN, repo, "main", _scope(tmp_path))
    assert cmd == [*MVN, "-Dtest=ArchitectureTest,ArchitectureTest$*,PlacingAnOrderTest,PlacingAnOrderTest$*", "-Dsurefire.failIfNoSpecifiedTests=false"]
    assert what.startswith("only ArchitectureTest")


def test_the_module_switch_adds_every_test_of_the_touched_modules(tmp_path):
    repo = _modulith(tmp_path)
    assert touched_modules(repo, "main") == ["be/x/app/orders"]  # billing is untouched; the root package is no module
    cmd, _ = scoped_command(MVN, repo, "main", _scope(tmp_path, runModuleTests=True))
    assert cmd[3].endswith(",be/x/app/orders/**/*")


def test_the_full_switch_and_other_build_tools_run_everything(tmp_path):
    repo = _modulith(tmp_path)
    assert scoped_command(MVN, repo, "main", _scope(tmp_path, runFullTestSuite=True, runModuleTests=True)) == (MVN, "the full test suite")
    assert scoped_command(["pytest", "-q"], repo, "main", _scope(tmp_path))[0] == ["pytest", "-q"]
    assert scoped_command(MVN, repo, "main", TestScope())[0] == MVN  # no settings file (tests, the CLI): as before


def test_a_branch_without_test_changes_runs_the_full_suite(tmp_path):
    repo = _modulith(tmp_path)
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert scoped_command(MVN, repo, "main", _scope(tmp_path))[0] == MVN


def test_the_agents_are_told_to_run_only_their_own_tests_unless_the_full_suite_is_on(tmp_path):
    note = agent_note(MVN, _scope(tmp_path))
    assert "./mvnw -B verify -Dtest=ClassName" in note and "Never run the whole suite" in note and "module" not in note
    assert "**/*" in agent_note(MVN, _scope(tmp_path, runModuleTests=True))
    assert agent_note(MVN, _scope(tmp_path, runFullTestSuite=True)) == "" and agent_note(["pytest"], _scope(tmp_path)) == ""


def test_the_test_switches_are_settings_that_are_remembered(tmp_path):
    root, path = tmp_path / "runs", tmp_path / "settings.json"
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent(), settings_path=path)))
    s = client.get("/api/settings").json()
    assert s["runFullTestSuite"] is False and s["runModuleTests"] is False
    client.post("/api/settings", json={"runModuleTests": True})
    assert TestScope(path).modules and not TestScope(path).full
    again = TestClient(create_app(root, Worker(root, lambda: FakeAgent(), settings_path=path)))
    assert again.get("/api/settings").json()["runModuleTests"] is True
