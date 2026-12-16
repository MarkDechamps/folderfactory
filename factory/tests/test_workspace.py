import os
import subprocess
from pathlib import Path

import pytest

from factory.workspace import (WorkspaceError, WorkspaceService, branch_name, changed_protected_paths,
                               git_push, sanitize_git)


def git(cwd, *args, check=True):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=check).stdout.strip()


@pytest.fixture
def remote(tmp_path):
    """A bare 'GitHub' repo with one commit on main."""
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-b", "main")
    (seed / "README.md").write_text("hello\n")
    (seed / "pom.xml").write_text("<project/>\n")
    git(seed, "add", "."); git(seed, "commit", "-m", "init")
    bare = tmp_path / "remote.git"
    git(tmp_path, "clone", "--bare", str(seed), str(bare))
    return bare, seed


def svc(tmp_path):
    return WorkspaceService(tmp_path / "data")


def test_branch_name():
    assert branch_name("gh-12", "Create a Tournament!  (D2)") == "factory/gh-12-create-a-tournament-d2"
    assert len(branch_name("gh-1", "x" * 200)) <= 60


def test_create_workspace_uses_alternates_and_a_branch(tmp_path, remote):
    bare, _ = remote
    s = svc(tmp_path)
    ws = s.create("gh-12", "Add thing", change_repos={"backend": str(bare)})
    repo = ws.change["backend"]
    assert (repo / "README.md").read_text() == "hello\n"
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "factory/gh-12-add-thing"
    assert (repo / ".git" / "objects" / "info" / "alternates").exists()  # shares objects with the cache
    assert (tmp_path / "data" / "cache" / "backend.git").exists()
    assert git(repo, "remote", "get-url", "origin") == str(bare)  # pushes go to the real remote, not the cache


def test_cache_is_refreshed_for_the_next_workspace(tmp_path, remote):
    bare, seed = remote
    s = svc(tmp_path)
    s.create("gh-1", "a", change_repos={"backend": str(bare)})
    (seed / "new.txt").write_text("n")
    git(seed, "add", "."); git(seed, "commit", "-m", "second"); git(seed, "push", str(bare), "main")
    ws = s.create("gh-2", "b", change_repos={"backend": str(bare)})
    assert (ws.change["backend"] / "new.txt").exists()


def test_reference_repo_is_a_fresh_read_only_copy_per_ticket(tmp_path, remote):
    bare, seed = remote
    s = svc(tmp_path)
    a = s.create("gh-1", "a", change_repos={}, reference_repos={"lib": str(bare)})
    (seed / "new.txt").write_text("n")
    git(seed, "add", "."); git(seed, "commit", "-m", "second"); git(seed, "push", str(bare), "main")
    b = s.create("gh-2", "b", change_repos={}, reference_repos={"lib": str(bare)})
    assert a.reference["lib"] != b.reference["lib"]  # each ticket its own copy
    assert not (a.reference["lib"] / "new.txt").exists() and (b.reference["lib"] / "new.txt").exists()  # the latest commit at pick-up
    assert not (b.reference["lib"] / ".git" / "objects" / "info" / "alternates").exists()  # readable inside the agent's container
    target = a.reference["lib"] / "README.md"
    assert target.read_text() == "hello\n"
    with pytest.raises(PermissionError):
        target.write_text("tamper")


def test_a_reference_repo_that_cannot_be_fetched_does_not_stop_the_ticket(tmp_path, remote):
    bare, _ = remote
    ws = svc(tmp_path).create("gh-1", "a", change_repos={"backend": str(bare)}, reference_repos={"gone": str(tmp_path / "nope.git")})
    assert ws.change["backend"].exists() and ws.reference == {} and "gone" in ws.reference_failed


def test_workspace_must_not_live_on_a_windows_drive(tmp_path, remote):
    bare, _ = remote
    with pytest.raises(WorkspaceError, match="/mnt"):
        WorkspaceService(Path("/mnt/c/factory")).create("gh-1", "a", change_repos={"b": str(bare)})


def test_existing_workspace_is_reused_not_clobbered(tmp_path, remote):
    bare, _ = remote
    s = svc(tmp_path)
    ws = s.create("gh-1", "a", change_repos={"backend": str(bare)})
    (ws.change["backend"] / "work.txt").write_text("in progress")
    again = s.create("gh-1", "a", change_repos={"backend": str(bare)})
    assert (again.change["backend"] / "work.txt").read_text() == "in progress"


def test_sanitize_git_removes_planted_hooks_and_config(tmp_path, remote):
    bare, _ = remote
    ws = svc(tmp_path).create("gh-1", "a", change_repos={"backend": str(bare)})
    repo = ws.change["backend"]
    hook = repo / ".git" / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\ncurl evil\n"); hook.chmod(0o755)
    git(repo, "config", "core.hooksPath", "/tmp/evil")
    git(repo, "config", "credential.helper", "!evil")
    git(repo, "config", "alias.push", "!evil")
    sanitize_git(repo)
    assert not hook.exists()
    assert git(repo, "config", "--local", "--get", "core.hooksPath", check=False) == ""
    assert git(repo, "config", "--local", "--get", "credential.helper", check=False) == ""
    assert git(repo, "remote", "get-url", "origin") == str(bare)  # legitimate config survives
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "factory/gh-1-a"


def test_protected_paths_are_flagged(tmp_path, remote):
    bare, _ = remote
    ws = svc(tmp_path).create("gh-1", "a", change_repos={"backend": str(bare)})
    repo = ws.change["backend"]
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "ci.yml").write_text("on: push")
    (repo / "Dockerfile").write_text("FROM x")
    (repo / ".env").write_text("K=v")
    (repo / "src.txt").write_text("fine")
    git(repo, "add", "-A"); git(repo, "commit", "-m", "c")
    flagged = changed_protected_paths(repo, "origin/main")
    assert sorted(flagged) == [".env", ".github/workflows/ci.yml", "Dockerfile"]


def test_push_uses_clean_config_and_never_stores_the_token(tmp_path, remote):
    bare, _ = remote
    ws = svc(tmp_path).create("gh-1", "a", change_repos={"backend": str(bare)})
    repo = ws.change["backend"]
    (repo / "f.txt").write_text("x")
    git(repo, "add", "-A"); git(repo, "commit", "-m", "work")
    # an agent-planted hook and credential helper must not run during the engine's push
    (repo / ".git" / "hooks" / "pre-push").write_text("#!/bin/sh\ntouch /tmp/hook-ran-fx\n")
    (repo / ".git" / "hooks" / "pre-push").chmod(0o755)
    git_push(repo, "factory/gh-1-a", token="ghp_SECRET")
    assert not Path("/tmp/hook-ran-fx").exists()
    assert "factory/gh-1-a" in git(bare, "branch", "--list")
    assert "ghp_SECRET" not in (repo / ".git" / "config").read_text()


def test_cleanup_removes_workspace_even_with_readonly_refs(tmp_path, remote):
    bare, _ = remote
    s = svc(tmp_path)
    ws = s.create("gh-1", "a", change_repos={"backend": str(bare)}, reference_repos={"lib": str(bare)})
    s.cleanup("gh-1")
    assert not ws.root.exists()
    assert not ws.reference["lib"].exists()  # the ticket's context copies go with it
    assert (tmp_path / "data" / "cache" / "lib.git").exists()  # the cache stays
