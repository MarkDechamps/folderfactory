#!/usr/bin/env bash
# Print a Windows environment variable from inside WSL, for values Windows sets that WSL does not pass through
# (e.g. a package registry token set by the company on every workstation).
#   ./scripts/windows_env.sh NAME            prints the value (exit 1 when it is not set on Windows)
#   export NAME="$(./scripts/windows_env.sh NAME)"
# The value goes to stdout only; never echo it into logs.
set -euo pipefail
name="${1:?usage: windows_env.sh NAME}"
[[ "$name" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || { echo "not a variable name: $name" >&2; exit 2; }
command -v cmd.exe >/dev/null 2>&1 || { echo "cmd.exe not found: not running under WSL with Windows interop" >&2; exit 2; }
# Run from a Windows directory so cmd.exe does not warn about a UNC working directory.
value="$(cd /mnt/c 2>/dev/null; cmd.exe /d /c "echo %$name%" 2>/dev/null | tr -d '\r')"
if [ -z "$value" ] || [ "$value" = "%$name%" ]; then
  echo "$name is not set on Windows" >&2; exit 1
fi
printf '%s\n' "$value"
