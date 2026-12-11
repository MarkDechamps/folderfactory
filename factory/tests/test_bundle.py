import json
import shutil
from pathlib import Path

from factory.bundle import check_bundle, validate_manifest
from factory.flow import validate_flow

DEMO = Path(__file__).parent.parent / "examples" / "demo-bundle"


def manifest(**kw):
    m = {"schemaVersion": 1, "name": "b", "bundleVersion": "1.0.0", "flow": "flow.json"}
    m.update(kw)
    return m


def test_valid_manifest():
    assert validate_manifest(manifest(parameters=[{"name": "build_cmd", "default": "mvn verify"}])).ok


def test_manifest_rejects_bad_version_and_param_name():
    assert not validate_manifest(manifest(bundleVersion="v1")).ok
    assert not validate_manifest(manifest(parameters=[{"name": "Build-Cmd"}])).ok


def test_manifest_requires_flow():
    m = manifest()
    del m["flow"]
    assert not validate_manifest(m).ok


def make_bundle(tmp_path, flow, **mkw):
    (tmp_path / "flow.json").write_text(json.dumps(flow))
    (tmp_path / "manifest.json").write_text(json.dumps(manifest(**mkw)))
    return tmp_path


def simple_flow(command=("true",), prompt="hi"):
    return {
        "schemaVersion": 1, "revision": 1, "name": "f", "edges": [],
        "nodes": [{"id": "a", "kind": "agent", "implementations": [
            {"type": "script", "command": list(command)}, {"type": "agent", "prompt": prompt}]}],
    }


def test_bundle_ok(tmp_path):
    assert check_bundle(make_bundle(tmp_path, simple_flow())).ok


def test_bundle_missing_manifest(tmp_path):
    r = check_bundle(tmp_path)
    assert not r.ok and "manifest.json" in r.format()


def test_bundle_flow_errors_are_surfaced(tmp_path):
    f = simple_flow()
    f["edges"] = [{"from": "a", "to": "zzz"}]
    r = check_bundle(make_bundle(tmp_path, f))
    assert not r.ok and "zzz" in r.format()


def test_undeclared_parameter_in_flow(tmp_path):
    b = make_bundle(tmp_path, simple_flow(prompt="run ${build_cmd}"))
    r = check_bundle(b)
    assert not r.ok and "build_cmd" in r.format()
    declared = make_bundle(tmp_path, simple_flow(prompt="run ${build_cmd}"),
                           parameters=[{"name": "build_cmd"}])
    assert check_bundle(declared).ok


def test_undeclared_secret_reference(tmp_path):
    f = simple_flow(prompt="use secret:github_token")
    assert not check_bundle(make_bundle(tmp_path, f)).ok
    assert check_bundle(make_bundle(tmp_path, f, secrets=["github_token"])).ok


def test_listed_script_must_exist(tmp_path):
    b = make_bundle(tmp_path, simple_flow(), scripts=["scripts/x.py"])
    assert not check_bundle(b).ok
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "x.py").write_text("")
    assert check_bundle(b).ok


def test_script_command_paths_must_be_listed(tmp_path):
    b = make_bundle(tmp_path, simple_flow(command=("python", "scripts/y.py")))
    r = check_bundle(b)
    assert not r.ok and "scripts/y.py" in r.format()


def test_flow_schema_version_must_match_manifest(tmp_path):
    b = make_bundle(tmp_path, simple_flow(), flowSchemaVersion=2)
    assert not check_bundle(b).ok


def test_demo_bundle_is_valid():
    r = check_bundle(DEMO)
    assert r.ok, r.format()


def test_demo_flow_is_a_real_pipeline():
    from factory.bundle import instantiate_bundle

    flow = instantiate_bundle(DEMO)
    assert validate_flow(flow).ok
    ids = [n["id"] for n in flow["nodes"]]
    for required in ["grill", "plan", "implement", "review", "open-pr", "follow-up"]:
        assert required in ids
    assert any(n["kind"] == "gate" for n in flow["nodes"])
    assert any(n["kind"] == "loop" for n in flow["nodes"])
