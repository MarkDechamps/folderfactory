"""The isolated network agents run in (map ticket 11 D4/D5): an ``--internal`` Docker network whose only
peers are an allowlisting CONNECT proxy and a model gateway that holds the real key.

Both are small containers started and removed by the engine; the agent sees neither the key nor the internet.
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
                 allow: list[str] | None = None, base_image: str = "python:3.12-alpine"):
        self.name = name
        self.net = f"fx-{name}"
        self.image, self.api_key, self.upstream = image, api_key, upstream
        self.allow = list(allow or [])
        if api_key is None:  # subscription mode: no gateway, the agent talks to the provider through the proxy
            self.allow.append("api.anthropic.com")
        self.base_image = base_image

    def _run_container(self, role: str, script: str, env: dict[str, str]) -> None:
        cname = f"{self.net}-{role}"
        args = ["run", "-d", "--name", cname, "--label", f"factory.net={self.name}", "--label", f"factory.run={self.name}",
                "--network", self.net, "--add-host", "host.docker.internal:host-gateway",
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
        return Profile(name="agent", uid=os.getuid(), network=self.net, proxy=self.proxy_url,
                       gateway=f"http://{self.net}-gateway:8080" if self.api_key is not None else None)

    @property
    def proxy_url(self) -> str:
        return f"http://{self.net}-proxy:3128"

    def runner_profile(self) -> Profile:
        """Test runners get the proxy only (package registries on the allowlist), never the gateway."""
        return Profile(name="runner", uid=os.getuid(), network=self.net, proxy=self.proxy_url)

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
