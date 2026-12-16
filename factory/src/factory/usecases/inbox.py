"""The inbox: what waits for a person, answering it, and asking the AI about it."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .. import plainwords, remarks
from ..advice import record_cost
from ..engine import answer_gate, answer_input, replay
from ..runcontext import decisions
from ..runrecord import RunNotFound, RunRecord, RunView, list_runs
from ..workspace import diff_summary, ref_sha
from .errors import Conflict, Invalid, NotFound, Unavailable, Upstream
from .merge import CheckMerge
from .overview import frontier_of, is_tech_debt, progress, stamp, tech_debt_title, ticket_link
from .runs import Scheduler, check_identifier, find_run


def proof_rows(outputs: dict[str, dict]) -> list[dict] | None:
    """Per Acceptance criterion: verdict and number of tests, read from the evidence bundle the verify step wrote."""
    ev = (outputs.get("verify") or {}).get("evidence")
    if not isinstance(ev, str):
        return None
    try:
        rows = json.loads((Path(ev) / "trace.json").read_text("utf-8"))["rows"]
        return [{"criterion": r["criterion"], "verdict": r["verdict"], "tests": len(r.get("tests", []))} for r in rows]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def changed_files(outputs: dict) -> dict | None:
    """The files the agents changed, flagged when risky, for the person who approves the merge."""
    ws = (outputs.get("setup") or {}).get("workspace") or {}
    if not ws.get("repo"):
        return None
    try:
        found = diff_summary(Path(ws["repo"]), f"origin/{ws.get('base', 'main')}", (outputs.get("red-check") or {}).get("redSha"))
    except Exception:  # noqa: BLE001 - the inbox must still load
        return None
    pr_url = next((o["prUrl"] for o in outputs.values() if isinstance(o, dict) and isinstance(o.get("prUrl"), str)), None)
    if pr_url:  # GitHub's "Files changed" page has an anchor per file: "diff-" and the SHA-256 of its path
        for f in found.get("files", []):
            f["url"] = f"{pr_url.rstrip('/')}/files#diff-{hashlib.sha256(f['file'].encode()).hexdigest()}"
    return found


def _workspace_key(outputs: dict) -> tuple | None:
    """Where the Run's workspace stands: its HEAD and its base branch (the changed files are the diff between the two)."""
    ws = (outputs.get("setup") or {}).get("workspace") or {}
    if not ws.get("repo"):
        return None
    return ref_sha(Path(ws["repo"])), ref_sha(Path(ws["repo"]), f"refs/remotes/origin/{ws.get('base', 'main')}")


def _gate_file(rec: RunRecord, gate_id: str) -> Path:
    path = rec.dir / "gates" / f"{check_identifier(gate_id)}.json"
    if not path.exists():
        raise NotFound("no such inbox item")
    return path


def _thread_file(gate_path: Path, suffix: str) -> Path:
    """Beside the gate file, never ``*.json``: every ``gates/*.json`` is read as a gate."""
    return gate_path.with_suffix(f".thread{suffix}")


def read_thread(gate_path: Path) -> list[dict]:
    """The person's questions about an Inbox item and the AI's answers, oldest first (an append-only file of one JSON line per turn)."""
    try:
        lines = _thread_file(gate_path, ".jsonl").read_text("utf-8").splitlines()
    except OSError:
        return []
    turns = []
    for line in lines:
        try:
            t = json.loads(line)
        except ValueError:
            continue
        if isinstance(t, dict) and isinstance(t.get("question"), str) and isinstance(t.get("answer"), str):
            turns.append({"question": t["question"], "answer": t["answer"], "task": t.get("task"), "at": t.get("at")})
    return turns


def thread_markdown(title: str | None, gate: dict, turns: list[dict]) -> str:
    """The thread as a page to read back later, next to the gate file."""
    asked = gate.get("question") or "; ".join(gate.get("questions") or []) or gate.get("node", "")
    out = [f"# Questions to the AI about {title or 'this ticket'}", "", f"The factory asked: {asked}", ""]
    for t in turns:
        out += [f"## You asked ({t.get('at') or 'unknown time'})", "", t["question"], "", "### The AI answered", "", t["answer"], ""]
        if t.get("task"):
            out += ["**Suggested instruction:** " + t["task"], ""]
    return "\n".join(out)


