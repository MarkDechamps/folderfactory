"""Which criterion does a test prove? The JUnit report only shows method names, but authors also say it with ``@Tag("AC-1")`` or
``@DisplayName("AC-1: ...")``. Reading those from the test sources means a test counts whichever way it was marked.

The verdict still comes from the report (did the test pass or fail); the sources only say which criterion the test belongs to."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

from .evidence import CRITERION, Case, canon

_ANN = r"(?:@[\w.]+(?:\([^)]*\))?\s*)"
_MODS = r"(?:(?:public|protected|private|static|final|abstract)\s+)*"
_CLASS = re.compile(rf"({_ANN}*){_MODS}class\s+(\w+)")
_METHOD = re.compile(rf"({_ANN}+){_MODS}[\w<>\[\],? ]+?\s+(\w+)\s*\(")
_MARK = re.compile(r"@(?:[\w.]*\.)?(?:Tag|DisplayName)\(\s*\"([^\"]*)\"")
SOURCE_SUFFIXES = (".java", ".kt")


def _ids(annotations: str) -> set[str]:
    return set(canon(i for text in _MARK.findall(annotations) for i in CRITERION.findall(text)))


def criteria_in_java(source: str) -> dict[tuple[str, str], set[str]]:
    """{(file's class, method): criteria}. A tag on a class covers every method of it (a nested class: its own methods). Methods without any
    criterion are left out. Nested classes are keyed under the outer class, because the report names them ``Outer$Inner`` and the file is ``Outer``."""
    classes = [(m.start(), m.group(2), _ids(m.group(1))) for m in _CLASS.finditer(source)]
    if not classes:
        return {}
    outer = classes[0][1]
    out: dict[tuple[str, str], set[str]] = {}
    for m in _METHOD.finditer(source):
        inner = [ids for pos, _, ids in classes if pos < m.start()]
        ids = _ids(m.group(1)) | classes[0][2] | (inner[-1] if inner else set())
        if ids:
            out.setdefault((outer, m.group(2)), set()).update(ids)
    return out


def _stem(classname: str) -> str:
    """'io.x.Outer$Inner' -> 'Outer': the source file is named after the outer class."""
    return classname.rsplit(".", 1)[-1].split("$", 1)[0]


def _method(name: str) -> str:
    """'rejects(int)[1]' -> 'rejects': parameterized tests are reported with their arguments."""
    return re.split(r"[\[(]", name, maxsplit=1)[0].strip()


def add_source_criteria(cases: list[Case], repo: Path, test_files: list[str]) -> list[Case]:
    """Cases with the criteria their source declares added to those found in the report. Unreadable or missing files are ignored."""
    declared: dict[tuple[str, str], set[str]] = {}
    for rel in test_files:
        if not rel.endswith(SOURCE_SUFFIXES):
            continue
        try:
            text = (Path(repo) / rel).read_text("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        declared.update(criteria_in_java(text))
    if not declared:
        return cases
    out = []
    for c in cases:
        extra = declared.get((_stem(c.classname), _method(c.name)), set())
        out.append(replace(c, criteria=sorted({*c.criteria, *extra})) if extra else c)
    return out
