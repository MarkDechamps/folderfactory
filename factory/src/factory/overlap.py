"""Will two tickets collide? Compare the files each unfinished ticket is expected to change (its plan) or has changed (its branch).

Two tickets that edit the same source files at the same time end in merge conflicts, which cost far more to repair than to avoid. This module
answers "which other tickets touch what I touch", so a person can be warned, or the later ticket can wait for the earlier one to merge."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .engine import TERMINAL, replay
from .runrecord import RunRecord, list_runs
from .workspace import HARDEN, _git_env

DOC_SUFFIXES = (".md", ".txt", ".rst", ".adoc")


def _norm(path: str) -> str:
    return path.strip().lstrip("./").replace("\\", "/")


def serious(path: str) -> bool:
    """Documentation conflicts are trivial to repair; everything else (code, tests, build files) is not."""
    p = _norm(path).lower()
    return bool(p) and not p.endswith(DOC_SUFFIXES) and not p.startswith("docs/")


def _touch(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    if a == b:
        return True
    return (a.endswith("/") and b.startswith(a)) or (b.endswith("/") and a.startswith(b))


def common_files(mine: list[str], theirs: list[str]) -> list[str]:
    return sorted({m for m in map(_norm, mine) if serious(m) and any(_touch(m, t) for t in theirs)})


def _changed(repo: Path, base: str) -> list[str]:
    r = subprocess.run(["git", *HARDEN, "diff", "--name-only", f"origin/{base}...HEAD"], cwd=repo, env=_git_env(), capture_output=True, text=True)
    return r.stdout.split() if r.returncode == 0 else []


def expected_files(rec: RunRecord) -> tuple[list[str], bool]:
    """What this ticket touches: the files its plan names plus, once there is a branch, the files it really changed. Second value: from real changes."""
    out = replay(rec.flow(), rec).outputs
    planned = [f for f in (out.get("plan") or {}).get("files", []) if isinstance(f, str)]
    ws = (out.get("setup") or {}).get("workspace") or {}
    actual = []
    if ws.get("repo") and Path(ws["repo"]).exists() and "implement" in out:
        actual = _changed(Path(ws["repo"]), ws.get("base", "main"))
    return sorted({*planned, *actual}), bool(actual)


def find_overlaps(root: Path, rec: RunRecord, mine: list[str], only_earlier: bool = False) -> list[dict]:
    """Other unfinished tickets that touch some of ``mine``. With ``only_earlier``, just those that were started before this one."""
    found = []
    for d in list_runs(Path(root)):
        other = RunRecord.load(d)
        if other.run["runId"] == rec.run["runId"] or other.run["status"] in TERMINAL or other.run["ticket"] == rec.run["ticket"]:
            continue
        if only_earlier and (other.run.get("createdAt") or "") >= (rec.run.get("createdAt") or ""):
            continue
        try:
            theirs, exact = expected_files(other)
        except Exception:  # noqa: BLE001 - one unreadable Run must not hide the others
            continue
        common = common_files(mine, theirs)
        if common:
            found.append({"ticket": other.run["ticket"], "runId": other.run["runId"], "status": other.run["status"], "files": common[:12],
                          "total": len(common), "fromChanges": exact})
    return found


def wait_enabled(rec: RunRecord) -> bool:
    """The person's setting: let a ticket wait for overlapping earlier tickets (kept next to the runs, in settings.json)."""
    try:
        return bool(json.loads((rec.dir.parents[2] / "settings.json").read_text("utf-8")).get("waitOnOverlap", False))
    except (OSError, ValueError, IndexError):
        return False
