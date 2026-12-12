"""Types shared by agent adapters (fake, container) and the engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentResult:
    outputs: dict[str, Any]
    cost_usd: float = 0.0
    session_id: str | None = None
    summary: str = ""


class AgentError(Exception):
    """The agent could not complete the Node; counts as a failed attempt."""


class NeedsInput(Exception):
    """The agent needs answers from a human; the Run waits (``waiting_input``)."""

    def __init__(self, questions: list[str], session_id: str | None = None, summary: str = "",
                 suggestions: list[dict] | None = None):
        super().__init__("needs input: " + "; ".join(questions))
        self.questions = questions
        # one {"answer", "why"} per question (empty answer = no suggestion); the human accepts or edits them
        self.suggestions = [{"answer": "", "why": "", "options": [], **((suggestions[i] if suggestions and i < len(suggestions) else None) or {})}
                            for i in range(len(questions))]
        self.session_id = session_id
        self.summary = summary


class Blocked(Exception):
    """The task cannot be done as specified (for example a ticket it depends on is not merged). A person decides: retry later or abort."""

    def __init__(self, reason: str):
        super().__init__("blocked: " + reason)
        self.reason = reason


class Waiting(Exception):
    """A step cannot go on yet and nothing is wrong (for example another ticket must merge first). The Run pauses and tries again at ``resume_at``."""

    def __init__(self, reason: str, resume_at: str):
        super().__init__(reason)
        self.reason, self.resume_at = reason, resume_at


class UsageLimited(Exception):
    """A usage window is exhausted; the Run pauses (``paused_limit``) and does not burn a retry."""

    def __init__(self, resume_at: str | None, session_id: str | None = None):
        super().__init__(f"usage limit reached (resumes {resume_at})")
        self.resume_at = resume_at
        self.session_id = session_id
