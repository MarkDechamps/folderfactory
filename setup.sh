#!/usr/bin/env bash
# Check what the Factory server needs and install what is missing, asking before each change.
#   ./setup.sh [--yes] [project.json | project-name]   (a project that is missing, empty or incomplete can be created here)
#   --yes answers yes to every question (no prompts).
# Without a project: the only ~/.factory/<name>/project.json, if there is exactly one; its images are then checked too.
# Checks: Python >= 3.12 with venv, factory/.venv with the factory package, Docker and its daemon,
# the project's agent and runner images, the built web UI, and (optional) the gh CLI.
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
assume_yes=0
if [ "${1:-}" = "--yes" ] || [ "${1:-}" = "-y" ]; then assume_yes=1; shift; fi
project="${1:-}"

missing=0   # problems still open at the end
ok()   { printf '  \033[32mok\033[0m    %s\n' "$*"; }
bad()  { printf '  \033[31mFAIL\033[0m  %s\n' "$*"; }
note() { printf '  \033[33mnote\033[0m  %s\n' "$*"; }
# confirm "question": yes with --yes; no without a terminal to ask on.
confirm() {
  [ "$assume_yes" = 1 ] && return 0
  [ -t 0 ] || { echo "        (no terminal to ask; rerun with --yes to accept)"; return 1; }
  local a; read -r -p "        $1 [y/N] " a; [ "$a" = y ] || [ "$a" = Y ]
}
run() { echo "        \$ $*"; "$@"; }

echo "Python"
py_ok=0
if ! command -v python3 >/dev/null 2>&1; then
  bad "python3 not found"
  if command -v apt-get >/dev/null 2>&1 && confirm "Install python3 with apt (sudo)?"; then
    run sudo apt-get update && run sudo apt-get install -y python3
  fi
fi
if command -v python3 >/dev/null 2>&1; then
  pyver="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
  if python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then
    ok "python3 $pyver"; py_ok=1
  else
    bad "python3 $pyver is too old (3.12 or newer needed); install a newer Python and rerun"; missing=1
  fi
fi

if [ "$py_ok" = 1 ]; then
  if python3 -c 'import venv, ensurepip' 2>/dev/null; then
    ok "venv module"
  else
    bad "venv module (ensurepip) missing"
    if command -v apt-get >/dev/null 2>&1 && confirm "Install python$pyver-venv with apt (sudo)?"; then
      run sudo apt-get update && run sudo apt-get install -y "python$pyver-venv"
    fi
    python3 -c 'import venv, ensurepip' 2>/dev/null && ok "venv module" || { missing=1; py_ok=0; }
  fi
fi

echo "Factory environment (factory/.venv)"
venv="$here/factory/.venv"
venv_ok() { [ -x "$venv/bin/factory" ] && "$venv/bin/python" -c 'import factory, fastapi, uvicorn, jsonschema' 2>/dev/null; }
if venv_ok; then
  ok "factory/.venv ($("$venv/bin/python" --version 2>&1))"
elif [ "$py_ok" = 0 ]; then
  bad "factory/.venv missing or broken; fix Python first"; missing=1
else
  if [ -d "$venv" ]; then
    bad "factory/.venv is broken (for example its Python was removed by an upgrade)"
    q="Recreate factory/.venv and install the factory package into it?"
  else
    bad "factory/.venv does not exist"
    q="Create factory/.venv and install the factory package into it?"
  fi
  if confirm "$q"; then
    [ -d "$venv" ] && run rm -rf "$venv"
    run python3 -m venv "$venv" && run "$venv/bin/pip" install -q --upgrade pip \
      && (cd "$here/factory" && run "$venv/bin/pip" install -q -e '.[dev]')
  fi
  venv_ok && ok "factory/.venv" || missing=1
fi

echo "Docker"
docker_ok=0
if ! command -v docker >/dev/null 2>&1; then
  bad "docker not found. Install Docker Desktop (on WSL: enable WSL integration for this distro) or Docker Engine, then rerun"
  missing=1
elif docker info >/dev/null 2>&1; then
  ok "docker $(docker info --format '{{.ServerVersion}}' 2>/dev/null)"; docker_ok=1
else
  bad "docker is installed but its daemon is not reachable"
  if command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files docker.service >/dev/null 2>&1 \
     && confirm "Start the docker service (sudo systemctl start docker)?"; then
    run sudo systemctl start docker
  else
    note "start Docker Desktop, or check that your user is in the docker group"
  fi
  docker info >/dev/null 2>&1 && { ok "docker daemon"; docker_ok=1; } || missing=1
fi

echo "Project"
# The project file: the path or ~/.factory/<name>/project.json given, else the only one in ~/.factory/.
mapfile -t found < <(ls -1 "$HOME"/.factory/*/project.json 2>/dev/null)
if [ -z "$project" ]; then
  if [ "${#found[@]}" -eq 1 ]; then project="${found[0]}"
  elif [ "${#found[@]}" -gt 1 ]; then note "several projects in ~/.factory/; name one to check it: ./setup.sh <name>"; fi
elif [[ "$project" != */* && "$project" != *.json ]]; then
  project="$HOME/.factory/$project/project.json"  # a project name
