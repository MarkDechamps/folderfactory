"""Built-in (trusted, engine-side) node implementations used by the demo flow (map ticket 25).

These hold the privileges agents never get: git push, tracker access, merge. Pass/fail verdicts are computed
from JUnit results by script, never from an agent's opinion (ticket 04).
"""

from __future__ import annotations

import contextlib
import json
from datetime import datetime, timedelta, timezone
import re
import shutil
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import proofkinds, remarks, runcontext, settings, testmap
from .evidence import CRITERION, build_trace_matrix, canon, parse_junit, render_comment, render_pr_body, write_bundle
from .github import GitHub, GitHubError, checks_reason
from .sandbox import Mount, Profile, docker_run_args
from .testscope import TestScope, scoped_command
from .testtimes import Timed, kind_of
from .testtags import add_source_criteria
from .workspace import WorkspaceService, branch_name, changed_protected_paths, git_push, sanitize_git, refresh_base_note, merged_baseline, git, branch_changes


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.M)


def _hunks(repo: Path, a: str, b: str, path: str) -> list[tuple[int, int, int, int]]:
    """(old start, old count, new start, new count) of each change between two versions of one file."""
    out = git(repo, "diff", "--no-color", "--no-ext-diff", "-U0", a, b, "--", path)
    return [(int(m[1]), int(m[2] or 1), int(m[3]), int(m[4] or 1)) for m in _HUNK.finditer(out)]


_MARK_ANN = re.compile(r"@(?:[\w.]*\.)?(?:Tag|DisplayName)\(\s*\"[^\"]*\bAC[-_]?\d+[^\"]*\"\s*\)\s*")
_MARK_PREFIX = re.compile(r"(?<![A-Za-z0-9])(?:AC_?\d+_)+")
_TAG_IMPORT = re.compile(r"^\s*import\s+org\.junit\.jupiter\.api\.(?:Tag|DisplayName)\s*;\s*$")


def _unmarked(lines: list[str]) -> list[str]:
    """The lines without criterion marks: ``@Tag("AC-1")``, ``@DisplayName("AC-1: ...")``, ``AC_1_`` name prefixes and their imports.
    Removing those changes no test: the test map links criteria to tests now (see testmap), and reviewers ask for them to go."""
    out = []
    for line in lines:
        if _TAG_IMPORT.match(line):
            continue
        line = _MARK_PREFIX.sub("", _MARK_ANN.sub("", line))
        if line.strip():
            out.append(line.rstrip())
    return out


def _diff_hunks(repo: Path, a: str, b: str, path: str) -> list[tuple[int, int, list[str], list[str]]]:
    """(old start, old count, old lines, new lines) of each change between two versions of one file."""
    out: list[tuple[int, int, list[str], list[str]]] = []
    for line in git(repo, "diff", "--no-color", "--no-ext-diff", "-U0", a, b, "--", path).splitlines():
        m = _HUNK.match(line)
        if m:
            out.append((int(m[1]), int(m[2] or 1), [], []))
        elif out and line[:1] == "-" and not line.startswith("---"):
            out[-1][2].append(line[1:])
        elif out and line[:1] == "+" and not line.startswith("+++"):
            out[-1][3].append(line[1:])
    return out


def _touched_test_lines(repo: Path, fork: str, reference: str, path: str) -> list[int]:
    """Lines the test-first step wrote in this file (as numbered in ``reference``) that were edited or deleted since, or that got a line
    inserted between or right above them (an added ``@Disabled``). Edits to the rest of the file, such as older tests a new rule breaks, are allowed,
    and so is taking criterion marks out (see ``_unmarked``)."""
    written = {n for _os, _oc, ns, nc in _hunks(repo, fork, reference, path) for n in range(ns, ns + nc)}
    touched: set[int] = set()
    for os_, oc, old, new in _diff_hunks(repo, reference, "HEAD", path):
        if _unmarked(old) == _unmarked(new):
            continue
        if oc:
            touched |= written & set(range(os_, os_ + oc))
        elif os_ + 1 in written:  # inserted after line os_: inside the new test, or right above it
            touched.add(os_ + 1)
    return sorted(touched)


@dataclass
class RunnerResult:
    exit_code: int
    junit_files: list[Path]
    output: str = ""
    reused_from: str = ""  # when these are the kept results of an earlier run: when that run was made


OUTPUT_KEPT = 2_000_000  # characters of a build's output: Maven prints the compiler's warnings long before the end


def _clear_results(repo: Path, junit_glob: str) -> None:
    """Old results must never be mistaken for the results of this run."""
    for old in repo.glob(junit_glob):
        old.unlink()


def _result(repo: Path, junit_glob: str, done: subprocess.CompletedProcess) -> RunnerResult:
    return RunnerResult(done.returncode, sorted(repo.glob(junit_glob)), (done.stdout + done.stderr)[-OUTPUT_KEPT:])


class UnsafeLocalRunner:
    """Runs the test command directly on the host. Tests only: Workspace-derived code belongs in a container."""

    def run(self, repo: Path, command: list[str], junit_glob: str, timeout: int = 900) -> RunnerResult:
        _clear_results(repo, junit_glob)
        # no bytecode: an edit of the same size within the same second would otherwise run a stale .pyc
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        return _result(repo, junit_glob, subprocess.run(command, cwd=repo, capture_output=True, text=True, timeout=timeout, env=env))


# One test run at a time through the project's shared test Docker daemon (``testDocker``): Runs work in parallel threads of one engine, and two
# builds starting Kafka, Postgres and RabbitMQ containers in the same daemon at once made a container fail at startup. Agents that run tests
# themselves are not held by this lock; a daemon per Run would cover them too.
_TEST_DOCKER = threading.Lock()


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
        _clear_results(repo, junit_glob)
        name = f"fx-test-{os.getpid()}-{int(time.time() * 1000) % 10_000_000}"
        args = docker_run_args(name=name, run_id="runner", image=self.image, profile=self.profile,
                               mounts=[Mount(repo, "/work", False), *self.mounts], env={"PYTHONDONTWRITEBYTECODE": "1", **self.env},
                               command=command, docker=self.docker)
        try:
            with _TEST_DOCKER if self.profile.docker_host else contextlib.nullcontext():
                r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            subprocess.run([self.docker, "rm", "-f", name], capture_output=True)
            return RunnerResult(124, [], f"timed out after {timeout}s")
        return _result(repo, junit_glob, r)


