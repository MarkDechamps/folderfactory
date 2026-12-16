"""The isolated network agents run in (map ticket 11 D4/D5): an ``--internal`` Docker network whose only
peers are an allowlisting CONNECT proxy and a model gateway that holds the real key.

Both are small containers started and removed by the engine; the agent sees neither the key nor the internet.

A project whose tests start containers (Testcontainers) also gets a test Docker daemon on that network (``test_images``): a privileged
``docker:dind`` container with no route to the internet, loaded by the engine with the images the tests need. The agents and the runner reach it
through ``DOCKER_HOST``; they never see the host's daemon. Code that breaks out of a privileged container reaches the WSL machine, so this is a
choice made per project, and the daemon is thrown away when the server stops.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from .sandbox import Profile

PKG = Path(__file__).resolve().parent


def _docker(*args: str, check: bool = True) -> str:
    r = subprocess.run(["docker", *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"docker {' '.join(args[:2])} failed: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


class SandboxNet:
    def __init__(self, name: str, *, image: str, api_key: str | None, upstream: str = "https://api.anthropic.com",
                 allow: list[str] | None = None, base_image: str = "python:3.12-alpine", test_images: list[str] | None = None,
                 dind_image: str = "docker:29-dind"):
        self.name = name
        self.net = f"fx-{name}"
        self.image, self.api_key, self.upstream = image, api_key, upstream
        self.allow = list(allow or [])
        if api_key is None:  # subscription mode: no gateway, the agent talks to the provider through the proxy
            self.allow.append("api.anthropic.com")
        self.base_image = base_image
        self.test_images, self.dind_image = test_images, dind_image

    def _run_container(self, role: str, script: str, env: dict[str, str]) -> None:
        cname = f"{self.net}-{role}"
        args = ["run", "-d", "--name", cname, "--label", f"factory.net={self.name}", "--label", f"factory.run={self.name}",
                "--label", f"factory.project={self.name}", "--network", self.net, "--add-host", "host.docker.internal:host-gateway",
                "-v", f"{PKG / script}:/app/{script}:ro", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--memory", "256m", "--pids-limit", "128"]
        for k, v in env.items():
            args += ["-e", f"{k}={v}"]
        _docker(*args, self.base_image, "python", f"/app/{script}", *(["3128", *self.allow] if role == "proxy" else []))
        _docker("network", "connect", "bridge", cname)  # the helpers (not the agents) may reach the outside

    def up(self) -> Profile:
        self.down()
        _docker("network", "create", "--internal", "--label", f"factory.net={self.name}", self.net)
        self._run_container("proxy", "proxy_server.py", {})
        if self.api_key is not None:
            self._run_container("gateway", "gateway.py", {"UPSTREAM": self.upstream, "GATEWAY_API_KEY": self.api_key, "PORT": "8080",
                                                            "PYTHONPATH": "/"})
        self._wait()
        if self.test_images is not None:
            self._start_test_docker()
        return Profile(name="agent", uid=os.getuid(), network=self.net, proxy=self.proxy_url,
                       gateway=f"http://{self.net}-gateway:8080" if self.api_key is not None else None, docker_host=self.docker_host,
                       project=self.name)

    @property
    def docker_host(self) -> str | None:
        return f"{self.net}-docker" if self.test_images is not None else None

    def _start_test_docker(self) -> None:
        """Start the test daemon on the internal network only (no bridge: it cannot pull), then load the test images into it from the host."""
        name = self.docker_host
        _docker("run", "-d", "--privileged", "--name", name, "--label", f"factory.net={self.name}", "--label", f"factory.run={self.name}",
                "--label", f"factory.project={self.name}", "--network", self.net, "-e", "DOCKER_TLS_CERTDIR=", "--memory", "8g", self.dind_image,
                "dockerd", "--host=tcp://0.0.0.0:2375", "--host=unix:///var/run/docker.sock", "--tls=false")
        for _ in range(120):
            if subprocess.run(["docker", "exec", name, "docker", "info"], capture_output=True).returncode == 0:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("the test Docker daemon did not start: " + self._logs("docker")[-300:])
        for image in self.test_images or []:
            if subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode != 0:
                _docker("pull", "-q", image)
            save = subprocess.Popen(["docker", "save", image], stdout=subprocess.PIPE)
            load = subprocess.run(["docker", "exec", "-i", name, "docker", "load", "-q"], stdin=save.stdout, capture_output=True, text=True)
            save.stdout.close()
            if save.wait() != 0 or load.returncode != 0:
                raise RuntimeError(f"could not load {image} into the test Docker daemon: {load.stderr.strip()[:300]}")

    @property
    def proxy_url(self) -> str:
        return f"http://{self.net}-proxy:3128"

    def runner_profile(self) -> Profile:
        """Test runners get the proxy only (package registries on the allowlist), never the gateway."""
        return Profile(name="runner", uid=os.getuid(), network=self.net, proxy=self.proxy_url, docker_host=self.docker_host,
                       project=self.name)

    def _wait(self) -> None:
        for _ in range(40):
            if all("listening" in self._logs(r) for r in (["proxy", "gateway"] if self.api_key is not None else ["proxy"])):
                return
            time.sleep(0.25)
        raise RuntimeError("sandbox network helpers did not start: " + self._logs("gateway")[-300:])

    def _logs(self, role: str) -> str:
        r = subprocess.run(["docker", "logs", f"{self.net}-{role}"], capture_output=True, text=True)
        return r.stdout + r.stderr

    def down(self) -> None:
        ids = _docker("ps", "-aq", "--filter", f"label=factory.net={self.name}", check=False).split()
        if ids:
            _docker("rm", "-f", *ids, check=False)
        _docker("network", "rm", self.net, check=False)
