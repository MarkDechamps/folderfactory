import json
from pathlib import Path

from factory.stream import parse_stream

FIX = Path(__file__).parent / "fixtures" / "stream_done.jsonl"


def lines(*events):
    return [json.dumps(e) for e in events]


INIT = {"type": "system", "subtype": "init", "session_id": "s-1"}


def result(**kw):
    base = {"type": "result", "subtype": "success", "is_error": False, "terminal_reason": "completed",
            "session_id": "s-1", "total_cost_usd": 0.01}
    base.update(kw)
    return base


def test_real_captured_stream_is_parsed():
    seen = []
    r = parse_stream(FIX.read_text().splitlines(), on_session=seen.append)
    assert r.status == "done"
    assert r.outputs == {"x": "1"} and r.summary == "Done"
    assert r.session_id == "e969c054-18c7-49cd-88cb-34b1e668c4c4"
    assert seen == [r.session_id]
    assert r.cost_usd > 0
    assert r.windows["five_hour"]["utilization"] == 0.06
    assert r.windows["seven_day"]["utilization"] == 0.44
    assert not r.limited


def test_needs_input():
    r = parse_stream(lines(INIT, result(structured_output={"status": "needs_input", "questions": ["Which db?"], "summary": "s"})))
    assert r.status == "needs_input" and r.questions == ["Which db?"]


def test_blocked():
    r = parse_stream(lines(INIT, result(structured_output={"status": "blocked", "summary": "no access"})))
    assert r.status == "blocked" and r.summary == "no access"


def test_budget_exhausted_is_an_error_with_reason():
    r = parse_stream(lines(INIT, result(subtype="error_max_budget_usd", is_error=True, terminal_reason="budget_exhausted", result=None)))
    assert r.status == "error" and "budget_exhausted" in r.error


def test_max_turns_is_an_error():
    r = parse_stream(lines(INIT, result(subtype="error_max_turns", is_error=True, terminal_reason="max_turns")))
    assert r.status == "error" and "max_turns" in r.error


def test_stream_without_result_is_an_error_but_keeps_session():
    r = parse_stream(lines(INIT))
    assert r.status == "error" and "no result" in r.error and r.session_id == "s-1"


def test_missing_structured_output_is_an_error():
    r = parse_stream(lines(INIT, result(result="plain text")))
    assert r.status == "error" and "structured" in r.error


def test_rejected_rate_limit_marks_limited_with_reset():
    rl = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "rateLimitType": "five_hour", "resetsAt": 1797000600,
          "unifiedWindows": {"five_hour": {"utilization": 1.0, "resetsAt": 1797000600, "status": "rejected"}}}}
    r = parse_stream(lines(INIT, rl, result(is_error=True, subtype="error_during_execution", terminal_reason="api_error")))
    assert r.limited and r.resets_at == 1797000600


def test_garbage_lines_are_skipped():
    r = parse_stream(["not json", ""] + lines(INIT, result(structured_output={"status": "done", "outputs": {}})))
    assert r.status == "done"


def test_needs_input_carries_a_suggestion_per_question():
    out = {"status": "needs_input", "outputs": {}, "questions": ["Which db?", "Which port?"],
           "suggestions": [{"answer": "postgres", "why": "pom.xml already has it"}]}
    r = parse_stream(lines(INIT, result(structured_output=out)))
    assert r.status == "needs_input" and r.suggestions == [{"answer": "postgres", "why": "pom.xml already has it", "options": []}]


def test_suggestion_options_are_kept_and_capped_at_four():
    out = {"status": "needs_input", "outputs": {}, "questions": ["Which?"],
           "suggestions": [{"answer": "a", "why": "w", "options": ["a", "b", "c", "d", "e"]}]}
    r = parse_stream(lines(INIT, result(structured_output=out)))
    assert r.suggestions[0]["options"] == ["a", "b", "c", "d"]
