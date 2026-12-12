"""Evidence bundle (map tickets 03/04): verdicts come from JUnit results, never from an agent's opinion."""

from __future__ import annotations

import json
import re
import shutil
import xml.etree.ElementTree as ET
from typing import Callable
from dataclasses import dataclass, field
from pathlib import Path

CRITERION = re.compile(r"(?<![A-Za-z0-9])AC[-_]?(\d+)(?!\d)")


def canon(ids) -> list[str]:
    """Normalise criterion ids: AC1, AC-1 and ac-1 all mean AC-1."""
    return [f"AC-{n}" for n in ids]
MARKER_RE = re.compile(r"<!-- factory:evidence run=([\w.-]+) -->")
COMMENT_LIMIT = 65_536  # GitHub issue comment limit (UNVERIFIED in research; used as the cap)


@dataclass
class Case:
    classname: str
    name: str
    status: str  # passed | failed | error | skipped
    criteria: list[str] = field(default_factory=list)
    message: str = ""


def parse_junit(path: Path) -> list[Case]:
    root = ET.parse(path).getroot()
    cases = []
    for tc in root.iter("testcase"):
        name, cls = tc.get("name", ""), tc.get("classname", "")
        status, message = "passed", ""
        for tag, st in (("failure", "failed"), ("error", "error"), ("skipped", "skipped")):
            el = tc.find(tag)
            if el is not None:
                status, message = st, el.get("message", "") or (el.text or "").strip()[:200]
                break
        tags = set(canon(CRITERION.findall(name)))
        for prop in tc.iter("property"):
            tags.update(canon(CRITERION.findall(prop.get("value", ""))))
        cases.append(Case(cls, name, status, sorted(tags), message))
    return cases


def build_trace_matrix(criteria: list[str], cases: list[Case]) -> dict:
    rows = []
    counts = {"pass": 0, "fail": 0, "unproven": 0, "untested": 0}
    criteria = [canon(CRITERION.findall(c))[0] if CRITERION.search(c) else c for c in criteria]
    for crit in criteria:
        tests = [c for c in cases if crit in c.criteria]
        if not tests:
            verdict = "untested"
        elif any(t.status in ("failed", "error") for t in tests):
            verdict = "fail"
        elif any(t.status == "passed" for t in tests):
            verdict = "pass"
        else:
            verdict = "unproven"
        counts[verdict] += 1
        rows.append({"criterion": crit, "verdict": verdict,
                     "tests": [{"name": f"{t.classname}.{t.name}" if t.classname else t.name, "status": t.status,
                                **({"message": t.message} if t.message else {})} for t in tests]})
    return {"rows": rows, "summary": {**counts, "ok": counts["pass"] == len(criteria) and bool(criteria)}}


ICON = {"pass": "✅ pass", "fail": "❌ fail", "unproven": "⚠️ unproven", "untested": "⚠️ no test"}


def _md(text: object, limit: int = 160) -> str:
    """Text from tests and criteria is written by an agent: make it inert in a GitHub comment (no mentions, links, HTML, table breaks)."""
    s = re.sub(r"\s+", " ", str(text)).strip()
    s = s[:limit] + ("…" if len(s) > limit else "")
    s = s.replace("\\", "\\\\").replace("|", "\\|").replace("`", "'").replace("<", "&lt;").replace(">", "&gt;").replace("@", "@\u200b")
    return re.sub(r"([\[\]()!*_~#])", r"\\\1", s)


def render_comment(run_id: str, ticket: str, matrix: dict, pr_urls: list[str] | None = None,
                   limit: int = COMMENT_LIMIT) -> str:
    s = matrix["summary"]
    head = [f"<!-- factory:evidence run={run_id} -->", f"### Evidence for {ticket} (run `{run_id}`)", ""]
    head.append(f"**{'All criteria proven' if s['ok'] else 'Not yet proven'}**: {s['pass']} pass, {s['fail']} fail, "
                f"{s['unproven']} unproven, {s['untested']} without a test.")
    for u in pr_urls or []:
        head.append(f"- PR: {u}")
    head += ["", "| Criterion | Result | Tests |", "|---|---|---|"]
    budget = int(limit * 0.9)
    lines, size = [], len("\n".join(head))
    shown = 0
    for r in matrix["rows"]:
        tests = "<br>".join(f"{_md(t['name'])} ({_md(t['status'], 20)})" for t in r["tests"]) or "-"
        line = f"| {_md(r['criterion'], 200)} | {ICON[r['verdict']]} | {tests} |"
        if size + len(line) + 1 > budget:
            break
        lines.append(line)
        size += len(line) + 1
        shown += 1
    out = "\n".join(head + lines)
    if shown < len(matrix["rows"]):
        out += f"\n\n_List truncated: {len(matrix['rows']) - shown} more criteria in the evidence bundle (trace.json)._"
    return out + "\n"


def write_bundle(root: Path, *, run_id: str, ticket: str, criteria: list[str], junit_files: list[Path],
                 pr_urls: list[str] | None = None, keep: Callable[[Case], bool] | None = None) -> Path:
    out = Path(root) / run_id
    (out / "junit").mkdir(parents=True, exist_ok=True)
    cases: list[Case] = []
    for f in junit_files:
        cases += parse_junit(f)
        shutil.copyfile(f, out / "junit" / Path(f).name)
    if keep:
        cases = [c for c in cases if keep(c)]
    matrix = build_trace_matrix(criteria, cases)
    (out / "trace.json").write_text(json.dumps(matrix, indent=2, sort_keys=True) + "\n")
    (out / "comment.md").write_text(render_comment(run_id, ticket, matrix, pr_urls))
    manifest = {"schemaVersion": 1, "runId": run_id, "ticket": ticket, "ok": matrix["summary"]["ok"],
                "summary": matrix["summary"], "files": {"trace": "trace.json", "comment": "comment.md", "junit": "junit/"}}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return out
