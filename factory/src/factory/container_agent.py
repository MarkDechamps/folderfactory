"""Agent adapter that runs ``claude -p`` in an ephemeral sandboxed container (map ticket 11/22)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable

from .agent import AgentError, AgentResult, NeedsInput, UsageLimited
from .sandbox import Mount, Profile, docker_run_args
from .stream import TurnResult, parse_stream

PROTOCOL = """You are running unattended inside a sandbox for the factory engine. Nobody can answer plain-text questions.
Work in /work. When you are finished, your final message must be the structured turn result:
- status "done" with `outputs` containing every declared output port (JSON values matching the port types);
- status "needs_input" with `questions` only if you genuinely cannot proceed without a human. Before you ask, try to answer it
  yourself from the ticket, the code base, its tests, its conventions and the project glossary. If you can, or if any
  reasonable default exists, do NOT ask: decide, and list the decision under `assumptions` in your outputs if the node has
  that port. Ask only about product or business choices that change what the user will see or get and that nothing in the
  repo settles. Never ask about technical details (names, HTTP codes, field widths, patterns, test layout): choose the
  convention the code base already uses. Ask at most 3 questions in one round, the most important first.
  Write each question in two lines: line 1 is the context (what you found and why it matters); line 2 is the question
  itself, answerable in a few words. For EVERY question also give, at the same index in `suggestions`: your recommended
  `answer`, one sentence `why` (grounded in the repo or ticket), and, when the answer is a choice, 2 to 4 short `options`
  (the recommended answer first). Use an empty `answer` only when you have no basis at all;
- status "blocked" with `turnSummary` explaining why if the task is impossible as specified.
`turnSummary` is a short free-text account of what you did. Declared output ports go only inside `outputs`, even when a
port has the same name as an envelope field.
Do not guess answers to open questions: ask them.
Write every question, suggestion and `why` so a busy person understands it at first read: start with one short sentence of context (what you found, and why you need to know); then ask one thing. Use Simplified Technical English (ASD-STE100): short sentences, simple words, active voice, one idea per sentence. Use the exact terms of the project's GLOSSARY.md (follow GLOSSARY-MAP.md to the right one if the repo has several); do not invent new names for known things."""

CONTINUE = "Continue from where you stopped. First verify the state of the working tree, then finish the task."


def turn_schema(node: dict) -> dict:
    """Envelope schema. The API refuses anyOf at the top level, so ``outputs`` is simply always required
    (``{}`` when not done) and the engine checks that every declared port is present."""
    ports = node.get("outputs", {})
    props = {k: ({a: b for a, b in v.items() if a != "x-optional"} if isinstance(v, dict) else {}) for k, v in ports.items()}
    return {
        "type": "object",
        "properties": {
            "status": {"enum": ["done", "needs_input", "blocked"]},
            "outputs": {"type": "object", "properties": props,
                        "description": "When status is done: one value for EVERY output port (" + ", ".join(ports) + "). Otherwise {}."},
            "questions": {"type": "array", "items": {"type": "string"}},
            "suggestions": {"type": "array", "description": "One per question, same order: your proposed answer to it.",
                            "items": {"type": "object", "properties": {"answer": {"type": "string"}, "why": {"type": "string"},
                                                                "options": {"type": "array", "items": {"type": "string"}}},
                                      "required": ["answer", "why"]}},
            "turnSummary": {"type": "string"},
        },
        "required": ["status", "outputs"],
    }


def _safe(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]", "-", s)


def list_leftovers(docker: str = "docker") -> list[str]:
    out = subprocess.run([docker, "ps", "-aq", "--filter", "label=factory.run"], capture_output=True, text=True)
    return out.stdout.split()


def remove_leftovers(docker: str = "docker") -> int:
    """Janitor: remove factory containers a dead engine left behind."""
    ids = list_leftovers(docker)
    if ids:
        subprocess.run([docker, "rm", "-f", *ids], capture_output=True)
    return len(ids)


