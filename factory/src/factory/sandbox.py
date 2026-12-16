"""Sandbox profile -> ``docker run`` arguments (map ticket 11, verified in research/sandbox-spikes.md).

Pure functions: nothing here talks to Docker. The agent never receives credentials; mounts
and environment are checked against deny lists before a command line is produced.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

DUMMY_KEY = "dummy-key-held-by-gateway"
FORBIDDEN_ENV = re.compile(
    r"^(GITHUB_TOKEN|GH_TOKEN|GH_ENTERPRISE_TOKEN|GITLAB_TOKEN|BITBUCKET_.*|JIRA_.*|ATLASSIAN_.*|DOCKER_.*|"
    r"SSH_AUTH_SOCK|SSH_.*|AWS_.*|AZURE_.*|GOOGLE_APPLICATION_CREDENTIALS|NPM_TOKEN|GIT_ASKPASS|GIT_SSH.*|"
    r".*_(TOKEN|SECRET|PASSWORD)|.*_API_KEY)$"
)
# Allowed even though they look like secrets: the model credential is the engine's explicit choice.
ALLOWED_AUTH_ENV = {"CLAUDE_CODE_OAUTH_TOKEN"}
# A build secret the project declared (e.g. a read-only package token): the env value is this marker, and docker gets ``-e NAME`` only, so the
# value comes from the engine's own environment and never appears on a command line, in a Run record or in a log.
FROM_ENGINE = "\x00from-engine-environment"


class SandboxError(Exception):
    pass


@dataclass(frozen=True)
class Mount:
    host: Path
    container: str
    read_only: bool = True


@dataclass(frozen=True)
class Profile:
    name: str
    network: str | None = None  # None = no network at all
    proxy: str | None = None  # allowlisting CONNECT proxy
    gateway: str | None = None  # model gateway holding the real key
    docker_host: str | None = None  # the per-server test Docker daemon (Testcontainers), never the host's daemon
    memory: str = "4g"
    cpus: str = "2"
    pids: int = 512
    shm: str = "1g"
    uid: int = 1001
    home: str = "/home/agent"
    project: str | None = None  # the server's project: its janitor removes only containers with this label


_HOME = Path.home()
_FORBIDDEN_UNDER = [
    _HOME / ".ssh", _HOME / ".claude", _HOME / ".config" / "gh", _HOME / ".aws", _HOME / ".gnupg",
    _HOME / ".docker", _HOME / ".netrc", _HOME / ".git-credentials", _HOME / ".kube", _HOME / ".config" / "factory",
    Path("/var/run"), Path("/run"), Path("/etc"), Path("/proc"), Path("/sys"), Path("/root"),
]
_FORBIDDEN_EXACT = [_HOME, Path("/"), Path("/home"), Path("/mnt")]


def check_mount(m: Mount) -> None:
    resolved = m.host.resolve()
    for p in (m.host, resolved):
        if p in _FORBIDDEN_EXACT:
            raise SandboxError(f"refusing to mount {p}")
        if str(p).startswith("/mnt/"):
            raise SandboxError(f"refusing to mount {p}: Windows drives are never mounted")
        if p.name == "docker.sock":
            raise SandboxError("the Docker socket is never mounted into an agent")
        for bad in _FORBIDDEN_UNDER:
            if p == bad or bad in p.parents:
                raise SandboxError(f"refusing to mount {p}: inside protected {bad}")


def check_env(env: dict[str, str], gateway: bool = False) -> None:
    for key, value in env.items():
        if key in ALLOWED_AUTH_ENV:
            continue
        if value == FROM_ENGINE:
            if not os.environ.get(key):
                raise SandboxError(f"build secret {key} is not set in the engine's environment")
            continue
        if FORBIDDEN_ENV.match(key) or (gateway and key.startswith("ANTHROPIC_")):
            raise SandboxError(f"environment variable {key} may not be passed to an agent container")


def docker_run_args(*, name: str, run_id: str, image: str, profile: Profile, mounts: list[Mount],
                    env: dict[str, str], command: list[str], workdir: str = "/work",
                    labels: dict[str, str] | None = None, docker: str = "docker") -> list[str]:
    check_env(env, gateway=bool(profile.gateway))
    for m in mounts:
        check_mount(m)
    a = [docker, "run", "--rm", "--name", name, "--label", f"factory.run={run_id}"]
    if profile.project:
        a += ["--label", f"factory.project={profile.project}"]
    for k, v in (labels or {}).items():
        a += ["--label", f"{k}={v}"]
    a += [
        "--user", f"{profile.uid}:{profile.uid}",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--read-only",
        "--tmpfs", f"/tmp:rw,size=1g,mode=1777",
        "--tmpfs", f"{profile.home}:rw,uid={profile.uid},gid={profile.uid},mode=0755",
        "--memory", profile.memory, "--cpus", profile.cpus, "--pids-limit", str(profile.pids),
        "--shm-size", profile.shm,
        "--network", profile.network or "none",
    ]
    full_env: dict[str, str] = {"HOME": profile.home}
    if profile.proxy:
        full_env.update(HTTPS_PROXY=profile.proxy, HTTP_PROXY=profile.proxy, https_proxy=profile.proxy, http_proxy=profile.proxy)
    no_proxy = []
    if profile.gateway:
        full_env["ANTHROPIC_BASE_URL"] = profile.gateway
        full_env["ANTHROPIC_API_KEY"] = DUMMY_KEY
        no_proxy.append(urlparse(profile.gateway).hostname or "")
    if profile.docker_host:
        # Set by the engine, after check_env: a project or an agent can never point DOCKER_HOST anywhere else.
        full_env.update(DOCKER_HOST=f"tcp://{profile.docker_host}:2375", TESTCONTAINERS_HOST_OVERRIDE=profile.docker_host,
                        TESTCONTAINERS_RYUK_DISABLED="true")  # the daemon is thrown away with the server: nothing to reap
        no_proxy.append(profile.docker_host)
    if no_proxy:
        full_env["NO_PROXY"] = ",".join(no_proxy)
        full_env["no_proxy"] = ",".join(no_proxy)
    full_env.update(env)
    for k, v in full_env.items():
        a += ["-e", k if v == FROM_ENGINE else f"{k}={v}"]
    for m in mounts:
        a += ["-v", f"{m.host}:{m.container}" + (":ro" if m.read_only else "")]
    a += ["-w", workdir, image, *command]
    return a
