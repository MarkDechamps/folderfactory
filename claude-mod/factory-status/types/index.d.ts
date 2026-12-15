export type PaneRun = {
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

declare module 'claude-code' {
  interface PluginState {
    'factory-status': { rows: Shaped<PaneRun[]>; url: Shaped<string> }
  }
}
