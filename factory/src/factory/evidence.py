"""Evidence bundle (map tickets 03/04): verdicts come from JUnit results, never from an agent's opinion."""

from __future__ import annotations

import json
import re
import shutil
import xml.etree.ElementTree as ET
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


def _criterion_text(criterion: str) -> str:
    """The criterion's own words without its id: "AC-1: a user can ..." gives "a user can ...". Empty when it is only an id."""
    m = CRITERION.search(criterion)
    rest = criterion[m.end():] if m and m.start() < 3 else criterion if not m else ""
    return rest.lstrip(" :.-–—)\t").strip()


def build_trace_matrix(criteria: list[str], cases: list[Case], kinds: dict[str, str] | None = None) -> dict:
    """Per criterion: its tests and a verdict. ``kinds`` says how each criterion is proven (see ``proofkinds``): a ``review`` criterion
    without tests is confirmed by the code review, so its verdict is ``review`` and it counts as done here."""
    rows = []
    counts = {"pass": 0, "fail": 0, "unproven": 0, "untested": 0, "review": 0}
    texts = [_criterion_text(c) for c in criteria]
    criteria = [canon(CRITERION.findall(c))[0] if CRITERION.search(c) else c for c in criteria]
    for crit, text in zip(criteria, texts):
        tests = [c for c in cases if crit in c.criteria]
        kind = (kinds or {}).get(crit)
        if not tests:
            verdict = "review" if kind == "review" else "untested"
        elif any(t.status in ("failed", "error") for t in tests):
            verdict = "fail"
        elif any(t.status == "passed" for t in tests):
            verdict = "pass"
        else:
            verdict = "unproven"
        counts[verdict] += 1
        rows.append({"criterion": crit, "verdict": verdict, **({"kind": kind} if kind else {}), **({"text": text} if text else {}),
                     "tests": [{"name": f"{t.classname}.{t.name}" if t.classname else t.name, "status": t.status,
                                **({"message": t.message} if t.message else {})} for t in tests]})
    return {"rows": rows, "summary": {**counts, "ok": counts["pass"] + counts["review"] == len(criteria) and bool(criteria)}}


ICON = {"pass": "✅ pass", "fail": "❌ fail", "unproven": "⚠️ unproven", "untested": "⚠️ no test", "review": "👀 code review"}


def _md(text: object, limit: int = 160) -> str:
    """Text from tests and criteria is written by an agent: make it inert in a GitHub comment (no mentions, links, HTML, table breaks)."""
    s = re.sub(r"\s+", " ", str(text)).strip()
    s = s[:limit] + ("…" if len(s) > limit else "")
    s = s.replace("\\", "\\\\").replace("|", "\\|").replace("`", "'").replace("<", "&lt;").replace(">", "&gt;").replace("@", "@\u200b")
    return re.sub(r"([\[\]()!*_~#])", r"\\\1", s)


SHOWN = 12  # criteria listed in the part people read; the rest are in the engineer's table


def _proof_words(row: dict) -> str:
    n = sum(1 for t in row["tests"] if t["status"] == "passed")
    return {"pass": f"proven ({n} {'test passes' if n == 1 else 'tests pass'})", "fail": "not proven: a test fails",
            "unproven": "not proven: its tests did not run", "untested": "not proven: no test checks it yet",
            "review": "no test can check this; the code review confirmed it"}[row["verdict"]]


def _proof_line(criterion: str, words: str, text: str) -> str:
    """One criterion for people: its id and how it is proven, then the criterion's own words, so nobody needs the ticket to know what AC-1 is."""
    return f"- **{_md(criterion, 40)}, {words}:** {_md(text, 400)}" if text else f"- **{_md(criterion, 200)}**: {words}"


