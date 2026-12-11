"""Flow validation: JSON Schema for structure, then semantic checks."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from typing import Any

from jsonschema import Draft202012Validator


@dataclass(frozen=True)
class Problem:
    code: str
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path or '<root>'}: {self.message} [{self.code}]"


@dataclass
class ValidationResult:
    errors: list[Problem] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def format(self) -> str:
        return "\n".join(str(e) for e in self.errors) or "ok"


@lru_cache(maxsize=None)
def load_schema(name: str) -> dict:
    return json.loads(resources.files("factory.schemas").joinpath(name).read_text("utf-8"))


def json_path(parts) -> str:
    out = ""
    for p in parts:
        out += f"[{p}]" if isinstance(p, int) else (f".{p}" if out else str(p))
    return out


def schema_problems(doc: Any, schema_name: str) -> list[Problem]:
    validator = Draft202012Validator(load_schema(schema_name))
    problems = []
    for err in sorted(validator.iter_errors(doc), key=lambda e: list(map(str, e.absolute_path))):
        problems.append(Problem("schema", json_path(err.absolute_path), _describe(err)))
    return problems


def _describe(err) -> str:
    # oneOf failures are noisy; report the branch that matched furthest into the document.
    if err.validator == "oneOf" and err.context:
        return max(err.context, key=lambda e: len(list(e.absolute_path))).message
    return err.message


def validate_flow(doc: Any) -> ValidationResult:
    result = ValidationResult(schema_problems(doc, "flow.schema.json"))
    if result.errors:
        return result  # semantic checks assume the structure is sound
    result.errors.extend(_semantic_problems(doc))
    return result


def _semantic_problems(flow: dict) -> list[Problem]:
    problems: list[Problem] = []
    nodes: dict[str, dict] = {}
    for i, n in enumerate(flow["nodes"]):
        if n["id"] in nodes:
            problems.append(Problem("duplicate-node", f"nodes[{i}].id", f"duplicate node id {n['id']!r}"))
        else:
            nodes[n["id"]] = n

    edges_ok: list[dict] = []
    for i, e in enumerate(flow["edges"]):
        good = True
        for end in ("from", "to"):
            if e[end] not in nodes:
                problems.append(Problem("unknown-node", f"edges[{i}].{end}", f"edge refers to unknown node {e[end]!r}"))
                good = False
        if not good:
            continue
        edges_ok.append(e)
        src, dst = nodes[e["from"]], nodes[e["to"]]
        for j, b in enumerate(e.get("bind", [])):
            out_s = src.get("outputs", {}).get(b["output"])
            in_s = dst.get("inputs", {}).get(b["input"])
            if b["output"] not in src.get("outputs", {}):
                problems.append(Problem("unknown-port", f"edges[{i}].bind[{j}].output",
                                        f"node {src['id']!r} has no output port {b['output']!r}"))
            if b["input"] not in dst.get("inputs", {}):
                problems.append(Problem("unknown-port", f"edges[{i}].bind[{j}].input",
                                        f"node {dst['id']!r} has no input port {b['input']!r}"))
            if out_s is not None and in_s is not None and _types(out_s).isdisjoint(_types(in_s)) \
                    and _types(out_s) and _types(in_s):
                problems.append(Problem("port-type-mismatch", f"edges[{i}].bind[{j}]",
                                        f"output {src['id']}.{b['output']} ({_fmt(out_s)}) cannot feed "
                                        f"input {dst['id']}.{b['input']} ({_fmt(in_s)})"))
        cond = e.get("when")
        if cond and "output" in cond and cond["output"] not in src.get("outputs", {}):
            problems.append(Problem("unknown-port", f"edges[{i}].when.output",
                                    f"node {src['id']!r} has no output port {cond['output']!r}"))

    problems.extend(_graph_problems(nodes, edges_ok))
    return problems


def _types(port_schema) -> set[str]:
    if not isinstance(port_schema, dict):
        return set()
    t = port_schema.get("type")
    if t is None:
        return set()
    types = {t} if isinstance(t, str) else set(t)
    if "integer" in types:
        types.add("number")
    if "number" in types:
        types.add("integer")  # a number port may carry an integer value and vice versa
    return types


def _fmt(port_schema) -> str:
    return "/".join(sorted(_types(port_schema))) or "any"


def _graph_problems(nodes: dict[str, dict], edges: list[dict]) -> list[Problem]:
    problems: list[Problem] = []
    adj: dict[str, list[str]] = {n: [] for n in nodes}
    for e in edges:
        adj[e["from"]].append(e["to"])

    # Every cycle must pass through a loop node: remove loop nodes, the rest must be acyclic.
    non_loop = {n for n, d in nodes.items() if d["kind"] != "loop"}
    state: dict[str, int] = {}
    reported: set[str] = set()

    def visit(n: str, stack: list[str]) -> None:
        state[n] = 1
        stack.append(n)
        for m in adj[n]:
            if m not in non_loop:
                continue
            if state.get(m) == 1:
                cyc = stack[stack.index(m):] + [m]
                key = ",".join(sorted(set(cyc)))
                if key not in reported:
                    reported.add(key)
                    problems.append(Problem("cycle-without-loop", "edges",
                                            "cycle " + " -> ".join(cyc) + " has no loop node (add one with maxAttempts)"))
            elif state.get(m) is None:
                visit(m, stack)
        stack.pop()
        state[n] = 2

    for n in non_loop:
        if state.get(n) is None:
            visit(n, [])

    # Reachability: entries are nodes with no incoming edge.
    incoming = {e["to"] for e in edges}
    entries = [n for n in nodes if n not in incoming]
    seen: set[str] = set()
    todo = list(entries)
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        todo.extend(adj[n])
    for n in nodes:
        if n not in seen:
            problems.append(Problem("unreachable", f"nodes.{n}", f"node {n!r} is not reachable from any entry node"))
    return problems
