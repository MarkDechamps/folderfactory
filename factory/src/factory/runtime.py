"""Project configuration and the glue that turns components into a running factory (map ticket 26 prep)."""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, replace
from pathlib import Path

from .bundle import check_bundle, instantiate_bundle
from .github import GitHub, GitHubError
from .runrecord import Fs, RunRecord
from .testscope import TestScope
from .tracker import GitHubTracker, Jira, JiraTracker, TicketPolicy, TrackerError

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
        """The domain language of this Project: the CONTEXT.md / GLOSSARY.md files of its change and reference repositories (read from
        the engine's cache clone, on the base branch), then the project's own ``glossary`` file if set. The factory's own words (Run,
        Gate, ...) are not the project's language and are left out."""
        from . import glossary as g

        groups: list[list[dict]] = []
        for name in self.doc.get("repos", {}):
            cache = self.data_dir / "cache" / f"{name}.git"
            if cache.exists():
                groups += g.load_git(cache, self.doc.get("baseBranch", "main"))
        if "glossary" in self.doc:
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


def tracker_for(project: Project, policy: TicketPolicy | None = None):
    """Where the Project's tickets live: ``"tracker": {"kind": "jira", ...}`` in project.json, else the GitHub issues of ``github``.
    Jira needs FACTORY_JIRA_EMAIL and FACTORY_JIRA_TOKEN (an API token from id.atlassian.com)."""
    conf = project.doc.get("tracker") or {"kind": "github"}
    policy = policy or TicketPolicy(project.data_dir / "settings.json")
    if conf.get("kind", "github") == "github":
        return GitHubTracker(github_for(project), policy)
    if conf["kind"] != "jira":
        raise ValueError(f"unknown tracker kind {conf['kind']!r} (github or jira)")
    email, token = os.environ.get("FACTORY_JIRA_EMAIL"), os.environ.get("FACTORY_JIRA_TOKEN")
    if not email or not token:
        raise RuntimeError("FACTORY_JIRA_EMAIL and FACTORY_JIRA_TOKEN are not set (your Atlassian email and an API token from "
                           "https://id.atlassian.com/manage-profile/security/api-tokens)")
    for key in ("site", "project"):
        if key not in conf:
            raise ValueError(f"tracker.{key} is missing in project.json (for example \"site\": \"https://example.atlassian.net\")")
    return JiraTracker(Jira(conf["site"], email, token), conf, policy)


def _queue_run(project: Project, bundle_dir: Path, ticket: dict, run_id: str) -> Path:
    """Freeze the bundle into a Flow and create a queued Run for the ticket. Only project facts are recorded, never credentials."""
    rec = RunRecord.create(project.runs_dir, ticket=ticket["id"], run_id=run_id, flow=instantiate_bundle(bundle_dir), fs=Fs(),
                           inputs={"ticket": ticket, "project": project.public_inputs()})
    return rec.dir


def enqueue(project: Project, issue: int | str, run_id: str | None = None, tracker=None) -> Path:
    """Queue a Run for one ticket: a GitHub issue number or a Jira key. Moving the ticket's status (when that setting is on) happens here,
    when a person picks it up."""
    tracker = tracker or tracker_for(project)
    try:
        ticket = tracker.get(issue)
    except (GitHubError, TrackerError) as e:
        raise RuntimeError(f"cannot read ticket {issue}: {e}") from None
    d = _queue_run(project, project.bundle_dir, ticket, run_id or time.strftime("run-%Y%m%d-%H%M%S"))
    try:
        warnings = tracker.started(ticket) or []
    except Exception as e:  # noqa: BLE001 - the Run is queued either way; a status the workflow refuses must not stop the work
        warnings = [f"could not mark the ticket started: {e}"]
    if warnings:
        (d / "artifacts").mkdir(exist_ok=True)
        (d / "artifacts" / PICKUP_LOG).write_text("".join(w.rstrip() + "\n" for w in warnings))
    return d


PICKUP_LOG = "tracker.log"  # what could not be done on the ticket at pick-up (assign, move): one line each


def pickup_warnings(run_dir: Path) -> list[str]:
    """What could not be done on the ticket when it was picked up (see ``enqueue``)."""
    try:
        return [line for line in (Path(run_dir) / "artifacts" / PICKUP_LOG).read_text("utf-8").splitlines() if line.strip()]
    except OSError:
        return []


