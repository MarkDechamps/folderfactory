"""Shared builders for engine tests."""

import sys

PY = sys.executable


def script_impl(code, **kw):
    return {"type": "script", "command": [PY, "-c", code], **kw}


def agent_impl(prompt="p", **kw):
    return {"type": "agent", "prompt": prompt, **kw}


def node(id, kind="script", impls=None, outputs=None, inputs=None, **kw):
    n = {"id": id, "kind": kind}
    if impls is not None:
        n["implementations"] = impls
    if outputs is not None:
        n["outputs"] = outputs
    if inputs is not None:
        n["inputs"] = inputs
    n.update(kw)
    return n


def flow(nodes, edges):
    return {"schemaVersion": 1, "revision": 1, "name": "t", "nodes": nodes, "edges": edges}


# A script that prints fixed JSON outputs, ignoring stdin.
def emit(**outputs):
    import json

    return script_impl(f"import json,sys; sys.stdin.read(); print(json.dumps({json.dumps(outputs)}))")


ECHO_INPUTS = script_impl("import json,sys; d=json.load(sys.stdin); print(json.dumps({'seen': d['inputs']}))")
