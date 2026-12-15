from factory import cilog

# Shaped like a real Maven job log on GitHub Actions: timestamps, a passing test that logs an exception, a failing test whose Kafka test
# container did not start, Maven's boilerplate, and the dependency snapshot noise that used to be all the worker saw.
CONTAINER_LOG = """2026-12-15T12:12:59.8680000Z Snapshot successfully created at 2026-12-15T12:12:59.868Z
2026-12-15T12:13:01.0000000Z Caused by: org.springframework.web.client.HttpClientErrorException$NotFound: 404 Not Found: [no body]
2026-12-15T12:18:24.6821103Z [ERROR] Tests run: 1, Failures: 0, Errors: 1, Skipped: 0, Time elapsed: 60.28 s <<< FAILURE! -- in be.x.ConsumingCustomerUpdatesTest
2026-12-15T12:18:24.6823385Z [ERROR] be.x.ConsumingCustomerUpdatesTest -- Time elapsed: 60.28 s <<< ERROR!
2026-12-15T12:18:24.6825208Z org.testcontainers.containers.ContainerLaunchException: Container startup failed for image apache/kafka-native:4.2.2
2026-12-15T12:18:24.6825300Z \tat org.testcontainers.containers.GenericContainer.doStart(GenericContainer.java:359)
2026-12-15T12:18:24.6848570Z Caused by: org.testcontainers.containers.ContainerLaunchException: Could not create/start container
2026-12-15T12:18:24.6858101Z Caused by: org.testcontainers.containers.ContainerLaunchException: Timed out waiting for log output matching '.*RUNNING.*'
2026-12-15T12:18:24.6860000Z
2026-12-15T12:21:14.5627924Z [ERROR] Errors:
2026-12-15T12:21:14.5630156Z [ERROR]   ConsumingCustomerUpdatesTest ? ContainerLaunch Container startup failed for image apache/kafka-native:4.2.2
2026-12-15T12:21:14.5632242Z [ERROR] Tests run: 2088, Failures: 0, Errors: 1, Skipped: 0
2026-12-15T12:21:14.5658237Z [ERROR] BUILD FAILURE
2026-12-15T12:21:14.5664000Z [ERROR]
2026-12-15T12:21:14.5669000Z [ERROR] To see the full stack trace of the errors, re-run Maven with the -e switch.
2026-12-15T12:21:14.5673000Z [ERROR] [Help 1] http://cwiki.apache.org/confluence/display/MAVEN/MojoFailureException
2026-12-15T12:21:14.6893790Z ##[error]Process completed with exit code 1.
2026-12-15T12:21:14.8934003Z Caused by: java.lang.NullPointerException: value must not be null
"""

ASSERTION_LOG = """2026-12-15T10:00:00.0000000Z [ERROR] Tests run: 3, Failures: 1, Errors: 0, Skipped: 0 <<< FAILURE! -- in be.x.OrderTest
2026-12-15T10:00:00.1000000Z [ERROR] be.x.OrderTest.rejectsZero -- Time elapsed: 0.1 s <<< FAILURE!
2026-12-15T10:00:00.2000000Z org.opentest4j.AssertionFailedError: expected: <400> but was: <500>
2026-12-15T10:00:00.3000000Z [ERROR] Tests run: 3, Failures: 1, Errors: 0, Skipped: 0
2026-12-15T10:00:00.4000000Z Caused by: java.net.ConnectException: Connection reset
"""


def test_the_excerpt_keeps_the_failing_test_its_exception_and_causes_and_drops_the_noise():
    out = cilog.excerpt(CONTAINER_LOG)
    lines = out.splitlines()
    assert lines[0].startswith("[ERROR] Tests run: 1, Failures: 0, Errors: 1")  # no timestamps
    assert "org.testcontainers.containers.ContainerLaunchException: Container startup failed for image apache/kafka-native:4.2.2" in lines
    assert "Caused by: org.testcontainers.containers.ContainerLaunchException: Could not create/start container" in lines
    assert "[ERROR] BUILD FAILURE" in lines and "##[error]Process completed with exit code 1." in lines
    assert "Snapshot" not in out and "To see the full stack trace" not in out and "[Help 1]" not in out and "[ERROR]" not in lines
    assert "404 Not Found" not in out and "value must not be null" not in out  # exceptions outside a failing test's block: other tests' logs
    assert not any(l.startswith("at ") for l in lines)


def test_the_excerpt_is_bounded():
    log = "\n".join(f"[ERROR] line {i}" for i in range(500))
    assert len(cilog.excerpt(log).splitlines()) == 60
    assert cilog.excerpt(log, room=100).endswith("(more in the CI log)")
    assert cilog.excerpt("all good\nBUILD SUCCESS\n") == ""


def test_a_test_container_that_did_not_start_is_the_infrastructure():
    assert cilog.infrastructure(CONTAINER_LOG) == "a test container did not start"


def test_a_failed_assertion_is_never_blamed_on_the_infrastructure():
    assert cilog.infrastructure(ASSERTION_LOG) is None
    assert cilog.infrastructure("[ERROR] COMPILATION ERROR\n[ERROR] Could not transfer artifact x\n") is None
    assert cilog.infrastructure("nothing recognisable\n") is None


def test_network_and_runner_faults_are_the_infrastructure():
    assert cilog.infrastructure("[ERROR] Failed to execute goal: Could not transfer artifact a:b:1 from/to central: Connection reset\n") == "a network error"
    assert cilog.infrastructure("##[error]The runner has received a shutdown signal.\n") == "the CI runner stopped"
