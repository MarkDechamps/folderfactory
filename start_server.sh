#!/usr/bin/env bash
# Start the Factory web server and worker for a project.
#   ./start_server.sh [--restart] [project.json | project-name] [port]
#   Without a project: the only ~/.factory/<name>/project.json, or a choice when there are several.
#   --restart stops a server already running for the project, then starts a new one.
# Credentials come from the environment, or from ~/.factory/env (one KEY=value per line, never committed).
# FACTORY_GITHUB_TOKEN falls back to `gh auth token` when unset.
#   FACTORY_GITHUB_TOKEN and FACTORY_CLAUDE_OAUTH_TOKEN (subscription mode) or FACTORY_ANTHROPIC_API_KEY (API mode)
#   With a Jira tracker: FACTORY_JIRA_EMAIL and FACTORY_JIRA_TOKEN (an API token from id.atlassian.com).
#   Build secrets the project names (maven.servers.*.passwordEnv) are read from Windows when unset (scripts/windows_env.sh).
set -euo pipefail
started=0
trap 'rc=$?; if [ "$started" = 0 ] && [ "$rc" != 0 ]; then echo "Server not started." >&2; fi' EXIT
restart=0
if [ "${1:-}" = "--restart" ]; then restart=1; shift; fi
here="$(cd "$(dirname "$0")" && pwd)"
project="${1:-}"
if [ -z "$project" ]; then
  mapfile -t found < <(ls -1 "$HOME"/.factory/*/project.json 2>/dev/null)
  if [ "${#found[@]}" -eq 0 ]; then
    echo "No project found in ~/.factory/. Create ~/.factory/<name>/project.json (see factory/examples/project.example.json)," >&2
    echo "or pass the path: ./start_server.sh path/to/project.json" >&2; exit 1
  elif [ "${#found[@]}" -eq 1 ]; then
    project="${found[0]}"
  elif [ -t 0 ]; then
    echo "Several projects in ~/.factory/:" >&2
    for i in "${!found[@]}"; do echo "  $((i + 1)). $(basename "$(dirname "${found[$i]}")")" >&2; done
    read -r -p "Which one? [1-${#found[@]}] " pick
    [[ "$pick" =~ ^[0-9]+$ ]] && [ "$pick" -ge 1 ] && [ "$pick" -le "${#found[@]}" ] || { echo "No such choice." >&2; exit 1; }
    project="${found[$((pick - 1))]}"
  else
    echo "Several projects in ~/.factory/; name one: ./start_server.sh <name>" >&2; exit 1
  fi
elif [ ! -f "$project" ] && [ -f "$HOME/.factory/$project/project.json" ]; then
  project="$HOME/.factory/$project/project.json"  # a project name instead of a path
fi
[ -f "$project" ] || { echo "Project file not found: $project" >&2; exit 1; }
project="$(cd "$(dirname "$project")" && pwd)/$(basename "$project")"
echo "Project: $project" >&2
port="${2:-8765}"

pids="$(pgrep -f "factory start --project $project" || true)"
if [ -n "$pids" ] && [ "$restart" = 0 ]; then
  echo "A server for this project is already running (pid $pids). Stop it first: kill $pids, or use --restart" >&2; exit 1
fi

if [ ! -x "$here/factory/.venv/bin/python" ] || [ ! -x "$here/factory/.venv/bin/factory" ]; then
  echo "The factory environment (factory/.venv) is missing or broken. Run ./setup.sh first." >&2; exit 1
fi
if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is not installed (the 'docker' command was not found). Install Docker Desktop (or Docker Engine) and try again." >&2; exit 1
fi
if ! docker_err="$(docker info 2>&1 >/dev/null)"; then
  echo "Docker is installed but not running (or not reachable)." >&2
  if grep -qi microsoft /proc/version 2>/dev/null; then
    echo "  Start Docker Desktop on Windows and make sure WSL integration is enabled for this distro" >&2
    echo "  (Docker Desktop > Settings > Resources > WSL integration), then rerun." >&2
  elif [ "$(uname -s)" = Darwin ]; then
    echo "  Start Docker Desktop (open -a Docker), wait until it says it is running, then rerun." >&2
  else
    echo "  Start the daemon (e.g. 'sudo systemctl start docker') or Docker Desktop, then rerun." >&2
    echo "  If it is running, check that your user may access it (docker group / permissions)." >&2
  fi
  echo "Details: $(printf '%s' "$docker_err" | head -n 1)" >&2
  exit 1
fi

if [ -f "$HOME/.factory/env" ]; then
  set -a; . "$HOME/.factory/env"; set +a
fi
if [ -z "${FACTORY_GITHUB_TOKEN:-}" ] && command -v gh >/dev/null 2>&1; then
  if FACTORY_GITHUB_TOKEN="$(gh auth token 2>/dev/null)" && [ -n "$FACTORY_GITHUB_TOKEN" ]; then
    export FACTORY_GITHUB_TOKEN
    echo "FACTORY_GITHUB_TOKEN not set: using the gh login (full account access)." >&2
  else
    FACTORY_GITHUB_TOKEN=""
  fi
fi
if [ -z "${FACTORY_GITHUB_TOKEN:-}" ]; then
  if [ ! -t 0 ]; then
    echo "FACTORY_GITHUB_TOKEN is not set and gh is not logged in. Export it, or put it in ~/.factory/env." >&2; exit 1
  fi
  echo "No GitHub token found. Create a fine-grained token (Issues, Pull requests, Contents: read/write on the one repo) at:" >&2
  echo "  https://github.com/settings/personal-access-tokens/new" >&2
  read -r -s -p "Paste the token (input hidden, empty to cancel): " FACTORY_GITHUB_TOKEN; echo >&2
  [ -n "$FACTORY_GITHUB_TOKEN" ] || { echo "No token given." >&2; exit 1; }
  export FACTORY_GITHUB_TOKEN
  read -r -p "Save it to ~/.factory/env for next time? [y/N] " save
  if [ "$save" = y ] || [ "$save" = Y ]; then
    mkdir -p "$HOME/.factory"; touch "$HOME/.factory/env"; chmod 600 "$HOME/.factory/env"
    printf 'FACTORY_GITHUB_TOKEN=%s\n' "$FACTORY_GITHUB_TOKEN" >> "$HOME/.factory/env"
    echo "Saved to ~/.factory/env." >&2
  fi
fi
if [ -z "${FACTORY_CLAUDE_OAUTH_TOKEN:-}" ] && [ -z "${FACTORY_ANTHROPIC_API_KEY:-}" ]; then
  if [ ! -t 0 ]; then
    echo "Set FACTORY_CLAUDE_OAUTH_TOKEN (subscription) or FACTORY_ANTHROPIC_API_KEY (API key)." >&2; exit 1
  fi
  echo "No Claude credential found. For a subscription, run 'claude setup-token' in another terminal and copy the token it prints." >&2
  echo "(For an API key instead, export FACTORY_ANTHROPIC_API_KEY and rerun.)" >&2
  read -r -s -p "Paste the OAuth token (input hidden, empty to cancel): " FACTORY_CLAUDE_OAUTH_TOKEN; echo >&2
  [ -n "$FACTORY_CLAUDE_OAUTH_TOKEN" ] || { echo "No token given." >&2; exit 1; }
  export FACTORY_CLAUDE_OAUTH_TOKEN
  read -r -p "Save it to ~/.factory/env for next time? [y/N] " save
  if [ "$save" = y ] || [ "$save" = Y ]; then
    mkdir -p "$HOME/.factory"; touch "$HOME/.factory/env"; chmod 600 "$HOME/.factory/env"
    printf 'FACTORY_CLAUDE_OAUTH_TOKEN=%s\n' "$FACTORY_CLAUDE_OAUTH_TOKEN" >> "$HOME/.factory/env"
    echo "Saved to ~/.factory/env." >&2
  fi
fi
# What the project needs besides GitHub and Claude: its tracker kind and its build secrets.
py="$here/factory/.venv/bin/python"
tracker_kind="$("$py" -c 'import json,sys; print((json.load(open(sys.argv[1])).get("tracker") or {}).get("kind","github"))' "$project")"
secret_names="$("$py" -c 'import json,sys; m=json.load(open(sys.argv[1])).get("maven") or {}; print(" ".join(sorted({s["passwordEnv"] for s in (m.get("servers") or {}).values()})))' "$project")"

if [ "$tracker_kind" = jira ]; then
  ask_secret() {  # ask_secret NAME "prompt" hidden(1|0)
    local name="$1" prompt="$2" hidden="$3" value save
    if [ ! -t 0 ]; then echo "$name is not set. Export it, or put it in ~/.factory/env." >&2; exit 1; fi
    if [ "$hidden" = 1 ]; then read -r -s -p "$prompt" value; echo >&2; else read -r -p "$prompt" value; fi
    [ -n "$value" ] || { echo "Nothing given." >&2; exit 1; }
    export "$name=$value"
    read -r -p "Save it to ~/.factory/env for next time? [y/N] " save
    if [ "$save" = y ] || [ "$save" = Y ]; then
      mkdir -p "$HOME/.factory"; touch "$HOME/.factory/env"; chmod 600 "$HOME/.factory/env"
      printf '%s=%s\n' "$name" "$value" >> "$HOME/.factory/env"
      echo "Saved to ~/.factory/env." >&2
    fi
  }
  if [ -z "${FACTORY_JIRA_EMAIL:-}" ]; then
    ask_secret FACTORY_JIRA_EMAIL "Your Atlassian (Jira) email address: " 0
  fi
  if [ -z "${FACTORY_JIRA_TOKEN:-}" ]; then
    echo "No Jira API token found. Create one at https://id.atlassian.com/manage-profile/security/api-tokens" >&2
    ask_secret FACTORY_JIRA_TOKEN "Paste the Jira API token (input hidden, empty to cancel): " 1
  fi
fi

for name in $secret_names; do
  if [ -z "${!name:-}" ]; then
    if value="$("$here/scripts/windows_env.sh" "$name" 2>/dev/null)"; then
      export "$name=$value"
      echo "$name: read from Windows." >&2
    else
      echo "Build secret $name is not set, and Windows does not have it either. Export it, or put it in ~/.factory/env." >&2; exit 1
    fi
  fi
done

# The web UI is built output (ui/dist, not in git): build it when it is missing or older than its sources, for example after a git pull.
# Before the old server stops, so a failed build leaves it running.
ui="$here/factory/ui"
if [ ! -f "$ui/dist/index.html" ] || [ -n "$(find "$ui/src" "$ui/index.html" "$ui/package.json" "$ui"/vite.config.* "$ui"/tsconfig*.json \
     -newer "$ui/dist/index.html" -print -quit 2>/dev/null)" ]; then
  echo "Building the web UI (its sources changed)..." >&2
  "$here/factory/build_ui.sh" >&2 || { echo "The web UI did not build; see the output above." >&2; exit 1; }
fi

if [ -n "$pids" ]; then
  echo "Stopping running server (pid $pids)..." >&2
  kill $pids
  for _ in $(seq 1 50); do
    pgrep -f "factory start --project $project" >/dev/null || break
    sleep 0.2
  done
  if pgrep -f "factory start --project $project" >/dev/null; then
    echo "Server did not stop within 10s. Stop it manually: kill -9 $pids" >&2; exit 1
  fi
fi

# The server writes server_url once it holds a port: the one asked for, or a free one when that is in use.
url_file="$(dirname "$project")/server_url"
rm -f "$url_file"
"$here/factory/.venv/bin/factory" start --project "$project" --port "$port" &
srv=$!
trap 'kill "$srv" 2>/dev/null' INT TERM
for _ in $(seq 1 100); do
  kill -0 "$srv" 2>/dev/null || break
  url="$(cat "$url_file" 2>/dev/null || true)"
  bound="${url##*:}"
  if [ -n "$url" ] && (exec 3<>"/dev/tcp/127.0.0.1/$bound") 2>/dev/null; then
    started=1
    [ "$bound" = "$port" ] || echo "Port $port is in use; the server took port $bound instead." >&2
    echo "Server started on $url (pid $srv). Ctrl-C to stop." >&2
    break
  fi
  sleep 0.2
done
rc=0
wait "$srv" || rc=$?
[ "$started" = 1 ] && echo "Server stopped." >&2
exit "$rc"
