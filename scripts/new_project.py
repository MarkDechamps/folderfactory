#!/usr/bin/env python3
"""Ask the questions a Factory project.json needs and write it (standard library only, so it runs before factory/.venv exists).

    python3 scripts/new_project.py OUT.json [--name NAME]

Every question has a default in [brackets]; Enter keeps it. Nothing is written until the result is shown and confirmed.
The required fields are those of factory/src/factory/runtime.py (REQUIRED); see factory/examples/project.example.json.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[1] / "factory"

# Defaults per kind of project: test command, JUnit report glob, agent and runner image, domains the sandbox may reach.
KINDS = {
    "java": {
        "label": "Java / Maven (Maven wrapper ./mvnw)",
        "testCommand": "./mvnw -B verify",
        "junitGlob": "target/surefire-reports/TEST-*.xml",
        "agentImage": "fx-java-agent:dev",
        "runnerImage": "fx-java-runner:dev",
        "allowDomains": "repo.maven.apache.org",
    },
    "python": {
        "label": "Python / pytest",
        "testCommand": "python -m pytest -q --junitxml=test-results/junit.xml",
        "junitGlob": "test-results/*.xml",
        "agentImage": "fx-agent:spike",
        "runnerImage": "fx-pytest:spike",
        "allowDomains": "",
    },
    "other": {
        "label": "something else (you give the test command and images)",
        "testCommand": "",
        "junitGlob": "",
        "agentImage": "fx-agent:spike",
        "runnerImage": "",
        "allowDomains": "",
    },
}


def ask(question: str, default: str = "", check=None) -> str:
    """Ask until the answer passes ``check`` (a function returning an error message or None). Enter keeps the default."""
    while True:
        try:
            raw = input(f"  {question}" + (f" [{default}]" if default else "") + ": ").strip()
        except EOFError:
            print("\nCancelled.", file=sys.stderr)
            sys.exit(1)
        value = raw or default
        error = "an answer is needed" if not value else (check(value) if check else None)
        if not error:
            return value
        print(f"    {error}")


def choose(question: str, options: dict[str, str], default: str) -> str:
    keys = list(options)
    for i, k in enumerate(keys, 1):
        print(f"    {i}. {options[k]}")
    pick = ask(question, str(keys.index(default) + 1),
               lambda v: None if v.isdigit() and 1 <= int(v) <= len(keys) else f"pick 1 to {len(keys)}")
    return keys[int(pick) - 1]


def yes(question: str, default: bool = True) -> bool:
    return ask(question + " (y/n)", "y" if default else "n", lambda v: None if v.lower() in ("y", "n", "yes", "no") else "y or n")[0] == "y"


def main() -> int:
    args = sys.argv[1:]
    if not args or args[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(args[0]).expanduser()
    name_default = args[args.index("--name") + 1] if "--name" in args else out.parent.name

    print(f"New project file: {out}")
    name = ask("Project name (short, used for folders and containers)", name_default,
               lambda v: None if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", v) else "letters, digits, - and _ only")
    github = ask("GitHub repository where pull requests go (OWNER/REPO)", "",
                 lambda v: None if re.fullmatch(r"[\w.-]+/[\w.-]+", v) else "write it as OWNER/REPO")
    base = ask("Base branch", "main")
    repo_url = ask("Clone URL of that repository", f"https://github.com/{github}.git")

    print("  Where do the tickets live?")
    tracker = choose("Tracker", {"github": "GitHub issues of that repository", "jira": "Jira"}, "github")
    tracker_conf = None
    if tracker == "jira":
        site = ask("Jira site (e.g. https://example.atlassian.net)", "",
                   lambda v: None if v.startswith("https://") else "start with https://")
        key = ask("Jira project key (e.g. ABC)", "", lambda v: None if re.fullmatch(r"[A-Z][A-Z0-9_]*", v) else "capital letters, e.g. ABC")
        tracker_conf = {"kind": "jira", "site": site.rstrip("/"), "project": key}

    print("  What kind of project is it?")
    kind = KINDS[choose("Kind", {k: v["label"] for k, v in KINDS.items()}, "java")]

    def splits(v: str):
        try:
            return None if shlex.split(v) else "an answer is needed"
        except ValueError as e:
            return f"cannot read it as a command: {e}"

    test_cmd = shlex.split(ask("Test command (run in the repository root)", kind["testCommand"], splits))
    junit = ask("JUnit XML reports, a glob relative to the repository", kind["junitGlob"])
    agent_image = ask("Agent image (Claude Code)", kind["agentImage"])
    runner_image = ask("Runner image (has your build tools)", kind["runnerImage"])
    domains = ask("Extra domains the sandbox may reach, comma separated (Enter for none)", kind["allowDomains"] or "-")
    domains = [] if domains.strip() == "-" else [d.strip() for d in domains.split(",") if d.strip()]

    bundles = sorted(p.name for p in (FACTORY / "examples").iterdir() if (p / "manifest.json").exists() and p.name != "tech-debt-bundle")
    bundle_default = str(FACTORY / "examples" / ("demo-bundle" if "demo-bundle" in bundles else bundles[0]))
    bundle = ask("Flow bundle (a folder with manifest.json)", bundle_default,
                 lambda v: None if (Path(v).expanduser() / "manifest.json").exists() else "no manifest.json in that folder")

    def not_windows(v: str):
        return "must be on the WSL filesystem, not under /mnt" if str(Path(v).expanduser().resolve()).startswith("/mnt/") else None

    data_dir = ask("Data folder (runs, caches, settings)", f"~/.factory/{name}", not_windows)

    doc: dict = {"name": name, "github": github, "bundle": str(Path(bundle).expanduser().resolve()), "baseBranch": base,
                 "repos": {"app": {"url": repo_url, "role": "change"}}, "testCommand": test_cmd}
    if junit:
        doc["junitGlob"] = junit
    doc.update({"agentImage": agent_image, "runnerImage": runner_image, "dataDir": data_dir})
    if domains:
        doc["allowDomains"] = domains
    if tracker_conf:
        doc["tracker"] = tracker_conf

    text = json.dumps(doc, indent=2) + "\n"
    print("\n" + text)
    if out.exists() and out.stat().st_size and not yes(f"{out} already has content. Replace it?", False):
        print("Nothing written.")
        return 1
    if not yes(f"Write this to {out}?"):
        print("Nothing written.")
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, "utf-8")
    print(f"Written. Other settings (maven servers, warmCommand, glossary...) can be added by hand; see factory/README.md.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