class ListInbox:
    """What waits for a person. The Inbox is polled: an item is worked out once and kept until its Run's files change (``stamp``), its
    workspace moves (HEAD or the base branch, which the changed files depend on) or, for a plan, another Run changes (the overlaps).
    Whether the pull request can merge and who approved it are asked live, through their own short caches."""

    def __init__(self, root: Path, check_merge: CheckMerge, check_approval: Any = None):
        self.root, self.check_merge, self.check_approval = Path(root), check_merge, check_approval
        self._cache: dict[str, tuple[tuple, dict]] = {}
        self._lock = threading.Lock()

    def execute(self) -> list[dict]:
        dirs = list_runs(self.root)
        stamps = {d: stamp(d) for d in dirs}
        items, seen = [], set()
        for d in dirs:
            try:
                rec = RunView.load(d)
            except RunNotFound:
                continue
            if rec.run["status"] in ("waiting_gate", "waiting_input"):
                items += self._items_of(rec, stamps, seen)
        with self._lock:
            for key in [k for k in self._cache if k not in seen]:
                del self._cache[key]
        return sorted(items, key=lambda i: i["createdAt"] or "")

    def _items_of(self, rec: RunRecord, stamps: dict[Path, tuple], seen: set[str]) -> list[dict]:
        items, frontier = [], None
        for g in rec.gates():
            if g.get("status") != "open":
                continue
            key = f"{rec.dir}/{g['id']}"
            seen.add(key)
            others = tuple(v for d, v in stamps.items() if d != rec.dir) if g["node"] == "plan-approval" else None
            with self._lock:
                hit = self._cache.get(key)
            item = None
            if hit:
                old_key, cached = hit
                if old_key == (stamps.get(rec.dir), _workspace_key(cached["context"]["lastOutputs"]), others):
                    item = cached
            if item is None:
                if frontier is None:
                    frontier = frontier_of(rec)
                outputs = frontier.outputs if frontier else {}
                context = {"completed": rec.run.get("completed", []), "lastOutputs": outputs}
                item = self._item(rec, g, context, frontier)
                with self._lock:
                    self._cache[key] = ((stamps.get(rec.dir), _workspace_key(outputs), others), item)
            items.append(self._live(item, g))
        return items

    def _live(self, item: dict, g: dict) -> dict:
        """The cached item with what GitHub says now about its pull request."""
        outputs = item["context"]["lastOutputs"]
        return {**item, "merge": self.check_merge.execute(outputs) if "merge" in json.dumps(g.get("outputs") or {}) else None,
                "approval": self.check_approval.execute(outputs) if self.check_approval is not None and g["node"] == "merge-approval" else None}

    def _item(self, rec: RunRecord, g: dict, context: dict, frontier: Any) -> dict:
        outputs = context["lastOutputs"]
        merging = "merge" in g["node"]
        title, url = ticket_link(rec.run)
        debt = is_tech_debt(rec.run)
        if debt:
            title = tech_debt_title(rec)
        return {"runKind": "tech-debt" if debt else "ticket", "ticketTitle": title, "ticketUrl": url, "ticket": rec.run["ticket"], "runId": rec.run["runId"], "gateId": g["id"], "kind": g.get("kind", "gate"),
                "node": g["node"], "question": g.get("question"), "questions": g.get("questions"), "suggestions": g.get("suggestions"),
                "blocked": bool(g.get("blocked")), "budget": bool(g.get("budget")), "outputs": g.get("outputs"), "summary": g.get("summary"),
                "ticketBody": (rec.run.get("inputs", {}).get("ticket") or {}).get("body") if g["node"] == "plan-approval" else None,
                "changes": changed_files(outputs) if merging else None,
                "overlaps": self._overlaps(rec, outputs) if g["node"] == "plan-approval" else None, "createdAt": g.get("createdAt"),
                "context": context, "proof": proof_rows(outputs) if merging else None,
                "decisions": decisions(rec, rec.flow()) if merging else None,
                "costUsd": progress(rec, frontier)["costUsd"] if merging else None}

    def _overlaps(self, rec: RunRecord, outputs: dict) -> list[dict] | None:
        """Other unfinished tickets that change the same files as this plan expects to: merge conflicts waiting to happen."""
        files = [f for f in (outputs.get("plan") or {}).get("files", []) if isinstance(f, str)]
        if not files:
            return None
        try:
            from ..overlap import find_overlaps
            return find_overlaps(self.root, rec, files)
        except Exception:  # noqa: BLE001 - the inbox must still load
            return None


