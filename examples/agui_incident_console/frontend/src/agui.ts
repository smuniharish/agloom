import {
  HttpAgent,
  type AgentSubscriber,
  type Interrupt,
  type ResumeEntry,
} from '@ag-ui/client'

export type Service = {
  name: string
  environment: 'production' | 'staging'
  owner: string
  version: string
  previous_version: string
  replicas: number
  health: 'healthy' | 'degraded' | 'recovering'
  error_rate: number
  p95_ms: number
}

export type Change = {
  change_id: string
  service: string
  action: string
  version: string
  replicas: number
}

export type Fleet = { services: Service[]; changes: Change[] }

export type RunSummary = {
  topology?: string | null
  selection_reason?: string
  workers?: string[]
  tool_results?: number
  status?: string
}

export type Item =
  | { kind: 'user'; id: string; text: string }
  | { kind: 'assistant'; id: string; text: string; streaming: boolean }
  | {
      kind: 'tool'
      id: string
      name: string
      args: string
      result?: string
      failed?: boolean
    }
  | {
      kind: 'approval'
      id: string
      interrupt: Interrupt
      decided?: 'approved' | 'rejected'
    }
  | { kind: 'run'; id: string; outcome: string; summary: RunSummary }
  | { kind: 'error'; id: string; text: string }

export type LogEntry = { id: number; type: string; detail: string; count: number }

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(body.detail ?? `HTTP ${response.status}`)
  }
  return response.json() as Promise<T>
}

export async function createThread(): Promise<string> {
  const body = await json<{ threadId: string }>(
    await fetch('/api/threads', { method: 'POST' }),
  )
  return body.threadId
}

export async function loadFleet(): Promise<Fleet> {
  return json<Fleet>(await fetch('/api/state'))
}

export function createAgent(threadId: string): HttpAgent {
  return new HttpAgent({ url: '/api/agent', threadId })
}

export function approvalResume(
  interrupt: Interrupt,
  approved: boolean,
  reason: string,
): ResumeEntry[] {
  return [
    {
      interruptId: interrupt.id,
      status: 'resolved',
      payload: { approved, reason },
    },
  ]
}

export type Handlers = {
  update: (fn: (items: Item[]) => Item[]) => void
  fleet: (fleet: Fleet) => void
  log: (type: string, detail: string) => void
  topology: (name: string, reason: string) => void
}

const patch = (items: Item[], id: string, fn: (item: Item) => Item): Item[] =>
  items.map((item) => (item.id === id ? fn(item) : item))

export function subscriber(on: Handlers): AgentSubscriber {
  return {
    onEvent: ({ event }) => {
      const e = event as unknown as Record<string, unknown>
      const detail =
        (e.stepName as string) ??
        (e.toolCallName as string) ??
        (e.name as string) ??
        ''
      on.log(String(event.type), detail)
    },
    onTextMessageStartEvent: ({ event }) => {
      on.update((items) => [
        ...items,
        { kind: 'assistant', id: event.messageId, text: '', streaming: true },
      ])
    },
    onTextMessageContentEvent: ({ event, textMessageBuffer }) => {
      // The SDK calls subscribers before updating its buffers.
      const text = textMessageBuffer + event.delta
      on.update((items) =>
        patch(items, event.messageId, (item) =>
          item.kind === 'assistant' ? { ...item, text } : item,
        ),
      )
    },
    onTextMessageEndEvent: ({ event }) => {
      on.update((items) =>
        patch(items, event.messageId, (item) =>
          item.kind === 'assistant' ? { ...item, streaming: false } : item,
        ),
      )
    },
    onToolCallStartEvent: ({ event }) => {
      on.update((items) => [
        ...items,
        { kind: 'tool', id: event.toolCallId, name: event.toolCallName, args: '' },
      ])
    },
    onToolCallArgsEvent: ({ event, toolCallBuffer }) => {
      const args = toolCallBuffer + event.delta
      on.update((items) =>
        patch(items, event.toolCallId, (item) =>
          item.kind === 'tool' ? { ...item, args } : item,
        ),
      )
    },
    onToolCallResultEvent: ({ event }) => {
      const content = String(event.content)
      const failed = event.metadata?.status === 'error'
      on.update((items) =>
        patch(items, event.toolCallId, (item) =>
          item.kind === 'tool' ? { ...item, result: content, failed } : item,
        ),
      )
    },
    onStateSnapshotEvent: ({ event }) => {
      on.fleet(event.snapshot as Fleet)
    },
    onCustomEvent: ({ event }) => {
      const value = event.value as Record<string, unknown>
      if (value?.agloom_event === 'TopologySelected' && !value.depth) {
        on.topology(String(value.topology ?? 'direct'), String(value.reason ?? ''))
      }
    },
    onRunFinishedEvent: (params) => {
      const summary = (params.event.result ?? {}) as RunSummary
      const id = `run-${params.event.runId}`
      if (params.outcome === 'interrupt') {
        on.update((items) => [
          ...items,
          { kind: 'run', id, outcome: 'paused for approval', summary },
          ...params.interrupts.map(
            (interrupt): Item => ({
              kind: 'approval',
              id: `approval-${interrupt.id}`,
              interrupt,
            }),
          ),
        ])
        return
      }
      on.update((items) => [
        ...items,
        { kind: 'run', id, outcome: summary.status ?? params.outcome, summary },
      ])
    },
    onRunErrorEvent: ({ event }) => {
      on.update((items) => [
        ...items,
        { kind: 'error', id: `error-${crypto.randomUUID()}`, text: event.message },
      ])
    },
  }
}