fi
project_state() {  # prints: missing | empty | invalid | incomplete | ok
  if [ ! -e "$project" ]; then echo missing; elif [ ! -s "$project" ]; then echo empty
  else python3 -c '
import json, sys
try: d = json.load(open(sys.argv[1]))
except Exception: print("invalid"); sys.exit()
need = ["name", "github", "bundle", "repos", "testCommand", "agentImage", "runnerImage", "dataDir"]
print("ok" if isinstance(d, dict) and all(k in d for k in need) else "incomplete")' "$project"; fi
}
images=()
if ! command -v python3 >/dev/null 2>&1; then
  note "cannot check or create a project without python3"
elif [ -z "$project" ] && [ "${#found[@]}" -gt 1 ]; then
  :
else
  state=missing; [ -n "$project" ] && state="$(project_state)"
  if [ "$state" != ok ]; then
    case "$state" in
      missing) if [ -n "$project" ]; then bad "$project does not exist"; else bad "no project in ~/.factory/"; fi ;;
      empty) bad "$project is empty" ;;
      invalid) bad "$project is not valid JSON" ;;
      incomplete) bad "$project misses required fields (see factory/examples/project.example.json)" ;;
    esac
    if [ ! -t 0 ]; then
      note "creating a project asks questions: run ./setup.sh in a terminal"
    elif confirm "Create the project file now (a few questions; nothing is written before you confirm)?"; then
      if [ -z "$project" ]; then
        read -r -p "        Project name: " pname
        [[ "$pname" =~ ^[A-Za-z0-9][A-Za-z0-9_-]*$ ]] && project="$HOME/.factory/$pname/project.json" || echo "        Not a valid name."
      fi
      [ -n "$project" ] && python3 "$here/scripts/new_project.py" "$project"
    fi
    [ -n "$project" ] && state="$(project_state)"
  fi
  if [ "$state" = ok ]; then
    ok "$project"
    mapfile -t images < <(python3 -c 'import json, sys; d = json.load(open(sys.argv[1])); print(d["agentImage"]); print(d["runnerImage"])' "$project")
  else
    missing=1
  fi
fi

# Images this repo can build: tag -> "dockerfile context" (paths under factory/).
declare -A recipe=(
  [fx-agent:spike]="docker/agent.Dockerfile docker"
  [fx-pytest:spike]="docker/pytest.Dockerfile docker"
  [fx-runner:spike]="spikes/sandbox/Dockerfile.runner spikes/sandbox"
  [fx-java-runner:dev]="docker/java-runner.Dockerfile docker"
  [fx-java-agent:dev]="docker/java-agent.Dockerfile docker"
)
declare -A needs=( [fx-java-agent:dev]="fx-java-runner:dev" )
build_image() {  # build_image TAG: builds what it is based on first
  local tag="$1" dep="${needs[$1]:-}"
  if [ -n "$dep" ] && ! docker image inspect "$dep" >/dev/null 2>&1; then build_image "$dep" || return 1; fi
  set -- ${recipe[$tag]}
  (cd "$here/factory" && run docker build -f "$1" -t "$tag" "$2")
}
if [ "${#images[@]}" -gt 0 ]; then
  echo "Docker images"
  for img in "${images[@]}"; do
    if [ "$docker_ok" = 0 ]; then note "$img: not checked (Docker not available)"; continue; fi
    if docker image inspect "$img" >/dev/null 2>&1; then ok "$img"; continue; fi
    bad "$img not found locally"
    if [ -n "${recipe[$img]:-}" ]; then
      confirm "Build $img from factory/${recipe[$img]%% *} (several minutes)?" && build_image "$img"
    else
      confirm "Pull $img from its registry?" && run docker pull "$img"
    fi
    docker image inspect "$img" >/dev/null 2>&1 && ok "$img" || missing=1
  done
fi

echo "Web UI"
if [ -f "$here/factory/ui/dist/index.html" ]; then
  ok "factory/ui/dist built (start_server.sh rebuilds it when its sources change)"
elif [ "$docker_ok" = 0 ]; then
  note "factory/ui/dist not built; it needs Docker (start_server.sh builds it on start)"
elif confirm "Build the web UI now in a Node container (otherwise start_server.sh does it on start)?"; then
  run "$here/factory/build_ui.sh" && ok "factory/ui/dist built" || missing=1
else
  note "factory/ui/dist not built; start_server.sh builds it on start"
fi

echo "Optional"
if command -v gh >/dev/null 2>&1; then ok "gh (start_server.sh can use its login when FACTORY_GITHUB_TOKEN is unset)"
else note "gh not installed: set FACTORY_GITHUB_TOKEN or put it in ~/.factory/env"; fi

echo
if [ "$missing" = 0 ]; then
  echo "Everything is in place. Start the server with ./start_server.sh"
else
  echo "Some things are still missing (see FAIL above). Fix them and rerun ./setup.sh"; exit 1
fi