@dataclass
class Services:
    workspaces: WorkspaceService
    runner: Any
    github: GitHub | None = None
    token: str | None = None
    tracker: Any = None  # where tickets live; None = the GitHub issues of ``github``
    sleep: Callable[[float], None] = time.sleep
    poll_interval: float = 30.0
    max_polls: int = 120
    overlap_poll: float = 120.0
    test_scope: TestScope = field(default_factory=TestScope)  # which tests the red check and verify run (Settings page)
    settings_path: Path | None = None  # settings.json: the extra repositories every ticket reads (Settings page)
    ask: Callable[..., str] | None = None  # a read-only AI answer (``ContainerAgent.ask``): answers PR remarks that ask for no code change


def _tracker(s: Services):
    if s.tracker is None:
        from .tracker import GitHubTracker
        s.tracker = GitHubTracker(s.github)
    return s.tracker


def _project(rec) -> dict:
    return rec.run["inputs"]["project"]


def _case_id(c) -> str:
    return f"{c.classname}.{c.name}"


def _failing(cases) -> list[str]:
    return sorted({_case_id(c) for c in cases if c.status in ("failed", "error")})


def _regressions(rec, cases) -> list[str]:
    """Tests that fail now and did not fail at the red check, which ran the same tests on the unchanged baseline. Without a red check there is no
    baseline to compare with, so nothing is judged. Failing tests are not stopped by the build itself: projects run Maven with
    -Dmaven.test.failure.ignore, which makes the exit code 0 whatever happens."""
    try:
        before = set(json.loads((rec.dir / "artifacts" / "red.json").read_text("utf-8")).get("failing"))
    except (OSError, ValueError, TypeError):
        return []
    return [t for t in _failing(cases) if t not in before]


def _summary(cases) -> dict:
    return {"total": len(cases), "failed": sum(c.status == "failed" for c in cases),
            "errors": sum(c.status == "error" for c in cases), "skipped": sum(c.status == "skipped" for c in cases)}


MARK_HELP = testmap.HELP


def _red_sha(rec) -> str | None:
    try:
        return json.loads((rec.dir / "artifacts" / "red.json").read_text("utf-8")).get("sha")
    except (OSError, ValueError):
        return None


DISPUTE_HELP = ("If you are sure this rule is wrong for this ticket (for example a criterion already works today, no test can observe it, or a "
                "criterion requires the locked test to change), do not bend the work to pass the check: say why in your `dispute` output, and a "
                "senior check decides.")


LAST_RUN = "last-test-run"


def _pinned_commit(ws: dict) -> str | None:
    """The commits the tests run on (the main repository and every other changed one), when no working tree has anything uncommitted;
    None otherwise: results then belong to no commit. Ignored files (build output, local settings) are not part of it."""
    shas = []
    for repo in dict.fromkeys([ws["repo"], *(ws.get("repos") or {}).values()]):
        if git(Path(repo), "status", "--porcelain", check=False).strip():
            return None
        sha = git(Path(repo), "rev-parse", "HEAD", check=False).strip()
        if not sha:
            return None
        shas.append(sha)
    return ",".join(shas)


def _rerun_asked_since(rec, t: float) -> bool:
    """Someone said the last results cannot be trusted after they were made: a senior check (``rerunTests``: a flaky test, a broken
    environment) or a person answering any gate (a Retry after an escalation means "try again for real", never "show me the same failure")."""
    for f in (rec.dir / "nodes").glob("*/*/outputs/rerunTests.json"):
        try:
            if f.stat().st_mtime > t and json.loads(f.read_text("utf-8")) is True:
                return True
        except (OSError, ValueError):
            continue
    for f in (rec.dir / "gates").glob("*.json"):
        try:
            gate = json.loads(f.read_text("utf-8"))
            when = gate.get("answeredAt") if isinstance(gate, dict) and not gate.get("auto") else None
            if when and datetime.fromisoformat(when.replace("Z", "+00:00")).timestamp() > t:
                return True
        except (OSError, ValueError, AttributeError):
            continue
    return False


# Signs that a failed run says something about the machine, not about the code: the same commit may well pass on the next try. Such a run is
# never reused. A wrong guess costs one real build; missing one leaves the Run replaying a failure no code change can fix (a Kafka container
# that did not start because another ticket's tests were starting theirs in the same test Docker daemon). Assertion failures and compile errors
# are not in the list: the same code gives them again, so they are reused.
ENVIRONMENT_TROUBLE = re.compile("|".join([
    # Testcontainers and Docker
    r"ContainerLaunchException", r"Container startup failed", r"Could not (?:create/)?start container", r"Could not find a valid Docker environment",
    r"DockerClientException", r"Wait strategy failed", r"Timed out waiting for (?:container|log output|.*port)", r"Connection refused",
    # the machine ran out of something, or a test JVM died
    r"OutOfMemoryError", r"OOMKilled", r"Cannot allocate memory", r"No space left on device", r"forked VM terminated without",
    r"error in the forked process",
    # Maven and the network
    r"Could not transfer artifact", r"Connection reset", r"Read timed out", r"Connect(?:ion)? timed out", r"UnknownHostException",
]), re.I)
COMPILE_ERROR = re.compile(r"COMPILATION ERROR|Compilation failure", re.I)
DEPRECATION = re.compile(r"deprecat|marked for removal", re.I)
JAVAC_WARNING = re.compile(r"^\[WARNING\]\s+(\S+\.java)(?::\[(\d+)(?:,\d+)?\])?:?\s+(.*)$", re.M)
CUT_OFF = (124, 137, 143)  # timed out, killed (also what an out-of-memory kill looks like), stopped


