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

    def glossary_entries(self) -> list[dict]:
        """The domain language of this Project: the CONTEXT.md / GLOSSARY.md files of its change and reference
        repositories (read from the engine's cache clone, on the base branch), then the factory's own glossary."""
        from . import glossary as g

        groups: list[list[dict]] = []
        for name in self.doc.get("repos", {}):
            cache = self.data_dir / "cache" / f"{name}.git"
            if cache.exists():
                groups += g.load_git(cache, self.doc.get("baseBranch", "main"))
        groups.append(g.load(self.glossary_path))
        return g.merge(groups)

    @property
    def glossary_path(self) -> Path:
        """The project's own `glossary` file if set, else the factory's GLOSSARY.md."""
        if "glossary" in self.doc:
            return (self.path.parent / self.doc["glossary"]).resolve()
        return Path(__file__).resolve().parents[3] / "GLOSSARY.md"

    @property
    def runs_dir(self) -> Path:
        return self.data_dir / "runs"

    @property
    def bundle_dir(self) -> Path:
        return (self.path.parent / self.doc["bundle"]).resolve()

    @property
    def tech_debt_bundle_dir(self) -> Path:
        """The scout flow: the project's own `techDebtBundle` if set, else the one shipped with the factory."""
        if "techDebtBundle" in self.doc:
            return (self.path.parent / self.doc["techDebtBundle"]).resolve()
        return Path(__file__).resolve().parents[2] / "examples" / "tech-debt-bundle"

    def public_inputs(self) -> dict:
        """What goes into a Run record: project facts only, never credentials."""
        keep = ("repos", "testCommand", "junitGlob", "baseBranch", "warmCommand")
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


def _queue_run(project: Project, bundle_dir: Path, ticket: dict, run_id: str) -> Path:
    """Freeze the bundle into a Flow and create a queued Run for the ticket. Only project facts are recorded, never credentials."""
    rec = RunRecord.create(project.runs_dir, ticket=ticket["id"], run_id=run_id, flow=instantiate_bundle(bundle_dir), fs=Fs(),
                           inputs={"ticket": ticket, "project": project.public_inputs()})
    return rec.dir


def enqueue(project: Project, issue: int, run_id: str | None = None) -> Path:
    try:
        data = github_for(project).get_issue(issue)
    except GitHubError as e:
        raise RuntimeError(f"cannot read issue {issue}: {e}") from None
    ticket = {"id": f"gh-{issue}", "number": issue, "title": data["title"], "body": data.get("body") or ""}
    return _queue_run(project, project.bundle_dir, ticket, run_id or time.strftime("run-%Y%m%d-%H%M%S"))


