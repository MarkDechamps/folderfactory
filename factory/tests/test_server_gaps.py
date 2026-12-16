"""Characterization tests for the parts of the server that had no direct tests: the merge-gate sweep, the merge check reasons,
worker settings persistence, the ask/answer error paths and issue dependency blocking. They pin today's behaviour so that the
logic can move out of the HTTP layer without changing what the person sees."""

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from factory.fakes import FakeAgent
from factory.runrecord import Fs, RunRecord
from factory.server import Worker, _due, create_app
from factory.usecases.merge import SweepMergeGates

from helpers import emit, flow, node
from test_server import _B, _Gh, _Intake, _merge_gate_client, ask_flow

S = {"type": "string"}
OBJ = {"type": "object"}


# ---- merge check: one reason per situation -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("pr, words", [
    ({"merged": True}, "already merged"),
    ({"state": "closed"}, "closed"),
    ({"draft": True}, "draft"),
    ({"mergeable": None}, "still checking"),
    ({"mergeable": True, "mergeable_state": "blocked"}, "blocks the merge (blocked)"),
    ({"mergeable": True, "mergeable_state": "behind"}, "blocks the merge (behind)"),
])
def test_merge_check_explains_why_a_pr_cannot_merge(tmp_path, pr, words):
    item = _merge_gate_client(tmp_path, _Gh(**pr)).get("/api/inbox").json()[0]
    assert item["merge"]["ok"] is False and words in item["merge"]["reason"]


def test_merge_check_survives_github_being_down(tmp_path):
    class Down:
        def get_pr(self, n):
            raise RuntimeError("502 bad gateway")

    item = _merge_gate_client(tmp_path, Down()).get("/api/inbox").json()[0]
    assert item["merge"] == {"ok": False, "reason": "Cannot ask GitHub: 502 bad gateway"}


def test_merge_check_asks_github_once_within_the_cache_window(tmp_path):
    class Counting(_Gh):
        calls = 0

        def get_pr(self, n):
            Counting.calls += 1
            return super().get_pr(n)

    client = _merge_gate_client(tmp_path, Counting())
    client.get("/api/inbox"); client.get("/api/inbox")
    assert Counting.calls == 1


def test_a_gate_without_a_pr_or_github_has_no_merge_verdict(tmp_path):
    f = flow([node("approve", "gate", outputs={"decision": {"enum": ["merge", "hold"]}}, settings={"question": "Merge?"})], [])
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-1", run_id="r1", flow=f, fs=Fs(fsync=False))
    worker = Worker(root, lambda: FakeAgent())
    worker.tick()
    assert TestClient(create_app(root, worker)).get("/api/inbox").json()[0]["merge"] is None


# ---- worker settings --------------------------------------------------------------------------------------------------------------------

def test_policy_switches_are_remembered_across_restarts(tmp_path):
    root, path = tmp_path / "runs", tmp_path / "data" / "settings.json"
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent(), settings_path=path)))
    got = client.post("/api/settings", json={"autoMerge": True, "waitOnOverlap": True}).json()
    assert got["autoMerge"] is True and got["waitOnOverlap"] is True
    again = Worker(root, lambda: FakeAgent(), settings_path=path)
    assert (again.auto_merge, again.wait_on_overlap, again.max_workers) == (True, True, 3)