def _errors_in(files: list[Path]) -> str:
    """The text of the failed and errored tests in JUnit reports: type, message and stack trace."""
    import xml.etree.ElementTree as ET
    out = []
    for f in files:
        try:
            root = ET.parse(f).getroot()
        except (OSError, ET.ParseError):
            continue
        for el in root.iter():
            if el.tag in ("failure", "error"):
                out.append(f"{el.get('type', '')} {el.get('message', '')} {el.text or ''}")
    return "\n".join(out)


def _environmental(res: RunnerResult) -> str | None:
    """Why this run's failure may be the environment's fault rather than the code's (None when it passed, or failed for a reason the same code
    would give again). Such results are never kept or reused: the next test step builds for real."""
    if res.exit_code == 0:
        return None
    if res.exit_code in CUT_OFF or "timed out after" in res.output:
        return f"the run was cut off (exit code {res.exit_code})"
    m = ENVIRONMENT_TROUBLE.search(_errors_in(res.junit_files)) or ENVIRONMENT_TROUBLE.search(res.output)
    if m:
        return f"signs of trouble in the test environment ({m.group(0)})"
    if not res.junit_files and not COMPILE_ERROR.search(res.output):
        return "the build failed without test results and without a compile error"
    return None


def _compiler_warnings(output: str, changed: list[str]) -> tuple[list[str], list[str]]:
    """The javac warnings in Maven output about the Java files the branch changed, as "File.java:37 text" lines: the deprecation and
    marked-for-removal ones, and the others."""
    java = [n for n in changed if n.endswith(".java")]
    found = [(path, line, text) for path, line, text in JAVAC_WARNING.findall(output) if any(path.endswith("/" + n) or path == n for n in java)]
    lines = [(DEPRECATION.search(text), f"{Path(path).name}{':' + line if line else ''} {text}") for path, line, text in found]
    return [t for d, t in lines if d], [t for d, t in lines if not d]


def _last_run(rec, step: str) -> Path:
    return rec.dir / "artifacts" / LAST_RUN / step