def enqueue_tech_debt(project: Project) -> Path:
    """Queue a Run of the tech-debt scout flow; it ends at a Gate where a human approves the drafted issue."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    ticket = {"id": f"debt-{stamp}", "number": 0, "title": "Tech debt scan", "body": ""}
    return _queue_run(project, project.tech_debt_bundle_dir, ticket, f"run-{stamp}")


class GithubIntake:
    """What the web UI's Issues tab uses: list the project's open issues, pick one up (queue a Run for it)."""

    def __init__(self, project: Project):
        self.project = project
        self.gh = github_for(project)

    def list(self) -> list[dict]:
        return [{"number": i["number"], "title": i["title"], "url": i["html_url"], "createdAt": i.get("created_at"),
                 "labels": [{"name": l["name"], "color": l.get("color") or "ededed"} for l in i.get("labels", [])],
                 "body": i.get("body") or ""}
                for i in self.gh.list_open_issues()]

    def pick(self, number: int) -> Path:
        return enqueue(self.project, number)

    def scout(self) -> Path:
        return enqueue_tech_debt(self.project)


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
        found = _image_exists(img)
        out.append(Check(f"image {img}", found, "" if found else "not found locally; build it first"))
    token = os.environ.get("FACTORY_GITHUB_TOKEN")
    out.append(Check("github token", bool(token), "" if token else "FACTORY_GITHUB_TOKEN is not set"))
    if token and issue is not None:
        try:
            github_for(project).get_issue(issue)
            out.append(Check(f"github issue {issue}", True))
        except GitHubError as e:
            out.append(Check(f"github issue {issue}", False, str(e)))
    cred = model_credential()
    out.append(Check("model credential", bool(cred),
                     f"mode: {cred[0]}" + (" (token is exposed to the agent container)" if cred[0] == "oauth" else " (held by the gateway)")
                     if cred else "set FACTORY_ANTHROPIC_API_KEY (gateway, recommended) or FACTORY_CLAUDE_OAUTH_TOKEN (subscription)"))
    return out


def maven_proxy_settings(host: str, port: int) -> str:
    one = "<proxy><id>{i}</id><active>true</active><protocol>{p}</protocol><host>%s</host><port>%d</port></proxy>" % (host, port)
    return "<settings><proxies>" + one.format(i="factory-http", p="http") + one.format(i="factory-https", p="https") + "</proxies></settings>\n"


def model_credential() -> tuple[str, str] | None:
    """('api_key', key) uses the gateway (compliant path); ('oauth', token) passes a subscription token into the agent."""
    if os.environ.get("FACTORY_ANTHROPIC_API_KEY"):
        return "api_key", os.environ["FACTORY_ANTHROPIC_API_KEY"]
    if os.environ.get("FACTORY_CLAUDE_OAUTH_TOKEN"):
        return "oauth", os.environ["FACTORY_CLAUDE_OAUTH_TOKEN"]
    return None


def build_worker(project: Project):
    """Assemble the real thing: sandbox network (+ gateway), container agents and runners, GitHub, built-ins."""
    from .builtins import Builtins, ContainerRunner, Services
    from .container_agent import ContainerAgent, remove_leftovers
    from .sandbox import Mount
    from .sandboxnet import SandboxNet
    from .server import Worker
    from .workspace import WorkspaceService

    gh = github_for(project)
    cred = model_credential()
    if not cred:
        raise RuntimeError("no model credential: set FACTORY_ANTHROPIC_API_KEY (gateway) or FACTORY_CLAUDE_OAUTH_TOKEN (subscription)")
    mode, secret = cred
    remove_leftovers()  # janitor: containers a dead engine left behind
    net = SandboxNet(project.name.lower(), image=project.doc["agentImage"], api_key=secret if mode == "api_key" else None,
                     allow=project.doc.get("allowDomains", []))
    profile = net.up()
    build_env = dict(project.doc.get("buildEnv", {}))
    build_mounts = []
    for cache, cpath in project.doc.get("buildCaches", {}).items():
        host = project.data_dir / "cache" / cache
        host.mkdir(parents=True, exist_ok=True)
        build_mounts.append(Mount(host, cpath, False))
    runner_profile = None
    if project.doc.get("runnerNetwork") == "proxy":
        runner_profile = net.runner_profile()
        host, port = net.proxy_url.split("//")[1].split(":")
        build_env.setdefault("MAVEN_OPTS", f"-Dhttp.proxyHost={host} -Dhttp.proxyPort={port} -Dhttps.proxyHost={host} -Dhttps.proxyPort={port}")
        # Maven's resolver ignores the JVM proxy properties; only a settings.xml proxy works on an internal network.
        mh = project.data_dir / "cache" / "mvn" / "mavenhome"
        mh.mkdir(parents=True, exist_ok=True)
        (mh / "settings.xml").write_text(maven_proxy_settings(host, int(port)))
        build_env.setdefault("MAVEN_ARGS", "-s /cache/mavenhome/settings.xml")
    services = Services(workspaces=WorkspaceService(project.data_dir),
                        runner=ContainerRunner(project.doc["runnerImage"], profile=runner_profile, env=build_env, mounts=build_mounts),
                        github=gh, token=os.environ["FACTORY_GITHUB_TOKEN"])
    extra_env = dict(build_env)  # the agent builds and tests with the same tools, caches and proxy as the runner
    if mode == "oauth":
        extra_env["CLAUDE_CODE_OAUTH_TOKEN"] = secret
    agent = ContainerAgent(image=project.doc["agentImage"], profile=profile, extra_env=extra_env, extra_mounts=list(build_mounts),
                           skills_dir=(project.bundle_dir / "skills") if (project.bundle_dir / "skills").exists() else None,
                           lessons_path=project.data_dir / "lessons.md")
    worker = Worker(project.runs_dir, lambda: agent, builtins=Builtins(services), settings_path=project.data_dir / "settings.json")
    return worker, net.down
