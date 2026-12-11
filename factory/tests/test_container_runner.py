import subprocess
from pathlib import Path

import pytest

from factory.builtins import ContainerRunner
from factory.workspace import WorkspaceService

from toy import IMPLEMENTATION, TEST_GREEN_AFTER, commit_all, make_remote

IMAGE = "fx-pytest:spike"


def ready():
    try:
        return subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=30).returncode == 0
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not ready(), reason=f"needs Docker and image {IMAGE} (factory/docker/pytest.Dockerfile)")

CMD = ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--junitxml=junit.xml"]


def workspace(tmp_path):
    remote = make_remote(tmp_path)
    ws = WorkspaceService(tmp_path / "data").create("gh-1", "toy", change_repos={"toy": str(remote)})
    repo = ws.change["toy"]
    (repo / "test_calc.py").write_text(TEST_GREEN_AFTER)
    commit_all(repo, "tests")
    return repo


def test_tests_run_in_a_network_less_container_and_produce_junit(tmp_path):
    repo = workspace(tmp_path)
    runner = ContainerRunner(IMAGE)
    red = runner.run(repo, CMD, "junit.xml")
    assert red.exit_code == 1 and len(red.junit_files) == 1  # stub implementation: tests fail
    (repo / "calc.py").write_text(IMPLEMENTATION)
    green = runner.run(repo, CMD, "junit.xml")
    assert green.exit_code == 0 and "AC-1" in green.junit_files[0].read_text()
    assert not list(repo.rglob("__pycache__"))  # no bytecode written into the Workspace


def test_container_cannot_reach_the_network(tmp_path):
    repo = workspace(tmp_path)
    (repo / "test_net.py").write_text(
        "import socket\n\ndef test_offline():\n    try:\n        socket.create_connection(('1.1.1.1', 443), timeout=3)\n"
        "        raise AssertionError('network reachable')\n    except OSError:\n        pass\n")
    r = ContainerRunner(IMAGE).run(repo, CMD + ["test_net.py"], "junit.xml")
    assert r.exit_code == 0


def test_timeout_kills_the_container(tmp_path):
    repo = workspace(tmp_path)
    (repo / "test_slow.py").write_text("import time\n\ndef test_slow():\n    time.sleep(60)\n")
    r = ContainerRunner(IMAGE).run(repo, CMD + ["test_slow.py"], "junit.xml", timeout=4)
    assert r.exit_code == 124
    left = subprocess.run(["docker", "ps", "-aq", "--filter", "name=fx-test-"], capture_output=True, text=True).stdout.split()
    assert left == []
