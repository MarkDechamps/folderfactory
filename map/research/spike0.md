# Spike 0: headless run, limits, resume, needs_input, gateway

Run on the dev machine with Claude Code 2.1.341, smallest model, a handful of calls (about US$0.02 in total). Script: `factory/spikes/spike0.sh`. Raw outputs were kept in a scratch directory, not committed.

## Observed

1. **JSON output** (`--output-format json`): a single object with `session_id`, `total_cost_usd`, `usage`, `modelUsage` (per model, with `costUSD`), `terminal_reason` (`completed`), `permission_denials`, and `result`. Exit 0. Matches the research.
2. **Stream** (`--output-format stream-json --verbose`): events `system` (hook_started, hook_response, init), `assistant`, **`rate_limit_event`**, `result`. The rate-limit event carries `status`, `rateLimitType`, `resetsAt` and `unifiedWindows` with `utilization` and `resetsAt` for both the `five_hour` and `seven_day` windows (utilization was 0.04 at the time). So the usage ledger can read live window utilization from the stream with no extra API.
3. **Resume across processes**: `--resume <session_id>` in a brand-new process kept the same `session_id` and remembered the earlier turn. Pause/resume per Run is confirmed. Not tested: resume after a hard kill mid-turn, and resume from another container (the session files live under the Claude home of the process, so the agent container must persist that directory per Run; inference, to verify in M3).
4. **Typed turn result** (`--json-schema`): the answer arrives in a `structured_output` field. A needs-input task returned `status: needs_input` with a `questions` array and a `summary`, exactly what the conversations/Gates design needs. **Needs turn headroom**: with `--max-turns 2` the run ended `error_max_turns` (exit 1, no structured output); with 6 it worked (4 turns used).
5. **Budget cap**: `--max-budget-usd 0.0001` ended with exit 1, `subtype: error_max_budget_usd`, `terminal_reason: budget_exhausted`, `is_error: true`, `result: null`. A clean machine-readable stop, used as a stand-in for the limit case.
6. **Gateway**: with `ANTHROPIC_BASE_URL` pointing at a local server and a dummy `ANTHROPIC_API_KEY`, the CLI sent `POST /v1/messages?beta=true` there with the dummy key in `x-api-key`, and **retried** after a 500 (three requests in 40 s). So a model gateway between the agent and Anthropic can hold the real key and inject it; the agent only ever holds a dummy. Tested with an API-key setup only, not the subscription OAuth path.
7. **Context overhead**: a trivial prompt still created about 12.6k cached input tokens and ran the machine's hooks (`hook_started` events), i.e. global settings, skills and hooks load in headless mode. In containers, start from a clean Claude home (no personal hooks or skills) and load only the skills the Node names.

## Not observed

- What a **subscription limit hit** returns (exit code, JSON): deliberately not provoked. Budget exhaustion (5) is the closest observed shape; treat any non-zero exit with `is_error` plus a `rate_limit_event` showing a rejected status as a limit candidate, and observe the real case when a window runs out naturally.
- Whether `/usage` or the status line work headless.
- `--bare` behaviour (refuses subscription OAuth per the research).

## Checks against the design tickets

- *Conversations/Gates ticket* (typed `needs_input`): confirmed feasible; add the rule "give schema runs at least 4-6 turns".
- *Usage governance ticket*: reading windows from `rate_limit_event` is confirmed and gives both windows; the limit-hit shape is still an assumption.
- *Run state ticket*: resume across processes confirmed; the fresh-session fallback stays as the safety net.
- *Sandbox ticket*: gateway idea confirmed for API-key mode; hooks/skills leakage into headless runs confirmed, so containers need a clean Claude home.
- No contradictions with settled decisions.