def test_unreadable_settings_fall_back_to_the_defaults(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not json", "utf-8")
    w = Worker(tmp_path / "runs", lambda: FakeAgent(), settings_path=path)
    assert (w.max_workers, w.auto_merge, w.wait_on_overlap) == (3, False, False)


def test_worker_limit_is_clamped_and_settings_report_the_queue(tmp_path):
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-1", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    w = Worker(root, lambda: FakeAgent(), max_workers=99)
    assert w.max_workers == Worker.MAX_LIMIT
    s = TestClient(create_app(root, w)).get("/api/settings").json()
    assert s["queued"] == 1 and s["working"] == 0 and s["limit"] == Worker.MAX_LIMIT


def test_due_treats_missing_or_unreadable_times_as_due():
    assert _due(None) and _due("garbage") and _due("2000-01-01T00:00:00Z")
    assert not _due("2999-01-01T00:00:00Z")


# ---- sweep of waiting merge gates -------------------------------------------------------------------------------------------------------

def _sweep_env(tmp_path, gh, *, verdicts=("pass", "pass", "pass"), follow="ready", choices=("merge", "changes", "hold"), repo="/nowhere", seen=()):
    f = flow(
        [node("setup", impls=[emit(workspace={"repo": repo, "base": "main"})], outputs={"workspace": OBJ}),
         node("open-pr", impls=[emit(prNumber=7, headSha="abc")], outputs={"prNumber": {"type": "integer"}, "headSha": S}),
         node("red-check", impls=[emit(redSha="r1")], outputs={"redSha": S}),
         node("verify", impls=[emit(verdict=verdicts[0])], outputs={"verdict": S}),
         node("guard", impls=[emit(verdict=verdicts[1])], outputs={"verdict": S}),
         node("review", impls=[emit(verdict=verdicts[2])], outputs={"verdict": S}),
         node("follow-up", impls=[emit(state=follow, seenRemarks=list(seen))], outputs={"state": S}),
         node("merge-approval", "gate", outputs={"decision": {"enum": list(choices)}, "reason": {"type": "string", "x-optional": True}}, settings={"question": "Merge?"})],
        [{"from": a, "to": b} for a, b in zip(["setup", "open-pr", "red-check", "verify", "guard", "review", "follow-up"],
                                              ["open-pr", "red-check", "verify", "guard", "review", "follow-up", "merge-approval"])],
    )
    root = tmp_path / "runs"
    rec = RunRecord.create(root, ticket="gh-1", run_id="r1", flow=f, fs=Fs(fsync=False))
    worker = Worker(root, lambda: FakeAgent(), builtins=_B(gh))
    worker.tick()
    assert RunRecord.load(rec.dir).run["status"] == "waiting_gate"
    return worker, rec


def _gate(rec):
    return json.loads(next((rec.dir / "gates").glob("*.json")).read_text("utf-8"))


@pytest.fixture
def no_risky_files(monkeypatch):
    monkeypatch.setattr("factory.usecases.merge.diff_summary", lambda *a, **k: {"flagged": False, "files": []})


def test_sweep_without_github_does_nothing(tmp_path):
    worker, rec = _sweep_env(tmp_path, _Gh())
    worker.builtins = None
    assert worker.auto_merge_ready() == 0


def test_sweep_leaves_a_clean_pr_alone_when_auto_merge_is_off(tmp_path, no_risky_files):
    worker, rec = _sweep_env(tmp_path, _Gh())
    assert worker.auto_merge_ready() == 0 and _gate(rec)["status"] == "open"


def test_sweep_merges_a_provably_safe_pr_when_auto_merge_is_on(tmp_path, no_risky_files):
    worker, rec = _sweep_env(tmp_path, _Gh())
    worker.set_auto_merge(True)
    assert worker.auto_merge_ready() == 1
    g = _gate(rec)
    assert g["status"] != "open" and RunRecord.load(rec.dir).run["status"] == "queued"


@pytest.mark.parametrize("kw, gh", [
    ({"verdicts": ("pass", "fail", "pass")}, {}),                          # guard failed
    ({"follow": "waiting"}, {}),                                          # CI not ready
    ({}, {"mergeable_state": "unstable"}),                                # GitHub does not say clean
    ({}, {"mergeable": None}),                                            # GitHub still checking
    ({}, {"draft": True}),                                                # a draft
    ({}, {"head": {"sha": "other"}}),                                     # the branch moved after review
    ({"choices": ("hold", "changes")}, {}),                               # this gate does not offer merge
])
def test_sweep_never_merges_what_is_not_proven(tmp_path, no_risky_files, kw, gh):
    worker, rec = _sweep_env(tmp_path, _Gh(**gh), **kw)
    worker.set_auto_merge(True)
    assert worker.auto_merge_ready() == 0 and _gate(rec)["status"] == "open"


def test_sweep_leaves_risky_changes_to_a_person(tmp_path, monkeypatch):
    monkeypatch.setattr("factory.usecases.merge.diff_summary", lambda *a, **k: {"flagged": True, "files": [{"name": ".github/ci.yml", "flags": ["ci"]}]})
    worker, rec = _sweep_env(tmp_path, _Gh())
    worker.set_auto_merge(True)
    assert worker.auto_merge_ready() == 0 and _gate(rec)["status"] == "open"


def test_sweep_sends_a_conflicting_pr_back_to_the_fix_loop_even_with_auto_merge_off(tmp_path):
    worker, rec = _sweep_env(tmp_path, _Gh(mergeable=False, mergeable_state="dirty"))
    assert worker.auto_merge_ready() == 1
    answered = _gate(rec)
    assert answered["status"] == "answered" and answered["answer"]["decision"] == "changes"
    reason = answered["answer"]["reason"]
    assert "merge conflicts with `main`" in reason
    assert "could not refresh origin/main" in reason  # the repo path does not exist here; the agent is still told to try


def test_sweep_cannot_send_back_a_conflict_when_the_gate_has_no_changes_choice(tmp_path):
    worker, rec = _sweep_env(tmp_path, _Gh(mergeable=False, mergeable_state="dirty"), choices=("merge", "hold"))
    assert worker.auto_merge_ready() == 0 and _gate(rec)["status"] == "open"


def test_sweep_skips_a_run_it_cannot_read_and_goes_on(tmp_path, no_risky_files, capsys):
    worker, rec = _sweep_env(tmp_path, _Gh())
    worker.set_auto_merge(True)

    class Boom(_Gh):
        def get_pr(self, n):
            raise RuntimeError("rate limited")

    worker.builtins = _B(Boom())
    assert worker.auto_merge_ready() == 0
    assert "merge-gate sweep skipped" in capsys.readouterr().out


# ---- inbox answer and ask error paths ------------------------------------------------------------------------------------------------

@pytest.fixture
def waiting(tmp_path):
    from factory.agent import NeedsInput
    agent = FakeAgent({"grill": [NeedsInput(["Which database?"], session_id="s1")]})
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-12", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    worker = Worker(root, lambda: agent)
    worker.tick()
    client = TestClient(create_app(root, worker))
    item = client.get("/api/inbox").json()[0]
    return client, agent, f"/api/inbox/gh-12/r1/{item['gateId']}"


def test_an_input_item_refuses_outputs_and_a_gate_refuses_answers(waiting):
    client, agent, url = waiting
    r = client.post(url + "/answer", json={"outputs": {"x": 1}})
    assert r.status_code == 422 and "answers" in r.json()["detail"]


def test_answering_a_missing_item_is_a_404(waiting):
    client, agent, url = waiting
    assert client.post("/api/inbox/gh-12/r1/nope/answer", json={"answers": ["a"]}).status_code == 404
    assert client.post("/api/inbox/gh-12/r1/nope/ask", json={"question": "why"}).status_code == 404


def test_ask_rejects_a_very_long_question_and_reports_a_failing_ai(waiting):
    client, agent, url = waiting
    agent.ask = lambda run_id, prompt, **_: (_ for _ in ()).throw(RuntimeError("model overloaded"))
    assert client.post(url + "/ask", json={"question": "x" * 2001}).status_code == 422
    r = client.post(url + "/ask", json={"question": "why?"})
    assert r.status_code == 502 and "model overloaded" in r.json()["detail"]


# ---- stop and resume ----------------------------------------------------------------------------------------------------------------

def test_stop_of_a_working_run_flags_it_and_kills_its_containers(tmp_path, monkeypatch):
    root = tmp_path / "runs"
    rec = RunRecord.create(root, ticket="gh-3", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    worker = Worker(root, lambda: FakeAgent())
    killed = []
    monkeypatch.setattr("factory.container_agent.remove_run_containers", killed.append)
    worker._active.add(str(rec.dir))
    client = TestClient(create_app(root, worker))
    assert client.post("/api/runs/gh-3/r1/stop").json() == {"status": "stopping"}
    assert killed == ["r1"] and str(rec.dir) in worker._cancel


def test_resume_refuses_a_run_that_is_not_failed_or_stopped(tmp_path):
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-3", run_id="r1", flow=ask_flow(), fs=Fs(fsync=False))
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent())))
    assert client.post("/api/runs/gh-3/r1/resume").status_code == 409
    assert client.post("/api/runs/gh-3/nope/resume").status_code == 404


