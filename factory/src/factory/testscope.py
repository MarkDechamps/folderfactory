"""Which tests does the factory run? The whole suite is slow, and the pull request's CI runs it anyway (a failure there goes back to the fix
loop). So by default the factory runs only the test classes the branch added or changed. Two Settings-page switches widen that:

* **Run the tests of the touched modules**: also every test in the Spring Modulith application modules the branch touched (a module is a
  direct sub-package of the package that holds the ``@SpringBootApplication`` or ``@Modulithic`` class).
* **Run the full test suite**: the project's test command as it is.

The selection works for Maven (``-Dtest=``). Any other test command always runs in full."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .workspace import _git

_SOURCE = re.compile(r"^(?:.*/)?src/(?:main|test)/(?:java|kotlin)/(.+)/[^/]+\.(?:java|kt)$")
_TEST_SOURCE = re.compile(r"^(?:.*/)?src/test/(?:java|kotlin)/.+/([^/]+)\.(?:java|kt)$")
_APP = re.compile(r"@(?:SpringBootApplication|Modulithic)\b")


class TestScope:
    """The two switches, read from settings.json each time (no restart needed). Without a settings file (tests, the CLI): the full suite."""

    __test__ = False  # not a pytest class

    def __init__(self, settings_path: Path | None = None):
        self.path = Path(settings_path) if settings_path else None

    def _get(self, key: str) -> bool:
        if self.path is None:
            return True
        try:
            return bool(json.loads(self.path.read_text("utf-8")).get(key, False))
        except (OSError, ValueError, AttributeError):
            return False

    @property
    def full(self) -> bool:
        return self._get("runFullTestSuite")

    @property
    def modules(self) -> bool:
        return self._get("runModuleTests")


def is_maven(command: list[str]) -> bool:
    return any(Path(a).name in ("mvn", "mvnw", "mvnw.cmd") for a in command[:2])


def _changed(repo: Path, base: str) -> list[str]:
    return _git(repo, "diff", "--name-only", f"origin/{base}...HEAD", check=False).splitlines()


def changed_test_classes(repo: Path, base: str) -> list[str]:
    """Simple names of the test classes the branch added or changed (deleted files are left out: there is nothing to run)."""
    out = []
    for f in _changed(repo, base):
        m = _TEST_SOURCE.match(f)
        if m and (repo / f).exists() and m.group(1) not in out:
            out.append(m.group(1))
    return out


def application_package(repo: Path) -> str | None:
    """Package path (``be/liantis/app``) of the class marked ``@SpringBootApplication`` or ``@Modulithic``; the shallowest one wins."""
    found = []
    for src in [*repo.glob("src/main/*/**/*.*"), *repo.glob("*/src/main/*/**/*.*")]:  # a single module, or one level of Maven modules
        if src.suffix in (".java", ".kt"):
            try:
                if _APP.search(src.read_text("utf-8", "replace")):
                    m = _SOURCE.match(src.relative_to(repo).as_posix())
                    if m:
                        found.append(m.group(1))
            except OSError:
                pass
    return min(found, key=lambda p: p.count("/")) if found else None


def touched_modules(repo: Path, base: str) -> list[str]:
    """Package paths of the application modules that the branch changed, in main or in test code."""
    root = application_package(repo)
    if not root:
        return []
    out = []
    for f in _changed(repo, base):
        m = _SOURCE.match(f)
        if m and m.group(1).startswith(root + "/"):
            module = root + "/" + m.group(1)[len(root) + 1:].split("/")[0]
            if module not in out:
                out.append(module)
    return out


def selection(repo: Path, base: str, scope: TestScope) -> list[str] | None:
    """Surefire ``-Dtest`` patterns, or None for the whole suite."""
    if scope.full:
        return None
    patterns = []
    for cls in changed_test_classes(repo, base):
        patterns += [cls, f"{cls}$*"]  # $*: its @Nested classes
    if scope.modules:
        patterns += [f"{m}/**/*" for m in touched_modules(repo, base)]
    return patterns or None


def scoped_command(command: list[str], repo: Path, base: str, scope: TestScope) -> tuple[list[str], str]:
    """(command to run, one line for the log that says what it runs)."""
    if not is_maven(command):
        return command, "all tests (only Maven test commands can be narrowed)"
    patterns = selection(repo, base, scope)
    if patterns is None:
        return command, "the full test suite"
    return [*command, "-Dtest=" + ",".join(patterns), "-Dsurefire.failIfNoSpecifiedTests=false"], "only " + ", ".join(patterns)


def agent_note(command: list[str], scope: TestScope) -> str:
    """What an agent is told about running tests. Empty when it runs the whole suite as before."""
    if scope.full or not is_maven(command):
        return ""
    cmd = " ".join(command)
    wider = (" Also run the tests of each Spring Modulith application module you changed (add the pattern `<package/path/of/module>/**/*`, "
             "for example `be/x/app/orders/**/*`).") if scope.modules else ""
    return ("Running tests: the whole test suite is slow, and the pull request's CI runs it. Run only the test classes this branch adds or "
            f"changes: `{cmd} -Dtest=ClassName,OtherClassName -Dsurefire.failIfNoSpecifiedTests=false`." + wider
            + " Never run the whole suite yourself. When the pull request's checks fail, you get what they reported (failed tests and messages): run those tests by name.")
