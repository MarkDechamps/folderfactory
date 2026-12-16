"""The janitor of one server never removes another live server's containers (its proxy and gateway: that server's agents then cannot
reach the model, EAI_AGAIN)."""

import stat
from pathlib import Path

from factory.container_agent import list_leftovers

# Three containers: one of project "shop", one of project "gateway", one left by a server of no project.
FAKE = """#!/bin/sh
case "$*" in
  *"label=factory.project=shop"*) echo aaa ;;
  *"label=factory.project=gateway"*) echo bbb ;;
  *"label=factory.run"*) printf 'aaa shop\\nbbb gateway\\nccc \\n' ;;
esac
"""


def fake_docker(tmp_path: Path) -> str:
    d = tmp_path / "docker"
    d.write_text(FAKE)
    d.chmod(d.stat().st_mode | stat.S_IEXEC)
    return str(d)


def test_a_project_server_lists_only_its_own_containers(tmp_path):
    assert list_leftovers(fake_docker(tmp_path), project="shop") == ["aaa"]


def test_a_server_of_no_project_leaves_every_project_alone(tmp_path):
    assert list_leftovers(fake_docker(tmp_path)) == ["ccc"]
