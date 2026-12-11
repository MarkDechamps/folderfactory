#!/usr/bin/env bash
# Start the Factory web server and worker for a project.
#   ./start_server.sh [project.json] [port]
# Credentials come from the environment, or from ~/.factory/env (one KEY=value per line, never committed):
#   FACTORY_GITHUB_TOKEN and FACTORY_CLAUDE_OAUTH_TOKEN (subscription mode) or FACTORY_ANTHROPIC_API_KEY (API mode)
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
project="${1:-$HOME/.factory/fide/project.json}"
port="${2:-8765}"

if [ -f "$HOME/.factory/env" ]; then
  set -a; . "$HOME/.factory/env"; set +a
fi
if [ -z "${FACTORY_GITHUB_TOKEN:-}" ]; then
  echo "FACTORY_GITHUB_TOKEN is not set. Export it, or put it in ~/.factory/env." >&2; exit 1
fi
if [ -z "${FACTORY_CLAUDE_OAUTH_TOKEN:-}" ] && [ -z "${FACTORY_ANTHROPIC_API_KEY:-}" ]; then
  echo "Set FACTORY_CLAUDE_OAUTH_TOKEN (subscription) or FACTORY_ANTHROPIC_API_KEY (API key)." >&2; exit 1
fi
[ -f "$project" ] || { echo "Project file not found: $project" >&2; exit 1; }

if pid="$(pgrep -f "factory start --project $project" || true)" && [ -n "$pid" ]; then
  echo "A server for this project is already running (pid $pid). Stop it first: kill $pid" >&2; exit 1
fi

exec "$here/factory/.venv/bin/factory" start --project "$project" --port "$port"
