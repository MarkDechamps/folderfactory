"""Which test proves which criterion is kept in the Run (artifacts/test-map.json), not in the test code."""

import subprocess
from pathlib import Path

from factory import testmap
from factory.evidence import Case

from test_builtins import TICKET, env, setup  # noqa: F401  (env is a fixture)
from toy import IMPLEMENTATION, commit_all

PLAIN_TESTS = """from calc import add


def test_adds_two_numbers():
    assert add(2, 3) == 5


def test_adds_negative_numbers():
    assert add(-2, -3) == -5
"""


def test_map_entries_match_methods_classes_and_parameterized_runs():
    cases = [Case("be.x.PlanShiftTest", "refusesALateShift", "passed"), Case("be.x.PlanShiftTest", "refusesNegative(int)[1]", "passed"),
             Case("be.x.PlanShiftTest$WhenDraft", "keepsIt", "passed"), Case("be.x.OtherTest", "refusesALateShift", "passed")]
    out = testmap.apply(cases, testmap.clean({"AC-1": ["PlanShiftTest.refusesALateShift"], "AC_2": ["be.x.PlanShiftTest#refusesNegative"],
                                               "AC-3": ["PlanShiftTest"], "nonsense": ["x"]}))
    assert [c.criteria for c in out] == [["AC-1", "AC-3"], ["AC-2", "AC-3"], ["AC-3"], []]


def test_the_latest_handed_over_map_is_stored_and_used_after(tmp_path):
    assert testmap.current(tmp_path, {"AC-1": ["ATest.a"]}, tmp_path, None, []) == {"AC-1": ["ATest.a"]}
    assert testmap.current(tmp_path, None, tmp_path, None, []) == {"AC-1": ["ATest.a"]}  # read back from the Run
    assert testmap.current(tmp_path, {"AC-1": ["ATest.b"]}, tmp_path, None, []) == {"AC-1": ["ATest.b"]}  # a new complete map replaces it


def test_a_run_from_before_the_map_gets_it_from_the_tags_at_the_red_check(tmp_path):
    repo = tmp_path / "repo"
    (repo / "src/test/java/x").mkdir(parents=True)
    git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=repo, check=True, capture_output=True)  # noqa: E731
    git("init", "-q")
    f = repo / "src/test/java/x/PlanShiftTest.java"
    f.write_text('class PlanShiftTest {\n  @Test\n  @Tag("AC-1")\n  void AC_1_refusesALateShift() {}\n}\n')
    git("add", "-A"); git("commit", "-qm", "red")
    red = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    f.write_text("class PlanShiftTest {\n  @Test\n  void refusesALateShift() {}\n}\n")  # a review remark removed the tag later
    git("commit", "-qam", "drop tags")
    run_dir = tmp_path / "run"
    m = testmap.current(run_dir, None, repo, red, ["src/test/java/x/PlanShiftTest.java"])
    assert m == {"AC-1": ["PlanShiftTest.AC_1_refusesALateShift", "PlanShiftTest.refusesALateShift"]} and testmap.load(run_dir) == m


def test_red_check_and_verify_prove_criteria_through_the_map_with_no_ids_in_the_tests(env):
    call, rec, *_ = env
    ws = setup(call, rec)
    repo = Path(ws["repo"])
    (repo / "test_calc.py").write_text(PLAIN_TESTS)
    commit_all(repo, "tests")
    m = {"AC-1": ["test_calc.test_adds_two_numbers"], "AC-2": ["test_calc.test_adds_negative_numbers"]}
    unlinked = call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"]})
    assert unlinked["verdict"] == "fail" and "has no test linked to it" in unlinked["reason"] and "testMap" in unlinked["reason"]
    assert call("red-check", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "testMap": m})["verdict"] == "pass"
    (repo / "calc.py").write_text(IMPLEMENTATION)
    commit_all(repo, "implement")
    out = call("run-tests", {"workspace": ws, "acceptanceCriteria": ["AC-1", "AC-2"], "ticket": TICKET})  # no map given: the stored one counts
    assert out["verdict"] == "pass", out["reason"]
