#!/usr/bin/env bash
# Build the UI into ui/dist inside a Node container (the host needs no Node). Runs as the host user.
set -euo pipefail
cd "$(dirname "$0")/ui"
docker run --rm -v "$PWD:/app" -w /app --user "$(id -u):$(id -g)" -e HOME=/tmp -e npm_config_cache=/tmp/.npm \
  node:22-slim sh -c "npm install --no-audit --no-fund --silent && npm run build"
