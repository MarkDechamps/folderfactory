"""Container adapter against a real Docker daemon, with a fake `claude` inside the container.
Skipped when Docker or the agent image is unavailable."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from factory.container_agent import ContainerAgent, list_leftovers, remove_leftovers, turn_schema
from factory.engine import Engine, answer_input
from factory.runrecord import Fs, RunRecord
from factory.sandbox import Mount

from helpers import agent_impl, flow, node

IMAGE = "fx-agent:spike"
FAKE = Path(__file__).parent / "fakeclaude"
S = {"type": "string"}


def docker_ready() -> bool:
    try:
        r = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=30)
        return r.returncode == 0
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not docker_ready(), reason=f"Docker or image {IMAGE} not available")


def agent(mode="done", **kw):
    env = {"FAKE_CLAUDE_MODE": mode, **kw.pop("env", {})}
    return ContainerAgent(image=IMAGE, claude_bin="/fake/claude.js", extra_mounts=[Mount(FAKE, "/fake", True)],
                          extra_env=env, **kw)


def make(tmp_path, outputs=None, impl=None):
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    n = node("work", "agent", impls=[impl or agent_impl("do the thing", model="haiku")], outputs=outputs or {"x": S})
    f = flow([n], [])
    return RunRecord.create(tmp_path / "runs", ticket="t", run_id="r1", flow=f, fs=Fs(fsync=False), workspace=str(ws))


@pytest.fixture(autouse=True)
def janitor():
    remove_leftovers()
    yield
    remove_leftovers()


def test_tiny_node_runs_in_a_container_and_returns_a_typed_result(tmp_path):
    rec = make(tmp_path)
    assert Engine(agent()).run(rec) == "succeeded"
    rec = RunRecord.load(rec.dir)
    assert rec.read_outputs("work", 1) == {"x": "1"}
    att = rec.attempts("work")[0]
    assert att["sessionId"].startswith("fake-") and att["costUsd"] == 0.001
    assert (rec.dir / "nodes/work/1/log.jsonl").read_text().count("\n") >= 2
    assert list_leftovers() == []  # --rm: nothing left behind


def test_container_is_hardened_and_holds_no_credentials(tmp_path, monkeypatch):
    # secrets in the engine's own environment must never reach the container
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-real")
    rec = make(tmp_path, outputs={"probe": {"type": "object"}})
    from factory.sandbox import Profile
    prof = Profile(name="agent", uid=os.getuid(), gateway="http://gw.invalid:8080")
    assert Engine(agent("probe", profile=prof)).run(rec) == "succeeded"
    probe = RunRecord.load(rec.dir).read_outputs("work", 1)["probe"]
    assert probe["uid"] == os.getuid() != 0
    assert probe["dockerSock"] is False and probe["ssh"] is False
    assert probe["canWriteRoot"] is False  # read-only root filesystem
    assert probe["canWriteWork"] is True
    assert probe["cwd"] == "/work"
    assert probe["anthropicKey"] == "dummy-key-held-by-gateway" and probe["baseUrl"] == "http://gw.invalid:8080"
    keys = probe["envKeys"]
    assert "GITHUB_TOKEN" not in keys and not any(k.startswith(("SSH_", "DOCKER_", "AWS_")) for k in keys)
    assert (tmp_path / "ws" / "probe.txt").exists()  # the workspace mount is the only writable host path


def test_no_network_by_default(tmp_path):
    out = subprocess.run(
        ["docker", "run", "--rm", "--network", "none", IMAGE, "node", "-e",
         "require('net').connect(443,'1.1.1.1').on('error',e=>{console.log('blocked');process.exit(0)}).on('connect',()=>{console.log('open');process.exit(0)})"],
        capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "blocked"


def test_needs_input_round_trip_resumes_the_same_session(tmp_path):
    rec = make(tmp_path)
    ag = agent("needs_input")
    assert Engine(ag).run(rec) == "waiting_input"
    rec = RunRecord.load(rec.dir)
    gate = json.loads((rec.dir / "gates/work-1-in1.json").read_text())
    assert gate["questions"] == ["Which database?"]
    first_session = rec.attempts("work")[0]["sessionId"]
    answer_input(rec, "work-1-in1", ["postgres"])
    assert Engine(ag).run(RunRecord.load(rec.dir)) == "succeeded"
    rec = RunRecord.load(rec.dir)
    done = rec.attempts("work")[1]
    assert done["sessionId"] == first_session  # --resume kept the session
    log = (rec.dir / "nodes/work/2/log.jsonl").read_text()
    assert "got: The human answered" in log and "A: postgres" in log


def test_usage_limit_pauses_the_run(tmp_path):
    rec = make(tmp_path)
    assert Engine(agent("limit")).run(rec) == "paused_limit"
    rec = RunRecord.load(rec.dir)
    assert rec.run["resumeAt"] == "2099-01-01T00:00:00Z" or rec.run["resumeAt"].startswith("20")
    assert rec.attempts("work")[0]["status"] == "interrupted"
    assert Engine(agent("done")).run(rec) == "succeeded"  # after the reset
    assert RunRecord.load(rec.dir).attempts("work")[1]["status"] == "succeeded"


def test_missing_structured_result_fails_the_attempt(tmp_path):
    rec = make(tmp_path)
    assert Engine(agent("plain")).run(rec) == "failed"
    assert "structured" in RunRecord.load(rec.dir).attempts("work")[0]["error"]


def test_timeout_kills_the_container(tmp_path):
    rec = make(tmp_path)
    t = time.time()
    assert Engine(agent("hang", timeout=4)).run(rec) == "failed"
    assert time.time() - t < 40
    assert "timed out" in RunRecord.load(rec.dir).attempts("work")[0]["error"]
    assert list_leftovers() == []


def test_kill_the_engine_then_resume_the_same_session(tmp_path):
    rec = make(tmp_path)
    driver = Path(__file__).parent / "_kill_driver.py"
    p = subprocess.Popen([sys.executable, str(driver), str(rec.dir), IMAGE, str(FAKE), "hang"])
    sess_file = rec.dir / "nodes/work/1/session.json"
    for _ in range(120):
        if sess_file.exists():
            break
        time.sleep(0.5)
    assert sess_file.exists(), "the agent never reported its session"
    session = json.loads(sess_file.read_text())["sessionId"]
    p.send_signal(signal.SIGKILL)  # a hard kill: no cleanup runs in the engine
    p.wait()
    assert RunRecord.load(rec.dir).attempts("work")[0]["status"] == "running"
    assert list_leftovers(), "an orphaned container survives the engine"
    assert remove_leftovers() >= 1  # janitor at engine start
    (rec.dir / "run.lock").write_text(json.dumps({"pid": 2**22 + 7, "heartbeat": 0}))  # a dead engine's lease
    from factory.engine import recover
    assert recover(tmp_path / "runs") == ["t/r1"]
    assert Engine(agent("done")).run(RunRecord.load(rec.dir)) == "succeeded"
    rec = RunRecord.load(rec.dir)
    atts = rec.attempts("work")
    assert [a["status"] for a in atts] == ["interrupted", "succeeded"]
    assert atts[1]["sessionId"] == session
    assert f"resume={session}" in (rec.dir / "nodes/work/2/log.jsonl").read_text()


def test_turn_schema_lists_declared_ports():
    s = turn_schema({"outputs": {"a": {"type": "string"}, "b": {"type": "integer"}}})
    assert s["required"] == ["status", "outputs"] and "anyOf" not in s  # the API refuses combinators at the top level
    assert "a, b" in s["properties"]["outputs"]["description"]
    assert s["properties"]["outputs"]["properties"]["b"] == {"type": "integer"}


def test_blocked_reason_is_taken_from_the_summary_output():
    """The agent explained itself in outputs.summary; the person must not see '(no reason given)'."""
    import pytest
    from factory.agent import Blocked
    from factory.container_agent import ContainerAgent
    from factory.stream import TurnResult
    res = TurnResult(status="blocked", outputs={"summary": "an older test contradicts this ticket"})
    with pytest.raises(Blocked) as e:
        ContainerAgent._to_result(res, None)
    assert "older test contradicts" in e.value.reason


def test_a_resumed_session_gets_the_reason_and_the_current_instructions(tmp_path):
    from factory.container_agent import ContainerAgent
    seen = {}
    agent = ContainerAgent.__new__(ContainerAgent)
    agent._once = lambda *a, prompt, resume, **k: seen.update(prompt=prompt) or __import__("factory.stream", fromlist=["TurnResult"]).TurnResult(status="done", outputs={})
    agent._previous = lambda *a: {"_session": "s1"}
    agent._run_dir = lambda att: tmp_path
    (tmp_path / "run.json").write_text('{"workspace": null, "runId": "r"}')
    att = type("A", (), {"number": 2})()
    agent.run({"id": "implement"}, {"prompt": "NEW RULES"}, {"reason": "you were blocked: X"}, att)
    assert "you were blocked: X" in seen["prompt"] and "NEW RULES" in seen["prompt"]



def test_context_repositories_are_mounted_read_only_and_named_in_the_prompt(tmp_path):
    from factory.container_agent import context_mounts, context_note
    lib = tmp_path / "lib"
    lib.mkdir()
    run = {"contextRepos": {"lib": str(lib), "gone": str(tmp_path / "missing")}, "contextFailed": {"ui": "clone failed"}}
    assert [(m.container, m.read_only) for m in context_mounts(run)] == [("/repos/lib", True)]
    note = context_note(run)
    assert "/repos/lib" in note and "/repos/gone" not in note and "ui" in note and "/work" in note
    assert context_note({}) == "" and context_mounts({}) == []
