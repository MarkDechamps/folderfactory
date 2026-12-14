"""Private package repositories: the runner and the agents get the credentials by name, never by value on a command line or in a file."""

import pytest

from factory.runtime import Project, build_secrets, maven_proxy_settings
from factory.sandbox import FROM_ENGINE, Profile, SandboxError, docker_run_args

MAVEN = {"localRepository": "/cache/repository",
         "servers": {"private-1": {"username": "x", "passwordEnv": "PACKAGE_REGISTRY_PAT", "origin": "https://maven.pkg.github.com"},
                     "private-2": {"username": "x", "passwordEnv": "PACKAGE_REGISTRY_PAT", "origin": "https://maven.pkg.github.com"}}}


def test_maven_settings_name_the_servers_with_their_origin_and_an_env_placeholder():
    xml = maven_proxy_settings("proxy", 3128, MAVEN)
    assert "<localRepository>/cache/repository</localRepository>" in xml and "<host>proxy</host><port>3128</port>" in xml
    assert xml.count("<password>${env.PACKAGE_REGISTRY_PAT}</password>") == 2
    assert xml.count("<repositoryOrigin>https://maven.pkg.github.com</repositoryOrigin>") == 2  # Maven 3.10 sends no credentials without it
    assert maven_proxy_settings("proxy", 3128) == maven_proxy_settings("proxy", 3128, {})  # projects without private repositories: as before


def test_a_build_secret_reaches_docker_by_name_only(monkeypatch, tmp_path):
    monkeypatch.setenv("PACKAGE_REGISTRY_PAT", "ghp_secretvalue")
    env = build_secrets(Project({"maven": MAVEN}, tmp_path / "project.json"))
    assert env == {"PACKAGE_REGISTRY_PAT": FROM_ENGINE}
    args = docker_run_args(name="n", run_id="r", image="i", profile=Profile(name="runner"), mounts=[], env=env, command=["true"])
    assert "PACKAGE_REGISTRY_PAT" in args and not any("ghp_secretvalue" in a for a in args)


def test_a_missing_build_secret_stops_the_start_not_a_run(monkeypatch, tmp_path):
    monkeypatch.delenv("PACKAGE_REGISTRY_PAT", raising=False)
    with pytest.raises(RuntimeError, match="PACKAGE_REGISTRY_PAT is not set"):
        build_secrets(Project({"maven": MAVEN}, tmp_path / "project.json"))
    with pytest.raises(SandboxError, match="not set"):
        docker_run_args(name="n", run_id="r", image="i", profile=Profile(name="runner"), mounts=[],
                        env={"PACKAGE_REGISTRY_PAT": FROM_ENGINE}, command=["true"])


def test_secret_looking_names_are_still_refused_when_passed_by_value():
    with pytest.raises(SandboxError):
        docker_run_args(name="n", run_id="r", image="i", profile=Profile(name="runner"), mounts=[], env={"NPM_TOKEN": "x"}, command=["true"])


def test_the_engine_points_containers_at_the_test_docker_daemon_and_nothing_else_can():
    args = docker_run_args(name="n", run_id="r", image="i", profile=Profile(name="runner", docker_host="fx-p-docker"), mounts=[], env={},
                           command=["true"])
    assert "DOCKER_HOST=tcp://fx-p-docker:2375" in args and "TESTCONTAINERS_HOST_OVERRIDE=fx-p-docker" in args
    assert "TESTCONTAINERS_RYUK_DISABLED=true" in args and any(a.startswith("NO_PROXY=") and "fx-p-docker" in a for a in args)
    plain = docker_run_args(name="n", run_id="r", image="i", profile=Profile(name="runner"), mounts=[], env={}, command=["true"])
    assert not any(a.startswith("DOCKER_HOST") for a in plain)
    with pytest.raises(SandboxError):  # a project cannot choose the daemon itself
        docker_run_args(name="n", run_id="r", image="i", profile=Profile(name="runner"), mounts=[],
                        env={"DOCKER_HOST": "unix:///var/run/docker.sock"}, command=["true"])


def test_container_limits_are_a_project_choice(tmp_path):
    from factory.runtime import container_limits
    assert container_limits(Project({"containerLimits": {"pids": "4096", "memory": "6g"}}, tmp_path / "p.json")) == {"pids": 4096, "memory": "6g"}
    assert container_limits(Project({}, tmp_path / "p.json")) == {}
    with pytest.raises(ValueError, match="unknown"):
        container_limits(Project({"containerLimits": {"privileged": True}}, tmp_path / "p.json"))
