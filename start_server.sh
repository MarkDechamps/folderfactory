#!/usr/bin/env bash
# Start the Factory web server and worker for a project.
#   ./start_server.sh [--restart] [project.json] [port]
#   --restart stops a server already running for the project, then starts a new one.
# Credentials come from the environment, or from ~/.factory/env (one KEY=value per line, never committed).
# FACTORY_GITHUB_TOKEN falls back to `gh auth token` when unset.
#   FACTORY_GITHUB_TOKEN and FACTORY_CLAUDE_OAUTH_TOKEN (subscription mode) or FACTORY_ANTHROPIC_API_KEY (API mode)
set -euo pipefail
restart=0
if [ "${1:-}" = "--restart" ]; then restart=1; shift; fi
here="$(cd "$(dirname "$0")" && pwd)"
project="${1:-$HOME/.factory/fide/project.json}"
port="${2:-8765}"

pids="$(pgrep -f "factory start --project $project" || true)"
if [ -n "$pids" ] && [ "$restart" = 0 ]; then
  echo "A server for this project is already running (pid $pids). Stop it first: kill $pids, or use --restart" >&2; exit 1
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
  echo "FACTORY_GITHUB_TOKEN is not set and gh is not logged in. Export it, put it in ~/.factory/env, or run: gh auth login" >&2; exit 1
fi
if [ -z "${FACTORY_CLAUDE_OAUTH_TOKEN:-}" ] && [ -z "${FACTORY_ANTHROPIC_API_KEY:-}" ]; then
  echo "Set FACTORY_CLAUDE_OAUTH_TOKEN (subscription) or FACTORY_ANTHROPIC_API_KEY (API key)." >&2; exit 1
fi
[ -f "$project" ] || { echo "Project file not found: $project" >&2; exit 1; }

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

exec "$here/factory/.venv/bin/factory" start --project "$project" --port "$port"
