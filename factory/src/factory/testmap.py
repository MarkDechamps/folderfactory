"""Which test proves which acceptance criterion? Test code carries no marks (no tags, no prefixes in method names): the link is kept in the
Run, in ``artifacts/test-map.json``:

    {"AC-1": ["PlanShiftTest.refusesAShiftThatAlreadyStarted", "PlanShiftTest"], "AC-2": [...]}

An entry is ``Class.method`` (simple or full class name; a parameterized method counts with all its arguments) or a bare ``Class`` for all
of its methods. The test-writing agent hands the map over as its ``testMap`` output; the implementing agent hands over a new one when it
renames or moves acceptance tests (the latest complete map replaces the stored one).

Runs that started when tests were still marked with ``@Tag``/``@DisplayName`` get their map once, from the test sources as they were at
the red check."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import replace
from pathlib import Path

from .evidence import CRITERION, Case, canon
from .testtags import SOURCE_SUFFIXES, _method, _stem, criteria_in_java

FILE = "test-map.json"


def path(run_dir: Path) -> Path:
    return Path(run_dir) / "artifacts" / FILE


def clean(test_map: object) -> dict[str, list[str]]:
    """Only well-formed entries, criterion ids in their canonical form (AC-1)."""
    out: dict[str, list[str]] = {}
    if not isinstance(test_map, dict):
        return out
    for key, tests in test_map.items():
        ids = canon(CRITERION.findall(str(key)))
        if not ids or not isinstance(tests, list):
            continue
        out.setdefault(ids[0], [])
        out[ids[0]] += [t.strip() for t in tests if isinstance(t, str) and t.strip() and t.strip() not in out[ids[0]]]
    return out


def load(run_dir: Path) -> dict[str, list[str]] | None:
    try:
        return clean(json.loads(path(run_dir).read_text("utf-8")))
    except (OSError, ValueError):
        return None


def save(run_dir: Path, test_map: dict[str, list[str]]) -> None:
    path(run_dir).parent.mkdir(parents=True, exist_ok=True)
    path(run_dir).write_text(json.dumps(test_map, indent=2, sort_keys=True) + "\n", "utf-8")


def from_sources_at(repo: Path, sha: str, test_files: list[str]) -> dict[str, list[str]]:
    """The map that the @Tag/@DisplayName marks in the test sources at ``sha`` describe (runs from before the map existed)."""
    out: dict[str, list[str]] = {}
    for rel in test_files:
        if not rel.endswith(SOURCE_SUFFIXES):
            continue
        shown = subprocess.run(["git", "show", f"{sha}:{rel}"], cwd=repo, capture_output=True, text=True)
        if shown.returncode != 0:
            continue
        for (cls, method), ids in criteria_in_java(shown.stdout).items():
            plain = re.sub(r"^(?:AC_?\d+_)+", "", method)  # the name once the id prefixes are dropped, as a later remark may ask
            for i in ids:
                for entry in dict.fromkeys((f"{cls}.{method}", f"{cls}.{plain}")):
                    if entry not in out.setdefault(i, []):
                        out[i].append(entry)
    return out


def current(run_dir: Path, given: object, repo: Path, red_sha: str | None, test_files: list[str]) -> dict[str, list[str]]:
    """The map to use now: the one an agent just handed over (stored), else the stored one, else one built from the marks at the red check."""
    handed = clean(given)
    if handed:
        save(run_dir, handed)
        return handed
    stored = load(run_dir)
    if stored is not None:
        return stored
    built = from_sources_at(repo, red_sha, test_files) if red_sha else {}
    if built:
        save(run_dir, built)
    return built


def _matches(entry: str, case: Case) -> bool:
    cls, _, method = entry.replace("#", ".").rpartition(".")
    if not cls or method[:1].isupper():  # a bare class name ("PlanShiftTest" or "be.x.PlanShiftTest")
        cls, method = entry, ""
    full = case.classname.split("$", 1)[0]
    if cls not in (full, _stem(case.classname)) and not full.endswith("." + cls):
        return False
    return not method or _method(case.name) == method


def apply(cases: list[Case], test_map: dict[str, list[str]]) -> list[Case]:
    """Cases with the criteria the map gives them added."""
    if not test_map:
        return cases
    out = []
    for c in cases:
        extra = {crit for crit, entries in test_map.items() if any(_matches(e, c) for e in entries)}
        out.append(replace(c, criteria=sorted({*c.criteria, *extra})) if extra else c)
    return out


HELP = ("Link each criterion to the tests that prove it in your `testMap` output: {\"AC-1\": [\"ClassName.methodName\", ...], ...}, "
        "one entry per test method (a bare ClassName covers all its methods). Do not put criterion ids in test code: no @Tag, no "
        "@DisplayName ids and no prefixes in method names.")