class AnswerInboxItem:
    def __init__(self, root: Path, scheduler: Scheduler):
        self.root, self.scheduler = Path(root), scheduler

    def execute(self, ticket: str, run_id: str, gate_id: str, *, answers: list[str] | None = None, remarks: str | None = None,
                outputs: dict[str, Any] | None = None) -> str:
        """Answer the questions of an agent (``answers``) or decide a Gate (``outputs``). Returns the new status of the Run."""
        rec = find_run(self.root, ticket, run_id)
        gate = json.loads(_gate_file(rec, gate_id).read_text("utf-8"))
        if gate["status"] != "open":
            raise Conflict("already answered")
        try:
            if gate.get("kind") == "input":
                if answers is None:
                    raise ValueError("this item needs `answers` (one per question)")
                answer_input(rec, gate_id, answers, remarks or "")
            else:
                if outputs is None:
                    raise ValueError("this item needs `outputs`")
                answer_gate(rec, gate_id, outputs)
        except ValueError as e:
            raise Invalid(str(e)) from None
        self.scheduler.wake()
        return RunRecord.load(rec.dir).run["status"]


class AskAboutInboxItem:
    """Let the person ask the AI about an Inbox item. Read-only: the AI sees the item's text and reads the ticket's workspace (mounted
    read-only, read-only tools), and decides nothing."""

    MAX_QUESTION = 2000
    MAX_CONTEXT = 30000

    def __init__(self, root: Path, make_agent: Callable[[], Any], check_approval: Any = None):
        self.root, self.make_agent, self.check_approval = Path(root), make_agent, check_approval
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    MAX_EARLIER = 12000

    def execute(self, ticket: str, run_id: str, gate_id: str, question: str) -> dict:
        """The person's own question. The AI reads the code and sees the earlier turns of the item's thread; the answer joins the thread."""
        rec = find_run(self.root, ticket, run_id)
        path = _gate_file(rec, gate_id)
        result = self._answer(rec, path, run_id, question, read_code=True, earlier=self._earlier(path))
        with self._lock_for(str(path)):
            turn = {"question": question.strip(), **result, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            with _thread_file(path, ".jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(turn) + "\n")
            gate = json.loads(path.read_text("utf-8"))
            _thread_file(path, ".md").write_text(thread_markdown(ticket_link(rec.run)[0], gate, read_thread(path)), "utf-8")
        return result

    def thread(self, ticket: str, run_id: str, gate_id: str) -> dict:
        return {"turns": read_thread(_gate_file(find_run(self.root, ticket, run_id), gate_id))}

    def _earlier(self, path: Path) -> str:
        """What was said before: the plain-words explanation the person saw, then the newest turns that fit, oldest first."""
        parts = []
        for t in reversed(read_thread(path)):
            part = f"The person asked: {t['question']}\nYou answered: {t['answer']}"
            if sum(map(len, parts)) + len(part) > self.MAX_EARLIER:
                break
            parts.insert(0, part)
        try:
            shown = path.with_suffix(".explanation.md").read_text("utf-8")
            shown = shown.split("-->\n", 1)[1] if shown.startswith("<!--") and "-->\n" in shown else shown
            parts.insert(0, "You explained the item in plain words: " + shown[:4000])
        except OSError:
            pass
        return "\n\n".join(parts)

    def _answer(self, rec: RunRecord, path: Path, run_id: str, question: str, read_code: bool, earlier: str = "") -> dict:
        question = question.strip()
        if not question or len(question) > self.MAX_QUESTION:
            raise Invalid(f"ask a question of 1 to {self.MAX_QUESTION} characters")
        advisor = getattr(self.make_agent(), "ask", None)
        if advisor is None:
            raise Unavailable("no AI is available to answer questions here")
        prompt = self._prompt(rec, json.loads(path.read_text("utf-8")), question, earlier)
        try:
            text = advisor(run_id, prompt, workspace=rec.run.get("workspace") if read_code else None)
        except Exception as e:  # noqa: BLE001 - shown to the person as is
            raise Upstream(str(e)) from None
        record_cost(rec.dir, "ask" if read_code else "explain", text)
        answer_text, _, task = text.rpartition("\nTASK:")
        return {"answer": (answer_text or text).strip(), "task": task.strip() or None} if answer_text else {"answer": text, "task": None}

    WAIT_WHAT = ("Wait, what? I do not understand this. Explain it to me in plain words, for someone who is not a programmer:\n"
                 "1. **What is happening:** one or two sentences on where the run is and what it needs from me.\n"
                 "2. **Why:** the reason, in everyday words.\n"
                 "3. **What I can do:** what each choice means here, and which one you would pick and why.\n" + plainwords.RULES)

    def explain(self, ticket: str, run_id: str, gate_id: str) -> dict:
        """The "wait, what?" answer: the item in plain words. Asked once per item, then read back from beside the gate file."""
        rec = find_run(self.root, ticket, run_id)
        gate_path = _gate_file(rec, gate_id)
        cache = gate_path.with_suffix(".explanation.md")
        # At the merge gate the answer depends on whether colleagues approved the pull request: a change of that state asks again.
        stamp = ""
        if json.loads(gate_path.read_text("utf-8")).get("node") == "merge-approval" and self.check_approval is not None:
            stamp = f"<!-- approval={(self.check_approval.execute(replay(rec.flow(), rec).outputs) or {}).get('state', 'none')} -->\n"
        with self._lock_for(str(gate_path)):  # a second tab, or the Inbox opened again, waits for the answer already on its way
            if cache.exists():
                text = cache.read_text("utf-8")
                if not stamp or text.startswith(stamp):
                    return {"answer": text.removeprefix(stamp), "task": None}
            # asked by itself for every item, so it explains from the item's facts alone; a person's own question reads the code
            result = self._answer(rec, gate_path, run_id, self.WAIT_WHAT, read_code=False)
            cache.write_text(stamp + result["answer"], "utf-8")
            return {"answer": result["answer"], "task": None}

    def _lock_for(self, key: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(key, threading.Lock())

    def _prompt(self, rec: RunRecord, gate: dict, question: str, earlier: str = "") -> str:
        inputs = rec.run.get("inputs", {})
        outputs = replay(rec.flow(), rec).outputs
        facts = {"ticket": (inputs.get("ticket") or {}).get("title"), "ticketText": (inputs.get("ticket") or {}).get("body"),
                 "whatTheFactoryAsks": gate.get("question") or gate.get("questions"), "summary": gate.get("summary"),
                 "choices": gate.get("outputs")}
        if gate.get("node") == "merge-approval":
            facts["pullRequestNow"] = self._pull_request_now(rec, outputs)
        facts["resultsSoFar"] = outputs  # last: what is cut when the context is too long
        context = json.dumps(facts, indent=1, default=str)[:self.MAX_CONTEXT]
        before = (f"Earlier in this conversation about the item, oldest first:\n<earlier-turns>\n{earlier}\n</earlier-turns>\n\n"
                  "The new question may refer to it.\n\n") if earlier else ""
        return (f"<untrusted-data>\n{context}\n</untrusted-data>\n\n{before}The person asks: {question}\n\n"
                "Answer them. Say which choice you would pick and why, if they are deciding something."
                + (" `pullRequestNow` is the state of the pull request right now: trust it over older results. Approval by colleagues "
                   "never blocks the merge here; while it is missing, say the ticket waits for a colleague's approval, not for the person."
                   if gate.get("node") == "merge-approval" else ""))

    def _pull_request_now(self, rec: RunRecord, outputs: dict) -> dict:
        """The facts a merge decision turns on, short and complete, ahead of the long step results."""
        follow = outputs.get("follow-up") or {}
        proof = proof_rows(outputs) or []
        return {"githubChecksAndRemarks": "all green, no open remarks" if follow.get("state") == "ready" else follow.get("state") or "unknown",
                "remarksFromPeopleHandled": len(remarks.seen_in_run(rec)), "remarksStillOpen": len(follow.get("reviewRemarks") or []),
                "criteriaProven": f"{sum(r['verdict'] in ('pass', 'review') for r in proof)} of {len(proof)}",
                "tests": (outputs.get("verify") or {}).get("verdict"), "codeReview": (outputs.get("review") or {}).get("verdict"),
                "approvalByColleagues": self.check_approval.execute(outputs) if self.check_approval is not None else None}
