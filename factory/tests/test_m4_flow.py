"""M4 done-criteria against local stand-ins: workspace from a repo, branch pushed, PR opened,
evidence comment updated idempotently."""

import os
import subprocess
from pathlib import Path

from factory.evidence import write_bundle
from factory.github import GitHub, publish_evidence
from factory.workspace import WorkspaceService, changed_protected_paths, git_push

from fake_github import FakeGitHub
from test_workspace import git, remote  # noqa: F401  (fixture)

JUNIT = """<testsuite><testcase classname="a.T" name="creates [AC-1]"/><testcase classname="a.T" name="lists [AC-2]"/></testsuite>"""


def test_ticket_to_pr_with_idempotent_evidence(tmp_path, remote):
    bare, _ = remote
    fake = FakeGitHub()
    gh = GitHub("o/r", "tok", api=fake.url, backoff=0.0)
    fake.add_issue(12, "Create tournament", labels=["factory:ready"])
    try:
        gh.claim(12)
        ws = WorkspaceService(tmp_path / "data").create("gh-12", "Create tournament", change_repos={"backend": str(bare)})
        repo = ws.change["backend"]
        (repo / "Tournament.java").write_text("class Tournament {}")
        git(repo, "add", "-A"); git(repo, "commit", "-m", "feat: tournament")
        assert changed_protected_paths(repo, "origin/main") == []
        git_push(repo, ws.branch, token="tok")
        pr = gh.open_pr(head=ws.branch, base="main", title="Create tournament", body="factory-run: run-1")
        junit = tmp_path / "TEST-a.xml"
        junit.write_text(JUNIT)
        bundle = write_bundle(tmp_path / "ev", run_id="run-1", ticket="gh-12", criteria=["AC-1", "AC-2"],
                              junit_files=[junit], pr_urls=[pr["html_url"]])
        c1 = publish_evidence(gh, 12, bundle)
        c2 = publish_evidence(gh, 12, bundle)  # a resumed Run republishes: no duplicate
        assert c1 == c2 and len(fake.issues[12]["comments"]) == 1
        # new results (a fix commit re-ran the tests): the same comment is updated in place
        junit.write_text(JUNIT.replace('name="lists [AC-2]"/>', 'name="lists [AC-2]"><failure message="no"/></testcase>'))
        bundle = write_bundle(tmp_path / "ev", run_id="run-1", ticket="gh-12", criteria=["AC-1", "AC-2"], junit_files=[junit])
        assert publish_evidence(gh, 12, bundle) == c1
        body = fake.issues[12]["comments"][0]["body"]
        assert "❌ fail" in body and len(fake.issues[12]["comments"]) == 1
        assert "factory:claimed" in [l["name"] for l in fake.issues[12]["labels"]]
        assert subprocess.run(["git", "-C", str(bare), "branch", "--list", ws.branch], capture_output=True, text=True).stdout.strip()
    finally:
        fake.stop()
