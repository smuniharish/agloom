export type ActionPayload = {
  name: string
  surfaceId: string
  sourceComponentId: string
  timestamp: string
  context: Record<string, unknown>
}

async function detail(response: Response): Promise<string> {
  try {
    const body = await response.json()
    if (typeof body?.detail === 'string') return body.detail
  } catch {
    // Not JSON; fall through to the status text.
  }
  return `${response.status} ${response.statusText}`.trim()
}

export async function createSession(): Promise<string> {
  const response = await fetch('/api/sessions', { method: 'POST' })
  if (!response.ok) throw new Error(`Could not start a session: ${await detail(response)}`)
  const body = (await response.json()) as { session_id: string }
  return body.session_id
}

export async function sessionExists(session: string): Promise<boolean> {
  const response = await fetch(`/api/sessions/${encodeURIComponent(session)}`)
  if (response.status === 404) return false
  if (!response.ok) throw new Error(await detail(response))
  return true
}

export function eventsUrl(session: string): string {
  return `/api/sessions/${encodeURIComponent(session)}/events`
}

export async function postAction(session: string, action: ActionPayload): Promise<void> {
  const { name, surfaceId, sourceComponentId, timestamp, context } = action
  const response = await fetch(`/api/sessions/${encodeURIComponent(session)}/actions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      version: '1.0',
      action: { name, surfaceId, sourceComponentId, timestamp, context },
    }),
  })
  if (!response.ok) throw new Error(await detail(response))
}
