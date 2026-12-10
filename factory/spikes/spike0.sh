#!/usr/bin/env bash
# Spike 0: cheap observations of headless Claude Code behaviour. Run in an empty scratch dir.
# Usage: spike0.sh   (uses the smallest model, one to six turns, tiny budgets)
set -u
M=haiku
claude -p "Reply with the single word OK" --model $M --output-format json --max-turns 1 --max-budget-usd 0.05 > e1.json
SID=$(python3 -c "import json;print(json.load(open('e1.json'))['session_id'])")
claude -p "Reply with the single word OK" --model $M --output-format stream-json --verbose --max-turns 1 > e2.jsonl
claude -p "What word did I ask for earlier?" --resume "$SID" --model $M --output-format json --max-turns 1 > e3.json
SCHEMA='{"type":"object","properties":{"status":{"enum":["done","needs_input","blocked"]},"questions":{"type":"array","items":{"type":"string"}},"summary":{"type":"string"}},"required":["status"]}'
claude -p "Task: add a login page. You lack the auth method. Do not guess: report needs_input with questions." --model $M --output-format json --max-turns 6 --max-budget-usd 0.10 --json-schema "$SCHEMA" > e4.json
claude -p "Write a haiku." --model $M --output-format json --max-turns 3 --max-budget-usd 0.0001 > e6.json