def enqueue_tech_debt(project: Project, idea: str | None = None) -> Path:
    """Queue a Run of the tech-debt scout flow; it ends at a Gate where a human approves the drafted issue. With ``idea`` (the person's own
    description) the scout writes that up instead of looking for something."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    ticket = {"id": f"debt-{stamp}", "number": 0, "title": "Tech debt scan", "body": ""}
    if idea:
        first = idea.strip().splitlines()[0]
        ticket.update(title="Tech debt: " + (first if len(first) <= 60 else first[:57] + "..."), idea=idea.strip())
    return _queue_run(project, project.tech_debt_bundle_dir, ticket, f"run-{stamp}")


class TrackerIntake:
    """What the web UI's Issues tab uses: list the project's pickable tickets, pick one up (queue a Run for it). The Ticket status tab
    also reads the tracker and the pull requests on GitHub through it."""

    def __init__(self, project: Project):
        self.project = project
        self.tracker = tracker_for(project)
        self.kind = self.tracker.kind
        self._github: GitHub | None = None

    @property
    def github(self) -> GitHub:
        if self._github is None:
            self._github = getattr(self.tracker, "gh", None) or github_for(self.project)
        return self._github

    def list(self) -> list[dict]:
        return self.tracker.list_open()

    def search(self, text: str) -> list[dict]:
        """Tickets outside the pickable list, found by key or title. GitHub lists every open issue already, so it finds nothing more."""
        return self.tracker.search(text) if hasattr(self.tracker, "search") else []

    def pick(self, ref: int | str) -> Path:
        return enqueue(self.project, ref, tracker=self.tracker)

    def scout(self, idea: str | None = None) -> Path:
        return enqueue_tech_debt(self.project, idea)


GithubIntake = TrackerIntake  # the old name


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
    kind = (project.doc.get("tracker") or {}).get("kind", "github")
    if kind == "github" and token and issue is not None:
        try:
            github_for(project).get_issue(int(issue))
            out.append(Check(f"github issue {issue}", True))
        except GitHubError as e:
            out.append(Check(f"github issue {issue}", False, str(e)))
    if kind != "github":
        try:
            t = tracker_for(project)
            out.append(Check("tracker", True, t.preflight()))
            if issue is not None:
                out.append(Check(f"ticket {issue}", True, t.get(issue)["title"][:80]))
        except (RuntimeError, ValueError, TrackerError) as e:
            out.append(Check("tracker", False, str(e)))
    for name in build_secret_names(project):
        out.append(Check(f"build secret {name}", bool(os.environ.get(name)), "" if os.environ.get(name) else "not set in the environment"))
    cred = model_credential()
    out.append(Check("model credential", bool(cred),
                     f"mode: {cred[0]}" + (" (token is exposed to the agent container)" if cred[0] == "oauth" else " (held by the gateway)")
                     if cred else "set FACTORY_ANTHROPIC_API_KEY (gateway, recommended) or FACTORY_CLAUDE_OAUTH_TOKEN (subscription)"))
    return out


def maven_proxy_settings(host: str, port: int, maven: dict | None = None) -> str:
    """settings.xml for the runner and the agents: the allowlist proxy, plus the project's private repositories (``maven.servers``) and local
    repository. A server's password is written as ``${env.NAME}``: the secret itself never lands in the file, only in the container's environment.
    ``repositoryOrigins`` is required by Maven 3.10, which sends no credentials to a server without it."""
    from xml.sax.saxutils import escape

    one = "<proxy><id>{i}</id><active>true</active><protocol>{p}</protocol><host>%s</host><port>%d</port></proxy>" % (host, port)
    out = "<settings>"
    maven = maven or {}
    if maven.get("localRepository"):
        out += f"<localRepository>{escape(maven['localRepository'])}</localRepository>"
    out += "<proxies>" + one.format(i="factory-http", p="http") + one.format(i="factory-https", p="https") + "</proxies>"
    servers = maven.get("servers") or {}
    if servers:
        out += "<servers>"
        for sid, conf in servers.items():
            origin = f"<repositoryOrigins><repositoryOrigin>{escape(conf['origin'])}</repositoryOrigin></repositoryOrigins>" if conf.get("origin") else ""
            out += (f"<server><id>{escape(sid)}</id><username>{escape(conf.get('username', 'factory'))}</username>"
                    f"<password>${{env.{conf['passwordEnv']}}}</password>{origin}</server>")
        out += "</servers>"
    return out + "</settings>\n"


def container_limits(project: Project) -> dict:
    """``containerLimits`` (pids, memory, cpus) for the agent and runner containers: a large test suite (many cached Spring contexts) needs more
    threads than the default 512."""
    given = project.doc.get("containerLimits") or {}
    unknown = set(given) - {"pids", "memory", "cpus"}
    if unknown:
        raise ValueError(f"containerLimits: unknown {', '.join(sorted(unknown))} (pids, memory, cpus)")
    return {k: (int(v) if k == "pids" else str(v)) for k, v in given.items()}


def build_secret_names(project: Project) -> list[str]:
    return sorted({c["passwordEnv"] for c in ((project.doc.get("maven") or {}).get("servers") or {}).values()})


def build_secrets(project: Project) -> dict[str, str]:
    """The build secrets the project names (``maven.servers.*.passwordEnv``), passed by name to the runner and the agents (a read-only package
    token is what a build needs). A missing one is an error now rather than a 401 in the middle of a Run."""
    from .sandbox import FROM_ENGINE

    names = build_secret_names(project)
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        raise RuntimeError(f"build secret {', '.join(missing)} is not set (start_server.sh reads it from Windows when it can)")
    return {n: FROM_ENGINE for n in names}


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
    from .sandbox import Mount, Profile
    from .sandboxnet import SandboxNet
    from .server import Worker
    from .workspace import WorkspaceService

    gh = github_for(project)
    cred = model_credential()
    if not cred:
        raise RuntimeError("no model credential: set FACTORY_ANTHROPIC_API_KEY (gateway) or FACTORY_CLAUDE_OAUTH_TOKEN (subscription)")
    mode, secret = cred
    net = SandboxNet(project.name.lower(), image=project.doc["agentImage"], api_key=secret if mode == "api_key" else None,
                     allow=project.doc.get("allowDomains", []),
                     test_images=(project.doc["testDocker"].get("images", []) if "testDocker" in project.doc else None))
    remove_leftovers(project=net.name)  # janitor: containers a dead engine of this project left behind; other servers' are not ours
    limits = container_limits(project)
    profile = replace(net.up(), **limits)
    build_env = {**project.doc.get("buildEnv", {}), **build_secrets(project)}
    build_mounts = []
    for cache, cpath in project.doc.get("buildCaches", {}).items():
        host = project.data_dir / "cache" / cache
        host.mkdir(parents=True, exist_ok=True)
        build_mounts.append(Mount(host, cpath, False))
    runner_profile = Profile(name="runner", uid=os.getuid(), project=net.name, **limits)
    if project.doc.get("runnerNetwork") == "proxy":
        runner_profile = replace(net.runner_profile(), **limits)
        host, port = net.proxy_url.split("//")[1].split(":")
        # user.home points Maven (and the Maven wrapper's download) at the shared cache: the image's own home is read-only, and a wrapper that
        # runs Maven inside its own JVM (MavenWrapperMain) never reads MAVEN_ARGS, while ~/.m2/settings.xml is read in every case.
        build_env.setdefault("MAVEN_OPTS", f"-Duser.home=/cache/mavenhome "
                                           f"-Dhttp.proxyHost={host} -Dhttp.proxyPort={port} -Dhttps.proxyHost={host} -Dhttps.proxyPort={port}")
        # Maven's resolver ignores the JVM proxy properties; only a settings.xml proxy works on an internal network.
        mh = project.data_dir / "cache" / "mvn" / "mavenhome"
        (mh / ".m2").mkdir(parents=True, exist_ok=True)
        settings = maven_proxy_settings(host, int(port), project.doc.get("maven"))
        (mh / "settings.xml").write_text(settings)
        (mh / ".m2" / "settings.xml").write_text(settings)
        build_env.setdefault("MAVEN_ARGS", "-s /cache/mavenhome/settings.xml")
    services = Services(workspaces=WorkspaceService(project.data_dir, token=os.environ["FACTORY_GITHUB_TOKEN"]),
                        runner=ContainerRunner(project.doc["runnerImage"], profile=runner_profile, env=build_env, mounts=build_mounts),
                        github=gh, token=os.environ["FACTORY_GITHUB_TOKEN"], tracker=tracker_for(project),
                        test_scope=TestScope(project.data_dir / "settings.json"), settings_path=project.data_dir / "settings.json")
    extra_env = dict(build_env)  # the agent builds and tests with the same tools, caches and proxy as the runner
    if mode == "oauth":
        extra_env["CLAUDE_CODE_OAUTH_TOKEN"] = secret
    agent = ContainerAgent(image=project.doc["agentImage"], profile=profile, extra_env=extra_env, extra_mounts=list(build_mounts),
                           skills_dir=(project.bundle_dir / "skills") if (project.bundle_dir / "skills").exists() else None,
                           lessons_path=project.data_dir / "lessons.md", test_scope=TestScope(project.data_dir / "settings.json"),
                           advice_model=project.doc.get("adviceModel"),
                           settings_path=project.data_dir / "settings.json")
    services.ask = agent.ask
    worker = Worker(project.runs_dir, lambda: agent, builtins=Builtins(services), settings_path=project.data_dir / "settings.json")
    worker.tracker_kind = services.tracker.kind
    # name -> URL: an extra repository may not take one of these names, nor be one of these repositories
    worker.project_repos = {n: r.get("url", "") for n, r in project.doc.get("repos", {}).items()}
    worker.started_status = (getattr(services.tracker, "statuses", None) or {}).get("started")
    # The cache clones carry the repositories' glossaries: refresh them now, in the background, so the Glossary tab shows the project's
    # words before the first ticket is picked up.
    import threading
    repos = {n: r["url"] for n, r in project.doc.get("repos", {}).items()}
    threading.Thread(target=services.workspaces.refresh_caches, args=(repos,), name="cache-refresh", daemon=True).start()
    return worker, net.down
