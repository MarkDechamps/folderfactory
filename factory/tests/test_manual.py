from fastapi.testclient import TestClient
from factory.fakes import FakeAgent
from factory.server import Worker, create_app


def test_api_serves_the_readme_as_manual(tmp_path):
    readme = tmp_path / "README.md"
    readme.write_text("# factory\n\nHello.\n", "utf-8")
    c = TestClient(create_app(tmp_path / "r", Worker(tmp_path / "r", lambda: FakeAgent()), manual=readme))
    assert c.get("/api/manual").text == "# factory\n\nHello.\n"
    readme.write_text("# factory\n\nChanged.\n", "utf-8")  # edits show without a restart
    assert "Changed." in c.get("/api/manual").text


def test_api_manual_defaults_to_this_package_readme(tmp_path):
    c = TestClient(create_app(tmp_path / "r", Worker(tmp_path / "r", lambda: FakeAgent())))
    assert c.get("/api/manual").text.startswith("# factory")


def test_api_manual_missing_is_empty(tmp_path):
    c = TestClient(create_app(tmp_path / "r", Worker(tmp_path / "r", lambda: FakeAgent()), manual=tmp_path / "none.md"))
    assert c.get("/api/manual").text == ""


def test_project_name(tmp_path):
    root = tmp_path / "r"
    assert TestClient(create_app(root, Worker(root, lambda: FakeAgent()))).get("/api/project").json() == {"name": None}
    c = TestClient(create_app(root, Worker(root, lambda: FakeAgent()), project="planning"))
    assert c.get("/api/project").json() == {"name": "planning"}
