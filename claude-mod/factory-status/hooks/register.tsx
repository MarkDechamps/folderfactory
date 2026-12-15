import { atom, read, update } from 'claude-code'
import type { Register } from 'claude-code'

const PANE = 'factory'
const rowsAtom = atom({ plugin: 'factory-status', key: 'rows' } as const, [], { shape: 'rows-1' })
const urlAtom = atom({ plugin: 'factory-status', key: 'url' } as const, 'http://localhost:8765', { shape: 'string-1' })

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
  gate?: string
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
        gate: run.gate ?? undefined,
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

// The mascot's mood, as on the web board: what a glance should tell.
function mood(r: Summary | undefined): [string, string] {
  if (!r) return ['idle', 'Nothing running']
  if (r.status === 'succeeded') return ['king', 'Done']
  if (['failed', 'aborted', 'cancelled'].includes(r.status)) return ['sad', 'Stopped']
  if (r.status === 'waiting_gate' && (r.gate ?? '').startsWith('merge-approval')) return ['cheer', 'Ready to merge']
  if (r.status === 'waiting_gate' || r.status === 'waiting_input') return ['wave', 'Waiting for you']
  if (r.status === 'running') return ['think', 'Working']
  return ['idle', 'Queued']
}

function ago(iso: string): string {
  if (!iso) return ''
  const s = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 1000))
  return s < 90 ? `${s}s ago` : s < 5400 ? `${Math.round(s / 60)}m ago` : `${Math.round(s / 3600)}h ago`
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({ name: 'factory', description: 'Show Folderfactory tickets and Run state' })
    void $.ui.open({ id: PANE, title: 'Factory', rows: 8, columns: 36 })
    // Web server link: $FACTORY_URL, else http://localhost:$FACTORY_PORT (default 8765, as start_server.sh).
    const envUrl = await $.env.get('FACTORY_URL')
    const envPort = await $.env.get('FACTORY_PORT')
    const fileUrl = async () => {
      const home = await $.env.get('HOME')
      if (!home || !(await $.fs.exists(`${home}/.factory`))) return ''
      for (const p of await $.fs.list(`${home}/.factory`)) {
        const f = `${home}/.factory/${p.name}/server_url`
        if (p.kind === 'dir' && (await $.fs.exists(f))) return (await $.fs.read(f)).trim()
      }
      return ''
    }
    const url = envUrl || (await fileUrl()) || `http://localhost:${envPort || 8765}`
    await update($, urlAtom, () => url)
    const tick = async () => {
      try {
        const rows = await all($)
        await update($, rowsAtom, () => rows.slice(0, 30))
      } catch {}
    }
    void tick()
    $.clock.every(5000, () => void tick())
    return next(e)
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const els = $.ui.resolve(e)
    const { Box, Text } = els
    const rows = await read($, rowsAtom)
    const url = await read($, urlAtom)
    const link = <Text dimColor>Web: {url}</Text>
    const active = rows.filter(r => !['succeeded', 'failed', 'aborted', 'cancelled'].includes(r.status))
    const a = active[0]
    // Someone waiting on you comes first in the mascot's face; otherwise the newest active Run, else the newest Run.
    const [face, feeling] = mood(active.find(r => r.status.startsWith('waiting')) ?? a ?? rows[0])
    const Image = e.surface === 'terminal' ? (els as any).Image : undefined
    const mascot = Image ? (
      <Image key="mascot" source={{ file: `${$.plugin.root}/assets/${face}.png`, format: 'png' }} columns={8} rows={4} alt={feeling} />
    ) : null
    const summary = a ? (
      <Text bold>
        {ICON[a.status] ?? ''} {a.ticket} {a.node}#{a.attempt} {a.status}
        {active.length > 1 ? ` +${active.length - 1}` : ''}
      </Text>
    ) : null
    if (rows.length === 0) return <Box flexDirection="column"><Text dimColor>No Runs found.</Text>{link}</Box>
    const room = Math.max(1, Math.floor(((e.viewport?.rows ?? 24) - 5) / 2))
    return (
      <Box flexDirection="column">
        <Box flexDirection="row" gap={1}>
          {mascot}
          <Box flexDirection="column">
            {summary}
            <Text dimColor>{feeling}</Text>
            {link}
          </Box>
        </Box>
        <Box flexDirection="column">
        {rows.slice(0, room).map(r => (
          <Box flexDirection="column">
            <Text bold={r.status === 'running' || r.status === 'waiting_gate'}>
              {ICON[r.status] ?? ' '} {r.ticket} {r.status}
            </Text>
            <Text dimColor>
              {'  '}{r.node}#{r.attempt} · {r.done} steps · ${r.cost.toFixed(2)} · {ago(r.updated)}
            </Text>
          </Box>
        ))}
        </Box>
      </Box>
    )
  })

  on('command.run', { command: 'factory' }, async $ => {
    await $.ui.open({ id: PANE, title: 'Factory', rows: 8, columns: 36 })
    const rows = await all($)
    const web = `Web: ${await read($, urlAtom)}`
    if (rows.length === 0) {
      return {
        text: web + '\nNo Runs found. Set FACTORY_RUNS_DIR, or start Claude Code in a folder with a runs/ directory (default: ~/.factory/<project>/runs).',
      }
    }
    const lines = rows.map(
      r =>
        `${ICON[r.status] ?? ' '} ${r.ticket.padEnd(8)} ${r.status.padEnd(14)} ${(r.node + '#' + r.attempt).padEnd(18)} ${String(r.done).padStart(2)} steps  $${r.cost.toFixed(2).padStart(5)}  ${ago(r.updated)}` +
        (r.reason && r.status !== 'running' ? `\n    ${r.reason.slice(0, 120)}` : ''),
    )
    return { text: ['Folderfactory Runs', web, ...lines].join('\n') }
  })
}
