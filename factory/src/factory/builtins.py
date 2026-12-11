"""Built-in (trusted, engine-side) node implementations used by the demo flow (map ticket 25).

These hold the privileges agents never get: git push, tracker access, merge. Pass/fail verdicts are computed
from JUnit results by script, never from an agent's opinion (ticket 04).
"""

from __future__ import annotations

import json
import re
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .evidence import build_trace_matrix, parse_junit, render_comment, write_bundle
from .github import GitHub, publish_evidence
from .sandbox import Mount, Profile, docker_run_args
from .workspace import WorkspaceService, branch_name, git_push, _git


@dataclass
class RunnerResult:
    exit_code: int
    junit_files: list[Path]
    output: str = ""


class UnsafeLocalRunner:
    """Runs the test command directly on the host. Tests only: Workspace-derived code belongs in a container."""

    def run(self, repo: Path, command: list[str], junit_glob: str, timeout: int = 900) -> RunnerResult:
        for old in repo.glob(junit_glob):
            old.unlink()
        # no bytecode: an edit of the same size within the same second would otherwise run a stale .pyc
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        r = subprocess.run(command, cwd=repo, capture_output=True, text=True, timeout=timeout, env=env)
        return RunnerResult(r.returncode, sorted(repo.glob(junit_glob)), (r.stdout + r.stderr)[-4000:])


class ContainerRunner:
    """Runs the test command in an ephemeral, non-root, network-less container with only the Workspace mounted."""

    def __init__(self, image: str, profile: Profile | None = None, docker: str = "docker",
                 env: dict[str, str] | None = None, mounts: list[Mount] | None = None):
        self.image = image
        self.profile = profile or Profile(name="runner", uid=os.getuid(), network=None)
        self.docker = docker
        self.env = env or {}
        self.mounts = mounts or []

    def run(self, repo: Path, command: list[str], junit_glob: str, timeout: int = 900) -> RunnerResult:
        for old in repo.glob(junit_glob):
            old.unlink()
        name = f"fx-test-{os.getpid()}-{int(time.time() * 1000) % 10_000_000}"
        args = docker_run_args(name=name, run_id="runner", image=self.image, profile=self.profile,
                               mounts=[Mount(repo, "/work", False), *self.mounts], env={"PYTHONDONTWRITEBYTECODE": "1", **self.env},
                               command=command, docker=self.docker)
        try:
            r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            subprocess.run([self.docker, "rm", "-f", name], capture_output=True)
            return RunnerResult(124, [], f"timed out after {timeout}s")
        return RunnerResult(r.returncode, sorted(repo.glob(junit_glob)), (r.stdout + r.stderr)[-4000:])


@dataclass
class Services:
    workspaces: WorkspaceService
    runner: Any
    github: GitHub | None = None
    token: str | None = None
    sleep: Callable[[float], None] = time.sleep
    poll_interval: float = 30.0
    max_polls: int = 120


def _project(rec) -> dict:
    return rec.run["inputs"]["project"]


def _summary(cases) -> dict:
    return {"total": len(cases), "failed": sum(c.status == "failed" for c in cases),
            "errors": sum(c.status == "error" for c in cases), "skipped": sum(c.status == "skipped" for c in cases)}


_TEST_DIRS = {"test", "tests", "__tests__", "e2e", "spec", "specs", "it", "integration-test"}
_TEST_NAME = re.compile(r"(^test_|_test\.|Tests?\.|IT\.|ITCase\.|\.test\.|\.spec\.|^conftest\.py$)")


def is_test_path(path: str) -> bool:
    """Tests are guarded after the red check; build files (pom.xml, package.json...) are not: the implementation needs them."""
    parts = path.split("/")
    return any(p.lower() in _TEST_DIRS for p in parts[:-1]) or bool(_TEST_NAME.search(parts[-1]))


