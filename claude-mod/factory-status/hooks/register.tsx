import type { Register } from 'claude-code'

// Reads the plain files a Folderfactory Run writes (runs/<ticket>/<run-id>/...), so it needs no server.
// Where are the runs?  1. $FACTORY_RUNS_DIR  2. ./runs  3. ~/.factory/<project>/runs

type Summary = {
  ticket: string
  runId: string
  status: string
  reason: string
  done: number
  node: string
  attempt: number
  cost: number
  updated: string
}

async function runsDirs($: any): Promise<string[]> {
  const found: string[] = []
  const env = await $.env.get('FACTORY_RUNS_DIR')
  if (env) found.push(env)
  if (await $.fs.exists('runs')) found.push('runs')
  const home = await $.env.get('HOME')
  if (home && (await $.fs.exists(`${home}/.factory`))) {
    for (const p of await $.fs.list(`${home}/.factory`)) {
      if (p.kind === 'dir' && (await $.fs.exists(`${home}/.factory/${p.name}/runs`))) {
        found.push(`${home}/.factory/${p.name}/runs`)
      }
    }
  }
  return found
}

async function json($: any, path: string): Promise<any | undefined> {
  try {
    return JSON.parse(await $.fs.read(path))
  } catch {
    return undefined
  }
}

async function summarise($: any, dir: string): Promise<Summary[]> {
  const out: Summary[] = []
  for (const t of await $.fs.list(dir)) {
    if (t.kind !== 'dir') continue
    for (const r of await $.fs.list(`${dir}/${t.name}`)) {
      if (r.kind !== 'dir') continue
      const base = `${dir}/${t.name}/${r.name}`
      const run = await json($, `${base}/run.json`)
      if (!run) continue
      // current node = the attempt that started last
      let node = ''
      let attempt = 0
      let last = ''
      let cost = 0
      if (await $.fs.exists(`${base}/nodes`)) {
        for (const n of await $.fs.list(`${base}/nodes`)) {
          if (n.kind !== 'dir') continue
          for (const a of await $.fs.list(`${base}/nodes/${n.name}`)) {
            const att = await json($, `${base}/nodes/${n.name}/${a.name}/attempt.json`)
            if (!att) continue
            cost += att.costUsd ?? 0
            if ((att.startedAt ?? '') > last) {
              last = att.startedAt
              node = n.name
              attempt = att.number ?? Number(a.name)
            }
          }
        }
      }
      out.push({
        ticket: t.name,
        runId: r.name,
        status: run.status,
        reason: run.reason ?? '',
        done: (run.completed ?? []).length,
        node,
        attempt,
        cost,
        updated: run.updatedAt ?? '',
      })
    }
  }
  return out
}

async function all($: any): Promise<Summary[]> {
  const rows: Summary[] = []
  for (const d of await runsDirs($)) rows.push(...(await summarise($, d)))
  return rows.sort((a, b) => b.updated.localeCompare(a.updated))
}

const ICON: Record<string, string> = {
  running: '▶',
  queued: '…',
  waiting_input: '?',
  waiting_gate: '✋',
  paused_limit: '⏸',
  failed: '✗',
  succeeded: '✓',
  aborted: '■',
}

function ago(iso: string): string {
  if (!iso) return ''
  const s = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 1000))
  return s < 90 ? `${s}s ago` : s < 5400 ? `${Math.round(s / 60)}m ago` : `${Math.round(s / 3600)}h ago`
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({ name: 'factory', description: 'Show Folderfactory tickets and Run state' })
    const tick = async () => {
      try {
        const active = (await all($)).filter(r => !['succeeded', 'failed', 'aborted'].includes(r.status))
        if (active.length === 0) return void $.ui.status(undefined)
        const r = active[0]
        const more = active.length > 1 ? ` +${active.length - 1}` : ''
        $.ui.status(`factory ${r.ticket} ${ICON[r.status] ?? ''} ${r.node}#${r.attempt} ${r.status}${more}`)
      } catch {
        $.ui.status(undefined)
      }
    }
    void tick()
    $.clock.every(5000, () => void tick())
    return next(e)
  })

  on('command.run', { command: 'factory' }, async $ => {
    const rows = await all($)
    if (rows.length === 0) {
      return {
        text: 'No Runs found. Set FACTORY_RUNS_DIR, or start Claude Code in a folder with a runs/ directory (default: ~/.factory/<project>/runs).',
      }
    }
    const lines = rows.map(
      r =>
        `${ICON[r.status] ?? ' '} ${r.ticket.padEnd(8)} ${r.status.padEnd(14)} ${(r.node + '#' + r.attempt).padEnd(18)} ${String(r.done).padStart(2)} steps  $${r.cost.toFixed(2).padStart(5)}  ${ago(r.updated)}` +
        (r.reason && r.status !== 'running' ? `\n    ${r.reason.slice(0, 120)}` : ''),
    )
    return { text: ['Folderfactory Runs', ...lines].join('\n') }
  })
}
