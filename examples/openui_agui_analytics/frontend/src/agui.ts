import { HttpAgent, type AgentSubscriber } from '@ag-ui/client'

export type Message = { role: 'user' | 'assistant'; content: string }

async function failure(response: Response): Promise<Error> {
  const body = await response.json().catch(() => ({}))
  return new Error(body.detail ?? `Request failed with HTTP ${response.status}`)
}

export async function createThread(): Promise<string> {
  const response = await fetch('/api/threads', { method: 'POST' })
  if (!response.ok) throw await failure(response)
  return (await response.json()).threadId
}

export async function loadThread(threadId: string): Promise<Message[] | null> {
  const response = await fetch(`/api/threads/${encodeURIComponent(threadId)}`)
  if (response.status === 404) return null
  if (!response.ok) throw await failure(response)
  return (await response.json()).messages
}

export function createAgent(threadId: string): HttpAgent {
  return new HttpAgent({ url: '/api/agent', threadId })
}

export type Handlers = {
  event: (type: string) => void
  topology: (name: string) => void
  toolStarted: (id: string, name: string) => void
  toolFinished: (id: string) => void
  draft: (text: string) => void
  answer: (program: string) => void
  error: (message: string) => void
}

/** Maps AG-UI events to the desk's view state; the answer is an OpenUI Lang program. */
export function subscriber(on: Handlers): AgentSubscriber {
  return {
    onEvent: ({ event }) => on.event(String(event.type)),
    onTextMessageStartEvent: () => on.draft(''),
    onTextMessageContentEvent: ({ event, textMessageBuffer }) =>
      on.draft(textMessageBuffer + event.delta),
    onToolCallStartEvent: ({ event }) => on.toolStarted(event.toolCallId, event.toolCallName),
    onToolCallResultEvent: ({ event }) => on.toolFinished(event.toolCallId),
    onCustomEvent: ({ event }) => {
      const value = event.value as Record<string, unknown>
      if (value?.agloom_event === 'TopologySelected' && !value.depth) {
        on.topology(String(value.topology ?? 'direct'))
      }
    },
    onRunFinishedEvent: ({ event }) => {
      const result = (event.result ?? {}) as { answer?: string }
      if (result.answer) on.answer(result.answer)
    },
    onRunErrorEvent: ({ event }) => on.error(event.message),
  }
}