# ---- issues and tech debt -------------------------------------------------------------------------------------------------------------

class _Issues(_Intake):
    def __init__(self, root, issues):
        super().__init__(root)
        self.issues = issues

    def list(self):
        return self.issues


def test_an_issue_that_waits_for_an_open_issue_cannot_be_picked(tmp_path):
    root = tmp_path / "runs"
    issues = [{"number": 1, "title": "base", "body": "", "labels": []},
              {"number": 2, "title": "next", "body": "This is blocked by #1 and also depends on #99", "labels": []}]
    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent()), intake=_Issues(root, issues)))
    r = client.post("/api/issues/2/pick")
    assert r.status_code == 409 and "#1" in r.json()["detail"] and "#99" not in r.json()["detail"]


def test_issue_listing_and_picking_report_github_failures(tmp_path):
    root = tmp_path / "runs"

    class Broken(_Intake):
        def list(self):
            raise RuntimeError("bad credentials")

    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent()), intake=Broken(root)))
    r = client.get("/api/issues")
    assert r.status_code == 502 and "bad credentials" in r.json()["detail"]

    class CannotPick(_Issues):
        def pick(self, number):
            raise RuntimeError("branch exists")

    c2 = TestClient(create_app(root, Worker(root, lambda: FakeAgent()),
                               intake=CannotPick(root, [{"number": 1, "title": "t", "body": "", "labels": []}])))
    r = c2.post("/api/issues/1/pick")
    assert r.status_code == 502 and "branch exists" in r.json()["detail"]
    assert c2.post("/api/issues/1/pick").status_code == 502  # a failed pick leaves no Run behind, so it can be tried again