class ContainerAgent:
    def __init__(self, *, image: str, profile: Profile | None = None, claude_bin: str = "claude",
                 extra_mounts: list[Mount] | None = None, extra_env: dict[str, str] | None = None,
                 skills_dir: Path | None = None, docker: str = "docker", timeout: float = 1800.0,
                 config_mount: str | None = None):
        self.image = image
        self.profile = profile or Profile(name="agent", uid=os.getuid())
        self.claude_bin = claude_bin
        self.extra_mounts = extra_mounts or []
        self.extra_env = extra_env or {}
        self.skills_dir = skills_dir
        self.docker = docker
        self.timeout = timeout
        self.config_mount = config_mount or f"{self.profile.home}/.claude-run"

    # -- context -------------------------------------------------------------

    @staticmethod
    def _run_dir(attempt) -> Path:
        return attempt.dir.parents[2]

    def _previous(self, run_dir: Path, attempt) -> dict | None:
        """Latest earlier attempt of this node in the same activation (the one we resume)."""
        me = json.loads((attempt.dir / "attempt.json").read_text("utf-8"))
        best = None
        for p in sorted((run_dir / "nodes" / attempt.node).iterdir(), key=lambda q: int(q.name)):
            if int(p.name) >= attempt.number:
                continue
            doc = json.loads((p / "attempt.json").read_text("utf-8"))
            if doc.get("activation") != me.get("activation"):
                continue
            sess = doc.get("sessionId")
            sfile = p / "session.json"
            if not sess and sfile.exists():
                sess = json.loads(sfile.read_text("utf-8")).get("sessionId")
            doc["_session"] = sess
            best = doc
        return best

    def _resume_prompt(self, run_dir: Path, prev: dict) -> str:
        gate = prev.get("inputGate")
        if gate:
            g = json.loads((run_dir / "gates" / f"{gate}.json").read_text("utf-8"))
            if g.get("status") == "answered":
                pairs = "\n".join(f"Q: {q}\nA: {a}" for q, a in zip(g["questions"], g["answers"]))
                return f"The human answered your questions:\n{pairs}\n\nContinue the task with these answers."
        return CONTINUE

    def _fresh_prompt(self, node: dict, impl: dict, inputs: dict, notes: str = "") -> str:
        parts = [impl["prompt"]]
        if notes:
            parts.append("Project notes:\n" + notes)
        if inputs:
            parts.append("Inputs (JSON):\n" + json.dumps(inputs, indent=2))
        if impl.get("skills") and self.skills_dir:
            parts.append("Skill files (read them first): " + ", ".join(f"/factory/skills/{Path(s).name}" for s in impl["skills"]))
        return "\n\n".join(parts)

    # -- run -----------------------------------------------------------------

    def run(self, node: dict, impl: dict, inputs: dict, attempt) -> AgentResult:
        run_dir = self._run_dir(attempt)
        run = json.loads((run_dir / "run.json").read_text("utf-8"))
        work = Path(run["workspace"]) if run.get("workspace") else run_dir / "scratch"
        work.mkdir(parents=True, exist_ok=True)
        cfg = run_dir / "claude-home"
        cfg.mkdir(exist_ok=True)

        prev = self._previous(run_dir, attempt)
        session = prev.get("_session") if prev else None
        res = None
        if session:
            res = self._once(node, impl, run, work, cfg, attempt,
                             prompt=self._resume_prompt(run_dir, prev), resume=session)
            if res.status == "error" and "No conversation found" in (res.error or ""):
                res = None  # session is gone: fall back to a fresh session below
        if res is None:
            notes = (run.get("inputs", {}).get("project") or {}).get("notes", "")
            prompt = self._fresh_prompt(node, impl, inputs, notes)
            if session:
                prompt += "\n\nNote: an earlier session on this task was lost; check the working tree for existing progress."
            res = self._once(node, impl, run, work, cfg, attempt, prompt=prompt, resume=None)
        return self._to_result(res, attempt)

    def _once(self, node, impl, run, work: Path, cfg: Path, attempt, *, prompt: str, resume: str | None) -> TurnResult:
        mounts = [Mount(work, "/work", False), Mount(cfg, self.config_mount, False), *self.extra_mounts]
        if self.skills_dir:
            mounts.append(Mount(self.skills_dir, "/factory/skills", True))
        cmd = [self.claude_bin, "-p", prompt, "--output-format", "stream-json", "--verbose",
               "--dangerously-skip-permissions", "--append-system-prompt", PROTOCOL,
               "--max-turns", str(max(int(impl.get("maxTurns", 30)), 6)),
               "--json-schema", json.dumps(turn_schema(node))]
        if impl.get("model"):
            cmd += ["--model", impl["model"]]
        if impl.get("maxBudgetUsd"):
            cmd += ["--max-budget-usd", str(impl["maxBudgetUsd"])]
        if resume:
            cmd += ["--resume", resume]
        name = _safe(f"fx-{run['runId']}-{node['id']}-{attempt.number}" + ("-r" if resume else ""))
        args = docker_run_args(
            name=name, run_id=run["runId"], image=self.image, profile=self.profile, mounts=mounts,
            env={"CLAUDE_CONFIG_DIR": self.config_mount, **self.extra_env}, command=cmd,
            labels={"factory.node": node["id"]}, docker=self.docker)
        return self._exec(args, name, attempt)

    def _exec(self, args: list[str], name: str, attempt) -> TurnResult:
        stderr_path = attempt.dir / "stderr.log"
        timed_out = threading.Event()
        with open(attempt.dir / "log.jsonl", "wb") as log, open(stderr_path, "wb") as err:
            proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=err)

            def kill() -> None:
                subprocess.run([self.docker, "rm", "-f", name], capture_output=True)
                proc.kill()

            def on_timeout() -> None:
                timed_out.set()
                kill()

            timer = threading.Timer(self.timeout, on_timeout)
            timer.start()

            def tee():
                for line in proc.stdout:
                    log.write(line)
                    log.flush()
                    yield line

            def remember(sid: str) -> None:
                tmp = attempt.dir / ".session.json.tmp"
                tmp.write_text(json.dumps({"sessionId": sid}))
                os.replace(tmp, attempt.dir / "session.json")

            try:
                result = parse_stream(tee(), on_session=remember)
                proc.wait()
            except BaseException:
                kill()
                raise
            finally:
                timer.cancel()
                if proc.poll() is None:
                    kill()
        if timed_out.is_set():
            result.status, result.error = "error", f"timed out after {self.timeout:.0f}s"
        elif result.status == "error" and proc.returncode not in (0, None):
            tail = stderr_path.read_text(errors="replace")[-400:].strip()
            result.error = f"{result.error} (exit {proc.returncode}){': ' + tail if tail else ''}"
        return result

    @staticmethod
    def _to_result(res: TurnResult, attempt) -> AgentResult:
        if res.status == "done":
            return AgentResult(outputs=res.outputs, cost_usd=res.cost_usd, session_id=res.session_id, summary=res.summary)
        if res.status == "needs_input":
            raise NeedsInput(res.questions or ["(the agent asked for input without questions)"], res.session_id, res.summary, res.suggestions)
        if res.status == "blocked":
            raise AgentError(f"blocked: {res.summary}")
        if res.limited:
            raise UsageLimited(res.resets_at_iso, res.session_id)
        raise AgentError(res.error or "agent failed")
