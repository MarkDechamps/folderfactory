"""A toy Python repo plus helpers shared by the builtin and end-to-end tests."""

import os
import subprocess
import sys
from pathlib import Path

PYTEST_CMD = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--junitxml=junit.xml"]

TEST_GREEN_AFTER = """from calc import add


def test_adds_two_numbers(record_property):
    record_property("tags", "AC-1")
    assert add(2, 3) == 5


def test_adds_negative_numbers(record_property):
    record_property("tags", "AC-2")
    assert add(-2, -3) == -5
"""

IMPLEMENTATION = "def add(a, b):\n    return a + b\n"


def git(cwd, *args, check=True):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=check).stdout.strip()


def make_remote(tmp_path: Path) -> Path:
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-b", "main")
    (seed / "calc.py").write_text("def add(a, b):\n    return 0\n")
    (seed / "README.md").write_text("toy\n")
    git(seed, "add", "."); git(seed, "commit", "-m", "init")
    bare = tmp_path / "toy-remote.git"
    git(tmp_path, "clone", "--bare", str(seed), str(bare))
    return bare


def commit_all(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD")
