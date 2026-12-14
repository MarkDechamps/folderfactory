"""How long test runs take: measured per kind of selection, estimated from the last runs of the same kind, shown while tests run."""

import json

from factory import testtimes
from factory.runrecord import Fs, RunRecord
from factory.usecases.overview import progress

from helpers import flow, node

MVN = ["./mvnw", "-B", "verify"]


def test_the_kind_of_a_test_run_follows_its_selection():
    assert testtimes.kind_of(MVN, MVN) == "full"
    assert testtimes.kind_of(MVN, [*MVN, "-Dtest=ATest,ATest$*"]) == "changed"
    assert testtimes.kind_of(MVN, [*MVN, "-Dtest=ATest,be/x/orders/**/*"]) == "modules"


def test_the_estimate_is_the_median_of_the_last_runs_of_the_same_kind(tmp_path):
    assert testtimes.estimate(tmp_path, "changed") is None
    for s in (400, 60, 70, 80, 75, 65, 90):
        testtimes.record(tmp_path, "changed", s, "run-tests")
    testtimes.record(tmp_path, "full", 420, "run-tests")
    assert testtimes.estimate(tmp_path, "changed") == 75  # the last five: 80 75 65 90 70 -> 75; the old 400 is no longer counted
    assert testtimes.estimate(tmp_path, "full") == 420 and testtimes.estimate(tmp_path, "modules") is None


def test_while_tests_run_the_board_gets_their_start_and_estimate(tmp_path):
    rec = RunRecord.create(tmp_path / "runs", ticket="gh-1", run_id="r1", flow=flow([node("verify", impls=[{"type": "builtin", "name": "run-tests"}])], []),
                           fs=Fs(fsync=False))
    testtimes.record(tmp_path / "runs", "changed", 120, "run-tests")
    rec.start_attempt("verify", implementation="builtin")
    with testtimes.Timed(rec.dir, "changed", "run-tests"):
        t = progress(rec)["current"]["tests"]
        assert t["kind"] == "changed" and t["estimateSeconds"] == 120 and t["startedAt"]
    assert testtimes.running(rec.dir) is None  # done: nothing left behind
    lines = (tmp_path / "runs" / "test-times.jsonl").read_text().splitlines()
    assert len(lines) == 2 and json.loads(lines[-1])["step"] == "run-tests"


def test_a_test_run_that_breaks_is_not_counted(tmp_path):
    run_dir = tmp_path / "runs" / "gh-1" / "r1"
    run_dir.mkdir(parents=True)
    try:
        with testtimes.Timed(run_dir, "full", "red-check"):
            raise RuntimeError("runner crashed")
    except RuntimeError:
        pass
    assert testtimes.estimate(tmp_path / "runs", "full") is None and testtimes.running(run_dir) is None
