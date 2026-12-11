"""Project configuration and the glue that turns components into a running factory (map ticket 26 prep)."""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .bundle import check_bundle, instantiate_bundle
from .github import GitHub, GitHubError
from .runrecord import Fs, RunRecord

REQUIRED = ["name", "github", "bundle", "repos", "testCommand", "agentImage", "runnerImage", "dataDir"]


@dataclass
class Project:
    doc: dict
    path: Path

    @property
    def name(self) -> str:
        return self.doc["name"]

    @property
    def data_dir(self) -> Path:
        return Path(self.doc["dataDir"]).expanduser()

    @property
    def runs_dir(self) -> Path:
        return self.data_dir / "runs"

    @property
    def bundle_dir(self) -> Path:
        return (self.path.parent / self.doc["bundle"]).resolve()

    def public_inputs(self) -> dict:
        """What goes into a Run record: project facts only, never credentials."""
        keep = ("repos", "testCommand", "junitGlob", "baseBranch")
        return {k: self.doc[k] for k in keep if k in self.doc}


def load_project(path: Path) -> Project:
    path = Path(path)
    doc = json.loads(path.read_text("utf-8"))
    for key in REQUIRED:
        if key not in doc:
            raise ValueError(f"{path}: missing required field {key!r}")
    if str(Path(doc["dataDir"]).expanduser().resolve()).startswith("/mnt/"):
        raise ValueError(f"{path}: dataDir must be on the WSL filesystem, not under /mnt (Windows drives)")
    return Project(doc, path)


def github_for(project: Project) -> GitHub:
    token = os.environ.get("FACTORY_GITHUB_TOKEN")
    if not token:
        raise RuntimeError("FACTORY_GITHUB_TOKEN is not set (a fine-grained token with Issues, Pull requests and Contents write)")
    return GitHub(project.doc["github"], token, api=project.doc.get("githubApi", "https://api.github.com"))


def enqueue(project: Project, issue: int, run_id: str | None = None) -> Path:
    try:
        data = github_for(project).get_issue(issue)
    except GitHubError as e:
        raise RuntimeError(f"cannot read issue {issue}: {e}") from None
    ticket = {"id": f"gh-{issue}", "number": issue, "title": data["title"], "body": data.get("body") or ""}
    flow = instantiate_bundle(project.bundle_dir)
    run_id = run_id or time.strftime("run-%Y%m%d-%H%M%S")
    rec = RunRecord.create(project.runs_dir, ticket=ticket["id"], run_id=run_id, flow=flow, fs=Fs(),
                           inputs={"ticket": ticket, "project": project.public_inputs()})
    return rec.dir


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


def _image_exists(image: str) -> bool:
    try:
        return subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=30).returncode == 0
    except Exception:
        return False


def doctor(project: Project, issue: int | None = None) -> list[Check]:
    out: list[Check] = []
    r = check_bundle(project.bundle_dir)
    out.append(Check("bundle", r.ok, "" if r.ok else r.format()))
    try:
        info = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], capture_output=True, text=True, timeout=30)
        out.append(Check("docker", info.returncode == 0, info.stdout.strip() or info.stderr.strip()[:120]))
    except Exception as e:
        out.append(Check("docker", False, str(e)))
    for key in ("agentImage", "runnerImage"):
        img = project.doc[key]
        out.append(Check(f"image {img}", _image_exists(img), "" if _image_exists(img) else "not found locally; build it first"))
    token = os.environ.get("FACTORY_GITHUB_TOKEN")
    out.append(Check("github token", bool(token), "" if token else "FACTORY_GITHUB_TOKEN is not set"))
    if token and issue is not None:
        try:
            github_for(project).get_issue(issue)
            out.append(Check(f"github issue {issue}", True))
        except GitHubError as e:
            out.append(Check(f"github issue {issue}", False, str(e)))
    key = os.environ.get("FACTORY_ANTHROPIC_API_KEY")
    out.append(Check("model credential", bool(key), "" if key else "FACTORY_ANTHROPIC_API_KEY is not set (the gateway holds it; agents never see it)"))
    return out


def build_worker(project: Project):
    """Assemble the real thing: sandbox network + gateway, container agents and runners, GitHub, built-ins."""
    from .builtins import Builtins, ContainerRunner, Services
    from .container_agent import ContainerAgent, remove_leftovers
    from .sandboxnet import SandboxNet
    from .server import Worker
    from .workspace import WorkspaceService

    gh = github_for(project)
    key = os.environ.get("FACTORY_ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("FACTORY_ANTHROPIC_API_KEY is not set")
    remove_leftovers()  # janitor: containers a dead engine left behind
    net = SandboxNet(project.name.lower(), image=project.doc["agentImage"], api_key=key,
                     allow=project.doc.get("allowDomains", []))
    profile = net.up()
    services = Services(workspaces=WorkspaceService(project.data_dir), runner=ContainerRunner(project.doc["runnerImage"]),
                        github=gh, token=os.environ["FACTORY_GITHUB_TOKEN"])
    agent = ContainerAgent(image=project.doc["agentImage"], profile=profile,
                           skills_dir=(project.bundle_dir / "skills") if (project.bundle_dir / "skills").exists() else None)
    worker = Worker(project.runs_dir, lambda: agent, builtins=Builtins(services))
    return worker, net.down