def _reused(rec, step: str, key: dict) -> RunnerResult | None:
    """The results of this step's last test run, when it ran on the same commits with the same command, runner and report files, nobody
    asked to run again since, and its failure was not the environment's. Same code and same tests give the same results, so a recheck after
    a changed rule, or a round that changed nothing, does not wait for the build."""
    keep = _last_run(rec, step)
    try:
        meta = json.loads((keep / "meta.json").read_text("utf-8"))
        made = (keep / "meta.json").stat().st_mtime
        output = (keep / "output.log").read_text("utf-8", "replace")
    except (OSError, ValueError):
        return None
    if not key.get("sha") or meta.get("key") != key or _rerun_asked_since(rec, made):
        return None
    res = RunnerResult(int(meta.get("exitCode", 0)), sorted((keep / "junit").glob("*.xml")), output,
                       reused_from=datetime.fromtimestamp(made, timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
    return None if _environmental(res) else res  # kept by an older factory that did not tell the environment's failures apart


def _keep_run(rec, step: str, key: dict, res: RunnerResult) -> None:
    keep = _last_run(rec, step)
    shutil.rmtree(keep, ignore_errors=True)
    if not key.get("sha") or _environmental(res):
        return
    (keep / "junit").mkdir(parents=True)
    for i, f in enumerate(res.junit_files):
        shutil.copyfile(f, keep / "junit" / f"{i:04d}-{Path(f).name}")
    (keep / "output.log").write_text(res.output[-OUTPUT_KEPT:], "utf-8")
    (keep / "meta.json").write_text(json.dumps({"key": key, "exitCode": res.exit_code}), "utf-8")


REUSE_NOTE = "(The tests were not run again: "


def _without_reuse_note(reason: str | None) -> str:
    """The complaint itself: a reused result says the same as the run it came from."""
    return (reason or "").split(" " + REUSE_NOTE)[0]


def _reuse_note(res: RunnerResult) -> str:
    return (f"{REUSE_NOTE}these are the results of the run of {res.reused_from} on the same commit with the same command. "
            "Answering any question of the Run, or a senior check asking for it, makes the next check run them for real.)") if res.reused_from else ""


def _unlinked(rec, ws: dict, criteria: list[str], kinds: dict[str, str], given_map: object, step: str) -> list[str]:
    """Criteria that the test map links to no test, known before any build: running it would only report them as untested. Without a map,
    or when the tests still carry criterion marks (older Runs), the build decides."""
    repo = Path(ws["repo"])
    files = branch_test_files(repo, ws["base"])
    tmap = testmap.current(rec.dir, given_map, repo, "HEAD" if step == "red-check" else _red_sha(rec), files)
    if not tmap or any(CRITERION.search((repo / f).read_text("utf-8", "replace")) for f in files if (repo / f).is_file()):
        return []
    ids = [(canon(CRITERION.findall(c)) or [c])[0] for c in criteria]  # "AC-1: the text" -> "AC-1", as the trace matrix names them
    return [c for c in ids if kinds.get(c) != "review" and not tmap.get(c)]


def _unlinked_reason(missing: list[str]) -> str:
    return "; ".join(f"{c} has no test linked to it. {MARK_HELP}" for c in missing) + " (The tests were not run for this.)"


def _write_red(rec, sha: str, rows: list, problems: list[str], failing: list[str]) -> None:
    """The red check's record: the commit whose tests are locked from here on, and what already failed there (the baseline)."""
    (rec.dir / "artifacts").mkdir(exist_ok=True)
    (rec.dir / "artifacts" / "red.json").write_text(json.dumps({"sha": sha, "rows": rows, "problems": problems, "failing": failing}, indent=2))


def _accepted(rec, sha: str) -> bool:
    """A senior check or a person accepted the tests as they are (``decision: accept`` on a node that leads back to the red check), after
    the red check had checked this very commit: its rule then lets these tests through. Tests it has not checked yet are checked as usual."""
    try:
        red = rec.dir / "artifacts" / "red.json"
        if json.loads(red.read_text("utf-8")).get("sha") != sha:
            return False
        since = red.stat().st_mtime
    except (OSError, ValueError):
        return False
    deciders = {e["from"] for e in rec.flow()["edges"] if e["to"] == "red-check" and (e.get("when") or {}).get("value") == "accept"}
    for nid in deciders:
        for f in (rec.dir / "nodes" / nid).glob("*/outputs/decision.json"):
            try:
                if f.stat().st_mtime > since and json.loads(f.read_text("utf-8")) == "accept":
                    return True
            except (OSError, ValueError):
                continue
    return False


def _red_problems(matrix: dict, res: RunnerResult) -> list[str]:
    """Why the red check is not red yet. How a criterion must behave on the unchanged baseline depends on its kind (see ``proofkinds``):
    a ``change`` criterion needs a linked test that FAILS by assertion, a ``guard`` criterion needs linked tests that PASS (they pin what works
    today), a ``review`` criterion needs no test (the code review confirms it)."""
    if not res.junit_files:
        return ["the build produced no test results, so no test could run (build or compile error?). Build output tail:\n" + res.output[-1500:]]
    problems = []
    for row in matrix["rows"]:
        kind = row.get("kind", "change")
        if kind == "review":
            continue
        if row["verdict"] == "untested":
            problems.append(f"{row['criterion']} has no test linked to it. {MARK_HELP}")
            continue
        if kind == "guard":
            bad = [f"{t['name']} ({t['status']})" for t in row["tests"] if t["status"] in ("failed", "error")]
            if bad:
                problems.append(f"{row['criterion']}: the plan says this behaviour already works, but its tests fail on the unchanged code: {', '.join(bad)}. "
                                f"If the test is wrong, fix it. If the behaviour really is missing, the plan is wrong: {DISPUTE_HELP}")
            continue
        bad = [f"{t['name']} ({t['status']})" for t in row["tests"] if t["status"] != "failed"]
        if bad:
            why = "errored instead of failing" if any("(error)" in b for b in bad) else "did not fail on the baseline"
            problems.append(f"{row['criterion']}: {why}: {', '.join(bad)}. {DISPUTE_HELP}")
    return problems


def _kinds(inputs: dict) -> dict[str, str]:
    return proofkinds.resolve(inputs["acceptanceCriteria"], inputs.get("proofKinds"), bool(inputs.get("characterization")))


def _waived_paths(waivers: object, rule: str) -> set[str]:
    """Files a senior check exempted from one rule, each with a written reason (see the ``judge`` step). The CI and credentials rule is never
    waived: the guard checks it before it reads any waiver."""
    return {str(w["path"]) for w in waivers or [] if isinstance(w, dict) and w.get("rule") == rule and w.get("path") and w.get("why")}


_TEST_DIRS = {"test", "tests", "__tests__", "e2e", "spec", "specs", "it", "integration-test"}
_TEST_NAME = re.compile(r"(^test_|_test\.|Tests?\.|IT\.|ITCase\.|\.test\.|\.spec\.|^conftest\.py$)")


def is_test_path(path: str) -> bool:
    """Tests are guarded after the red check; build files (pom.xml, package.json...) are not: the implementation needs them."""
    parts = path.split("/")
    return any(p.lower() in _TEST_DIRS for p in parts[:-1]) or bool(_TEST_NAME.search(parts[-1]))


_CODE = (".java", ".kt", ".groovy", ".scala", ".py", ".ts", ".tsx", ".js", ".jsx", ".cs", ".go", ".rb")
_SPEC_NAME = re.compile(r"spec\.|specs\.", re.I)
# Anything that looks like a test or a check, in the usual test languages. A support file with one of these stays locked.
_CHECKS = re.compile(r"@(?:Test|ParameterizedTest|RepeatedTest|TestFactory|TestTemplate|Property)\b|\[(?:Fact|Theory|Test|TestMethod)\b|"
                     r"^\s*(?:async\s+)?def test_|\b(?:it|test|describe)(?:\.each)?\(|\bfunc Test|\bt\.(?:Error|Fatal)|"
                     r"\bassert|\bexpect\b|\bverify\(|\.?should|\bfail(?:With\w*)?\(|AssertionError|^\s*(?:then|expect|and):", re.M | re.I)


def _support_code(repo: Path, sha: str, path: str, declared: list[str]) -> bool:
    """A helper under the test folders that the test-first step declared in ``supportFiles`` (for example a test annotation's processor it left
    as an empty stub): implementation, not an acceptance test, so the guard does not lock it. Only source code, not named like a test, with no
    test and no check in it at the red check: test data and anything that tests or asserts stays locked, declared or not."""
    if path not in declared or not path.endswith(_CODE):
        return False
    name = path.rsplit("/", 1)[-1]
    if _TEST_NAME.search(name) or _SPEC_NAME.search(name):
        return False
    try:
        source = git(repo, "show", f"{sha}:{path}")
    except Exception:  # noqa: BLE001  (not in that commit: nothing to unlock)
        return False
    return not _CHECKS.search(source)


def branch_test_files(repo: Path, base: str) -> list[str]:
    """The test files this ticket added or changed."""
    return [n for n in branch_changes(repo, base) if is_test_path(n)]


def branch_test_filter(repo: Path, base: str) -> Callable:
    """Evidence for an Acceptance criterion must come from tests this ticket added or changed. Criterion ids are ticket-local ("AC-1"),
    so without this a test of an older ticket that carries the same id would count as proof (or as a baseline that "did not fail")."""
    stems = {Path(n).stem for n in branch_test_files(repo, base)}

    def keep(case) -> bool:
        return any(seg in stems for seg in re.split(r"[.$/]", case.classname or ""))
    return keep


class Builtins:
    def __init__(self, services: Services):
        self.s = services
        self._table: dict[str, Callable] = {
            "setup-workspace": self.setup_workspace, "red-check": self.red_check, "run-tests": self.run_tests,
            "test-guard": self.test_guard, "open-pr": self.open_pr, "follow-up": self.follow_up, "merge": self.merge,
            "retro-enqueue": self.retro_enqueue, "overlap-check": self.overlap_check, "list-issues": self.list_issues, "create-issue": self.create_issue,
        }

    @property
    def github(self) -> GitHub | None:
        """The GitHub adapter (None when the factory runs without one); use cases ask it about pull requests."""
        return self.s.github

    @property
    def token(self) -> str | None:
        return self.s.token

    @property
    def ask(self) -> Callable[..., str] | None:
        """The read-only AI answer that answers PR remarks without a code change (None when there is none)."""
        return self.s.ask

    def run(self, name: str, rec, attempt, inputs: dict, params: dict) -> dict:
        out = self._table[name](rec, inputs, params)
        if "verdict" in out and "checkedSha" in out:
            out["stalled"] = self._stalled(rec, attempt.node, out)
        if out.get("ciSha"):
            out["stalled"] = self._ci_stalled(rec, attempt.node, out)
        return out

    @staticmethod
    def _ci_stalled(rec, node: str, out: dict) -> bool:
        """The pull request's checks fail on the same commit with the same report as the last time this step looked: the worker's round
        changed nothing (it made no commit), so another round cannot change the outcome either. The repair loop then hands over at once."""
        prev = [a for a in rec.attempts(node) if a["status"] == "succeeded"]
        last = (rec.read_outputs(node, prev[-1]["number"]) or {}) if prev else {}
        return out.get("state") == "needs-fix" and last.get("ciSha") == out["ciSha"] and last.get("reason") == out.get("reason")

    @staticmethod
    def _stalled(rec, node: str, out: dict) -> bool:
        """A check that fails on the same commit with the same complaint as its previous run: another round of the same work cannot change the
        outcome (the worker changed nothing). The loop then hands over at once (see ``Engine._pointless``)."""
        prev = [a for a in rec.attempts(node) if a["status"] == "succeeded"]
        last = (rec.read_outputs(node, prev[-1]["number"]) or {}) if prev else {}
        return (out["verdict"] == "fail" and last.get("checkedSha") == out["checkedSha"]
                and _without_reuse_note(last.get("reason")) == _without_reuse_note(out["reason"]))

    # -- workspace ---------------------------------------------------------------

    def setup_workspace(self, rec, inputs, params) -> dict:
        project, ticket = _project(rec), inputs.get("ticket") or rec.run["inputs"]["ticket"]
        changes = {n: r["url"] for n, r in project["repos"].items() if r.get("role", "change") == "change"}
        refs = {n: r["url"] for n, r in project["repos"].items() if r.get("role") == "reference"}
        known = {settings.same_repo(r["url"]) for r in project["repos"].values() if r.get("url")}
        for extra in settings.load(self.s.settings_path)["extraRepos"] if self.s.settings_path else []:
            # a project repository of the same name would share its cache folder; one of the same URL would be read twice
            if extra["name"] not in project["repos"] and settings.same_repo(extra["url"]) not in known:
                refs.setdefault(extra["name"], extra["url"])
        ws = self.s.workspaces.create(ticket["id"], ticket["title"], change_repos=changes, reference_repos=refs)
        repo = next(iter(ws.change.values()))
        rec.update_run(workspace=str(repo), contextRepos={n: str(p) for n, p in ws.reference.items()},
                       contextFailed=dict(ws.reference_failed))
        self._warm(rec, repo, project)
        return {"workspace": {"repo": str(repo), "branch": ws.branch, "base": project.get("baseBranch", "main"),
                              "repos": {n: str(p) for n, p in ws.change.items()}}}

    def _warm(self, rec, repo: Path, project: dict) -> None:
        """Run the project's one-off preparation (for example installing a sibling module into the shared build cache) in the runner,
        so no agent pays for doing it. Best effort: a failure here is logged and the agents carry on as before."""
        cmd = project.get("warmCommand")
        if not cmd:
            return
        (rec.dir / "artifacts").mkdir(exist_ok=True)
        try:
            res = self.s.runner.run(repo, cmd, project.get("junitGlob", "junit.xml"))
            (rec.dir / "artifacts" / "warm.log").write_text(f"exit {res.exit_code}\n" + res.output[-8000:])
        except Exception as e:  # noqa: BLE001
            (rec.dir / "artifacts" / "warm.log").write_text(f"warm-up failed: {e}\n")

    # -- proof ---------------------------------------------------------------------

    def _run_tests(self, rec, ws: dict, step: str, given_map: object = None):
        project = _project(rec)
        repo = Path(ws["repo"])
        sanitize_git(repo)
        cmd, what = scoped_command(project["testCommand"], repo, ws["base"], self.s.test_scope)
        glob = project.get("junitGlob", "junit.xml")
        key = {"sha": _pinned_commit(ws), "cmd": cmd, "glob": glob, "runner": str(getattr(self.s.runner, "image", type(self.s.runner).__name__))}
        res = _reused(rec, step, key)
        if res is not None:
            what = f"{what} (not run again: reused from {res.reused_from}, the last run on the same commit {key['sha'][:8]} with the same command)"
        else:
            with Timed(rec.dir, kind_of(project["testCommand"], cmd), step):  # the board fills the step's bar from earlier runs of this kind
                res = self.s.runner.run(repo, cmd, glob)
            _keep_run(rec, step, key, res)
        cases = [c for f in res.junit_files for c in parse_junit(f)]
        # The report shows method names only. Which criterion a test proves is in the Run's test map (see testmap); Runs whose tests still
        # carry @Tag or @DisplayName marks are read from the source as well.
        files = branch_test_files(repo, ws["base"])
        red_sha = "HEAD" if step == "red-check" else _red_sha(rec)
        cases = testmap.apply(add_source_criteria(cases, repo, files), testmap.current(rec.dir, given_map, repo, red_sha, files))
        keep = branch_test_filter(repo, ws["base"])  # not stored on self: Runs share this object and run in parallel threads
        out = rec.dir / "artifacts"
        out.mkdir(exist_ok=True)
        (out / "test-output.log").write_text(f"ran: {what}\n" + res.output[-20000:])  # last run's build output, for humans and for the reason below
        return repo, res, cases, keep

    def red_check(self, rec, inputs, params) -> dict:
        ws, criteria = inputs["workspace"], inputs["acceptanceCriteria"]
        accepted = _accepted(rec, git(Path(ws["repo"]), "rev-parse", "HEAD"))
        missing = _unlinked(rec, ws, criteria, _kinds(inputs), inputs.get("testMap"), "red-check")
        if missing:
            sha = git(Path(ws["repo"]), "rev-parse", "HEAD")
            problems = [_unlinked_reason(missing)]
            _write_red(rec, sha, build_trace_matrix(criteria, [], _kinds(inputs))["rows"], problems, [])
            return {"verdict": "fail", "reason": problems[0], "redSha": sha, "checkedSha": sha}
        repo, res, cases, keep = self._run_tests(rec, ws, "red-check", inputs.get("testMap"))
        sha = git(repo, "rev-parse", "HEAD")
        matrix = build_trace_matrix(criteria, [c for c in cases if keep(c)], _kinds(inputs))
        problems = _red_problems(matrix, res)
        _write_red(rec, sha, matrix["rows"], problems, _failing(cases))
        if problems and accepted:
            return {"verdict": "pass", "reason": "Accepted as they are, with: " + "; ".join(problems), "redSha": sha, "checkedSha": sha}
        return {"verdict": "fail" if problems else "pass", "reason": " ".join(filter(None, ["; ".join(problems), problems and _reuse_note(res)])),
                "redSha": sha, "checkedSha": sha}

    def run_tests(self, rec, inputs, params) -> dict:
        ws, criteria, ticket = inputs["workspace"], inputs["acceptanceCriteria"], inputs["ticket"]
        missing = _unlinked(rec, ws, criteria, _kinds(inputs), inputs.get("testMap"), "run-tests")
        if missing:
            matrix = build_trace_matrix(criteria, [], _kinds(inputs))
            bundle = write_bundle(rec.dir / "evidence", run_id=rec.run["runId"], ticket=ticket["id"], criteria=criteria,
                                  junit_files=[], matrix=matrix)
            return {"verdict": "fail", "reason": _unlinked_reason(missing), "report": _summary([]), "evidence": str(bundle),
                    "checkedSha": git(Path(ws["repo"]), "rev-parse", "HEAD")}
        repo, res, cases, keep = self._run_tests(rec, ws, "run-tests", inputs.get("testMap"))
        matrix = build_trace_matrix(criteria, [c for c in cases if keep(c)], _kinds(inputs))
        bundle = write_bundle(rec.dir / "evidence", run_id=rec.run["runId"], ticket=ticket["id"], criteria=criteria,
                              junit_files=res.junit_files, matrix=matrix)
        problems = [f"{r['criterion']}: {r['verdict']}" for r in matrix["rows"] if r["verdict"] not in ("pass", "review")]
        if any(r["verdict"] == "untested" for r in matrix["rows"]):
            problems.append("'untested' means that no test is linked to the criterion: the tests may pass, but the factory cannot tell which "
                            "test proves it. Do not change the tests for this. " + MARK_HELP)
        broken = _regressions(rec, cases)
        if broken:
            shown = ", ".join(broken[:5]) + (f" and {len(broken) - 5} more" if len(broken) > 5 else "")
            problems.append(f"{len(broken)} {'test' if len(broken) == 1 else 'tests'} that passed before this change now fail: {shown}. "
                            "Change the production code so they pass again. Never skip a test or weaken it to hide a real defect. "
                            "But if such a test is from an earlier ticket and asserts something that this ticket's criteria require to become false "
                            "(for example, that no production file changed against the base branch), you fix the test yourself: "
                            "scope it to its own situation, keep its purpose, and say which test you changed and why in your summary")
        if res.exit_code != 0 and not problems:
            problems.append(f"test command exited with {res.exit_code}")
        deprecated, other = _compiler_warnings(res.output, branch_changes(repo, ws["base"]))
        if deprecated:
            problems.append("the build warns about deprecated code in files this branch changed. Code that is deprecated or marked for removal "
                            "must not be used: use the replacement the warning or the API documentation names. " + "; ".join(deprecated))
        note = ""
        if other:
            note = "Other compiler warnings in the files of this branch (they do not fail the build): " + "; ".join(other)
        if not res.junit_files:
            problems.append("no test results were produced (build failure?): " + res.output[-200:])
        return {"verdict": "fail" if problems else "pass",
                "reason": " ".join(filter(None, ["; ".join(problems), note, problems and _reuse_note(res)])),
                "report": _summary(cases), "evidence": str(bundle), "checkedSha": git(repo, "rev-parse", "HEAD")}

    def test_guard(self, rec, inputs, params) -> dict:
        ws, red = inputs["workspace"], inputs["redSha"]
        repo = Path(ws["repo"])
        sanitize_git(repo)
        ci = changed_protected_paths(repo, f"origin/{ws['base']}")
        if ci:
            return {"verdict": "fail", "reason": "these files must not be changed by the factory (CI, credentials, settings): " + ", ".join(ci)
                    + ". Undo the change to them. If the ticket really needs it, say so in the summary and a person will do it."}
        head = git(repo, "rev-parse", "HEAD")
        if inputs.get("reviewRemarks"):  # a person reviewing the pull request may ask for a test to change; the commit message says who and why
            return {"verdict": "pass", "reason": "", "checkedSha": head}
        waived = _waived_paths(inputs.get("waivers"), "guard")
        # three dots = from the merge base: tests the base branch gained later (merged in by a conflict fix) are not ours
        protected = [f for f in git(repo, "diff", "--name-only", f"origin/{ws['base']}...{red}").splitlines()
                     if is_test_path(f) and not _support_code(repo, red, f, inputs.get("supportFiles") or [])]
        reference, conflicted, fork = merged_baseline(repo, f"origin/{ws['base']}", red) if protected else (red, set(), red)
        changed = []
        for f in (f for f in protected if f not in conflicted and f not in waived):
            touched = _touched_test_lines(repo, fork, reference, f)
            if touched:
                changed.append(f"{f} (line {touched[0]})" if len(touched) == 1 else f"{f} (lines {touched[0]}-{touched[-1]})")
        return {"verdict": "fail" if changed else "pass", "checkedSha": head,
                "reason": ("the new acceptance tests were changed after the red check: " + ", ".join(changed)
                           + ". Undo those edits. Older tests in the same files may be adjusted. " + DISPUTE_HELP) if changed else ""}

    def overlap_check(self, rec, inputs, params) -> dict:
        """With the person's setting on, a ticket whose files are also being changed by an EARLIER unfinished ticket waits until that one is done.
        It then starts from the fresh base branch and the conflict never happens. Off by default: the person is warned on the plan card instead."""
        from .agent import Waiting
        from .overlap import find_overlaps, wait_enabled
        mine = [f for f in (inputs.get("files") or []) if isinstance(f, str)]
        found = find_overlaps(rec.dir.parents[1], rec, mine, only_earlier=True) if mine else []
        if found and wait_enabled(rec):
            who = ", ".join(f"{o['ticket']} ({o['files'][0]}{' and more' if o['total'] > 1 else ''})" for o in found)
            resume = (datetime.now(timezone.utc) + timedelta(seconds=self.s.overlap_poll)).strftime("%Y-%m-%dT%H:%M:%SZ")
            raise Waiting(f"Waiting for {who} to be finished: it changes the same files.", resume)
        return {"overlaps": found}

    # -- delivery -------------------------------------------------------------------

    def open_pr(self, rec, inputs, params) -> dict:
        gh = self.s.github
        ws, ticket, evidence = inputs["workspace"], inputs["ticket"], Path(inputs["evidence"])
        repo = Path(ws["repo"])
        git_push(repo, ws["branch"], token=self.s.token)
        tracker = _tracker(self.s)
        matrix = json.loads((evidence / "trace.json").read_text())
        body = render_pr_body(rec.run["runId"], ticket.get("title", ""), tracker.pr_reference(ticket), matrix, runcontext.decisions(rec, rec.flow()))
        pr = gh.open_pr(head=ws["branch"], base=params.get("base", ws["base"]), title=tracker.pr_title(ticket), body=body)
        (evidence / "comment.md").write_text(render_comment(rec.run["runId"], ticket.get("key", ticket["id"]), matrix, [pr["html_url"]]))
        try:
            result = tracker.report_pr(ticket, evidence, pr["html_url"])
        except Exception as e:  # noqa: BLE001 - the pull request is open; a tracker that refuses a comment must not undo that
            result = f"failed: {e}"
        (evidence / "tracker.txt").write_text(result + "\n")
        # The commit we pushed, not what the API answers: right after a push the reply to updating an existing pull request can still show the old head,
        # and the merge approval is pinned to this sha.
        return {"prNumber": pr["number"], "prUrl": pr["html_url"], "headSha": git(repo, "rev-parse", "HEAD")}

    def follow_up(self, rec, inputs, params) -> dict:
        """Watch the PR until it can merge. Failed checks and merge conflicts are the factory's job: they go back to the fix loop. Remarks
        people write go back to the fix loop only when a review asks for changes; other remarks get an answer and change no code (see
        ``remarks``)."""
        gh, n = self.s.github, inputs["prNumber"]
        # Flows saved before remarks were tracked do not hand seenRemarks to this step: without the fallback every look at the pull request
        # would find the same remark "new" again and send the Run round the fix loop forever.
        seen = remarks.with_replied(rec, inputs["seenRemarks"]) if "seenRemarks" in inputs else remarks.seen_in_run(rec)
        if inputs.get("reviewRemarks"):  # the previous round handled remarks and its fix is pushed now: answer on the pull request
            sha = inputs.get("headSha") or gh.get_pr(n)["head"]["sha"]
            marker, body = remarks.reply(rec.run["runId"], inputs["reviewRemarks"], inputs.get("summary", ""), sha)
            gh.upsert_comment(n, marker, body)
            self._answer_in_threads(rec, n, inputs.get("remarkAnswers"), sha, (inputs.get("workspace") or {}).get("repo"))

        def result(state: str, reason: str = "", failed: list | None = None, handed: list | None = None) -> dict:
            return {"state": state, "failed": failed or [], "reason": reason, "reviewRemarks": handed or [], "seenRemarks": remarks.seen_after(seen, handed or [])}

        for i in range(self.s.max_polls):
            last_poll = i == self.s.max_polls - 1
            try:
                out = self._look_at_pr(rec, inputs, n, seen, last_poll, result)
            except GitHubError as e:
                if not e.transient or last_poll:
                    raise
                # GitHub was briefly down or busy (it happens): watching goes on, a short outage must not end the Run
                print(f"GitHub did not answer while watching PR #{n}, looking again later: {e}", flush=True)
                out = None
            if out is not None:
                return out
            if not last_poll:
                self.s.sleep(self.s.poll_interval)
        return result("needs-human", f"timed out waiting for checks after {self.s.max_polls} polls")

    def _look_at_pr(self, rec, inputs, n: int, seen: list, last_poll: bool, result) -> dict | None:
        """One look at the pull request: the step's answer, or None to look again after a while."""
        gh = self.s.github
        talk = gh.pr_remarks(n)
        new = remarks.unseen(talk, seen)
        if remarks.asks_for_changes(new):
            return result("needs-fix", remarks.reason(talk, new), handed=new)
        if new and self.s.ask:  # people wrote, but nobody asked for changes: answer, change no code
            seen += remarks.answer_without_change(gh, self.s.ask, rec, n, talk, new, (inputs.get("workspace") or {}).get("repo"))
        c = gh.checks(n)
        if c["state"] == "failure":
            if not last_poll and self._rerun_infrastructure(rec, c):
                return None  # the job runs again: no worker for a fault in the CI's own machinery
            out = result("needs-fix", checks_reason(c) + self._warnings_note(n, c, False), c["failed"])
            out["ciSha"] = c.get("sha") or ""
            return out
        if c["state"] == "success":
            if warned := self._warnings_note(n, c, True):  # green, but the build warns about code this pull request changes
                out = result("needs-fix", "The checks passed, but they warn about deprecated code in files this pull request changes. "
                             "Change the code so it compiles without these warnings." + warned)
                out["ciSha"] = c.get("sha") or ""
                return out
            pr = gh.get_pr(n)
            if pr.get("mergeable") is False or pr.get("mergeable_state") == "dirty":
                return result("needs-fix", self._conflict_instructions(pr, inputs.get("workspace")))
            if pr.get("mergeable") is None and not last_poll:
                return None  # GitHub is still working out mergeability
            return result("ready")
        return None  # the checks are still running

    def _warnings_note(self, n: int, c: dict, deprecated_only: bool) -> str:
        """The warning annotations of the checks that are about files the pull request changes, as lines for the worker (empty when there
        are none). Only deprecated or marked-for-removal code when ``deprecated_only``: other warnings never hold back a green pull request."""
        found = [w for w in c.get("warnings") or [] if not deprecated_only or DEPRECATION.search(w["note"])]
        changed = set(self.s.github.pr_files(n)) if found else set()
        notes = [w["note"] for w in found if w["path"] in changed and w["note"] not in c.get("details", "")]
        return "\n\nWarnings in the files of this pull request:\n" + "\n".join(notes) if notes else ""

    def _rerun_infrastructure(self, rec, c: dict) -> bool:
        """When every failed check failed because of the CI's infrastructure (a test container that did not start, the network, a runner that
        stopped: see ``cilog.infrastructure``), run those jobs again, once per commit and check, and say so. A worker cannot fix such a
        failure, and without a new commit nothing would ever run the check again: the fix loop went round and round on it. False when
        something else failed too, when a job already had its second chance on this commit, or when GitHub refuses the re-run."""
        infra, jobs, sha = c.get("infra") or {}, c.get("jobs") or {}, c.get("sha") or ""
        if not c.get("failed") or any(name not in infra or name not in jobs for name in c["failed"]):
            return False
        path = rec.dir / "artifacts" / "ci-reruns.json"
        done = json.loads(path.read_text("utf-8")) if path.exists() else []
        if any(d.get("sha") == sha and d.get("check") in c["failed"] for d in done):
            return False
        for name in c["failed"]:
            try:
                self.s.github.rerun_job(jobs[name])
            except GitHubError as e:
                print(f"could not run check {name!r} again: {e}", flush=True)
                return False
            done.append({"sha": sha, "check": name, "job": jobs[name], "why": infra[name], "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(done, indent=2), "utf-8")
        return True

    def _answer_in_threads(self, rec, n: int, answers: object, sha: str, repo: str | None) -> None:
        """After a fix round, each inline remark the agent answered gets that answer in its own thread. The thread is closed only when the agent
        applied the remark and the new commits changed the remark's file: a remark that no code change settled stays open for the reviewer.
        Answers are matched by remark id against the conversation as it is now, so an answer never lands on a remark that does not exist.
        Conversation comments and review texts have no thread: the summary comment answers them. A failure here is logged, never fatal: the
        summary is already posted."""
        by_id = {a["id"]: a for a in (answers if isinstance(answers, list) else []) if isinstance(a, dict) and isinstance(a.get("id"), str)
                 and a["id"].startswith("l") and str(a.get("answer") or "").strip()}
        if not by_id:
            return
        gh = self.s.github
        try:
            talk = {r["id"]: r for r in gh.pr_remarks(n) if not r.get("byFactory")}
        except GitHubError as e:
            print(f"could not read the remarks on PR #{n} to answer them: {e}", flush=True)
            return
        for rid, a in by_id.items():
            if rid not in talk:
                continue
            root = talk.get(talk[rid].get("thread") or rid, talk[rid])
            applied = a.get("applied") is True
            closed = applied and remarks.file_changed(repo, root, sha)
            marker, body = remarks.thread_reply(rec.run["runId"], rid, str(a["answer"]), applied, closed, sha)
            try:
                gh.reply_to_review_comment(n, int(root["id"][1:]), marker, body)
                if closed:
                    gh.resolve_review_thread(n, int(root["id"][1:]))
            except GitHubError as e:
                print(f"could not answer remark {rid} in its thread on PR #{n}: {e}", flush=True)

    def _conflict_instructions(self, pr: dict, ws: dict | None) -> str:
        """What the fix loop's agent is told when the branch conflicts with its base. The base is refreshed first, so the agent can merge it offline."""
        base = (ws or {}).get("base") or pr.get("base", {}).get("ref", "main")
        note = refresh_base_note(Path(ws["repo"]), base, token=self.s.token) if ws else ""
        return (f"The branch has merge conflicts with `{base}`. origin/{base} is already up to date in the working tree: run `git merge origin/{base}`, "
                "resolve every conflict so that both the new behaviour on the base branch and this ticket's change stay correct (never delete the "
                "other side's work), run the tests, and commit the merge.") + note

    def merge(self, rec, inputs, params) -> dict:
        self.s.github.merge_pr(inputs["prNumber"], inputs["headSha"], params.get("method", "squash"))
        return {"merged": True}

    # -- tech debt scout ------------------------------------------------------------

    def list_issues(self, rec, inputs, params) -> dict:
        return {"existingIssues": _tracker(self.s).summaries(params.get("max", 100))}

    def create_issue(self, rec, inputs, params) -> dict:
        made = _tracker(self.s).create(inputs["title"].strip(), inputs["body"], sorted({*params.get("labels", []), *inputs.get("labels", [])}))
        # "create-and-pick": the server picks the new ticket up once this Run has ended (``PickCreatedTicket``)
        return {"issueNumber": made.get("number", 0), "issueKey": made["key"], "issueUrl": made.get("url", ""),
                "pickUp": inputs.get("decision") == "create-and-pick"}

    def retro_enqueue(self, rec, inputs, params) -> dict:
        q = rec.dir / "retro-queue.json"
        queue = json.loads(q.read_text()) if q.exists() else []
        queue += [{"kind": k, "run": rec.run["runId"]} for k in params.get("kinds", ["automation", "lesson", "skill", "domain"])]
        q.write_text(json.dumps(queue, indent=2))
        return {"queued": len(queue)}
