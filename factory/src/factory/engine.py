"""Engine core (map tickets 01, 07): a stateless scheduler over a Run record.

The frontier is *replayed* from the succeeded attempts on disk, so resuming after
a crash, a Gate answer or a usage pause is always "recompute and continue".

Semantics, in short:
- A node is activated when any incoming edge fires (entry nodes start active).
- A node's implementations are tried in order, one attempt each; a failure or a
  contract mismatch (declared output ports missing or invalid) moves on to the
  next implementation; when none is left the Run fails.
- A ``loop`` node answers ``route: retry`` until it has been entered
  ``maxAttempts`` times, then ``route: exhausted``.
- A ``gate`` node persists ``gates/<node>-<n>.json`` and the process exits.
- Edges fire on a declarative condition over the node's outputs, or on
  ``route``; an unconditional edge always fires. A node whose outgoing edges
  all fail to match fails the Run.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from jsonschema import Draft202012Validator

from .agent import Blocked, NeedsInput, UsageLimited, Waiting
from .flow import validate_flow
from .runrecord import FINISHED, Attempt, RunRecord, list_runs, now

TRANSIENT_FREE = 2
OPS = {
    "eq": lambda a, b: a == b,
    "ne": lambda a, b: a != b,
    "lt": lambda a, b: a < b,
    "lte": lambda a, b: a <= b,
    "gt": lambda a, b: a > b,
    "gte": lambda a, b: a >= b,
    "in": lambda a, b: a in b,
}


class LeaseHeld(Exception):
    pass


# -- lease ---------------------------------------------------------------------


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def lease_is_stale(path: Path, ttl: float = 60.0, clock: Callable[[], float] = time.time) -> bool:
    try:
        data = json.loads(Path(path).read_text("utf-8"))
        return clock() - float(data["heartbeat"]) >= ttl or not _pid_alive(int(data["pid"]))
    except FileNotFoundError:
        return True
    except (ValueError, KeyError, TypeError):
        return True  # unreadable lock: nobody can be relying on it


class Lease:
    """``run.lock`` with pid + heartbeat; stale after ``ttl`` seconds or when the pid is dead."""

    def __init__(self, path: Path, ttl: float = 60.0, clock: Callable[[], float] = time.time):
        self.path, self.ttl, self.clock = Path(path), ttl, clock
        self.token = f"{os.getpid()}-{id(self)}"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _write(self) -> None:
        tmp = self.path.with_name(self.path.name + f".{self.token}.tmp")
        tmp.write_text(json.dumps({"pid": os.getpid(), "token": self.token, "heartbeat": self.clock()}))
        os.replace(tmp, self.path)

    def _owned(self) -> bool:
        try:
            return json.loads(self.path.read_text("utf-8")).get("token") == self.token
        except (FileNotFoundError, ValueError):
            return False

    def acquire(self) -> None:
        if self.path.exists() and not lease_is_stale(self.path, self.ttl, self.clock):
            raise LeaseHeld(str(self.path))
        self._write()

    def renew(self) -> None:
        if self._owned():
            self._write()

    def start_heartbeat(self) -> None:
        def beat():
            while not self._stop.wait(self.ttl / 4):
                self.renew()

        self._thread = threading.Thread(target=beat, daemon=True)
        self._thread.start()

    def release(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
        if self._owned():
            self.path.unlink(missing_ok=True)


def recover(root: Path, ttl: float = 60.0) -> list[str]:
    """Re-queue Runs that were running when their engine died (stale or missing lease)."""
    recovered = []
    for d in list_runs(root):
        rec = RunRecord.load(d)
        if rec.run["status"] in {"running", "retrying"} and lease_is_stale(d / "run.lock", ttl):
            rec.mark_all_interrupted()
            rec.reconcile()
            rec.set_status("queued", recovered=True)
            (d / "run.lock").unlink(missing_ok=True)
            recovered.append(f"{rec.run['ticket']}/{rec.run['runId']}")
    return recovered


# -- replay --------------------------------------------------------------------


@dataclass
class State:
    pending: list[str] = field(default_factory=list)
    succeeded: dict[str, int] = field(default_factory=dict)
    failed_in_activation: dict[str, int] = field(default_factory=dict)
    outputs: dict[str, dict] = field(default_factory=dict)  # latest outputs per node
    blackboard: dict[str, Any] = field(default_factory=dict)  # latest value per port name
    error: str | None = None
    aborted: str | None = None  # a person chose "abort" at a gate
    loop_base: dict[str, int] = field(default_factory=dict)  # how often each loop had run when a person last decided: rounds count from there
    came_from: dict[str, str] = field(default_factory=dict)  # which node's result last asked for each node
    dispute: str | None = None  # the latest worker says a rule is wrong for this ticket (its ``dispute`` output)
    disputed: str | None = None  # the check that rule belongs to
    last_failed: str | None = None  # the latest check that failed


def edge_fires(edge: dict, outputs: dict) -> bool:
    cond = edge.get("when")
    if cond is None:
        return True
    if "route" in cond:
        return outputs.get("route") == cond["route"]
    key, op = cond["output"], cond["op"]
    if op == "exists":
        return key in outputs
    if key not in outputs:
        return False
    try:
        return OPS[op](outputs[key], cond.get("value"))
    except TypeError:
        return False


def replay(flow: dict, rec: RunRecord) -> State:
    order = [n["id"] for n in flow["nodes"]]
    nodes = {n["id"]: n for n in flow["nodes"]}
    incoming = {e["to"] for e in flow["edges"]}
    out_edges: dict[str, list[dict]] = {n: [] for n in order}
    for e in flow["edges"]:
        out_edges[e["from"]].append(e)

    done = []
    for nid in order:
        done += [a for a in rec.attempts(nid) if a["status"] == "succeeded"]
    done.sort(key=lambda a: (a["finishedAt"], order.index(a["node"]), a["number"]))

    st = State()
    # Who currently asks for which step ("" is the flow's entry points). A node's newest result replaces what its older result asked for:
    # if a follow-up first says "needs-fix" and later "ready", the repair step it asked for first is no longer wanted.
    asked: dict[str, set[str]] = {"": {n for n in order if n not in incoming}}
    for a in done:
        n = a["node"]
        outputs = rec.read_outputs(n, a["number"]) or {}
        st.succeeded[n] = st.succeeded.get(n, 0) + 1
        st.outputs[n] = outputs
        st.blackboard.update(outputs)
        node = nodes[n]
        if node.get("kind") == "gate" and outputs.get("decision") not in (None, "abort"):
            st.loop_base = {x["id"]: st.succeeded.get(x["id"], 0) for x in flow["nodes"] if x["kind"] == "loop"}  # a person decided: fresh rounds
        if "dispute" in node.get("outputs", {}):
            st.dispute = outputs.get("dispute") or None
            st.disputed = st.last_failed  # the check whose rule the worker disputes: the one that sent the work back
        elif node.get("kind") == "gate" or outputs.get("route") == "exhausted" or (outputs.get("verdict") == "pass" and n == st.disputed):
            st.dispute = None  # handed over, answered by a person, or the check it was about passes after all (another check passing says nothing)
        if outputs.get("verdict") == "fail":
            st.last_failed = n
        for wanted in asked.values():
            wanted.discard(n)  # n has run: every request for it is answered
        asked[n] = set()
        edges = out_edges[n]
        if not edges:
            continue
        fired = [e["to"] for e in edges if edge_fires(e, outputs)]
        if not fired and outputs.get("decision") == "abort":
            st.aborted = f"Aborted by you at {n!r}."
            continue
        if not fired:
            st.error = f"node {n!r} finished but no edge matches its outputs"
            continue
        asked[n] = set(fired)
        st.came_from.update((t, n) for t in fired)
    pending = set().union(*asked.values())
    st.pending = [n for n in order if n in pending]
    for n in st.pending:
        act = st.succeeded.get(n, 0) + 1
        resumed_at = rec.run.get("resumedAt") or ""  # a person chose "continue from the failed step": earlier failures are forgiven
        failed = [a for a in rec.attempts(n) if a["status"] == "failed" and a.get("activation") == act and (a.get("finishedAt") or "") > resumed_at]
        # A crash or kill of the agent process (not a verdict of the agent) is not the implementation's fault:
        # the first TRANSIENT_FREE of them per activation do not count towards "all implementations failed".
        free = min(sum(1 for a in failed if a.get("transient")), TRANSIENT_FREE)
        st.failed_in_activation[n] = len(failed) - free
    return st


def _describe(edge: dict, st: State, skipped: set[str]) -> str:
    cond, src = edge.get("when"), edge["from"]
    if cond is None:
        text = f"after {src}"
    elif "route" in cond:
        text = f"when {src} routes {cond['route']}"
    else:
        sym = {"eq": "=", "ne": "!=", "lt": "<", "lte": "<=", "gt": ">", "gte": ">=", "in": "in", "exists": "exists"}[cond["op"]]
        text = f"when {src} {cond['output']} {sym} {cond.get('value')}".replace(" exists None", " exists")
        if src in st.succeeded:
            got = st.outputs[src].get(cond["output"], "missing")
            text += f" (it was {got})"
    if src in skipped:
        text += " (which was skipped)"
    return text


def skipped_nodes(flow: dict, st: State) -> dict[str, str]:
    """Nodes this Run did not run and will not run, with why: their edges did not fire, or only skipped nodes lead to them.

    Everything else without an attempt is just ahead. Walk every edge forward from the frontier: a retry can still send the
    Run through any of them."""
    order = [n["id"] for n in flow["nodes"]]
    out_edges: dict[str, list[dict]] = {n: [] for n in order}
    for e in flow["edges"]:
        out_edges[e["from"]].append(e)
    reach, todo = set(), list(st.pending)
    while todo:
        n = todo.pop()
        if n in reach:
            continue
        reach.add(n)
        todo += [e["to"] for e in out_edges[n]]  # a node reached again re-runs, so its old outputs rule nothing out
    skipped = {n for n in order if n not in reach and n not in st.succeeded}
    return {n: "it only runs " + "; or ".join(_describe(e, st, skipped) for e in flow["edges"] if e["to"] == n) for n in order if n in skipped}


# -- script execution ----------------------------------------------------------


class ImplError(Exception):
    pass


def run_script(impl: dict, inputs: dict, cwd: Path, log: Path | None = None) -> dict:
    timeout = impl.get("timeoutSeconds", 600)
    try:
        proc = subprocess.run(
            impl["command"], input=json.dumps({"inputs": inputs}), capture_output=True, text=True,
            cwd=cwd, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise ImplError(f"script timed out after {timeout}s") from None
    except OSError as e:
        raise ImplError(f"cannot start script: {e}") from None
    if log is not None:
        log.write_text(proc.stderr[-20000:])
    if proc.returncode != 0:
        raise ImplError(f"script exit code {proc.returncode}: {proc.stderr.strip()[-300:]}")
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        raise ImplError("script stdout is not a JSON object (contract mismatch)") from None
    if not isinstance(out, dict):
        raise ImplError("script stdout is not a JSON object (contract mismatch)")
    return out


def check_outputs(node: dict, outputs: dict) -> str | None:
    for port, schema in node.get("outputs", {}).items():
        if port not in outputs:
            if isinstance(schema, dict) and schema.get("x-optional"):
                continue
            return f"contract mismatch: missing output port {port!r}"
        errs = list(Draft202012Validator(schema).iter_errors(outputs[port]))
        if errs:
            return f"contract mismatch: output {port!r}: {errs[0].message}"
    return None


# -- gates ---------------------------------------------------------------------


def _gate_path(rec: RunRecord, gate_id: str) -> Path:
    return rec.dir / "gates" / f"{gate_id}.json"


def _write_gate(rec: RunRecord, gate_id: str, doc: dict) -> None:
    """Persist a gate file atomically (a crash leaves the old file or the new one, never half of one)."""
    rec.fs.atomic_write(_gate_path(rec, gate_id), (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode())


def answer_gate(rec: RunRecord, gate_id: str, outputs: dict) -> None:
    path = _gate_path(rec, gate_id)
    gate = json.loads(path.read_text("utf-8"))
    node = next(n for n in rec.flow()["nodes"] if n["id"] == gate["node"])
    problem = check_outputs({"outputs": gate["outputs"]} if gate.get("blocked") else node, outputs)
    if problem:
        raise ValueError(problem.replace("contract mismatch", "invalid answer"))
    gate.update({"status": "answered", "answer": outputs, "answeredAt": now()})
    _write_gate(rec, gate_id, gate)
    rec._append_event("gate.answered", {"gate": gate_id})
    if rec.run["status"] == "waiting_gate":
        rec.set_status("queued")


def answer_input(rec: RunRecord, gate_id: str, answers: list[str], remarks: str = "") -> None:
    """Answer the questions of an agent that needs input; the Run is re-queued."""
    path = _gate_path(rec, gate_id)
    gate = json.loads(path.read_text("utf-8"))
    if gate.get("kind") != "input":
        raise ValueError(f"{gate_id} is not an input request")
    if len(answers) != len(gate["questions"]):
        raise ValueError(f"expected {len(gate['questions'])} answers, got {len(answers)}")
    gate.update({"status": "answered", "answers": answers, "remarks": remarks.strip(), "answeredAt": now()})
    _write_gate(rec, gate_id, gate)
    rec._append_event("input.answered", {"gate": gate_id})
    if rec.run["status"] == "waiting_input":
        rec.set_status("queued")


def _pending_blocked_gate(rec: RunRecord, nid: str, activation: int) -> dict | None:
    """The 'work is blocked' gate of this activation that still decides what happens next (open, or answered but not yet used)."""
    d = rec.dir / "gates"
    if not d.exists():
        return None
    for p in sorted(d.glob(f"{nid}-{activation}-blocked*.json")):
        g = json.loads(p.read_text("utf-8"))
        if g["status"] == "open" or not g.get("consumed"):
            return g
    return None


BUDGET_GATE = "budget"  # cost-cap gates: <node>-<activation>-budget<k> (see ``costcap``)
MAX_AUTO_RETRIES = 2


def _blocked_gates(rec: RunRecord, nid: str, activation: int) -> list[dict]:
    d = rec.dir / "gates"
    return [json.loads(p.read_text("utf-8")) for p in sorted(d.glob(f"{nid}-{activation}-blocked*.json"))] if d.exists() else []


def _auto_retry_note(rec: RunRecord, nid: str, activation: int) -> str | None:
    """What to tell the agent when the factory itself sends a blocked step back for another try."""
    for g in _blocked_gates(rec, nid, activation):
        if (g.get("auto") or g["status"] == "answered") and not g.get("consumed"):
            note = (g.get("answer") or {}).get("note")
            return ("Your previous attempt reported that you were blocked: " + g.get("blockedReason", g.get("question", "")) + "\n"
                    + (f"A person read it and wrote this for you: {note}\n" if note else "")
                    + "Solve it yourself within your rules (see the instructions about older tests that contradict this ticket). "
                    "Report 'blocked' again only if it is truly impossible, and then name the specific cause and what you tried.")
    return None


def _open_input_gate(rec: RunRecord, nid: str, activation: int) -> str | None:
    d = rec.dir / "gates"
    if not d.exists():
        return None
    for p in sorted(d.glob(f"{nid}-{activation}-in*.json")):
        if json.loads(p.read_text("utf-8")).get("status") == "open":
            return p.stem
    return None


GITHUB_DOWN = re.compile(r"^GitHub (0|429|5\d\d) on [A-Z]+ \S+: (.*)$", re.S)


def failure_reason(node: dict, attempts: list[dict]) -> str:
    """Why a step gave up, for the person who reads the board: the error of its last failed attempt, not only "it failed"."""
    step = node.get("title") or node["id"]
    errors = [str(a.get("error") or "").strip() for a in attempts if a.get("status") == "failed"]
    error = errors[-1] if errors and errors[-1] else ""
    if not error:
        return f"the step '{step}' failed and has no other way to try"
    if m := GITHUB_DOWN.match(error):
        what = "network error" if m.group(1) == "0" else f"error {m.group(1)}"
        return (f"GitHub could not be reached during the step '{step}' ({what}: {m.group(2).strip()[:160]}). This is usually brief: "
                "Retry carries on from this step")
    return f"the step '{step}' failed: {error if len(error) <= 400 else error[:397] + '...'}"


# -- engine --------------------------------------------------------------------


class Engine:
    def __init__(self, agent, *, builtins=None, can_start: Callable[[dict, dict], str | None] | None = None,
                 before_execute: Callable[[str, dict], None] | None = None,
                 lease_ttl: float = 60.0, should_stop: Callable[[], bool] | None = None,
                 cancelled: Callable[[], bool] | None = None,
                 computed: dict[str, Callable[[RunRecord, dict], Any]] | None = None,
                 budget: Callable[[RunRecord], dict | None] | None = None):
        self.agent = agent
        self.budget = budget  # before an agent step: has the Run (or today) spent its cost cap? (see ``costcap.checker``)
        self.computed = computed or {}  # input ports the engine computes from the Run record (for example a person's latest note)
        self.should_stop = should_stop
        self.cancelled = cancelled  # a person pressed Stop on this Run
        self.builtins = builtins
        self.can_start = can_start
        self.before_execute = before_execute
        self.lease_ttl = lease_ttl

    def run(self, rec: RunRecord) -> str:
        """Drive the Run until it finishes, fails, waits for a Gate or pauses. Returns its status."""
        lease = Lease(rec.dir / "run.lock", ttl=self.lease_ttl)
        lease.acquire()
        lease.start_heartbeat()
        try:
            return self._drive(rec)
        finally:
            lease.release()

    def _drive(self, rec: RunRecord) -> str:
        if rec.run["status"] in FINISHED:
            return rec.run["status"]
        flow = rec.flow()
        checked = validate_flow(flow)
        if not checked.ok:
            return self._fail(rec, "invalid flow: " + "; ".join(str(e) for e in checked.errors))
        nodes = {n["id"]: n for n in flow["nodes"]}
        rec.mark_all_interrupted()  # we hold the lease, so any "running" attempt is dead
        rec.reconcile()
        rec.set_status("running", reason=None, resumeAt=None)
        while True:
            if self.cancelled and self.cancelled():
                rec.set_status("cancelled", reason="Stopped by you.")
                return "cancelled"
            st = replay(flow, rec)
            if st.error:
                return self._fail(rec, st.error)
            if st.aborted:
                rec.set_status("aborted", reason=st.aborted)
                return "aborted"
            if not st.pending:
                rec.set_status("succeeded")
                return "succeeded"
            outcome = self._step(rec, flow, nodes[st.pending[0]], st)
            if outcome:
                return outcome

    def _fail(self, rec: RunRecord, reason: str) -> str:
        rec.set_status("failed", reason=reason)
        return "failed"

    def _inputs(self, rec: RunRecord, flow: dict, node: dict, st: State) -> dict:
        bound = {}
        for e in flow["edges"]:
            if e["to"] == node["id"]:
                for b in e.get("bind", []):
                    if b["output"] in st.outputs.get(e["from"], {}):
                        bound[b["input"]] = st.outputs[e["from"]][b["output"]]
        values = {}
        for port in node.get("inputs", {}):
            computed = self.computed[port](rec, flow) if port in self.computed and port not in bound else None
            if port in bound:
                values[port] = bound[port]
            elif computed is not None:
                values[port] = computed
            elif port in st.blackboard:
                values[port] = st.blackboard[port]
            elif port in rec.run.get("inputs", {}):
                values[port] = rec.run["inputs"][port]
        return values

    def _step(self, rec: RunRecord, flow: dict, node: dict, st: State) -> str | None:
        """Do the next piece of work of the Run. Returns a status when the Run must stop here, None to go on."""
        nid, kind = node["id"], node["kind"]
        activation = st.succeeded.get(nid, 0) + 1
        if kind == "loop":
            return self._loop(rec, flow, node, st, activation)
        if kind == "gate":
            return self._gate(rec, node, activation, st)

        inputs = self._inputs(rec, flow, node, st)
        problem = self._input_problem(node, inputs)
        if problem:
            return self._fail(rec, problem)
        note = _auto_retry_note(rec, nid, activation)
        waiting = self._wait_for_person(rec, nid, activation)
        if waiting:
            return waiting
        if note and "reason" in node.get("inputs", {}):
            inputs["reason"] = (inputs.get("reason", "") + "\n\n" + note).strip()

        impls = node["implementations"]
        idx = st.failed_in_activation.get(nid, 0)
        if idx >= len(impls):
            return self._fail(rec, failure_reason(node, rec.attempts(nid)))
        impl = impls[idx]
        if impl["type"] == "agent" and self.budget:
            waiting = self._wait_for_budget(rec, nid, activation)
            if waiting:
                return waiting
        if impl["type"] == "agent" and self.can_start:
            resume_at = self.can_start(node, impl)
            if resume_at:
                rec.set_status("paused_limit", resumeAt=resume_at)
                return "paused_limit"
        return self._attempt(rec, node, impl, idx, activation, inputs)

    def _loop(self, rec: RunRecord, flow: dict, node: dict, st: State, activation: int) -> None:
        nid = node["id"]
        count = st.succeeded.get(nid, 0) - st.loop_base.get(nid, 0)
        route = "retry" if count < node["maxAttempts"] else "exhausted"
        if self._pointless(flow, nid, st):
            route = "exhausted"
        att = rec.start_attempt(nid, implementation="builtin", activation=activation)
        rec.finish_attempt(att, "succeeded", outputs={"route": route, "entered": count + 1})

    @staticmethod
    def _pointless(flow: dict, nid: str, st: State) -> bool:
        """Another round of this work loop cannot change the outcome: the check that sent the work back gave the same verdict on the same commit
        as before (``stalled``), or the worker says a rule is wrong for this ticket (``dispute``). Then the loop gives up at once, so whoever
        judges that (a senior check, or a person) sees it now. Only for a loop that can give up, and that a check entered (not another loop, and not a person's answer)."""
        can_stop = any(e["from"] == nid and (e.get("when") or {}).get("route") == "exhausted" for e in flow["edges"])
        nodes = {n["id"]: n for n in flow["nodes"]}
        retry_to = [e["to"] for e in flow["edges"] if e["from"] == nid and (e.get("when") or {}).get("route") == "retry"]
        if any(str(nodes.get(t, {}).get("origin") or "").endswith("/judge") for t in retry_to):
            return False  # this loop is a senior check's budget: a dispute or a stall is exactly what the senior check is there to judge
        trigger = st.came_from.get(nid, "")
        by_check = nodes.get(trigger, {}).get("kind") not in (None, "loop", "gate")
        disputed = bool(st.dispute) and st.disputed in (None, trigger)  # a dispute of another check's rule says nothing about this one
        return can_stop and by_check and (st.outputs.get(trigger, {}).get("stalled") is True or disputed)

    @staticmethod
    def _input_problem(node: dict, inputs: dict) -> str | None:
        """Why this node cannot start with these inputs, or None."""
        declared = node.get("inputs", {})
        optional = {p for p, sch in declared.items() if isinstance(sch, dict) and sch.get("x-optional")}
        missing = [p for p in declared if p not in inputs and p not in optional]
        if missing:
            return f"node {node['id']!r} is missing input {missing[0]!r}"
        for port, schema in declared.items():
            if port in inputs:
                errs = list(Draft202012Validator(schema).iter_errors(inputs[port]))
                if errs:
                    return f"node {node['id']!r} input {port!r} invalid: {errs[0].message}"
        return None

    def _wait_for_person(self, rec: RunRecord, nid: str, activation: int) -> str | None:
        """Stop while an agent's question or a 'work is blocked' gate of this activation waits for a person. An answered
        'retry' lets the node run again once; an answered 'abort' ends the Run."""
        open_gate = _open_input_gate(rec, nid, activation)
        if open_gate:
            rec.set_status("waiting_input", gate=open_gate)
            return "waiting_input"
        bg = _pending_blocked_gate(rec, nid, activation)
        if bg:
            if bg["status"] == "open":
                rec.set_status("waiting_gate", gate=bg["id"])
                return "waiting_gate"
            if bg["answer"].get("decision") == "abort":
                rec.set_status("aborted", reason=f"Aborted by you: {nid!r} was blocked.")
                return "aborted"
            bg["consumed"] = True  # "retry": run the node again, once
            _write_gate(rec, bg["id"], bg)
        return None

    def _wait_for_budget(self, rec: RunRecord, nid: str, activation: int) -> str | None:
        """Before an agent step: when the Run, or all Runs today, spent the cost cap (Settings) since a person last let it go on, pause and
        ask a person (Retry: go on with a fresh allowance; abort). Asked once: an answered "go on" lets this step start without asking again."""
        d = rec.dir / "gates"
        for p in sorted(d.glob(f"*-{BUDGET_GATE}*.json")) if d.exists() else []:
            g = json.loads(p.read_text("utf-8"))
            if g["status"] == "open":
                rec.set_status("waiting_gate", gate=g["id"])
                return "waiting_gate"
            if g.get("consumed"):
                continue
            if (g.get("answer") or {}).get("decision") == "abort":
                rec.set_status("aborted", reason="Aborted by you: the Run reached its cost cap.")
                return "aborted"
            g["consumed"] = True
            _write_gate(rec, g["id"], g)
            return None
        over = self.budget(rec) if self.budget else None
        if not over:
            return None
        rec.fs.mkdir(d)
        k = len(list(d.glob(f"{nid}-{activation}-{BUDGET_GATE}*.json"))) + 1
        gid = f"{nid}-{activation}-{BUDGET_GATE}{k}"
        _write_gate(rec, gid, {**over, "id": gid, "kind": "gate", "node": nid, "activation": activation, "blocked": True, "budget": True,
                               "status": "open", "outputs": {"decision": {"enum": ["retry", "abort"]}}, "createdAt": now()})
        rec.set_status("waiting_gate", gate=gid)
        return "waiting_gate"

    def _attempt(self, rec: RunRecord, node: dict, impl: dict, idx: int, activation: int, inputs: dict) -> str | None:
        """One attempt of one implementation: record it, execute it, record how it ended."""
        nid = node["id"]
        info: dict[str, Any] = {"activation": activation, "implIndex": idx}
        if impl.get("model"):
            info["model"] = impl["model"]
        att = rec.start_attempt(nid, implementation=impl["type"], **info)
        if self.before_execute:
            self.before_execute(nid, impl)
        cost, session = None, None
        try:
            outputs, cost, session = self._execute(rec, node, impl, inputs, att)
            problem = check_outputs(node, outputs)
            if problem:
                raise ImplError(problem)
        except NeedsInput as e:
            return self._wait_for_input(rec, att, nid, activation, e)
        except Blocked as e:
            rec.finish_attempt(att, "interrupted", reason="blocked")
            return self._wait_blocked(rec, nid, activation, e.reason)
        except Waiting as e:
            rec.finish_attempt(att, "interrupted", reason="waiting")
            rec.set_status("paused_limit", resumeAt=e.resume_at, reason=e.reason)
            return "paused_limit"
        except UsageLimited as e:
            rec.finish_attempt(att, "interrupted", reason="usage_limit",
                               **({"session_id": e.session_id} if e.session_id else {}))
            rec.set_status("paused_limit", resumeAt=e.resume_at)
            return "paused_limit"
        except Exception as e:  # a failing implementation; BaseException (a kill) propagates
            return self._attempt_failed(rec, att, e, cost)
        extra = {}
        if cost is not None:
            extra["cost_usd"] = cost
        if session:
            extra["session_id"] = session
        rec.finish_attempt(att, "succeeded", outputs=outputs, **extra)
        return None

    def _execute(self, rec: RunRecord, node: dict, impl: dict, inputs: dict, att: Attempt) -> tuple[dict, float | None, str | None]:
        """Run the implementation. Returns its outputs, what it cost and the agent session (the last two only for agents)."""
        if impl["type"] == "builtin":
            if self.builtins is None:
                raise ImplError("this engine has no built-ins configured")
            return self.builtins.run(impl["name"], rec, att, inputs, impl.get("params", {})), None, None
        if impl["type"] == "script":
            cwd = Path(rec.run["workspace"]) if rec.run.get("workspace") else rec.dir
            return run_script(impl, inputs, cwd, att.dir / "stderr.log"), None, None
        res = self.agent.run(node, impl, inputs, att)
        return res.outputs, res.cost_usd, res.session_id

    def _attempt_failed(self, rec: RunRecord, att: Attempt, e: Exception, cost: float | None) -> str | None:
        if self.cancelled and self.cancelled():
            rec.finish_attempt(att, "interrupted", reason="stopped")
            rec.set_status("cancelled", reason="Stopped by you.")
            return "cancelled"
        if self.should_stop and self.should_stop():
            # The factory is shutting down and its teardown killed the container: that is not the implementation's fault.
            # Keep the attempt out of the failure count and queue the Run, so the next start continues it.
            rec.finish_attempt(att, "interrupted", reason="shutdown")
            rec.set_status("queued", interrupted="shutdown")
            return "queued"
        extra = {"cost_usd": cost} if cost is not None else {}
        if "no result event" in str(e):  # the agent process died (killed, crashed, OOM, network down): try again, up to TRANSIENT_FREE times
            extra["transient"] = True
        rec.finish_attempt(att, "failed", error=str(e), **extra)
        return None

    def _wait_for_input(self, rec: RunRecord, att: Attempt, nid: str, activation: int, e: NeedsInput) -> str:
        d = rec.dir / "gates"
        rec.fs.mkdir(d)
        k = len(list(d.glob(f"{nid}-{activation}-in*.json"))) + 1
        gid = f"{nid}-{activation}-in{k}"
        doc = {"id": gid, "kind": "input", "node": nid, "activation": activation, "status": "open",
               "questions": e.questions, "suggestions": e.suggestions, "summary": e.summary, "createdAt": now()}
        # attempt first (carries the session), then the gate file, then the status: each step is resumable
        extra = {"session_id": e.session_id} if e.session_id else {}
        rec.finish_attempt(att, "interrupted", reason="needs_input", input_gate=gid, **extra)
        _write_gate(rec, gid, doc)
        rec.set_status("waiting_input", gate=gid)
        return "waiting_input"

    def _wait_blocked(self, rec: RunRecord, nid: str, activation: int, reason: str) -> str | None:
        """A blocked step is first sent back to the agent by the factory itself, with the reason. A person is asked only when that did not help:
        the limit is reached, or the agent gives the same reason again."""
        d = rec.dir / "gates"
        rec.fs.mkdir(d)
        before = _blocked_gates(rec, nid, activation)
        gid = f"{nid}-{activation}-blocked{len(before) + 1}"
        doc = {"id": gid, "kind": "gate", "node": nid, "activation": activation, "blocked": True, "blockedReason": reason,
               "outputs": {"decision": {"enum": ["retry", "abort"]}}, "createdAt": now()}
        repeated = bool(before) and before[-1].get("blockedReason") == reason
        if len(before) < MAX_AUTO_RETRIES and not repeated:
            _write_gate(rec, gid, {**doc, "status": "answered", "auto": True, "answer": {"decision": "retry"}, "answeredAt": now(),
                                   "question": "The factory sends this step back to the agent by itself.\n\nWhy it was blocked: " + reason})
            return None
        _write_gate(rec, gid, {**doc, "status": "open", "question":
                               "The factory tried to solve this itself and did not succeed.\n\nWhat is blocking it: " + reason
                               + "\n\nChoose Retry to let the factory try again, or abort this Run."})
        rec.set_status("waiting_gate", gate=gid)
        return "waiting_gate"

    def _gate(self, rec: RunRecord, node: dict, activation: int, st: State) -> str | None:
        nid = node["id"]
        gid = f"{nid}-{activation}"
        path = _gate_path(rec, gid)
        if not path.exists():
            rec.fs.mkdir(path.parent)
            settings = node.get("settings", {})
            # ``context`` names ports whose latest value explains the question (for example the senior check's assessment)
            context = [str(st.blackboard[p]) for p in settings.get("context", []) if st.blackboard.get(p)]
            doc = {"id": gid, "node": nid, "activation": activation, "status": "open",
                   "question": "\n\n".join([settings.get("question", ""), *context]).strip(),
                   "outputs": node.get("outputs", {}), "createdAt": now()}
            _write_gate(rec, gid, doc)
        gate = json.loads(path.read_text("utf-8"))
        if gate["status"] == "answered":
            att = rec.start_attempt(nid, implementation="gate", activation=activation, gate=gid)
            rec.finish_attempt(att, "succeeded", outputs=gate["answer"])
            return None
        rec.set_status("waiting_gate", gate=gid)
        return "waiting_gate"
