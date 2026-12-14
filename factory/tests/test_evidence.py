import json
from pathlib import Path

from factory.evidence import MARKER_RE, build_trace_matrix, parse_junit, render_comment, write_bundle

JUNIT = """<?xml version="1.0"?>
<testsuite name="s" tests="4">
  <testcase classname="demo.CreateTournamentTest" name="creates a tournament [AC-1]"/>
  <testcase classname="demo.CreateTournamentTest" name="rejects empty name [AC-2]"><failure message="expected 400 but was 200">trace</failure></testcase>
  <testcase classname="demo.RegisterTest" name="registers player">
    <properties><property name="tags" value="AC-3,smoke"/></properties>
  </testcase>
  <testcase classname="demo.Misc" name="unrelated"/>
  <testcase classname="demo.Skipped" name="pending [AC-4]"><skipped/></testcase>
  <testcase classname="demo.Broken" name="boom [AC-1]"><error message="NPE">trace</error></testcase>
</testsuite>"""


def junit_file(tmp_path, text=JUNIT):
    p = tmp_path / "TEST-s.xml"
    p.write_text(text)
    return p


def test_parse_junit_statuses_and_tags(tmp_path):
    cases = parse_junit(junit_file(tmp_path))
    by = {c.name: c for c in cases}
    assert by["creates a tournament [AC-1]"].status == "passed" and by["creates a tournament [AC-1]"].criteria == ["AC-1"]
    assert by["rejects empty name [AC-2]"].status == "failed" and "expected 400" in by["rejects empty name [AC-2]"].message
    assert by["registers player"].criteria == ["AC-3"]  # tag from a property
    assert by["unrelated"].criteria == []
    assert by["pending [AC-4]"].status == "skipped"
    assert by["boom [AC-1]"].status == "error"


def test_trace_matrix_verdicts(tmp_path):
    cases = parse_junit(junit_file(tmp_path))
    m = build_trace_matrix(["AC-1", "AC-2", "AC-3", "AC-4", "AC-5"], cases)
    v = {r["criterion"]: r["verdict"] for r in m["rows"]}
    assert v["AC-1"] == "fail"  # one passed, one errored: not proven
    assert v["AC-2"] == "fail"
    assert v["AC-3"] == "pass"
    assert v["AC-4"] == "unproven"  # only skipped
    assert v["AC-5"] == "untested"  # no tagged test at all
    assert m["summary"] == {"pass": 1, "fail": 2, "unproven": 1, "untested": 1, "review": 0, "ok": False}


def test_all_green_matrix_is_ok(tmp_path):
    cases = parse_junit(junit_file(tmp_path))
    m = build_trace_matrix(["AC-3"], cases)
    assert m["summary"]["ok"] is True


def test_comment_has_marker_and_one_row_per_criterion(tmp_path):
    cases = parse_junit(junit_file(tmp_path))
    m = build_trace_matrix(["AC-1", "AC-3"], cases)
    text = render_comment("run-7", "gh-12", m, pr_urls=["https://example/pr/1"])
    assert MARKER_RE.search(text).group(1) == "run-7"
    assert text.count("| AC-") == 2
    assert "AC-1" in text and "fail" in text.lower()
    assert "https://example/pr/1" in text
    people = text.split("For the engineer")[0]
    assert "**What is happening:**" in people and "**What you can do:**" in people and "run-7" not in people.split("-->", 1)[1]


def test_comment_is_capped_below_the_limit():
    rows = [{"criterion": f"AC-{i}", "verdict": "pass", "tests": [{"name": "t" * 300, "status": "passed"}]} for i in range(400)]
    m = {"rows": rows, "summary": {"pass": 400, "fail": 0, "unproven": 0, "untested": 0, "ok": True}}
    text = render_comment("r", "t", m, limit=20_000)
    assert len(text) <= 20_000 * 0.9 + 400
    assert "truncated" in text and MARKER_RE.search(text)


def test_write_bundle_files(tmp_path):
    junit = junit_file(tmp_path)
    out = write_bundle(tmp_path / "evidence", run_id="run-7", ticket="gh-12", criteria=["AC-1", "AC-3"], junit_files=[junit])
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["runId"] == "run-7" and manifest["ticket"] == "gh-12"
    assert {"trace.json", "comment.md", "manifest.json"} <= {p.name for p in out.iterdir()}
    assert manifest["files"]["trace"] == "trace.json" and manifest["ok"] is False
    assert (out / "comment.md").read_text().startswith("<!-- factory:evidence")
    assert (out / "junit" / "TEST-s.xml").exists()  # raw results are kept with the bundle
    # idempotent: writing again gives identical content
    before = (out / "comment.md").read_text()
    write_bundle(tmp_path / "evidence", run_id="run-7", ticket="gh-12", criteria=["AC-1", "AC-3"], junit_files=[junit])
    assert (out / "comment.md").read_text() == before


def test_criterion_ids_are_normalised(tmp_path):
    xml = '<testsuite><testcase classname="a.T" name="home page renders [AC4]"/><testcase classname="a.T" name="x"><properties><property name="tags" value="AC1"/></properties></testcase></testsuite>'
    f = tmp_path / "t.xml"
    f.write_text(xml)
    cases = parse_junit(f)
    assert [c.criteria for c in cases] == [["AC-4"], ["AC-1"]]
    m = build_trace_matrix(["AC1", "AC-4", "AC9: something"], cases)
    assert [(r["criterion"], r["verdict"]) for r in m["rows"]] == [("AC-1", "pass"), ("AC-4", "pass"), ("AC-9", "untested")]


def test_criterion_id_found_in_junit_method_names(tmp_path):
    xml = ('<testsuite><testcase classname="a.T" name="AC_1_buildIsolation()"/><testcase classname="a.T" name="home_AC4_title"/>'
           '<testcase classname="a.T" name="AC-12: long"/><testcase classname="a.T" name="MAC1x"/></testsuite>')
    f = tmp_path / "t.xml"
    f.write_text(xml)
    assert [c.criteria for c in parse_junit(f)] == [["AC-1"], ["AC-4"], ["AC-12"], []]
