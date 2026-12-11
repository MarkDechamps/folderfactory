"""Catalogue of reusable node templates, expanded inline into a Flow (map ticket 06).

A flow node may say ``{"id": "grill", "use": "grill"}``; expansion deep-merges the node over the
template (dicts merge, lists and scalars replace) and records ``origin: catalogue/<name>``.
"""

from __future__ import annotations

import copy
import json
from importlib import resources
from typing import Any


class CatalogueError(Exception):
    pass


def _dir():
    return resources.files("factory.catalogue")


def available() -> list[str]:
    return sorted(p.name[:-5] for p in _dir().iterdir() if p.name.endswith(".json"))


def template(name: str) -> dict:
    p = _dir().joinpath(f"{name}.json")
    if not p.is_file():
        raise CatalogueError(f"no catalogue node named {name!r} (available: {', '.join(available())})")
    return json.loads(p.read_text("utf-8"))


def _merge(base: Any, over: Any) -> Any:
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for k, v in over.items():
            out[k] = _merge(base[k], v) if k in base else copy.deepcopy(v)
        return out
    return copy.deepcopy(over)


def expand_flow(flow: dict) -> dict:
    out = copy.deepcopy(flow)
    nodes = []
    for n in out["nodes"]:
        use = n.pop("use", None)
        if use:
            merged = _merge(template(use), n)
            merged["origin"] = f"catalogue/{use}"
            n = merged
        nodes.append(n)
    out["nodes"] = nodes
    return out
