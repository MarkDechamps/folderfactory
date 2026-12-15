"""Parse ``claude -p --output-format stream-json`` into a typed turn result."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable


@dataclass
class TurnResult:
    status: str  # done | needs_input | blocked | error
    outputs: dict[str, Any] = field(default_factory=dict)
    questions: list[str] = field(default_factory=list)
    suggestions: list[dict] = field(default_factory=list)
    summary: str = ""
    session_id: str | None = None
    cost_usd: float = 0.0
    error: str | None = None
    windows: dict[str, dict] = field(default_factory=dict)  # five_hour / seven_day utilization
    limited: bool = False
    resets_at: int | None = None

    @property
    def resets_at_iso(self) -> str | None:
        if self.resets_at is None:
            return None
        return datetime.fromtimestamp(self.resets_at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_stream(lines: Iterable[str | bytes], on_session: Callable[[str], None] | None = None) -> TurnResult:
    session: str | None = None
    rate: dict | None = None
    final: dict | None = None
    for raw in lines:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        raw = raw.strip()
        if not raw:
            continue
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        sid = ev.get("session_id")
        if sid and session is None and ev.get("type") == "system" and ev.get("subtype") == "init":
            session = sid
            if on_session:
                on_session(sid)
        elif sid and session is None:
            session = sid
        if ev.get("type") == "rate_limit_event":
            rate = ev.get("rate_limit_info") or rate
        elif ev.get("type") == "result":
            final = ev
            break  # one prompt, one result: anything after it is the agent waking itself up, not part of this turn

    res = TurnResult(status="error", session_id=session)
    if rate:
        res.windows = {k: v for k, v in (rate.get("unifiedWindows") or {}).items()}
        rejected = rate.get("status") not in (None, "allowed", "allowed_warning") or any(
            w.get("status") not in (None, "allowed", "allowed_warning") for w in res.windows.values())
        if rejected:
            res.limited = True
            res.resets_at = rate.get("resetsAt")
    if final is None:
        res.error = "stream ended with no result event (process killed or crashed)"
        return res
    res.session_id = final.get("session_id") or session
    res.cost_usd = float(final.get("total_cost_usd") or 0.0)
    if final.get("is_error"):
        res.error = f"{final.get('terminal_reason') or final.get('subtype')}: {final.get('result') or ''}".strip(": ")
        return res
    out = final.get("structured_output")
    if not isinstance(out, dict) or out.get("status") not in ("done", "needs_input", "blocked"):
        res.error = "no structured turn result in the final message"
        return res
    res.status = out["status"]
    res.outputs = out.get("outputs") or {}
    res.questions = list(out.get("questions") or [])
    res.suggestions = [{"answer": str(s.get("answer") or ""), "why": str(s.get("why") or ""),
                        "options": [str(o) for o in (s.get("options") or [])][:4]} if isinstance(s, dict) else {"answer": "", "why": "", "options": []}
                       for s in (out.get("suggestions") or [])]
    res.summary = out.get("turnSummary") or out.get("summary") or ""
    return res
