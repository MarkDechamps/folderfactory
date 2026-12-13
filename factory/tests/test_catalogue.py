import json
from pathlib import Path

import pytest

from factory.bundle import instantiate_bundle
from factory.catalogue import CatalogueError, available, expand_flow
from factory.flow import validate_flow


def flow_with(*nodes, edges=()):
    return {"schemaVersion": 1, "revision": 1, "name": "t", "nodes": list(nodes), "edges": list(edges)}


def test_catalogue_lists_its_nodes():
    names = available()
    for n in ["setup", "grill", "plan", "approval", "test-first", "red-check", "test-review", "implement", "verify", "guard", "review",
              "open-pr", "follow-up", "merge", "retro", "loop"]:
        assert n in names


def test_use_expands_inline_and_records_origin():
    f = expand_flow(flow_with({"id": "grill", "use": "grill"}))
    n = f["nodes"][0]
    assert n["origin"] == "catalogue/grill" and "use" not in n
    assert n["kind"] == "agent" and n["implementations"][0]["type"] == "agent"


def test_overrides_win_and_dicts_merge():
    f = expand_flow(flow_with({"id": "gate1", "use": "approval", "settings": {"question": "Ship it?"}, "title": "Plan gate"}))
    n = f["nodes"][0]
    assert n["settings"]["question"] == "Ship it?" and n["title"] == "Plan gate" and n["kind"] == "gate"
    f = expand_flow(flow_with({"id": "i", "use": "implement", "implementations": [{"type": "agent", "prompt": "custom"}]}))
    assert f["nodes"][0]["implementations"] == [{"type": "agent", "prompt": "custom"}]  # lists are replaced, not merged


def test_unknown_template_is_a_clear_error():
    with pytest.raises(CatalogueError, match="no-such"):
        expand_flow(flow_with({"id": "x", "use": "no-such"}))


def test_nodes_without_use_pass_through_and_input_is_not_mutated():
    src = flow_with({"id": "a", "kind": "script", "implementations": [{"type": "script", "command": ["true"]}]})
    before = json.dumps(src)
    out = expand_flow(src)
    assert out["nodes"][0]["id"] == "a" and json.dumps(src) == before


def test_instantiate_bundle_substitutes_parameters(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({
        "schemaVersion": 1, "name": "b", "bundleVersion": "1.0.0", "flow": "flow.json",
        "parameters": [{"name": "review_model", "default": "m-default"}, {"name": "must", "required": True}]}))
    (tmp_path / "flow.json").write_text(json.dumps(flow_with(
        {"id": "r", "use": "review", "implementations": [{"type": "agent", "prompt": "p ${must}", "model": "${review_model}"}]})))
    with pytest.raises(ValueError, match="must"):
        instantiate_bundle(tmp_path, {})
    f = instantiate_bundle(tmp_path, {"must": "now"})
    impl = f["nodes"][0]["implementations"][0]
    assert impl["model"] == "m-default" and impl["prompt"] == "p now"
    f = instantiate_bundle(tmp_path, {"must": "x", "review_model": "other"})
    assert f["nodes"][0]["implementations"][0]["model"] == "other"
