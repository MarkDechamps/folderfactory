"""mvn-brief runs Maven and prints only the result, the failed tests, the errors and the Java warnings; the full log goes to a file."""

import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "docker" / "mvn-brief"

FAILED = """\
[INFO] Scanning for projects...
[INFO] Downloading from central: https://repo.example/some/very/long/artifact.pom
[INFO] Running com.x.FooTest
[ERROR] Tests run: 3, Failures: 1, Errors: 0, Skipped: 0, Time elapsed: 0.05 s <<< FAILURE! -- in com.x.FooTest
[ERROR] com.x.FooTest.bar -- Time elapsed: 0.01 s <<< FAILURE!
org.opentest4j.AssertionFailedError: expected: <1> but was: <2>
\tat org.junit.Assert.fail(Assert.java:1)
\tat com.x.FooTest.bar(FooTest.java:12)
[INFO] Tests run: 2, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 0.1 s -- in com.x.OkTest
[WARNING] /w/src/main/java/com/x/Foo.java:[10,5] unchecked call
[WARNING] The POM for x is deprecated
[INFO] Tests run: 5, Failures: 1, Errors: 0, Skipped: 0
[ERROR] Failed to execute goal surefire:test on project demo: There are test failures.
[INFO] BUILD FAILURE
"""

PASSED = "[INFO] Downloading a\n[INFO] Tests run: 5, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS\n"


def brief(tmp_path, maven_output, code, *args, max_lines=None):
    """Run the script with a fake ``mvn`` that prints the given text and exits with ``code``."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (tmp_path / "out.txt").write_text(maven_output, "utf-8")
    mvn = bin_dir / "mvn"
    mvn.write_text(f'#!/bin/sh\necho "$@" >{tmp_path}/args.txt\ncat {tmp_path}/out.txt\nexit {code}\n', "utf-8")
    mvn.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "MVN_BRIEF_LOG": str(tmp_path / "mvn.log")}
    if max_lines:
        env["MVN_BRIEF_MAX_LINES"] = str(max_lines)
    return subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True, env=env)


def test_a_failed_build_shows_the_failed_test_the_errors_and_the_java_warning(tmp_path):
    r = brief(tmp_path, FAILED, 1, "-q", "test")
    assert r.returncode == 1
    for kept in ("BUILD FAILURE", "Tests run: 5, Failures: 1", "com.x.FooTest.bar", "AssertionFailedError: expected: <1> but was: <2>",
                 "Failed to execute goal", "Foo.java:[10,5] unchecked call"):
        assert kept in r.stdout
    for left_out in ("Downloading", "Scanning", "Assert.java:1", "FooTest.java:12", "The POM", "OkTest"):
        assert left_out not in r.stdout


def test_the_full_log_is_written_and_named(tmp_path):
    r = brief(tmp_path, FAILED, 1, "test")
    assert (tmp_path / "mvn.log").read_text() == FAILED
    assert str(tmp_path / "mvn.log") in r.stdout


def test_the_arguments_reach_maven_and_a_good_build_exits_zero(tmp_path):
    r = brief(tmp_path, PASSED, 0, "-pl", "api", "verify")
    assert r.returncode == 0 and "BUILD SUCCESS" in r.stdout and "Downloading" not in r.stdout
    assert (tmp_path / "args.txt").read_text().strip() == "-pl api verify"


def test_a_long_result_is_cut_and_says_so(tmp_path):
    errors = "".join(f"[ERROR] problem {i}\n" for i in range(40))
    r = brief(tmp_path, errors, 1, "compile", max_lines=10)
    assert "problem 9" in r.stdout and "problem 10" not in r.stdout and "30 more lines left out" in r.stdout


def test_the_build_steps_tell_the_agent_to_use_it_and_the_java_image_has_it():
    from factory.catalogue import expand_flow
    for name in ("implement", "test-first", "judge"):
        node = expand_flow({"schemaVersion": 1, "revision": 1, "name": "t", "nodes": [{"id": name, "use": name}], "edges": []})["nodes"][0]
        assert "`mvn-brief`" in node["implementations"][0]["prompt"]
    assert "COPY mvn-brief /usr/local/bin/mvn-brief" in (SCRIPT.parent / "java-agent.Dockerfile").read_text()
