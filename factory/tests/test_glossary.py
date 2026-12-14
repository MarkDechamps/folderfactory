from fastapi.testclient import TestClient

from factory import glossary
from factory.fakes import FakeAgent
from factory.server import Worker, create_app

TEXT = """# Title

Intro text.

## Language

**Run**:
One execution of a flow.
_Avoid_: Job, build

**Gate**:
A node where a run pauses.
It waits for the user.
_Avoid_: Checkpoint
"""


def test_parse_entries():
    e = glossary.parse(TEXT)
    assert [x["term"] for x in e] == ["Run", "Gate"]
    assert e[0] == {"slug": "run", "term": "Run", "definition": "One execution of a flow.", "avoid": ["Job", "build"], "context": "Title"}
    assert e[1]["definition"] == "A node where a run pauses.\nIt waits for the user."


def test_repo_glossary_parses():
    from pathlib import Path
    e = glossary.parse((Path(__file__).resolve().parents[2] / "GLOSSARY.md").read_text("utf-8"))
    assert len(e) > 30 and all(x["definition"] for x in e)
    assert len({x["slug"] for x in e}) == len(e)


def test_missing_file_is_empty(tmp_path):
    assert glossary.load(tmp_path / "nope.md") == []
    assert glossary.load(None) == []


def test_api_serves_glossary(tmp_path):
    g = tmp_path / "GLOSSARY.md"
    g.write_text(TEXT, "utf-8")
    c = TestClient(create_app(tmp_path / "r", Worker(tmp_path / "r", lambda: FakeAgent()), glossary=g))
    assert [x["slug"] for x in c.get("/api/glossary").json()] == ["run", "gate"]
    g.write_text(TEXT + "\n**Node**:\nA step.\n", "utf-8")  # edits show without a restart
    assert len(c.get("/api/glossary").json()) == 3


def test_api_without_glossary_is_empty(tmp_path):
    c = TestClient(create_app(tmp_path / "r", Worker(tmp_path / "r", lambda: FakeAgent())))
    assert c.get("/api/glossary").json() == []


def _git(*a, cwd):
    import subprocess
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


def test_project_glossary_reads_context_files_from_the_cache_clone_and_keeps_both_meanings(tmp_path):
    import json, subprocess
    from factory.runtime import load_project
    src = tmp_path / "src"; (src / "webapp").mkdir(parents=True)
    (src / "CONTEXT.md").write_text("# Pairing\n\n## Language\n\n**Tournament**:\nThe record of pairings.\n\n**Round**:\nOne set of games.\n", "utf-8")
    (src / "webapp" / "CONTEXT.md").write_text("# Tournament Administration\n\n**Tournament**:\nWhat the arbiter runs.\n", "utf-8")
    _git("init", "-q", "-b", "main", cwd=src); _git("add", ".", cwd=src)
    _git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x", cwd=src)
    data = tmp_path / "data"; (data / "cache").mkdir(parents=True)
    subprocess.run(["git", "clone", "-q", "--mirror", str(src), str(data / "cache" / "app.git")], check=True)
    (tmp_path / "g.md").write_text(TEXT, "utf-8")
    pj = tmp_path / "project.json"
    pj.write_text(json.dumps({"name": "p", "github": "o/r", "bundle": "b", "dataDir": str(data), "glossary": "g.md", "baseBranch": "main",
                              "repos": {"app": {"url": "u", "role": "change"}}, "testCommand": ["true"], "junitGlob": "x", "agentImage": "a", "runnerImage": "r"}))
    entries = load_project(pj).glossary_entries()
    by = [(e["slug"], e["context"]) for e in entries]
    assert by[0] == ("tournament", "Tournament Administration")      # most specific context first
    assert ("tournament-pairing", "Pairing") in by and ("round", "Pairing") in by
    assert ("run", "Title") in by                                    # the project's own glossary file comes last
