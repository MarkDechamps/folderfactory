"""The JUnit report shows only method names, but tests also say which criterion they prove with @Tag and @DisplayName.
The factory reads those from the test sources, so a test counts whichever way its author marked it."""

from pathlib import Path

from factory.evidence import Case, build_trace_matrix
from factory.testtags import add_source_criteria, criteria_in_java

# the exact shape of a Run that got stuck: tags and display names, plain method names
ROUNDS = '''package io.x.domain;

import org.junit.jupiter.api.*;

class RoundsTest {

    @Test
    @Tag("AC-1")
    @DisplayName("AC-1: keepsTheValueOfOneRound")
    void keepsTheValueOfOneRound() {
    }

    @Test
    @Tag("AC-2")
    void rejectsZeroRounds() {
        assertThatThrownBy(() -> new Rounds(0)).isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void untaggedHelperTest() {
    }

    @ParameterizedTest
    @ValueSource(ints = {-1, -5})
    @DisplayName("AC-3: negative numbers are refused")
    void rejectsNegative(int n) {
    }
}
'''


def test_tags_and_display_names_are_found_per_method():
    found = criteria_in_java(ROUNDS)
    assert found[("RoundsTest", "keepsTheValueOfOneRound")] == {"AC-1"}
    assert found[("RoundsTest", "rejectsZeroRounds")] == {"AC-2"}
    assert found[("RoundsTest", "rejectsNegative")] == {"AC-3"}
    assert ("RoundsTest", "untaggedHelperTest") not in found


def test_a_tag_on_the_class_covers_every_method_of_it():
    src = '@Tag("AC-7")\nclass AllSeven {\n  @Test\n  void a() {}\n  @Test\n  @Tag("AC-8")\n  void b() {}\n}\n'
    found = criteria_in_java(src)
    assert found[("AllSeven", "a")] == {"AC-7"} and found[("AllSeven", "b")] == {"AC-7", "AC-8"}


def test_report_cases_gain_the_criteria_their_source_declares(tmp_path):
    d = tmp_path / "webapp/src/test/java/io/x/domain"
    d.mkdir(parents=True)
    (d / "RoundsTest.java").write_text(ROUNDS)
    cases = [Case("io.x.domain.RoundsTest", "keepsTheValueOfOneRound", "passed"),
             Case("io.x.domain.RoundsTest", "rejectsNegative(int)[1]", "passed"),   # a parameterized report name
             Case("io.x.domain.RoundsTest", "untaggedHelperTest", "passed"),
             Case("io.x.other.NoSourceTest", "AC_9_named_in_the_method", "passed", ["AC-9"])]
    out = add_source_criteria(cases, tmp_path, ["webapp/src/test/java/io/x/domain/RoundsTest.java"])
    assert [c.criteria for c in out] == [["AC-1"], ["AC-3"], [], ["AC-9"]]
    matrix = build_trace_matrix(["AC-1", "AC-2", "AC-3"], out)
    assert [r["verdict"] for r in matrix["rows"]] == ["pass", "untested", "pass"]  # AC-2 has no report entry at all, so it stays unproven


def test_nested_classes_and_unreadable_files_do_not_break_the_run(tmp_path):
    (tmp_path / "Odd.java").write_bytes(b"\xff\xfe not text \x00")
    cases = [Case("a.Outer$Inner", "x", "passed")]
    assert add_source_criteria(cases, tmp_path, ["Odd.java", "missing/File.java", "notes.md"])[0].criteria == []


def test_fully_qualified_annotations_work_too():
    src = 'class Q {\n @org.junit.jupiter.api.Test\n @org.junit.jupiter.api.Tag("AC-4")\n void four() {}\n}\n'
    assert criteria_in_java(src) == {("Q", "four"): {"AC-4"}}
