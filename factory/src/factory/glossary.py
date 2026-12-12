"""The domain language: parse GLOSSARY.md / CONTEXT.md files into entries the web server can serve.

Format (one entry per block; a leading ``# Title`` names the context)::

    # Context name

    **Term**:
    One-sentence definition.
    _Avoid_: Word, other word
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Callable

ENTRY = re.compile(r"^\*\*(?P<term>[^*]+)\*\*:[ \t]*\n(?P<body>.*?)(?=\n\s*\n\*\*|\n\s*\n#|\Z)", re.S | re.M)
AVOID = re.compile(r"^_Avoid_:\s*(?P<words>.+)$", re.M)
TITLE = re.compile(r"^#\s+(?P<title>.+)$", re.M)
GLOSSARY_FILES = {"CONTEXT.md", "GLOSSARY.md"}


def slug(term: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", term.lower()).strip("-")


def parse(text: str, context: str | None = None) -> list[dict]:
    """Entries ``{slug, term, definition, avoid, context}`` in file order. Text outside entries is ignored."""
    title = TITLE.search(text)
    context = context or (title["title"].strip() if title else "")
    out = []
    for m in ENTRY.finditer(text):
        body = m["body"].strip()
        avoid = AVOID.search(body)
        definition = AVOID.sub("", body).strip()
        words = [w.strip() for w in re.split(r",\s*", avoid["words"])] if avoid else []
        out.append({"slug": slug(m["term"]), "term": m["term"].strip(), "definition": definition,
                    "avoid": [w for w in words if w], "context": context})
    return out


def load(path: Path | None) -> list[dict]:
    try:
        return parse(Path(path).read_text("utf-8")) if path else []
    except OSError:
        return []


def _git(gitdir: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "--git-dir", str(gitdir), *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def load_git(gitdir: Path, ref: str) -> list[list[dict]]:
    """Every CONTEXT.md / GLOSSARY.md on ``ref`` of a (bare) repository, deepest folder first, so that the
    most specific context wins when two contexts define the same word."""
    listing = _git(gitdir, "ls-tree", "-r", "--name-only", ref)
    paths = sorted((p for p in (listing or "").splitlines() if p.rsplit("/", 1)[-1] in GLOSSARY_FILES),
                   key=lambda p: (-p.count("/"), p))
    return [parse(t) for t in (_git(gitdir, "show", f"{ref}:{p}") for p in paths) if t]


def merge(groups: list[list[dict]]) -> list[dict]:
    """One list from several glossaries in priority order. A word defined twice keeps both entries; the first one
    keeps the plain slug, later ones get their context appended, so every link stays unique."""
    seen: set[str] = set()
    out = []
    for group in groups:
        for e in group:
            s = e["slug"]
            if s in seen:
                s = f"{s}-{slug(e['context']) or 'other'}"
                while s in seen:
                    s += "-2"
            seen.add(s)
            out.append({**e, "slug": s})
    return out


Source = Callable[[], list[dict]]
