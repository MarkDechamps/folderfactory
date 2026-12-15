"""An Inbox question is answered from the ticket's code: the workspace is mounted read-only and only reading tools are offered."""

import json
import subprocess

from factory.container_agent import ContainerAgent


def _capture(monkeypatch):
    seen = {}

    def run(args, **kw):
        seen["args"] = args
        return subprocess.CompletedProcess(args, 0, json.dumps({"result": "It is in Clock.java.", "is_error": False}), "")
    monkeypatch.setattr(subprocess, "run", run)
    return seen


def test_a_question_reads_the_workspace_read_only_with_reading_tools(tmp_path, monkeypatch):
    seen = _capture(monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    assert ContainerAgent(image="img").ask("r1", "where?", workspace=repo) == "It is in Clock.java."
    args = seen["args"]
    mount = next(a for a in args if str(repo) in a)
    assert "readonly" in mount or mount.endswith(":ro")
    assert args[args.index("--tools") + 1] == "Read,Grep,Glob"
    assert int(args[args.index("--max-turns") + 1]) > 2


def test_without_a_workspace_the_question_gets_no_tools(tmp_path, monkeypatch):
    seen = _capture(monkeypatch)
    ContainerAgent(image="img").ask("r1", "what?")
    args = seen["args"]
    assert args[args.index("--tools") + 1] == "" and args[args.index("--max-turns") + 1] == "2"
