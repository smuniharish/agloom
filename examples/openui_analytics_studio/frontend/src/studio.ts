export type Message = { role: 'user' | 'assistant'; content: string }

export type StudioEvent =
  | { type: 'run_started'; threadId: string; runId: string }
  | { type: 'topology'; topology: string }
  | { type: 'tool_started'; id: string; name: string }
  | { type: 'tool_finished'; id: string; name: string }
  | { type: 'delta'; messageId: string; text: string }
  | { type: 'run_finished'; answer: string; topology: string | null; toolCalls: number }
  | { type: 'run_error'; message: string }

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

/** Streams one turn's server-sent events to `onEvent`. */
export async function sendTurn(
  threadId: string,
  content: string,
  context: unknown,
  onEvent: (event: StudioEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch(`/api/threads/${encodeURIComponent(threadId)}/turns`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({ content, context }),
    signal,
  })
  if (!response.ok || !response.body) throw await failure(response)
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += value
    let end
    while ((end = buffer.indexOf('\n\n')) >= 0) {
      const frame = buffer.slice(0, end)
      buffer = buffer.slice(end + 2)
      const data = frame
        .split('\n')
        .filter((line) => line.startsWith('data: '))
        .map((line) => line.slice(6))
        .join('\n')
      if (data) onEvent(JSON.parse(data) as StudioEvent)
    }
  }
}