def plain_evidence(matrix: dict, pr_url: str | None = None) -> dict:
    """The part of the evidence comment that people read, the same on GitHub and on Jira (see ``plainwords``): what is happening,
    how it is proven, what you can do. Each criterion comes with its id and its own words; test names stay in the engineer's part."""
    rows, s = matrix["rows"], matrix["summary"]
    n = len(rows)
    if s["ok"]:
        by_review = s.get("review", 0)
        how = "proven by tests that pass" if not by_review else f"proven: {n - by_review} by tests that pass, {by_review} by the code review"
        happening = "The work on this ticket is done. " + (f"All {n} acceptance criteria are" if n != 1 else "Its acceptance criterion is") + \
            f" {how}." + (" The change is in a pull request." if pr_url else "")
        can = "Nothing is needed from you here. The pull request waits for review and merge."
    else:
        happening = f"{n - s['pass'] - s.get('review', 0)} of {n} acceptance criteria are not proven yet. The factory keeps working on it."
        can = "Nothing yet. If the factory gets stuck, it asks for help in its Inbox."
    proven = [(r["criterion"], _proof_words(r), r.get("text", "")) for r in rows[:SHOWN]]
    more = f"and {n - SHOWN} more criteria, listed for the engineer below" if n > SHOWN else ""
    return {"happening": happening, "proven": proven, "more": more, "can": can}


def render_pr_body(run_id: str, title: str, reference: str, matrix: dict, decisions: list[str] | None = None) -> str:
    """The pull request's description, in plain words (see ``plainwords``): what the ticket asks, how it is proven, which decisions the
    factory took by itself when its rules got in the way (``decisions``, see ``judge``), what a reviewer can do."""
    p = plain_evidence(matrix)
    took = ["**Decisions the factory took:** when its own rules blocked the work, a senior check decided this. Check that you agree.",
            *[f"- {_md(d, 600)}" for d in decisions], ""] if decisions else []
    return "\n".join([
        f"**What the ticket asks:** {_md(title, 200)}. {reference}", "",
        "**How it is proven:**", *[_proof_line(c, w, t) for c, w, t in p["proven"]], *([f"- {p['more']}"] if p["more"] else []), "",
        *took,
        "**What you can do:** review the change. When something must change, submit a review with *Request changes*: the factory picks it "
        "up within a minute, reads the whole conversation, makes the change and answers here. A comment or a question without *Request "
        "changes* gets an answer, but no code change.", "",
        "#### For the engineer", f"factory-run: {run_id}. The tests behind each criterion are listed in the evidence comment on the ticket.", ""])


def render_comment(run_id: str, ticket: str, matrix: dict, pr_urls: list[str] | None = None,
                   limit: int = COMMENT_LIMIT) -> str:
    p = plain_evidence(matrix, (pr_urls or [None])[0])
    head = [f"<!-- factory:evidence run={run_id} -->", f"### The factory's work on {ticket}", "",
            f"**What is happening:** {p['happening']}" + "".join(f" Pull request: {u}" for u in pr_urls or []), "",
            "**How it is proven:**", *[_proof_line(c, w, t) for c, w, t in p["proven"]], *([f"- {p['more']}"] if p["more"] else []), "",
            f"**What you can do:** {p['can']}", "",
            "#### For the engineer", f"Run `{run_id}`. The tests behind each criterion:", "",
            "| Criterion | Result | Tests |", "|---|---|---|"]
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
                 pr_urls: list[str] | None = None, matrix: dict | None = None) -> Path:
    """The evidence on disk: the JUnit files, the trace matrix, the comment. ``matrix`` is the one the verdict was taken from (it knows the
    test map and each criterion's kind); without it the matrix is built from the JUnit files alone."""
    out = Path(root) / run_id
    (out / "junit").mkdir(parents=True, exist_ok=True)
    cases: list[Case] = []
    for f in junit_files:
        cases += parse_junit(f)
        shutil.copyfile(f, out / "junit" / Path(f).name)
    matrix = matrix or build_trace_matrix(criteria, cases)
    (out / "trace.json").write_text(json.dumps(matrix, indent=2, sort_keys=True) + "\n")
    (out / "comment.md").write_text(render_comment(run_id, ticket, matrix, pr_urls))
    manifest = {"schemaVersion": 1, "runId": run_id, "ticket": ticket, "ok": matrix["summary"]["ok"],
                "summary": matrix["summary"], "files": {"trace": "trace.json", "comment": "comment.md", "junit": "junit/"}}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return out
