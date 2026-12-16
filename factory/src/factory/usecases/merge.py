"""Merging: can this pull request merge right now, and which waiting merge gates can the factory answer by itself."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .. import remarks
from ..github import checks_reason
from ..engine import answer_gate, replay
from ..runrecord import RunRecord, list_runs
from ..workspace import diff_summary, refresh_base_note


def github_of(builtins: Any) -> Any:
    """The GitHub adapter of the built-in nodes, or None when the factory runs without one."""
    return getattr(builtins, "github", None)


def pull_request_of(outputs: dict) -> dict | None:
    """The pull request a Run opened: the output that names both its number and the commit that was reviewed."""
    return next((o for o in outputs.values() if isinstance(o, dict) and "prNumber" in o and "headSha" in o), None)


class CheckMerge:
    """Can the pull request of a merge gate be merged right now? Asks GitHub at most once every ``ttl`` seconds per pull request and commit."""

    def __init__(self, builtins: Callable[[], Any], ttl: float = 15.0, clock: Callable[[], float] = time.monotonic):
        self.builtins, self.ttl, self.clock = builtins, ttl, clock
        self._cache: dict[tuple, tuple[float, dict]] = {}

    def execute(self, outputs: dict) -> dict | None:
        """None when the Run has no pull request or the factory has no GitHub access."""
        pr = pull_request_of(outputs)
        github = github_of(self.builtins())
        if not pr or github is None:
            return None
        key = (pr["prNumber"], pr["headSha"])
        hit = self._cache.get(key)
        if hit and self.clock() - hit[0] < self.ttl:
            return hit[1]
        try:
            verdict = self._verdict(github.get_pr(pr["prNumber"]), pr["headSha"])
        except Exception as e:  # noqa: BLE001 - GitHub down must not break the inbox
            return {"ok": False, "reason": f"Cannot ask GitHub: {e}"}
        self._cache[key] = (self.clock(), verdict)
        return verdict

    @staticmethod
    def _verdict(d: dict, reviewed_sha: str) -> dict:
        def no(reason: str) -> dict:
            return {"ok": False, "reason": reason}

        if d.get("merged"):
            return no("This pull request is already merged.")
        if d.get("state") != "open":
            return no("This pull request is closed.")
        if d.get("draft"):
            return no("This pull request is a draft.")
        if d["head"]["sha"] != reviewed_sha:
            return no("The branch changed after the Run opened the pull request.")
        if d.get("mergeable") is None:
            return no("GitHub is still checking whether it can merge. Reload in a moment.")
        if d.get("mergeable") is False or d.get("mergeable_state") == "dirty":
            return no("There are merge conflicts with the base branch.")
        if d.get("mergeable_state") in ("blocked", "behind"):
            return no(f"GitHub blocks the merge ({d.get('mergeable_state')}): required checks or reviews are missing.")
        return {"ok": True, "reason": None}


class CheckApproval:
    """Did colleagues approve the pull request of a Run? Not a condition for merging here (GitHub's own rules decide that), but the person
    deciding should see it. Asks GitHub at most once every ``ttl`` seconds per pull request."""

    def __init__(self, builtins: Callable[[], Any], ttl: float = 60.0, clock: Callable[[], float] = time.monotonic):
        self.builtins, self.ttl, self.clock = builtins, ttl, clock
        self._cache: dict[int, tuple[float, dict]] = {}

    def execute(self, outputs: dict) -> dict | None:
        """None when the Run has no pull request or the factory has no GitHub access."""
        pr = pull_request_of(outputs)
        github = github_of(self.builtins())
        if not pr or github is None:
            return None
        hit = self._cache.get(pr["prNumber"])
        if hit and self.clock() - hit[0] < self.ttl:
            return hit[1]
        try:
            found = github.pr_approval(pr["prNumber"])
        except Exception as e:  # noqa: BLE001 - GitHub down must not break the board or the inbox
            return {"state": "unknown", "approvedBy": [], "approvedAt": None, "changesBy": [], "reason": f"Cannot ask GitHub: {e}"}
        self._cache[pr["prNumber"]] = (self.clock(), found)
        return found


def _conflict_reason(base: str) -> str:
    return (f"The branch now has merge conflicts with `{base}` (another change was merged first). Run `git merge origin/{base}`, resolve every "
            "conflict so that the new behaviour on the base branch and this ticket's change both stay correct (never delete the other side's "
            "work), run the tests, and commit the merge.")


class SweepMergeGates:
    """Look at every Run waiting at its merge gate. A pull request that now conflicts with the base branch (another ticket merged first) goes back
    to the fix loop. With auto-merge on, one that is demonstrably safe is merged: tests, guard and review passed, CI green, GitHub says it merges
    cleanly onto the commit that was reviewed, and no CI, credential or build file was touched. Returns how many gates were answered."""

    def __init__(self, root: Path, builtins: Any, auto_merge: Callable[[], bool]):
        self.root, self.builtins, self.auto_merge = Path(root), builtins, auto_merge

    _answering: set[str] = set()  # the Runs whose remarks are being answered now (shared: a new sweep must not start a second answer)
    _lock = threading.Lock()

    def _answer(self, github: Any, rec: RunRecord, number: int, talk: list[dict], new: list[dict], repo: str | None) -> None:
        """Answer remarks that ask for no code change, in a thread of its own: the AI may take minutes, and the sweep must not wait for it."""
        ask = getattr(self.builtins, "ask", None)
        key = str(rec.dir)
        with self._lock:
            if key in self._answering:
                return
            self._answering.add(key)

        def work() -> None:
            try:
                remarks.answer_without_change(github, ask, rec, number, talk, new, repo)
            finally:
                with self._lock:
                    self._answering.discard(key)

        threading.Thread(target=work, name=f"answer-remarks-{rec.run['runId']}", daemon=True).start()

    def execute(self) -> int:
        github = github_of(self.builtins)
        if github is None:
            return 0
        done = 0
        for d in list_runs(self.root):
            try:
                done += self._sweep_one(github, RunRecord.load(d))
            except Exception as e:  # noqa: BLE001 - one odd Run must not stop the others
                print("merge-gate sweep skipped:", d.name, e, flush=True)
        return done

    def _sweep_one(self, github: Any, rec: RunRecord) -> int:
        if rec.run["status"] != "waiting_gate":
            return 0
        gate = self._open_merge_gate(rec)
        choices = ((gate or {}).get("outputs") or {}).get("decision", {}).get("enum", [])
        if "merge" not in choices:
            return 0
        st = replay(rec.flow(), rec)
        out = st.outputs
        pr = pull_request_of(out)
        if not pr:
            return 0
        d_pr = github.get_pr(pr["prNumber"])
        if d_pr.get("state") != "open" or d_pr.get("draft") or d_pr.get("merged") or d_pr["head"]["sha"] != pr["headSha"]:
            return 0
        seen = remarks.with_replied(rec, st.blackboard.get("seenRemarks"))
        talk = github.pr_remarks(pr["prNumber"])
        new = remarks.unseen(talk, seen)
        ws = (out.get("setup") or {}).get("workspace") or {}
        if remarks.asks_for_changes(new) and "changes" in choices:  # a review asks for changes while it waits here: make them, do not merge
            answer_gate(rec, gate["id"], {"decision": "changes", "reason": remarks.reason(talk, new), "reviewRemarks": new,
                                          "seenRemarks": remarks.seen_after(seen, new)})
            return 1
        if new and getattr(self.builtins, "ask", None) is not None:  # people wrote, but nobody asked for changes: answer in the background,
            # and do not merge before the answer is posted
            self._answer(github, rec, pr["prNumber"], talk, new, ws.get("repo"))
            return 0
        if d_pr.get("mergeable") is False or d_pr.get("mergeable_state") == "dirty":
            return self._send_back(rec, gate, choices, ws)
        checks = github.checks(pr["prNumber"])
        if checks["state"] == "failure" and "changes" in choices:  # a check went red after the follow-up said ready (re-run, late workflow)
            answer_gate(rec, gate["id"], {"decision": "changes", "reason": checks_reason(checks)})
            return 1
        if not self._safe_to_merge(d_pr, out, ws):
            return 0
        answer_gate(rec, gate["id"], {"decision": "merge"})
        return 1

    @staticmethod
    def _open_merge_gate(rec: RunRecord) -> dict | None:
        gates = (json.loads(p.read_text("utf-8")) for p in sorted((rec.dir / "gates").glob("*.json")))
        return next((g for g in gates if g.get("status") == "open" and g.get("node") == "merge-approval"), None)

    def _send_back(self, rec: RunRecord, gate: dict, choices: list, ws: dict) -> int:
        if "changes" not in choices or not ws.get("repo"):  # runs started before the fix loop existed cannot be sent back
            return 0
        base = ws.get("base", "main")
        reason = _conflict_reason(base) + refresh_base_note(Path(ws["repo"]), base, token=getattr(self.builtins, "token", None))
        answer_gate(rec, gate["id"], {"decision": "changes", "reason": reason})
        return 1

    def _safe_to_merge(self, d_pr: dict, out: dict, ws: dict) -> bool:
        if not self.auto_merge() or d_pr.get("mergeable") is not True or d_pr.get("mergeable_state") != "clean":
            return False
        if any((out.get(n) or {}).get("verdict") != "pass" for n in ("verify", "guard", "review")) or (out.get("follow-up") or {}).get("state") != "ready":
            return False
        changes = diff_summary(Path(ws["repo"]), f"origin/{ws.get('base', 'main')}", (out.get("red-check") or {}).get("redSha"))
        return not changes.get("flagged")  # a person looks at changes to CI, credentials or build files
