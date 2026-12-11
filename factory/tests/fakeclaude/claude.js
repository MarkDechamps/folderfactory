#!/usr/bin/env node
// Fake `claude` for deterministic container tests. Behaviour chosen by FAKE_CLAUDE_MODE.
const fs = require('fs');
const argv = process.argv.slice(2);
const arg = (n) => { const i = argv.indexOf(n); return i >= 0 ? argv[i + 1] : undefined; };
const prompt = arg('-p') || '';
const resume = arg('--resume');
const sid = resume || 'fake-' + Math.random().toString(36).slice(2, 10);
const mode = process.env.FAKE_CLAUDE_MODE || 'done';
const out = (o) => process.stdout.write(JSON.stringify(o) + '\n');
const result = (structured, extra = {}) => out({ type: 'result', subtype: 'success', is_error: false, terminal_reason: 'completed',
  session_id: sid, total_cost_usd: 0.001, structured_output: structured, ...extra });
out({ type: 'system', subtype: 'init', session_id: sid, model: 'fake' });
const cfg = process.env.CLAUDE_CONFIG_DIR;
if (cfg) { try { fs.writeFileSync(cfg + '/session-' + sid, 'x'); } catch (e) {} }
const outputs = JSON.parse(process.env.FAKE_CLAUDE_OUTPUTS || '{"x":"1"}');
if (mode === 'done') {
  result({ status: 'done', outputs, summary: 'resume=' + (resume || 'none') + ' prompt=' + prompt.slice(0, 80).replace(/\n/g, ' ') });
} else if (mode === 'needs_input') {
  if (prompt.includes('The human answered')) result({ status: 'done', outputs, summary: 'got: ' + prompt.replace(/\n/g, ' | ') });
  else result({ status: 'needs_input', questions: ['Which database?'], summary: 'need db' });
} else if (mode === 'hang') {
  setInterval(() => {}, 1000);
} else if (mode === 'limit') {
  out({ type: 'rate_limit_event', rate_limit_info: { status: 'rejected', rateLimitType: 'five_hour', resetsAt: 4070908800,
    unifiedWindows: { five_hour: { utilization: 1, resetsAt: 4070908800, status: 'rejected' } } } });
  result(undefined, { subtype: 'error_during_execution', is_error: true, terminal_reason: 'api_error', result: 'limit' });
  process.exitCode = 1;
} else if (mode === 'plain') {
  result(undefined, { result: 'just text' });
} else if (mode === 'probe') {
  const exists = (p) => fs.existsSync(p);
  let canWriteRoot = true; try { fs.writeFileSync('/etc/x', 'x'); } catch (e) { canWriteRoot = false; }
  let canWriteWork = true; try { fs.writeFileSync('/work/probe.txt', 'x'); } catch (e) { canWriteWork = false; }
  result({ status: 'done', outputs: { probe: {
    uid: process.getuid(), envKeys: Object.keys(process.env).sort(), dockerSock: exists('/var/run/docker.sock'),
    ssh: exists(process.env.HOME + '/.ssh'), canWriteRoot, canWriteWork, cwd: process.cwd(),
    anthropicKey: process.env.ANTHROPIC_API_KEY || null, baseUrl: process.env.ANTHROPIC_BASE_URL || null } } });
}
