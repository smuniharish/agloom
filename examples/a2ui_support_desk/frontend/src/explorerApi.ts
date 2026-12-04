export type TopologyId =
  | 'react'
  | 'supervisor'
  | 'pipeline'
  | 'planner'
  | 'reflection'
  | 'swarm'
  | 'blackboard'
  | 'hybrid'

export type TopologyInfo = {
  id: TopologyId
  title: string
  summary: string
  best_for: string
  flow: string[]
  requires_workers: boolean
  example: string
}

export type Catalogue = {
  default_mode: 'auto' | 'explicit'
  topologies: TopologyInfo[]
  direct: { title: string; summary: string }
  workers: { name: string; description: string }[]
  hybrid: { min: number; max: number; default: TopologyId[] }
  auto_example: string
}

export type ExplorerRequest = {
  task: string
  mode: 'auto' | 'explicit'
  topology?: TopologyId
  candidates?: TopologyId[]
  composition?: TopologyId[]
  use_workers: boolean
  max_reflections: number
  max_handoffs: number
}

export type Progress = {
  type: 'progress'
  kind: 'info' | 'select' | 'worker' | 'tool'
  label: string
  elapsed_ms: number
}

type Summary = {
  requested: { mode: 'auto' | 'explicit'; topology: TopologyId | null; candidates: TopologyId[] }
  selected: {
    mode: 'direct' | 'topology' | null
    topology: string | null
    reason: string
    nested: string[]
  }
  workers: string[]
  tool_calls: number
  events: number
  duration_ms: number
}

export type Outcome =
  | ({ type: 'result'; status: 'completed'; answer: string } & Summary)
  | ({ type: 'error'; status: 'failed'; message: string } & Summary)

export type ExplorerRecord = Progress | Outcome

function message(body: unknown, response: Response): string {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail
      .map((item: { msg?: string }) => String(item?.msg ?? '').replace(/^Value error, /, ''))
      .join('; ')
  }
  return `${response.status} ${response.statusText}`.trim()
}

export async function fetchCatalogue(): Promise<Catalogue> {
  const response = await fetch('/api/topologies')
  const body = await response.json().catch(() => null)
  if (!response.ok) throw new Error(message(body, response))
  return body as Catalogue
}

/** Run one request and call `onRecord` for every streamed NDJSON record. */
export async function explore(
  request: ExplorerRequest,
  onRecord: (record: ExplorerRecord) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch('/api/explorer/runs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
    signal,
  })
  if (!response.ok || !response.body) {
    const body = await response.json().catch(() => null)
    throw new Error(message(body, response))
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += value
    const lines = buffer.split('\n')
    buffer = lines.pop() ?? ''
    for (const line of lines) if (line.trim()) onRecord(JSON.parse(line) as ExplorerRecord)
  }
  if (buffer.trim()) onRecord(JSON.parse(buffer) as ExplorerRecord)
}