def test_tech_debt_scan_reports_failures_and_allows_a_new_scan_after_the_old_one_ended(tmp_path):
    root = tmp_path / "runs"

    class Scout(_Intake):
        n = 0

        def scout(self):
            Scout.n += 1
            if Scout.n == 1:
                raise RuntimeError("no repo")
            return RunRecord.create(self.root, ticket=f"debt-{Scout.n}", run_id="rs", flow=ask_flow(), fs=Fs(fsync=False)).dir

    client = TestClient(create_app(root, Worker(root, lambda: FakeAgent()), intake=Scout(root)))
    assert client.post("/api/tech-debt").status_code == 502
    first = client.post("/api/tech-debt").json()
    RunRecord.load(root / first["ticket"] / first["runId"]).set_status("succeeded")
    assert client.post("/api/tech-debt").status_code == 200


# ---- glossary --------------------------------------------------------------------------------------------------------------------------

def test_glossary_comes_from_a_file_or_from_a_cached_callable(tmp_path):
    (tmp_path / "GLOSSARY.md").write_text("# G\n\n**Run**: one pass of a flow.\n", "utf-8")
    root = tmp_path / "runs"
    from_file = TestClient(create_app(root, Worker(root, lambda: FakeAgent()), glossary=tmp_path / "GLOSSARY.md"))
    assert isinstance(from_file.get("/api/glossary").json(), list)
    calls = []

    def source():
        calls.append(1)
        return [{"term": "Run", "definition": "x"}]

    cached = TestClient(create_app(root, Worker(root, lambda: FakeAgent()), glossary=source))
    assert cached.get("/api/glossary").json() == cached.get("/api/glossary").json() == [{"term": "Run", "definition": "x"}]
    assert len(calls) == 1


# ---- plan overlap and change summary in the inbox ---------------------------------------------------------------------------------------

def test_plan_gate_lists_other_tickets_that_touch_the_same_files(tmp_path, monkeypatch):
    f = flow([node("plan", impls=[emit(files=["src/A.java"])], outputs={"files": {"type": "array"}}),
              node("plan-approval", "gate", outputs={"decision": {"enum": ["approve"]}}, settings={"question": "Plan ok?"})],
             [{"from": "plan", "to": "plan-approval"}])
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-1", run_id="r1", flow=f, fs=Fs(fsync=False))
    worker = Worker(root, lambda: FakeAgent())
    worker.tick()
    seen = []
    monkeypatch.setattr("factory.overlap.find_overlaps", lambda root, rec, files: seen.append(files) or [{"ticket": "gh-2", "files": files}])
    item = TestClient(create_app(root, worker)).get("/api/inbox").json()[0]
    assert item["overlaps"] == [{"ticket": "gh-2", "files": ["src/A.java"]}] and seen == [["src/A.java"]]


