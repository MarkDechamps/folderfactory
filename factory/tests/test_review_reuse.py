"""A review that would read exactly what an earlier review of the Run passed is not run again (no container, no cost)."""

import subprocess
from pathlib import Path

from factory.container_agent import ContainerAgent
from factory.runrecord import Fs, RunRecord
from factory.stream import TurnResult

from helpers import agent_impl, flow, node


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)


def _setup(tmp_path, verdicts):
    ws = tmp_path / "ws"
    ws.mkdir()
    _git(ws, "init", "-q", "-b", "main")
    (ws / "a.txt").write_text("1")
    _git(ws, "add", "-A")
    _git(ws, "commit", "-qm", "base")
    _git(ws, "checkout", "-qb", "factory/x")
    impl = {**agent_impl("review it"), "reuseWhenUnchanged": True}
    n = node("review", "agent", impls=[impl], outputs={"verdict": {"enum": ["pass", "fail"]}})
    rec = RunRecord.create(tmp_path / "runs", ticket="t", run_id="r1", flow=flow([n], []), fs=Fs(fsync=False), workspace=str(ws))
    agent = ContainerAgent.__new__(ContainerAgent)
    agent.lessons_path, agent.test_scope, agent.skills_dir = None, None, None
    calls = []
    agent._once = lambda *a, **k: calls.append(1) or TurnResult(status="done", outputs={"verdict": verdicts[len(calls) - 1]}, cost_usd=0.3)
    inputs = {"workspace": {"repo": str(ws), "base": "main"}, "plan": "p"}

    def review(inp=None):
        att = rec.start_attempt("review", implementation="agent")
        res = agent.run(n, impl, inp or inputs, att)
        rec.finish_attempt(att, "succeeded", outputs=res.outputs, costUsd=res.cost_usd)
        return res

    return ws, review, calls, inputs


def test_an_unchanged_branch_keeps_the_passed_review(tmp_path):
    ws, review, calls, inputs = _setup(tmp_path, ["pass", "pass", "pass"])
    assert review().cost_usd == 0.3 and len(calls) == 1
    again = review()  # the fix round made no commit
    assert again.outputs == {"verdict": "pass"} and again.cost_usd == 0.0 and len(calls) == 1
    (ws / "a.txt").write_text("2")
    _git(ws, "commit", "-qam", "a real change")
    assert review().cost_usd == 0.3 and len(calls) == 2  # new code: reviewed again
    review({**inputs, "plan": "a new plan"})
    assert len(calls) == 3  # other inputs: reviewed again


def test_a_failed_review_is_never_reused(tmp_path):
    ws, review, calls, inputs = _setup(tmp_path, ["fail", "pass"])
    review()
    assert review().outputs == {"verdict": "pass"} and len(calls) == 2
