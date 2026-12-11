"""Bundle manifest validation and whole-bundle checks."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .flow import Problem, ValidationResult, schema_problems, validate_flow

_PARAM = re.compile(r"\$\{([a-z][a-z0-9_]*)\}")
_SECRET = re.compile(r"\bsecret:([a-z][a-z0-9_]*)")
_SCRIPT_PATH = re.compile(r"^scripts/[\w./-]+$")


def validate_manifest(doc: Any) -> ValidationResult:
    return ValidationResult(schema_problems(doc, "manifest.schema.json"))


def _strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _load(path: Path, result: ValidationResult, what: str):
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        result.errors.append(Problem("missing-file", what, f"{path.name} not found in bundle"))
    except json.JSONDecodeError as e:
        result.errors.append(Problem("bad-json", what, f"{path.name} is not valid JSON: {e}"))
    return None


def check_bundle(root: Path) -> ValidationResult:
    root = Path(root)
    result = ValidationResult()
    manifest = _load(root / "manifest.json", result, "manifest")
    if manifest is None:
        return result
    mres = validate_manifest(manifest)
    result.errors.extend(Problem(p.code, f"manifest.{p.path}".rstrip("."), p.message) for p in mres.errors)
    if mres.errors:
        return result

    flow = _load(root / manifest["flow"], result, "flow")
    if flow is None:
        return result
    from .catalogue import CatalogueError, expand_flow

    try:
        expanded = expand_flow(flow) if isinstance(flow, dict) and isinstance(flow.get("nodes"), list) else flow
    except CatalogueError as e:
        result.errors.append(Problem("unknown-catalogue-node", "flow", str(e)))
        return result
    result.errors.extend(Problem(p.code, f"flow.{p.path}".rstrip("."), p.message)
                         for p in validate_flow(expanded).errors)
    flow = expanded

    want = manifest.get("flowSchemaVersion")
    if want is not None and isinstance(flow, dict) and flow.get("schemaVersion") != want:
        result.errors.append(Problem("schema-version", "manifest.flowSchemaVersion",
                                     f"manifest expects flow schemaVersion {want}, flow has {flow.get('schemaVersion')}"))

    declared_params = {p["name"] for p in manifest.get("parameters", [])}
    declared_secrets = set(manifest.get("secrets", []))
    listed_scripts = set(manifest.get("scripts", []))
    listed_skills = set(manifest.get("skills", []))
    for text in _strings(flow):
        for name in _PARAM.findall(text):
            if name not in declared_params:
                result.errors.append(Problem("undeclared-parameter", "flow", f"flow uses ${{{name}}} but the manifest does not declare it"))
        for name in _SECRET.findall(text):
            if name not in declared_secrets:
                result.errors.append(Problem("undeclared-secret", "flow", f"flow references secret:{name} but the manifest does not list it"))
    for node in flow.get("nodes", []) if isinstance(flow, dict) else []:
        for impl in node.get("implementations", []):
            if impl.get("type") == "script":
                for arg in impl["command"]:
                    if _SCRIPT_PATH.match(arg) and arg not in listed_scripts:
                        result.errors.append(Problem("unlisted-script", f"nodes.{node['id']}",
                                                     f"command uses {arg} which the manifest does not list under scripts"))
            for skill in impl.get("skills", []):
                if skill not in listed_skills:
                    result.errors.append(Problem("unlisted-skill", f"nodes.{node['id']}",
                                                 f"skill {skill} is not listed in the manifest"))
    for rel in sorted(listed_scripts | listed_skills):
        if not (root / rel).exists():
            result.errors.append(Problem("missing-file", "manifest", f"{rel} is listed but missing from the bundle"))
    return result


def _substitute(value: Any, params: dict[str, str]) -> Any:
    if isinstance(value, str):
        def sub(m):
            return params[m.group(1)] if m.group(1) in params else m.group(0)
        return _PARAM.sub(sub, value)
    if isinstance(value, dict):
        return {k: _substitute(v, params) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, params) for v in value]
    return value


def instantiate_bundle(root: Path, values: dict[str, str] | None = None) -> dict:
    """Load a bundle's flow, expand catalogue nodes, fill parameters (defaults from the manifest)."""
    from .catalogue import expand_flow

    root = Path(root)
    manifest = json.loads((root / "manifest.json").read_text("utf-8"))
    params = {}
    for p in manifest.get("parameters", []):
        if values and p["name"] in values:
            params[p["name"]] = values[p["name"]]
        elif "default" in p:
            params[p["name"]] = p["default"]
        elif p.get("required"):
            raise ValueError(f"bundle parameter {p['name']!r} is required")
    flow = json.loads((root / manifest["flow"]).read_text("utf-8"))
    return _substitute(expand_flow(flow), params)
