from pathlib import Path

import pytest

from factory.sandbox import Mount, Profile, SandboxError, docker_run_args, check_mount, check_env

P = Profile(name="agent", network="fx-int", proxy="http://fx-proxy:3128", gateway="http://fx-gw:8080")


def args(**kw):
    base = dict(name="fx-r1-grill-1", run_id="r1", image="img:1", profile=P,
                mounts=[Mount(Path("/work/ws"), "/work", False)], env={"A": "1"}, command=["claude", "-p", "hi"])
    base.update(kw)
    return docker_run_args(**base)


def test_hardening_flags_present():
    a = args()
    assert a[:3] == ["docker", "run", "--rm"]
    for flag in ["--cap-drop", "--read-only", "--pids-limit", "--memory", "--cpus"]:
        assert flag in a
    assert a[a.index("--cap-drop") + 1] == "ALL"
    assert "no-new-privileges" in a
    assert a[a.index("--user") + 1] == "1001:1001"
    assert "--privileged" not in a


def test_labels_name_network_and_command_tail():
    a = args()
    assert a[a.index("--name") + 1] == "fx-r1-grill-1"
    assert "factory.run=r1" in a
    assert a[a.index("--network") + 1] == "fx-int"
    assert a[-3:] == ["claude", "-p", "hi"]
    assert a[a.index("img:1") - 1] != "img:1"  # image is followed by the command


def test_a_project_profile_labels_the_container_with_its_project():
    from dataclasses import replace
    assert "factory.project=shop" in args(profile=replace(P, project="shop"))
    assert not any(x.startswith("factory.project=") for x in args())


def test_proxy_and_gateway_env():
    a = args()
    env = {a[i + 1].split("=", 1)[0]: a[i + 1].split("=", 1)[1] for i, x in enumerate(a) if x == "-e"}
    assert env["HTTPS_PROXY"] == "http://fx-proxy:3128"
    assert env["ANTHROPIC_BASE_URL"] == "http://fx-gw:8080"
    assert env["ANTHROPIC_API_KEY"] == "dummy-key-held-by-gateway"
    assert env["NO_PROXY"] == "fx-gw"
    assert env["A"] == "1"


def test_mounts_are_explicit_and_readonly_flag_respected():
    a = args(mounts=[Mount(Path("/work/ws"), "/work", False), Mount(Path("/skills"), "/skills", True)])
    vols = [a[i + 1] for i, x in enumerate(a) if x == "-v"]
    assert vols == ["/work/ws:/work", "/skills:/skills:ro"]


@pytest.mark.parametrize("bad", [
    "/var/run/docker.sock", "/run/docker.sock", "~/.ssh", "~/.claude", "~/.config/gh", "~/.aws", "~", "/mnt/c/Users", "/mnt/c", "/",
])
def test_forbidden_mounts_rejected(bad):
    path = Path(bad).expanduser()
    with pytest.raises(SandboxError):
        check_mount(Mount(path, "/x", False))


def test_forbidden_mount_via_symlink(tmp_path):
    link = tmp_path / "link"
    link.symlink_to(Path("~/.ssh").expanduser())
    with pytest.raises(SandboxError):
        check_mount(Mount(link, "/x", False))


def test_child_of_forbidden_dir_rejected():
    with pytest.raises(SandboxError):
        check_mount(Mount(Path("~/.ssh/keys").expanduser(), "/x", False))


@pytest.mark.parametrize("key", ["GITHUB_TOKEN", "GH_TOKEN", "JIRA_API_TOKEN", "DOCKER_HOST", "SSH_AUTH_SOCK", "AWS_SECRET_ACCESS_KEY", "GIT_ASKPASS"])
def test_credential_env_rejected(key):
    with pytest.raises(SandboxError):
        check_env({key: "x"})
    with pytest.raises(SandboxError):
        args(env={key: "x"})


def test_anthropic_key_env_rejected_when_gateway_holds_it():
    with pytest.raises(SandboxError):
        args(env={"ANTHROPIC_API_KEY": "sk-real"})


def test_no_network_profile_means_none_network():
    a = args(profile=Profile(name="offline", network=None))
    assert a[a.index("--network") + 1] == "none"
