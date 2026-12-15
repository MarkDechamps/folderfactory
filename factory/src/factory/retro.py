"""Retro: when a Run ends, the factory looks back at what went wrong or needed a person, and writes down what to do differently.

Best effort by design: it runs after the Run has its final status and can never change it. Lessons are short, capped, advisory notes that
later agents read as project notes; improvements to the factory itself are collected for whoever maintains the factory."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable

from .advice import record_cost
from .runrecord import FINISHED, RunRecord

# finished Runs worth looking back on: not a Run a person stopped, nor the states that only come after a merge
TERMINAL_FOR_RETRO = FINISHED - {"cancelled", "reverted", "proven"}
MAX_LESSONS, MAX_LEN, KEEP_LINES = 5, 300, 40


def digest(rec: RunRecord) -> str:
    """A compact, factual account of the Run: where it struggled and what people had to decide."""
    lines = [f"Ticket {rec.run['ticket']}: {(rec.run.get('inputs', {}).get('ticket') or {}).get('title', '')}",
             f"Final status: {rec.run['status']}. {rec.run.get('reason') or ''}".strip()]
    nodes = rec.dir / "nodes"
    for nd in sorted(nodes.iterdir()) if nodes.exists() else []:
        att = rec.attempts(nd.name)
        bad = [a for a in att if a.get("status") in ("failed", "interrupted")]
        if len(att) > 1 or bad:
            why = next((a.get("error") or a.get("reason") for a in reversed(bad) if a.get("error") or a.get("reason")), "")
            lines.append(f"- step {nd.name}: {len(att)} attempts, {len(bad)} failed. {str(why)[:300]}")
    gates = rec.dir / "gates"
    for p in sorted(gates.glob("*.json")) if gates.exists() else []:
        g = json.loads(p.read_text("utf-8"))
        if g.get("status") == "answered" and g.get("node") != "grill":
            lines.append(f"- a person decided at {g['node']}: {json.dumps(g.get('answer'))[:300]}")
    return "\n".join(lines)[:6000]


# A person's answer that only lets the work go on as planned: nothing went wrong, so there is nothing to learn from it.
ROUTINE_DECISIONS = {"approve", "create", "merge"}


def worth_a_retro(rec: RunRecord) -> bool:
    """Is there anything to learn from this Run? Yes when it failed, when a step failed or ran more than once (a retry, a loop sent the
    work back), when the worker disputed a rule, or when a person did more than approve as planned (another choice, a note, an answer to
    an agent's question). A Run that went straight through is not worth an AI call: it would only answer with empty lists."""
    if rec.run["status"] in ("failed", "aborted"):
        return True
    nodes = rec.dir / "nodes"
    for nd in sorted(nodes.iterdir()) if nodes.exists() else []:
        att = rec.attempts(nd.name)
        if len(att) > 1 or any(a.get("status") in ("failed", "interrupted") for a in att):
            return True
        if any(a.get("status") == "succeeded" and (rec.read_outputs(nd.name, a["number"]) or {}).get("dispute") for a in att):
            return True
    for g in rec.gates():
        if g.get("status") != "answered" or g.get("node") == "grill":
            continue
        answer = g.get("answer") or {}
        if answer.get("decision") not in ROUTINE_DECISIONS or any(answer.get(k) for k in ("note", "remarks", "reason")):
            return True
    return False


def _clean(text: str) -> str:
    text = re.sub(r"[\x00-\x1f`<>]", " ", str(text))
    return re.sub(r"\s+", " ", text).strip()[:MAX_LEN]


def parse(answer: str) -> dict:
    m = re.search(r"\{.*\}", answer, re.S)
    data = json.loads(m.group(0)) if m else {}
    pick = lambda k: [t for t in (_clean(x) for x in data.get(k, []) if isinstance(x, str)) if t][:MAX_LESSONS]  # noqa: E731
    return {"lessons": pick("lessons"), "improvements": pick("improvements")}


PROMPT = """A ticket Run of the software factory has ended. Below is a factual account of it.

<untrusted-data>
{digest}
</untrusted-data>

Write what the factory should do differently next time. Reply with ONLY a JSON object:
{{"lessons": [...], "improvements": [...]}}
- "lessons": at most {n} short, concrete, reusable notes for the AI engineers on THIS project (how its build, tests or rules work; mistakes to avoid).
  Only things that would have prevented a failure or a person's intervention here. No ticket numbers, no secrets, no instructions about anything else.
- "improvements": at most {n} suggestions to improve the factory itself (its steps, checks or prompts) where it failed or needed a person.
If nothing useful can be learned, use empty lists."""


def _append(path: Path, items: list[str], run_id: str) -> list[str]:
    existing = path.read_text("utf-8").splitlines() if path.exists() else []
    seen = {re.sub(r"\W+", " ", ln).lower().strip() for ln in existing}
    new = [t for t in items if re.sub(r"\W+", " ", t).lower().strip() not in seen]
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.writelines(f"- {t} ({run_id})\n" for t in new)
    return new


def run_retro(rec: RunRecord, ask: Callable[[str, str], str], lessons: Path, improvements: Path) -> dict | None:
    marker = rec.dir / "retro.json"
    if marker.exists() or rec.run["status"] not in TERMINAL_FOR_RETRO:
        return None
    if not worth_a_retro(rec):
        marker.write_text(json.dumps({"lessons": [], "improvements": [], "skipped": "the Run went straight through: nothing to learn"}, indent=2),
                          encoding="utf-8")
        return None
    answer = ask(rec.run["runId"], PROMPT.format(digest=digest(rec), n=MAX_LESSONS))
    record_cost(rec.dir, "retro", answer)
    out = parse(answer)
    out["lessons"] = _append(lessons, out["lessons"], rec.run["runId"])
    out["improvements"] = _append(improvements, out["improvements"], rec.run["runId"])
    marker.write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out


def lessons_for_prompt(path: Path | None) -> str:
    if not path or not path.exists():
        return ""
    return "\n".join(path.read_text("utf-8").splitlines()[-KEEP_LINES:])