def test_a_failing_overlap_lookup_does_not_break_the_inbox(tmp_path, monkeypatch):
    f = flow([node("plan", impls=[emit(files=["a.java"])], outputs={"files": {"type": "array"}}),
              node("plan-approval", "gate", outputs={"decision": {"enum": ["approve"]}}, settings={"question": "ok?"})],
             [{"from": "plan", "to": "plan-approval"}])
    root = tmp_path / "runs"
    RunRecord.create(root, ticket="gh-1", run_id="r1", flow=f, fs=Fs(fsync=False))
    worker = Worker(root, lambda: FakeAgent())
    worker.tick()
    monkeypatch.setattr("factory.overlap.find_overlaps", lambda *a: (_ for _ in ()).throw(RuntimeError("git gone")))
    assert TestClient(create_app(root, worker)).get("/api/inbox").json()[0]["overlaps"] is None


REMARK = {"id": "c9", "author": "alice", "url": "https://gh/c9", "body": "Use the glossary name.", "at": "2026-12-14T10:00:00Z", "state": None}
CHANGES = {"id": "r10", "author": "bob", "url": "https://gh/r10", "body": "Please rename it.", "at": "2026-12-14T10:05:00Z", "state": "CHANGES_REQUESTED"}


def test_sweep_sends_a_review_that_asks_for_changes_back_to_the_agent_with_the_whole_conversation(tmp_path, no_risky_files):
    gh = _Gh()
    gh.remarks = [REMARK, CHANGES]
    worker, rec = _sweep_env(tmp_path, gh)
    worker.set_auto_merge(True)
    assert worker.auto_merge_ready() == 1
    answer = _gate(rec)["answer"]
    assert answer["decision"] == "changes" and "@bob asked for changes" in answer["reason"] and "Use the glossary name." in answer["reason"]
    assert answer["reviewRemarks"] == [REMARK, CHANGES] and answer["seenRemarks"] == ["c9", "r10"]


def test_sweep_answers_a_remark_without_a_change_request_and_merges_only_after_the_answer(tmp_path, no_risky_files):
    gh = _Gh()
    gh.remarks = [REMARK]
    posted = []
    gh.upsert_comment = lambda n, marker, body: posted.append(body)
    go = threading.Event()

    def ask(run_id, prompt, workspace=None):
        go.wait(5)
        return '[{"id": "c9", "answer": "It already uses the glossary name."}]'

    worker, rec = _sweep_env(tmp_path, gh)
    worker.builtins = _B(gh, ask)
    worker.set_auto_merge(True)
    assert worker.auto_merge_ready() == 0 and _gate(rec)["status"] == "open"  # the answer is still being written: no merge
    assert worker.auto_merge_ready() == 0  # and a second sweep does not start a second answer
    go.set()
    for _ in range(100):
        if posted and not SweepMergeGates._answering:
            break
        time.sleep(0.05)
    assert len(posted) == 1 and "It already uses the glossary name." in posted[0]
    assert worker.auto_merge_ready() == 1 and _gate(rec)["answer"]["decision"] == "merge"


def test_sweep_does_not_send_back_a_remark_that_was_already_handled(tmp_path, no_risky_files):
    gh = _Gh()
    gh.remarks = [REMARK]
    worker, rec = _sweep_env(tmp_path, gh, seen=["c9"])
    worker.set_auto_merge(True)
    assert worker.auto_merge_ready() == 1 and _gate(rec)["answer"]["decision"] == "merge"


def test_sweep_sends_a_pr_whose_checks_went_red_back_with_what_they_reported(tmp_path, no_risky_files):
    gh = _Gh()
    gh.ci = {"state": "failure", "failed": ["Test results"], "details": "- OrderTest.java:31 OrderTest.rejectsZero: expected 400"}
    worker, rec = _sweep_env(tmp_path, gh)
    worker.set_auto_merge(True)
    assert worker.auto_merge_ready() == 1
    answer = _gate(rec)["answer"]
    assert answer["decision"] == "changes" and "OrderTest.rejectsZero: expected 400" in answer["reason"] and "by name" in answer["reason"]