class Builtins:
    def __init__(self, services: Services):
        self.s = services
        self._table: dict[str, Callable] = {
            "setup-workspace": self.setup_workspace, "red-check": self.red_check, "run-tests": self.run_tests,
            "test-guard": self.test_guard, "open-pr": self.open_pr, "follow-up": self.follow_up, "merge": self.merge,
            "retro-enqueue": self.retro_enqueue, "list-issues": self.list_issues, "create-issue": self.create_issue,
        }

    def run(self, name: str, rec, attempt, inputs: dict, params: dict) -> dict:
        fn = self._table[name]
        return fn(rec, inputs, params)

    # -- workspace ---------------------------------------------------------------

    def setup_workspace(self, rec, inputs, params) -> dict:
        project, ticket = _project(rec), inputs.get("ticket") or rec.run["inputs"]["ticket"]
        changes = {n: r["url"] for n, r in project["repos"].items() if r.get("role", "change") == "change"}
        refs = {n: r["url"] for n, r in project["repos"].items() if r.get("role") == "reference"}
        ws = self.s.workspaces.create(ticket["id"], ticket["title"], change_repos=changes, reference_repos=refs)
        repo = next(iter(ws.change.values()))
        rec.update_run(workspace=str(repo))
        return {"workspace": {"repo": str(repo), "branch": ws.branch, "base": project.get("baseBranch", "main"),
                              "repos": {n: str(p) for n, p in ws.change.items()}}}

    # -- proof ---------------------------------------------------------------------

    def _run_tests(self, rec, ws: dict):
        project = _project(rec)
        repo = Path(ws["repo"])
        res = self.s.runner.run(repo, project["testCommand"], project.get("junitGlob", "junit.xml"))
        cases = [c for f in res.junit_files for c in parse_junit(f)]
        out = rec.dir / "artifacts"
        out.mkdir(exist_ok=True)
        (out / "test-output.log").write_text(res.output[-20000:])  # last run's build output, for humans and for the reason below
        return repo, res, cases

    def red_check(self, rec, inputs, params) -> dict:
        ws, criteria = inputs["workspace"], inputs["acceptanceCriteria"]
        repo, res, cases = self._run_tests(rec, ws)
        sha = _git(repo, "rev-parse", "HEAD")
        matrix = build_trace_matrix(criteria, cases)
        problems = []
        if not res.junit_files:
            problems.append("the build produced no test results, so no test could run (build or compile error?). Build output tail:\n" + res.output[-1500:])
        for row in matrix["rows"] if res.junit_files else []:
            if row["verdict"] == "untested":
                problems.append(f"{row['criterion']} has no tagged test")
                continue
            bad = [f"{t['name']} ({t['status']})" for t in row["tests"] if t["status"] != "failed"]
            if bad:
                kind = "errored instead of failing" if any("(error)" in b for b in bad) else "did not fail on the baseline"
                problems.append(f"{row['criterion']}: {kind}: {', '.join(bad)}")
        (rec.dir / "artifacts").mkdir(exist_ok=True)
        (rec.dir / "artifacts" / "red.json").write_text(json.dumps({"sha": sha, "rows": matrix["rows"], "problems": problems}, indent=2))
        return {"verdict": "fail" if problems else "pass", "reason": "; ".join(problems), "redSha": sha}

    def run_tests(self, rec, inputs, params) -> dict:
        ws, criteria, ticket = inputs["workspace"], inputs["acceptanceCriteria"], inputs["ticket"]
        repo, res, cases = self._run_tests(rec, ws)
        matrix = build_trace_matrix(criteria, cases)
        bundle = write_bundle(rec.dir / "evidence", run_id=rec.run["runId"], ticket=ticket["id"], criteria=criteria,
                              junit_files=res.junit_files)
        problems = [f"{r['criterion']}: {r['verdict']}" for r in matrix["rows"] if r["verdict"] != "pass"]
        if res.exit_code != 0 and not problems:
            problems.append(f"test command exited with {res.exit_code}")
        if not res.junit_files:
            problems.append("no test results were produced (build failure?): " + res.output[-200:])
        return {"verdict": "fail" if problems else "pass", "reason": "; ".join(problems),
                "report": _summary(cases), "evidence": str(bundle)}

    def test_guard(self, rec, inputs, params) -> dict:
        ws, red = inputs["workspace"], inputs["redSha"]
        repo = Path(ws["repo"])
        protected = [f for f in _git(repo, "diff", "--name-only", f"origin/{ws['base']}..{red}").splitlines() if is_test_path(f)]
        changed = _git(repo, "diff", "--name-status", f"{red}..HEAD", "--", *protected).splitlines() if protected else []
        return {"verdict": "fail" if changed else "pass",
                "reason": ("acceptance tests were changed after the red check: " + ", ".join(c.replace("\t", " ") for c in changed)) if changed else ""}

    # -- delivery -------------------------------------------------------------------

    def open_pr(self, rec, inputs, params) -> dict:
        gh = self.s.github
        ws, ticket, evidence = inputs["workspace"], inputs["ticket"], Path(inputs["evidence"])
        repo = Path(ws["repo"])
        git_push(repo, ws["branch"], token=self.s.token)
        body = f"factory-run: {rec.run['runId']}\n\nCloses #{ticket['number']}"
        pr = gh.open_pr(head=ws["branch"], base=params.get("base", ws["base"]), title=ticket["title"], body=body)
        matrix = json.loads((evidence / "trace.json").read_text())
        (evidence / "comment.md").write_text(render_comment(rec.run["runId"], ticket["id"], matrix, [pr["html_url"]]))
        publish_evidence(gh, ticket["number"], evidence)
        return {"prNumber": pr["number"], "prUrl": pr["html_url"], "headSha": pr["head"]["sha"]}

    def follow_up(self, rec, inputs, params) -> dict:
        gh, n = self.s.github, inputs["prNumber"]
        for i in range(self.s.max_polls):
            c = gh.checks(n)
            if c["state"] == "success":
                return {"state": "ready", "failed": [], "reason": ""}
            if c["state"] == "failure":
                return {"state": "needs-human", "failed": c["failed"], "reason": "checks failed: " + ", ".join(c["failed"])}
            if i < self.s.max_polls - 1:
                self.s.sleep(self.s.poll_interval)
        return {"state": "needs-human", "failed": [], "reason": f"timed out waiting for checks after {self.s.max_polls} polls"}

    def merge(self, rec, inputs, params) -> dict:
        self.s.github.merge_pr(inputs["prNumber"], inputs["headSha"], params.get("method", "squash"))
        return {"merged": True}

    # -- tech debt scout ------------------------------------------------------------

    def list_issues(self, rec, inputs, params) -> dict:
        issues = self.s.github.list_open_issues()[: params.get("max", 100)]
        return {"existingIssues": [f"#{i['number']} {i['title']}" for i in issues]}

    def create_issue(self, rec, inputs, params) -> dict:
        gh, title = self.s.github, inputs["title"].strip()
        same = next((i for i in gh.list_open_issues() if i["title"].strip().lower() == title.lower()), None)
        issue = same or gh.create_issue(title, inputs["body"], sorted({*params.get("labels", []), *inputs.get("labels", [])}))
        return {"issueNumber": issue["number"], "issueUrl": issue.get("html_url", "")}

    def retro_enqueue(self, rec, inputs, params) -> dict:
        q = rec.dir / "retro-queue.json"
        queue = json.loads(q.read_text()) if q.exists() else []
        queue += [{"kind": k, "run": rec.run["runId"]} for k in params.get("kinds", ["automation", "lesson", "skill", "domain"])]
        q.write_text(json.dumps(queue, indent=2))
        return {"queued": len(queue)}
