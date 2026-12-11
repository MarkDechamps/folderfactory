"""Run an engine against a container agent in its own process so a test can SIGKILL it.
Usage: _kill_driver.py RECORD_DIR IMAGE FAKE_DIR MODE"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from factory.container_agent import ContainerAgent
from factory.engine import Engine
from factory.runrecord import RunRecord
from factory.sandbox import Mount

rec_dir, image, fake, mode = sys.argv[1:5]
agent = ContainerAgent(image=image, claude_bin="/fake/claude.js", extra_mounts=[Mount(Path(fake), "/fake", True)],
                       extra_env={"FAKE_CLAUDE_MODE": mode})
Engine(agent).run(RunRecord.load(Path(rec_dir)))
