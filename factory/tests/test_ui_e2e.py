"""Browser round trip (ticket 24): a Run pauses for a question, the answer typed in the browser
resumes it, the approval Gate is clicked, the Run succeeds. Playwright runs in the runner image;
the server runs here. Skipped without Docker, the runner image or a built UI."""

import json
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from factory.agent import NeedsInput
from factory.fakes import FakeAgent
from factory.runrecord import Fs, RunRecord
from factory.server import Worker, create_app

from helpers import agent_impl, emit, flow, node
from test_server import ask_flow

ROOT = Path(__file__).parent.parent
UI = ROOT / "ui"
RUNNER = "fx-runner:spike"


def ready() -> bool:
    if not (UI / "dist" / "index.html").exists():
        return False
    try:
        return subprocess.run(["docker", "image", "inspect", RUNNER], capture_output=True, timeout=30).returncode == 0
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not ready(), reason="needs Docker, the fx-runner image and a built UI (factory/build_ui.sh)")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("", 0))
        return s.getsockname()[1]


def test_question_answer_gate_round_trip_in_a_real_browser(tmp_path):
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-12", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    agent = FakeAgent({"grill": [NeedsInput(["Which database?", "Which port?"], summary="This Run builds the storage layer. It cannot start until it knows the database."), {"spec": "use postgres"}]})
    worker = Worker(root, lambda: agent, interval=0.3)
    gl = tmp_path / "GLOSSARY.md"
    gl.write_text("**Run**:\nOne execution of a flow.\n_Avoid_: Job\n\n**Gate**:\nA node where a run pauses.\n", "utf-8")
    worker.start()
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(root, worker, ui_dir=UI / "dist", glossary=gl), host="0.0.0.0", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.05)
    out = tmp_path / "shots"
    out.mkdir()
    out.chmod(0o777)
    try:
        r = subprocess.run(
            ["docker", "run", "--rm", "--add-host=host.docker.internal:host-gateway", "-e", f"BASE=http://host.docker.internal:{port}", "-e", "OUT=/out",
             "-v", f"{UI / 'e2e' / 'inbox.js'}:/e2e/inbox.js:ro", "-v", f"{out}:/out", "fx-runner:spike", "node", "/e2e/inbox.js"],
            capture_output=True, text=True, timeout=180)
        line = [l for l in r.stdout.splitlines() if l.startswith("E2E-")]
        assert line and line[-1].startswith("E2E-OK"), (r.stdout + r.stderr)[-800:]
    finally:
        server.should_exit = True
        worker.stop()
        t.join(timeout=5)
    rec = RunRecord.load(root / "gh-12" / "r1")
    assert rec.run["status"] == "succeeded"
    gate = json.loads((rec.dir / "gates" / "grill-1-in1.json").read_text())
    assert gate["answers"] == ["postgres", "5432"]
    assert gate["remarks"] == "Keep it simple."
    assert json.loads((rec.dir / "gates" / "approve-1.json").read_text())["answer"] == {"decision": "approve"}
    assert (out / "3-runs.png").exists()
    keep = ROOT / "ui" / "e2e" / "screenshots"
    keep.mkdir(exist_ok=True)
    for f in out.glob("*.png"):
        (keep / f.name).write_bytes(f.read_bytes())
