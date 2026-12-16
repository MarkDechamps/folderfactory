"""Workspace service (map ticket 17): engine-owned cache mirrors, alternates clones per ticket,
per-ticket read-only copies of the repositories read for context, and post-agent git hygiene (ticket 11 D3/D9)."""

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


# Every host-side git call runs with these, because the repo's .git is written by an agent: no hooks, no fsmonitor, no pager, no external diff.
HARDEN = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.pager=cat", "-c", "diff.external=", "-c", "core.sshCommand=false"]


def git_env(extra: dict | None = None) -> dict:
    """The engine's environment without its own credentials: a git call must never see FACTORY_* tokens or API keys."""
    env = {k: v for k, v in os.environ.items() if not re.search(r"(TOKEN|SECRET|API_KEY|PASSWORD|_PAT$)", k.upper()) and not k.upper().startswith("FACTORY_")}
    return {**env, **CLEAN_ENV, **(extra or {})}


def git(cwd: Path | None, *args: str, env: dict | None = None, check: bool = True) -> str:
    r = subprocess.run(["git", *HARDEN, *args], cwd=cwd, env=git_env(env), capture_output=True, text=True)
    if check and r.returncode != 0:
        raise WorkspaceError(f"git {' '.join(args[:2])} failed: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def branch_changes(repo: Path, base: str) -> list[str]:
    """Paths the branch changed since it left ``origin/<base>`` (committed changes only); [] when git cannot tell."""
    return git(repo, "diff", "--name-only", f"origin/{base}...HEAD", check=False).splitlines()


def ref_sha(repo: Path, ref: str = "HEAD") -> str | None:
    """The commit a ref points at (``HEAD``, ``refs/remotes/origin/main``), read from the repository's files without running git: cheap
    enough to ask on every poll. None when it cannot be read that way."""
    gitdir = Path(repo) / ".git"
    try:
        if gitdir.is_file():  # a linked worktree: "gitdir: <path>"
            gitdir = (Path(repo) / gitdir.read_text("utf-8").strip().removeprefix("gitdir: ")).resolve()
        dirs = [gitdir]
        if (gitdir / "commondir").is_file():  # a linked worktree keeps its branches in the main repository
            dirs.append((gitdir / (gitdir / "commondir").read_text("utf-8").strip()).resolve())
        for _ in range(5):  # HEAD -> refs/heads/x -> sha; a few symbolic hops at most
            loose = next((d / ref for d in dirs if (d / ref).is_file()), None)
            if loose is not None:
                text = loose.read_text("utf-8").strip()
                if not text.startswith("ref: "):
                    return text or None
                ref = text.removeprefix("ref: ")
                continue
            for packed in (d / "packed-refs" for d in dirs):
                for line in packed.read_text("utf-8").splitlines() if packed.is_file() else []:
                    sha, _, name = line.partition(" ")
                    if name == ref:
                        return sha
            return None
    except OSError:
        return None
    return None


def branch_name(ticket: str, title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    name = f"factory/{ticket}-{slug}"
    return name[:60].rstrip("-")


@dataclass
class Workspace:
    root: Path
    branch: str
    change: dict[str, Path] = field(default_factory=dict)
    reference: dict[str, Path] = field(default_factory=dict)  # read-only context, per ticket
    reference_failed: dict[str, str] = field(default_factory=dict)  # name -> why it could not be fetched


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
    def __init__(self, data_dir: Path, token: str | None = None):
        self.data = Path(data_dir)
        self.token = token  # for private repositories: sent as a one-shot header on clone and update, never stored in git config
        if str(self.data.resolve()).startswith("/mnt/"):
            raise WorkspaceError(f"{data_dir}: Workspaces must live on the WSL filesystem, never under /mnt (Windows drives)")

    # -- cache ---------------------------------------------------------------

    def refresh_caches(self, repos: dict[str, str]) -> dict[str, str]:
        """Create or update the cache clone of each repository; returns the error per repository that failed (best effort)."""
        failed = {}
        for name, url in repos.items():
            try:
                self._cache(name, url)
            except WorkspaceError as e:
                failed[name] = str(e)
        return failed

    def _cache(self, name: str, url: str) -> Path:
        cache = self.data / "cache" / f"{name}.git"
        auth = _auth_args(self.token)
        if cache.exists():
            git(cache, *auth, "remote", "update", "--prune")
        else:
            cache.parent.mkdir(parents=True, exist_ok=True)
            git(None, *auth, "clone", "--mirror", url, str(cache))
        return cache

    @staticmethod
    def _default_branch(cache: Path) -> str:
        head = git(cache, "symbolic-ref", "--short", "HEAD")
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
            git(None, "clone", "--reference", str(cache), str(cache), str(dest))
            git(dest, "remote", "set-url", "origin", url)
            git(dest, "checkout", "-b", ws.branch, f"origin/{default}")
            git(dest, "config", "user.name", "factory")
            git(dest, "config", "user.email", "factory@localhost")
            shutil.copyfile(dest / ".git" / "config", dest / ".git" / "factory-config.orig")
        for name, url in (reference_repos or {}).items():
            try:
                ws.reference[name] = self._reference(root, name, url)
            except WorkspaceError as e:  # context only: the ticket can go on without it
                ws.reference_failed[name] = str(e)
        return ws

    def _reference(self, root: Path, name: str, url: str) -> Path:
        """The ticket's own read-only copy of a repository it reads for context: the latest commit of its default branch, with no history
        and no link to the cache (the agent's container cannot see the cache). A resumed Run keeps the copy it had."""
        dest = root / ".context" / name
        if not dest.exists():
            cache = self._cache(name, url)
            dest.parent.mkdir(parents=True, exist_ok=True)
            git(None, "clone", "-q", "--depth", "1", "--no-tags", f"file://{cache}", str(dest))
            _readonly(dest)
        return dest

    def cleanup(self, ticket: str) -> None:
        remove_workspace(self.data, ticket)


def remove_workspace(data_dir: Path, ticket: str) -> bool:
    """Delete a ticket's Workspace (its clones of the change repositories and its copies of the context ones). The caches stay.
    Returns whether there was one."""
    root = Path(data_dir) / "workspaces" / ticket
    if not root.exists():
        return False
    _writable(root)  # the agent may have left read-only files behind
    shutil.rmtree(root)
    return True


# -- git hygiene --------------------------------------------------------------


def sanitize_git(repo: Path) -> None:
    """Undo what an agent may have planted in .git: hooks and dangerous config keys."""
    hooks = repo / ".git" / "hooks"
    if hooks.exists():
        shutil.rmtree(hooks)
    hooks.mkdir()
    out = git(repo, "config", "--local", "--list", check=False)
    for line in out.splitlines():
        key = line.split("=", 1)[0]
        if DANGEROUS_CONFIG.match(key.lower()):
            git(repo, "config", "--local", "--unset-all", key, check=False)
    for extra in ("info/attributes", "info/exclude"):
        p = repo / ".git" / extra
        if extra.endswith("attributes") and p.exists():
            p.unlink()


def changed_protected_paths(repo: Path, base: str) -> list[str]:
    names = git(repo, "diff", "--name-only", f"{base}...HEAD").splitlines()
    names += [line[3:] for line in git(repo, "status", "--porcelain").splitlines()]  # uncommitted too
    flagged = {n for n in names if any(fnmatch.fnmatch(n, pat) or fnmatch.fnmatch(Path(n).name, pat) for pat in PROTECTED)}
    return sorted(flagged)


BUILD_FILES = ["pom.xml", "*/pom.xml", "build.gradle*", "*/build.gradle*", "settings.gradle*", "package.json", "*/package.json",
               "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "requirements*.txt", "pyproject.toml", "setup.py", "Gemfile*", "go.mod",
               "Cargo.toml", "Makefile", ".mvn/*", "mvnw", "*/mvnw", "*surefire*", "*failsafe*", "pytest.ini", "tox.ini", "jest.config.*", "vitest.config.*"]


def _matches(name: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(name, p) or fnmatch.fnmatch(Path(name).name, p) for p in patterns)


TEST_FILE = re.compile(r"(^|/)(test|tests|__tests__)/|Test\.|Tests\.|IT\.java$|\.(spec|test)\.[jt]sx?$|_test\.py$|^test_")


def is_test_file(name: str) -> bool:
    return bool(TEST_FILE.search(name))


def _size(rows: list[dict]) -> dict:
    """Files and changed lines of some rows. Binary files have no line counts: they count as files only."""
    return {"files": len(rows), "added": sum(r["added"] or 0 for r in rows), "removed": sum(r["removed"] or 0 for r in rows)}


def diff_summary(repo: Path, base: str, red_sha: str | None = None) -> dict:
    """What the agents changed, for the person who approves the merge: every file with its size, and a red flag on the risky ones.
    ``flags`` per file: ci (protected path), build (build or test configuration), new-test (a test file added after the red check)."""
    rows = []
    for line in git(repo, "diff", "--numstat", f"{base}...HEAD", check=False).splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        added, removed, name = parts
        flags = []
        if _matches(name, PROTECTED):
            flags.append("ci")
        if _matches(name, BUILD_FILES):
            flags.append("build")
        rows.append({"file": name, "added": int(added) if added.isdigit() else None, "removed": int(removed) if removed.isdigit() else None, "flags": flags})
    if red_sha:
        late = set(git(repo, "diff", "--name-only", "--diff-filter=A", f"{red_sha}..HEAD", check=False).splitlines())
        for r in rows:
            if r["file"] in late and is_test_file(r["file"]):
                r["flags"].append("new-test")
    tests = [r for r in rows if is_test_file(r["file"])]
    return {"files": rows, "flagged": sum(1 for r in rows if r["flags"]), "total": len(rows),
            "production": _size([r for r in rows if r not in tests]), "tests": _size(tests)}


def _is_ancestor(repo: Path, a: str, b: str) -> bool:
    return subprocess.run(["git", *HARDEN, "merge-base", "--is-ancestor", a, b], cwd=repo, env=git_env()).returncode == 0


def merged_baseline(repo: Path, base: str, red: str) -> tuple[str, set[str], str]:
    """What the acceptance tests should look like now. Normally that is the red commit. When the branch has since merged a newer base branch
    (a conflict fix), it is the red commit *plus* the base commit it merged, computed by git without touching the working tree. Files the merge could not do
    by itself were resolved by the agent: they come back as the second value and are not judged. The third value is the base commit the first one
    builds on: diffing the two shows what the test-first step itself wrote."""
    # The newest base commit this branch actually contains (the base may have moved on since the agent merged it).
    contained = subprocess.run(["git", *HARDEN, "merge-base", "HEAD", base], cwd=repo, env=git_env(), capture_output=True, text=True).stdout.strip()
    fork = subprocess.run(["git", *HARDEN, "merge-base", red, base], cwd=repo, env=git_env(), capture_output=True, text=True).stdout.strip() or base
    if not contained or _is_ancestor(repo, contained, red):
        return red, set(), fork
    r = subprocess.run(["git", *HARDEN, "merge-tree", "--write-tree", "--name-only", red, contained], cwd=repo, env=git_env(), capture_output=True, text=True)
    out = r.stdout.splitlines()
    if r.returncode not in (0, 1) or not out:
        return red, set(), fork
    return out[0], (set(out[1:]) if r.returncode == 1 else set()), contained


def fetch_base(repo: Path, base: str, token: str | None = None, remote: str = "origin") -> None:
    """Bring origin/<base> up to date as the engine (the agent's container has no network and no credentials)."""
    sanitize_git(repo)
    args = []
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        args += ["-c", f"http.extraheader=Authorization: Basic {basic}"]
    git(repo, *args, "fetch", "--no-tags", remote, f"+{base}:refs/remotes/{remote}/{base}")
    # The workspace borrows objects from the engine's cache (alternates), and that path does not exist inside the agent's container: git would
    # skip copying objects the cache already has, and the agent could not read the new base. Copy everything reachable into the workspace itself.
    git(repo, "repack", "-a", "-d", "-q")


def refresh_base_note(repo: Path, base: str, token: str | None = None) -> str:
    """Fetch the base branch for the agent that has to merge it. Never raises: returns '' when it worked, else a note to add to the agent's instructions."""
    try:
        fetch_base(repo, base, token=token)
    except Exception as e:  # noqa: BLE001 - the fix loop can still try; never fail the Run over a refresh
        return f" (The factory could not refresh origin/{base}: {e})"
    return ""


def _auth_args(token: str | None) -> list[str]:
    if not token:
        return []
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return ["-c", f"http.extraheader=Authorization: Basic {basic}"]


def git_push(repo: Path, branch: str, token: str | None = None, remote: str = "origin") -> None:
    """Push as the engine: sanitized repo, clean config, token only in a one-shot header."""
    sanitize_git(repo)
    git(repo, *_auth_args(token), "push", "--no-verify", remote, f"{branch}:{branch}")
