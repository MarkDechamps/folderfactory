"""Workspace service (map ticket 17): engine-owned cache mirrors, alternates clones per ticket,
shared read-only reference checkouts, and post-agent git hygiene (ticket 11 D3/D9)."""

from __future__ import annotations

import base64
import fnmatch
import os
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


class WorkspaceError(Exception):
    pass


CLEAN_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "GIT_TERMINAL_PROMPT": "0"}
PROTECTED = [".github/*", ".gitlab-ci.yml", ".circleci/*", "Jenkinsfile", "azure-pipelines.yml", "Dockerfile*",
             "*/Dockerfile*", "docker-compose*.yml", "docker-compose*.yaml", ".env", ".env.*", "*.pem", "*.key",
             "id_rsa*", ".gitmodules", ".npmrc", ".mvn/settings.xml", "settings.xml"]
# config keys an agent could use to run code or redirect traffic during the engine's git calls
DANGEROUS_CONFIG = re.compile(r"^(core\.hookspath|core\.fsmonitor|core\.sshcommand|core\.editor|core\.pager|"
                              r"credential\..*|alias\..*|filter\..*|diff\..*\.(textconv|command)|"
                              r"http\..*|url\..*|include\..*|includeif\..*|protocol\..*|uploadpack\..*|receive\..*)$")


def _git(cwd: Path | None, *args: str, env: dict | None = None, check: bool = True) -> str:
    full_env = {**os.environ, **CLEAN_ENV, **(env or {})}
    r = subprocess.run(["git", *args], cwd=cwd, env=full_env, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise WorkspaceError(f"git {' '.join(args[:2])} failed: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def branch_name(ticket: str, title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    name = f"factory/{ticket}-{slug}"
    return name[:60].rstrip("-")


@dataclass
class Workspace:
    root: Path
    branch: str
    change: dict[str, Path] = field(default_factory=dict)
    reference: dict[str, Path] = field(default_factory=dict)


def _writable(top: Path) -> None:
    for p in [top, *top.rglob("*")]:
        try:
            if not p.is_symlink():
                p.chmod(p.stat().st_mode | stat.S_IWUSR | (stat.S_IXUSR if p.is_dir() else 0))
        except OSError:
            pass


def _readonly(top: Path) -> None:
    for p in [*top.rglob("*"), top]:
        if not p.is_symlink():
            p.chmod(p.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


class WorkspaceService:
    def __init__(self, data_dir: Path):
        self.data = Path(data_dir)
        if str(self.data.resolve()).startswith("/mnt/"):
            raise WorkspaceError(f"{data_dir}: Workspaces must live on the WSL filesystem, never under /mnt (Windows drives)")

    # -- cache ---------------------------------------------------------------

    def _cache(self, name: str, url: str) -> Path:
        cache = self.data / "cache" / f"{name}.git"
        if cache.exists():
            _git(cache, "remote", "update", "--prune")
        else:
            cache.parent.mkdir(parents=True, exist_ok=True)
            _git(None, "clone", "--mirror", url, str(cache))
        return cache

    @staticmethod
    def _default_branch(cache: Path) -> str:
        head = _git(cache, "symbolic-ref", "--short", "HEAD")
        return head

    # -- workspaces ----------------------------------------------------------

    def create(self, ticket: str, title: str, *, change_repos: dict[str, str],
               reference_repos: dict[str, str] | None = None) -> Workspace:
        root = self.data / "workspaces" / ticket
        ws = Workspace(root=root, branch=branch_name(ticket, title))
        for name, url in change_repos.items():
            dest = root / name
            ws.change[name] = dest
            if (dest / ".git").exists():
                continue  # reuse: a resumed Run must not lose work in progress
            cache = self._cache(name, url)
            default = self._default_branch(cache)
            root.mkdir(parents=True, exist_ok=True)
            _git(None, "clone", "--reference", str(cache), str(cache), str(dest))
            _git(dest, "remote", "set-url", "origin", url)
            _git(dest, "checkout", "-b", ws.branch, f"origin/{default}")
            _git(dest, "config", "user.name", "factory")
            _git(dest, "config", "user.email", "factory@localhost")
            shutil.copyfile(dest / ".git" / "config", dest / ".git" / "factory-config.orig")
        for name, url in (reference_repos or {}).items():
            ws.reference[name] = self._reference(name, url)
        return ws

    def _reference(self, name: str, url: str) -> Path:
        dest = self.data / "refs" / name
        if not dest.exists():
            cache = self._cache(name, url)
            dest.parent.mkdir(parents=True, exist_ok=True)
            _git(None, "clone", "--reference", str(cache), str(cache), str(dest))
            _readonly(dest)
        return dest

    def cleanup(self, ticket: str) -> None:
        root = self.data / "workspaces" / ticket
        if root.exists():
            _writable(root)
            shutil.rmtree(root)


# -- git hygiene --------------------------------------------------------------


def sanitize_git(repo: Path) -> None:
    """Undo what an agent may have planted in .git: hooks and dangerous config keys."""
    hooks = repo / ".git" / "hooks"
    if hooks.exists():
        shutil.rmtree(hooks)
    hooks.mkdir()
    out = _git(repo, "config", "--local", "--list", check=False)
    for line in out.splitlines():
        key = line.split("=", 1)[0]
        if DANGEROUS_CONFIG.match(key.lower()):
            _git(repo, "config", "--local", "--unset-all", key, check=False)
    for extra in ("info/attributes", "info/exclude"):
        p = repo / ".git" / extra
        if extra.endswith("attributes") and p.exists():
            p.unlink()


def changed_protected_paths(repo: Path, base: str) -> list[str]:
    names = _git(repo, "diff", "--name-only", f"{base}...HEAD").splitlines()
    names += [line[3:] for line in _git(repo, "status", "--porcelain").splitlines()]  # uncommitted too
    flagged = {n for n in names if any(fnmatch.fnmatch(n, pat) or fnmatch.fnmatch(Path(n).name, pat) for pat in PROTECTED)}
    return sorted(flagged)


def git_push(repo: Path, branch: str, token: str | None = None, remote: str = "origin") -> None:
    """Push as the engine: sanitized repo, clean config, token only in a one-shot header."""
    sanitize_git(repo)
    args = ["-c", "core.hooksPath=/dev/null"]
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        args += ["-c", f"http.extraheader=Authorization: Basic {basic}"]
    _git(repo, *args, "push", "--no-verify", remote, f"{branch}:{branch}")
