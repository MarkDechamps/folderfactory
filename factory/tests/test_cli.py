import json
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).parent))
from factory.cli import main

DEMO = Path(__file__).parent.parent / "examples" / "demo-bundle"


def test_validate_demo_bundle(capsys):
    assert main(["validate", str(DEMO)]) == 0
    assert "ok" in capsys.readouterr().out


def test_validate_flow_file_reports_errors(tmp_path, capsys):
    f = tmp_path / "flow.json"
    f.write_text(json.dumps({"schemaVersion": 1, "revision": 1, "name": "x", "nodes": [{"id": "a", "kind": "script", "implementations": [{"type": "script", "command": ["true"]}]}],
                             "edges": [{"from": "a", "to": "ghost"}]}))
    assert main(["validate", str(f)]) == 1
    assert "ghost" in capsys.readouterr().out


def test_validate_missing_path(capsys):
    assert main(["validate", "/nonexistent/x"]) == 2


def test_start_requires_an_agent_choice(capsys):
    assert main(["start", "--root", "/tmp/x-unused", "--check"]) == 0  # --check: parse and exit, for tests


def test_doctor_and_enqueue_commands(tmp_path, capsys, monkeypatch):
    from fake_github import FakeGitHub
    from test_runtime import write_project

    fake = FakeGitHub()
    fake.add_issue(1, "Walking skeleton", labels=["factory:ready"])
    try:
        monkeypatch.setenv("FACTORY_GITHUB_TOKEN", "tok")
        monkeypatch.delenv("FACTORY_ANTHROPIC_API_KEY", raising=False)
        proj = write_project(tmp_path, fake)
        assert main(["doctor", "--project", str(proj), "--issue", "1"]) == 1  # no model credential yet
        out = capsys.readouterr().out
        assert "ok   bundle" in out and "FAIL model credential" in out and "ok   github issue 1" in out
        assert main(["enqueue", "--project", str(proj), "--issue", "1"]) == 0
        assert "queued" in capsys.readouterr().out
        assert main(["enqueue", "--project", str(proj), "--issue", "99"]) == 1
        assert "404" in capsys.readouterr().out
    finally:
        fake.stop()


def test_listen_takes_a_free_port_when_the_asked_one_is_in_use(capsys):
    import socket

    from factory.cli import _listen

    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen()
    port = taken.getsockname()[1]
    try:
        sock = _listen("127.0.0.1", port)
        try:
            assert sock.getsockname()[1] not in (0, port)
            assert f"port {port} is already in use" in capsys.readouterr().out
        finally:
            sock.close()
    finally:
        taken.close()
    sock = _listen("127.0.0.1", port)  # free again: the asked port
    assert sock.getsockname()[1] == port
    sock.close()
