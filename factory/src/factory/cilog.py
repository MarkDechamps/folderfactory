"""Read a failed CI job's log: the lines a worker needs (errors, failing tests, their causes), and whether the failure came from the
infrastructure (a test container that did not start, the network, a runner that died) rather than from the code.

Before this, the fix loop's worker got the check's annotations only. On GitHub Actions those are often notices of unrelated steps (a
dependency snapshot upload) plus "Process completed with exit code 1", so the worker had nothing to go on and guessed, round after round.
"""

from __future__ import annotations

import re

_STAMP = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ?")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# Lines worth showing anywhere in the log: Maven/Surefire, Gradle, pytest, npm and the Actions runner's own error marker. Exceptions and
# their causes count only inside a failing test's block (after "<<< FAILURE!"/"<<< ERROR!"): elsewhere they are passing tests' logs.
_KEEP = re.compile(
    r"\[ERROR\]|^##\[error\]|BUILD FAILURE|COMPILATION ERROR|^FAILED |^E\s{2,}|npm ERR!|^> Task .*FAILED")
_BLOCK_START = re.compile(r"<<< (?:FAILURE|ERROR)!")
_BLOCK_KEEP = re.compile(r"^Caused by:|^[\w.$]+(?:Exception|Error|Failure)\b")
_BLOCK_LINE = re.compile(r"^(?:at |Caused by:|\.\.\. \d+ more|Suppressed:|[\w.$]+(?:Exception|Error|Failure)\b)")
# Maven's closing boilerplate and blank error lines: never useful.
_NOISE = re.compile(
    r"^\[ERROR\]\s*$|\[Help \d\]|To see the full stack trace|Re-run Maven using|For more information about the errors|"
    r"See dump files|for the individual test results|^\[ERROR\] -> ")

# What makes a failure the infrastructure's, not the code's. Only counted when no test failed on an assertion and nothing failed to compile.
_INFRA = (
    ("a test container did not start", re.compile(
        r"ContainerLaunchException|Could not start container|Container startup failed|Could not find a valid Docker environment|"
        r"DockerClientException|Timed out waiting for container port|Cannot connect to the Docker daemon")),
    ("a network error", re.compile(
        r"Could not transfer artifact|Connection reset|Connection timed out|connect timed out|UnknownHostException|"
        r"Temporary failure in name resolution|ECONNRESET|ETIMEDOUT|503 Service Unavailable|502 Bad Gateway|TLS handshake timeout")),
    ("the CI runner stopped", re.compile(
        r"The runner has received a shutdown signal|lost communication with the server|No space left on device|"
        r"The hosted runner encountered an error")),
)
_CODE_FAILURE = re.compile(
    r"AssertionError|AssertionFailedError|ComparisonFailure|expected:? ?<|Failures: [1-9]|COMPILATION ERROR|cannot find symbol|^FAILED ", re.M)


def clean(text: str) -> list[str]:
    return [_ANSI.sub("", _STAMP.sub("", line)).rstrip() for line in text.splitlines()]


def excerpt(text: str, max_lines: int = 60, room: int = 4000) -> str:
    """The lines of a CI log that say what failed: Maven ``[ERROR]`` lines, failing tests with their exception and its causes, pytest's
    ``FAILED``/``E`` lines, in log order, without repeats or Maven's boilerplate. Empty when the log says nothing recognisable."""
    out: list[str] = []
    seen: set[str] = set()
    in_block = False
    for line in clean(text):
        s = line.strip()
        if in_block and s and _BLOCK_LINE.search(s):
            keep = bool(_BLOCK_KEEP.search(s))
        else:
            in_block = False
            keep = bool(s) and not _NOISE.search(s) and bool(_KEEP.search(s))
        if _BLOCK_START.search(s):
            in_block = True
        if keep and s not in seen:
            seen.add(s)
            out.append(s)
            if len(out) >= max_lines:
                break
    text_out = "\n".join(out)
    return text_out if len(text_out) <= room else text_out[:room].rsplit("\n", 1)[0] + "\n(more in the CI log)"


def infrastructure(text: str) -> str | None:
    """What in the infrastructure broke this job (a short phrase), or None when the code or its tests are (or may be) to blame.
    Judged on the excerpt (see ``excerpt``): a passing test that logs a connection error must not make a real failure look like noise."""
    lines = excerpt(text, max_lines=200, room=20000)
    if not lines or _CODE_FAILURE.search(lines) or re.search(r"^E\s{2,}", lines, re.M):
        return None
    for label, pattern in _INFRA:
        if pattern.search(lines):
            return label
    return None
