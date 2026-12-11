"""Deterministic stand-ins used by tests and by flows run without a real model."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class AgentResult:
    outputs: dict[str, Any]
    cost_usd: float = 0.0
    session_id: str | None = None


class Fail:
    """A scripted agent failure (raised as an exception by FakeAgent)."""

    def __init__(self, message: str):
        self.message = message


class AgentError(Exception):
    pass


class FakeAgent:
    """Agent adapter returning scripted outputs per node id, in call order.

    Each script entry is a dict of outputs, a ``Fail``, or a callable taking the
    node inputs. A node with no script (or an exhausted one) returns ``{}``.
    """

    def __init__(self, script: dict[str, list] | None = None, cost: float = 0.0, by_activation: bool = False):
        """With ``by_activation`` the n-th activation of a node always gets the n-th entry
        (the last one repeats), so re-running a node after a crash is deterministic."""
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.cost = cost
        self.by_activation = by_activation
        self._calls: dict[str, int] = {}

    def calls(self, node_id: str) -> int:
        return self._calls.get(node_id, 0)

    def run(self, node: dict, impl: dict, inputs: dict, attempt) -> AgentResult:
        nid = node["id"]
        self._calls[nid] = self._calls.get(nid, 0) + 1
        queue = self.script.get(nid, [])
        if self.by_activation:
            activation = json.loads((attempt.dir / "attempt.json").read_text("utf-8"))["activation"]
            item: Any = queue[min(activation, len(queue)) - 1] if queue else {}
        else:
            item = queue.pop(0) if queue else {}
        if isinstance(item, Fail):
            raise AgentError(item.message)
        if callable(item):
            item = item(inputs)
        return AgentResult(dict(item), cost_usd=self.cost, session_id=f"fake-{nid}-{self._calls[nid]}")
