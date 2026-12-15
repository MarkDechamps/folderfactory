"""Run record: the plain-file source of truth for one Run (see map ticket 07).

Layout under ``<root>/<ticket>/<run-id>/``::

    run.json  flow.snapshot.json  events.jsonl  memory.md
    nodes/<node>/<attempt>/{attempt.json, outputs/<port>.json, memory.md}

Every file is written atomically (temp, fsync, rename) except ``events.jsonl``,
which is append-only and tolerates one torn trailing line.  Ordering rules make
a crash at any single write step leave a readable record.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SCHEMA_VERSION = 1

RUN_STATES = {
    "queued", "running", "waiting_gate", "waiting_input", "paused_limit", "paused_manual",
    "retrying", "failed", "succeeded", "following_up", "proven", "reverted", "cancelled", "aborted",
}
# A Run in one of these states is over: the engine never runs it again (a person may resume a failed or stopped one, which queues it).
FINISHED = frozenset({"succeeded", "failed", "cancelled", "reverted", "proven", "aborted"})
ATTEMPT_STATES = {"pending", "running", "succeeded", "failed", "skipped", "interrupted"}


class RunNotFound(Exception):
    pass


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Fs:
    """Filesystem primitives with a fault-injection hook called before each step."""

    def __init__(self, hook: Callable[[str, Path], None] | None = None, fsync: bool = True):
        self.hook = hook or (lambda step, path: None)
        self.fsync = fsync  # tests may skip the (slow) syscalls; hook points stay identical

    def mkdir(self, path: Path) -> None:
        self.hook("mkdir", path)
        path.mkdir(parents=True, exist_ok=True)

    def atomic_write(self, path: Path, data: bytes) -> None:
        tmp = path.with_name(f".{path.name}.tmp")
        half = len(data) // 2
        self.hook("write-tmp", path)
        with open(tmp, "wb") as f:
            f.write(data[:half])
            f.flush()
            self.hook("write-tmp-rest", path)
            f.write(data[half:])
            f.flush()
            self.hook("fsync", path)
            if self.fsync:
                os.fsync(f.fileno())
        self.hook("rename", path)
        os.replace(tmp, path)
        self.hook("fsync-dir", path)
        if self.fsync:
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def append(self, path: Path, data: bytes) -> None:
        half = len(data) // 2
        self.hook("append", path)
        with open(path, "ab") as f:
            f.write(data[:half])
            f.flush()
            self.hook("append-rest", path)
            f.write(data[half:])
            f.flush()
            self.hook("fsync", path)
            if self.fsync:
                os.fsync(f.fileno())

    def truncate(self, path: Path, size: int) -> None:
        self.hook("truncate", path)
        with open(path, "r+b") as f:
            f.truncate(size)
            if self.fsync:
                os.fsync(f.fileno())


def _json_bytes(obj: Any) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode()


def write_memory(path: Path, frontmatter: dict[str, str], body: str, fs: Fs | None = None) -> None:
    fs = fs or Fs()
    lines = ["---"] + [f"{k}: {v}" for k, v in frontmatter.items()] + ["---", "", body.rstrip("\n"), ""]
    fs.atomic_write(path, "\n".join(lines).encode())


def read_memory(path: Path) -> tuple[dict[str, str], str]:
    text = Path(path).read_text("utf-8")
    if not text.startswith("---\n"):
        return {}, text
    head, _, body = text[4:].partition("\n---\n")
    fm = {}
    for line in head.splitlines():
        key, _, value = line.partition(": ")
        fm[key] = value
    return fm, body


@dataclass
class Attempt:
    node: str
    number: int
    dir: Path


class RunRecord:
    def __init__(self, dir: Path, run: dict, fs: Fs):
        self.dir = Path(dir)
        self.run = run
        self.fs = fs

    # -- construction -------------------------------------------------------

    @classmethod
    def create(cls, root: Path, *, ticket: str, run_id: str, flow: dict, fs: Fs | None = None,
               workspace: str | None = None, inputs: dict | None = None) -> "RunRecord":
        fs = fs or Fs()
        d = Path(root) / ticket / run_id
        fs.mkdir(d)
        # snapshot and events first; run.json last, so a half-created Run is "not found".
        fs.atomic_write(d / "flow.snapshot.json", _json_bytes(flow))
        run = {
            "schemaVersion": SCHEMA_VERSION,
            "runId": run_id,
            "ticket": ticket,
            "flowRevision": flow.get("revision"),
            "workspace": workspace,
            "inputs": inputs or {},
            "status": "queued",
            "completed": [],
            "createdAt": now(),
            "updatedAt": now(),
        }
        rec = cls(d, run, fs)
        rec._append_event("run.created", {"ticket": ticket, "flowRevision": flow.get("revision")})
        fs.atomic_write(d / "run.json", _json_bytes(run))
        return rec

    @classmethod
    def load(cls, dir: Path, fs: Fs | None = None) -> "RunRecord":
        d = Path(dir)
        p = d / "run.json"
        if not p.exists():
            raise RunNotFound(str(d))
        run = json.loads(p.read_text("utf-8"))
        return cls(d, run, fs or Fs())

    def flow(self) -> dict:
        return json.loads((self.dir / "flow.snapshot.json").read_text("utf-8"))

    # -- events -------------------------------------------------------------

    @property
    def _events_path(self) -> Path:
        return self.dir / "events.jsonl"

    def events(self) -> list[dict]:
        events, _ = self._scan_events()
        return events

    def _scan_events(self) -> tuple[list[dict], int]:
        """Return parsed events and the byte length of the intact prefix."""
        p = self._events_path
        if not p.exists():
            return [], 0
        raw = p.read_bytes()
        events: list[dict] = []
        good = 0
        pos = 0
        while pos < len(raw):
            nl = raw.find(b"\n", pos)
            if nl == -1:
                break  # torn trailing line: ignored
            line = raw[pos:nl]
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise ValueError(f"{p}: corrupt event at byte {pos}: {e}") from e
            pos = nl + 1
            good = pos
        return events, good

    def _append_event(self, type_: str, data: dict | None = None) -> None:
        p = self._events_path
        seq = self._last_seq(p) + 1 if p.exists() else 1
        event = {"seq": seq, "ts": now(), "type": type_, "data": data or {}}
        self.fs.append(p, (json.dumps(event, sort_keys=True) + "\n").encode())

    def _last_seq(self, p: Path) -> int:
        """The seq of the last intact event, read from the end of the file (another RunRecord of the same Run may have appended since
        this one last did). A torn trailing line is cut off first, so the next event starts on a line of its own."""
        with open(p, "rb") as f:
            size = f.seek(0, 2)
            chunk, tail = 4096, b""
            while True:
                start = max(0, size - chunk)
                f.seek(start)
                tail = f.read(size - start)
                cut = tail.rfind(b"\n")
                if cut == -1 and start > 0:
                    chunk *= 4
                    continue
                good = start + cut + 1 if cut != -1 else 0  # end of the intact prefix
                prev = tail.rfind(b"\n", 0, cut) if cut != -1 else -1
                if cut != -1 and prev == -1 and start > 0:
                    chunk *= 4  # the last intact line does not fit in the chunk yet
                    continue
                break
        if good != size:
            self.fs.truncate(p, good)  # repair a torn tail before appending
        if good == 0:
            return 0
        last = tail[prev + 1:cut]
        try:
            return int(json.loads(last)["seq"])
        except (ValueError, KeyError, TypeError) as e:
            raise ValueError(f"{p}: corrupt event at byte {start + prev + 1}: {e}") from e

    # -- run.json -----------------------------------------------------------

    def _save_run(self) -> None:
        self.run["updatedAt"] = now()
        self.fs.atomic_write(self.dir / "run.json", _json_bytes(self.run))

    def update_run(self, **fields: Any) -> None:
        """Atomically set extra fields on run.json (e.g. the workspace a setup node created)."""
        self.run.update(fields)
        self._save_run()

    def set_status(self, status: str, **extra: Any) -> None:
        if status not in RUN_STATES:
            raise ValueError(f"unknown run status {status!r}")
        self._append_event("run.status", {"status": status, **extra})
        self.run["status"] = status
        self.run.update({k: v for k, v in extra.items()})
        self._save_run()

    # -- attempts -----------------------------------------------------------

    def _attempt_dir(self, node: str, number: int) -> Path:
        return self.dir / "nodes" / node / str(number)

    def _attempt_numbers(self, node: str) -> list[int]:
        base = self.dir / "nodes" / node
        if not base.exists():
            return []
        return sorted(int(p.name) for p in base.iterdir() if p.name.isdigit())

    def start_attempt(self, node: str, *, implementation: str, **info: Any) -> Attempt:
        # An attempt directory without attempt.json (crash) is reused, never skipped over.
        numbers = [n for n in self._attempt_numbers(node) if (self._attempt_dir(node, n) / "attempt.json").exists()]
        number = (numbers[-1] if numbers else 0) + 1
        d = self._attempt_dir(node, number)
        self.fs.mkdir(d)
        doc = {"schemaVersion": SCHEMA_VERSION, "node": node, "number": number, "status": "running",
               "implementation": implementation, "startedAt": now(),
               **{_camel(k): v for k, v in info.items()}}
        self.fs.atomic_write(d / "attempt.json", _json_bytes(doc))
        self._append_event("attempt.started", {"node": node, "attempt": number})
        return Attempt(node, number, d)

    def finish_attempt(self, attempt: Attempt, status: str, *, outputs: dict[str, Any] | None = None,
                       **info: Any) -> None:
        if status not in ATTEMPT_STATES or status == "running":
            raise ValueError(f"cannot finish an attempt with status {status!r}")
        # Order (ticket 07): outputs, attempt.json, event, run.json.
        for port, value in (outputs or {}).items():
            self.fs.mkdir(attempt.dir / "outputs")
            self.fs.atomic_write(attempt.dir / "outputs" / f"{port}.json", _json_bytes(value))
        doc = self._read_attempt(attempt.node, attempt.number)
        doc.update({"status": status, "finishedAt": now(), **{_camel(k): v for k, v in info.items()}})
        if outputs is not None:
            doc["outputPorts"] = sorted(outputs)
        self.fs.atomic_write(attempt.dir / "attempt.json", _json_bytes(doc))
        self._append_event("attempt.finished", {"node": attempt.node, "attempt": attempt.number, "status": status})
        if status == "succeeded" and attempt.node not in self.run["completed"]:
            self.run["completed"].append(attempt.node)
            self._save_run()

    def _read_attempt(self, node: str, number: int) -> dict:
        return json.loads((self._attempt_dir(node, number) / "attempt.json").read_text("utf-8"))

    def attempts(self, node: str) -> list[dict]:
        out = []
        for n in self._attempt_numbers(node):
            p = self._attempt_dir(node, n) / "attempt.json"
            if p.exists():
                out.append(json.loads(p.read_text("utf-8")))
        return out

    def read_outputs(self, node: str, number: int) -> dict[str, Any] | None:
        d = self._attempt_dir(node, number)
        doc = self._read_attempt(node, number)
        ports = doc.get("outputPorts")
        if ports is None:
            return None
        return {p: json.loads((d / "outputs" / f"{p}.json").read_text("utf-8")) for p in ports}

    def gates(self) -> list[dict]:
        """Every Gate and question of the Run (``gates/<id>.json``), in file-name order; an unreadable file is left out."""
        out = []
        for p in sorted((self.dir / "gates").glob("*.json")):
            try:
                g = json.loads(p.read_text("utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(g, dict):
                out.append(g)
        return out

    def running_attempts(self) -> list[Attempt]:
        found = []
        nodes = self.dir / "nodes"
        if not nodes.exists():
            return found
        for nd in sorted(nodes.iterdir()):
            for att in self.attempts(nd.name):
                if att["status"] == "running":
                    found.append(Attempt(nd.name, att["number"], self._attempt_dir(nd.name, att["number"])))
        return found

    def completed_nodes(self) -> list[str]:
        """Nodes with a succeeded attempt: the truth; ``run.json`` only caches it."""
        nodes = self.dir / "nodes"
        if not nodes.exists():
            return []
        return sorted(nd.name for nd in nodes.iterdir()
                      if any(a["status"] == "succeeded" for a in self.attempts(nd.name)))

    def reconcile(self) -> bool:
        """Repair cached run.json fields after a crash; True if anything changed."""
        truth = self.completed_nodes()
        if sorted(self.run["completed"]) == truth:
            return False
        self.run["completed"] = truth
        self._save_run()
        return True

    def mark_interrupted(self, attempt: Attempt) -> None:
        doc = self._read_attempt(attempt.node, attempt.number)
        doc.update({"status": "interrupted", "finishedAt": now()})
        self.fs.atomic_write(attempt.dir / "attempt.json", _json_bytes(doc))
        self._append_event("attempt.interrupted", {"node": attempt.node, "attempt": attempt.number})

    def mark_all_interrupted(self) -> None:
        for a in self.running_attempts():
            self.mark_interrupted(a)

    # -- memory -------------------------------------------------------------

    def write_run_memory(self, frontmatter: dict[str, str], body: str) -> None:
        write_memory(self.dir / "memory.md", frontmatter, body, self.fs)

    def write_node_memory(self, attempt: Attempt, frontmatter: dict[str, str], body: str) -> None:
        write_memory(attempt.dir / "memory.md", frontmatter, body, self.fs)


class RunView(RunRecord):
    """A read-only look at a Run as it is now, for the pages: every file is read at most once, however often the page's parts ask
    (replay, progress, history, the inbox all read the same attempts and outputs). Take a new view to see later changes."""

    def __init__(self, dir: Path, run: dict, fs: Fs):
        super().__init__(dir, run, fs)
        self._memo: dict[tuple, Any] = {}

    def _once(self, key: tuple, read: Callable[[], Any]) -> Any:
        if key not in self._memo:
            self._memo[key] = read()
        return self._memo[key]

    def flow(self) -> dict:
        return self._once(("flow",), super().flow)

    def attempts(self, node: str) -> list[dict]:
        return list(self._once(("attempts", node), lambda: super(RunView, self).attempts(node)))

    def _read_attempt(self, node: str, number: int) -> dict:
        known = next((a for a in self._once(("attempts", node), lambda: super(RunView, self).attempts(node)) if a.get("number") == number), None)
        return known if known is not None else super()._read_attempt(node, number)

    def read_outputs(self, node: str, number: int) -> dict[str, Any] | None:
        return self._once(("outputs", node, number), lambda: super(RunView, self).read_outputs(node, number))

    def gates(self) -> list[dict]:
        return self._once(("gates",), super().gates)

    def events(self) -> list[dict]:
        return self._once(("events",), super().events)

    def _append_event(self, type_: str, data: dict | None = None) -> None:
        raise TypeError("a RunView is read-only: load a RunRecord to change the Run")

    def _save_run(self) -> None:
        raise TypeError("a RunView is read-only: load a RunRecord to change the Run")


def _camel(key: str) -> str:
    head, *rest = key.split("_")
    return head + "".join(w.title() for w in rest)


def list_runs(root: Path) -> list[Path]:
    """Directories of all Runs (with a run.json) under ``root/<ticket>/<run-id>``."""
    root = Path(root)
    if not root.exists():
        return []
    return sorted(p.parent for p in root.glob("*/*/run.json"))
