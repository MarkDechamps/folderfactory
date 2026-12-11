import copy

import pytest

from factory.flow import validate_flow

STR = {"type": "string"}


def node(id, kind="script", **kw):
    n = {"id": id, "kind": kind}
    if kind == "script":
        n["implementations"] = [{"type": "script", "command": ["true"]}]
    if kind == "agent":
        n["implementations"] = [{"type": "agent", "prompt": "do it"}]
    n.update(kw)
    return n


def flow(nodes, edges=(), **kw):
    f = {"schemaVersion": 1, "revision": 1, "name": "t", "nodes": nodes, "edges": list(edges)}
    f.update(kw)
    return f


def codes(result):
    return {e.code for e in result.errors}


def test_minimal_flow_is_valid():
    r = validate_flow(flow([node("a")]))
    assert r.ok, r.errors


def test_missing_required_field_reports_path():
    f = flow([node("a")])
    del f["revision"]
    r = validate_flow(f)
    assert not r.ok
    assert "schema" in codes(r)
    assert any("revision" in e.message for e in r.errors)


def test_wrong_schema_version():
    r = validate_flow(flow([node("a")], schemaVersion=2))
    assert not r.ok and "schema" in codes(r)


def test_duplicate_node_ids():
    r = validate_flow(flow([node("a"), node("a")]))
    assert "duplicate-node" in codes(r)


def test_edge_to_unknown_node():
    r = validate_flow(flow([node("a")], [{"from": "a", "to": "ghost"}]))
    assert "unknown-node" in codes(r)
    assert any("ghost" in e.message for e in r.errors)


def test_agent_node_needs_implementation():
    n = {"id": "a", "kind": "agent"}
    r = validate_flow(flow([n]))
    assert not r.ok and "schema" in codes(r)


def test_implementation_must_be_known_type():
    n = node("a", implementations=[{"type": "magic"}])
    assert not validate_flow(flow([n])).ok


def test_script_then_agent_fallback_is_allowed():
    n = node(
        "a",
        "agent",
        implementations=[
            {"type": "script", "command": ["python", "x.py"]},
            {"type": "agent", "prompt": "fallback"},
        ],
    )
    assert validate_flow(flow([n])).ok


def test_bind_must_reference_declared_ports():
    a = node("a", outputs={"result": STR})
    b = node("b", inputs={"text": STR})
    good = flow([a, b], [{"from": "a", "to": "b", "bind": [{"output": "result", "input": "text"}]}])
    assert validate_flow(good).ok
    bad = copy.deepcopy(good)
    bad["edges"][0]["bind"][0]["output"] = "nope"
    assert "unknown-port" in codes(validate_flow(bad))
    bad = copy.deepcopy(good)
    bad["edges"][0]["bind"][0]["input"] = "nope"
    assert "unknown-port" in codes(validate_flow(bad))


def test_bound_port_schemas_must_be_compatible():
    a = node("a", outputs={"result": {"type": "integer"}})
    b = node("b", inputs={"text": {"type": "string"}})
    f = flow([a, b], [{"from": "a", "to": "b", "bind": [{"output": "result", "input": "text"}]}])
    assert "port-type-mismatch" in codes(validate_flow(f))


def test_condition_output_must_exist_on_source():
    a = node("a", outputs={"verdict": STR})
    b = node("b")
    ok = flow([a, b], [{"from": "a", "to": "b", "when": {"output": "verdict", "op": "eq", "value": "pass"}}])
    assert validate_flow(ok).ok
    bad = copy.deepcopy(ok)
    bad["edges"][0]["when"]["output"] = "other"
    assert "unknown-port" in codes(validate_flow(bad))


def test_route_condition_is_allowed_without_ports():
    f = flow([node("a"), node("b")], [{"from": "a", "to": "b", "when": {"route": "retry"}}])
    assert validate_flow(f).ok


def test_unknown_operator_rejected():
    f = flow([node("a"), node("b")], [{"from": "a", "to": "b", "when": {"output": "x", "op": "regex", "value": "."}}])
    assert not validate_flow(f).ok


def test_cycle_without_loop_node_is_rejected():
    f = flow([node("a"), node("b")], [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}])
    r = validate_flow(f)
    assert "cycle-without-loop" in codes(r)


def test_cycle_through_loop_node_is_allowed():
    loop = node("fix", "loop", maxAttempts=3)
    f = flow(
        [node("start"), node("test"), loop],
        [{"from": "start", "to": "test"}, {"from": "test", "to": "fix"}, {"from": "fix", "to": "test"}],
    )
    assert validate_flow(f).ok


def test_loop_requires_attempt_limit():
    n = {"id": "l", "kind": "loop"}
    assert not validate_flow(flow([n])).ok


def test_self_edge_is_a_cycle():
    f = flow([node("a")], [{"from": "a", "to": "a"}])
    assert "cycle-without-loop" in codes(validate_flow(f))


def test_unreachable_node_is_an_error():
    # b has no incoming edge and a also has none: two entry points are fine,
    # but a node that only exists in a cycle with no entry is unreachable.
    loop = node("l", "loop", maxAttempts=2)
    f = flow([node("a"), node("x"), loop], [{"from": "x", "to": "l"}, {"from": "l", "to": "x"}])
    r = validate_flow(f)
    # a is an entry; x/l only reachable from each other
    assert "unreachable" in codes(r)


def test_errors_are_readable_strings():
    r = validate_flow(flow([node("a")], [{"from": "a", "to": "ghost"}]))
    text = r.format()
    assert "edges[0]" in text and "ghost" in text


def test_non_object_input():
    r = validate_flow([])
    assert not r.ok


def test_builtin_implementation_is_valid():
    n = {"id": "a", "kind": "script", "implementations": [{"type": "builtin", "name": "run-tests", "params": {"x": 1}}]}
    assert validate_flow(flow([n])).ok
    bad = {"id": "a", "kind": "script", "implementations": [{"type": "builtin"}]}
    assert not validate_flow(flow([bad])).ok
