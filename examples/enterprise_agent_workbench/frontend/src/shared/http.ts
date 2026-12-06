const configuredBase = import.meta.env.VITE_API_BASE_URL?.trim() || '/api'
const apiBase = configuredBase.replace(/\/+$/, '')

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export async function request<T>(path: string, unreachable: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${apiBase}${path}`, {
      ...init,
      headers: {
        Accept: 'application/json',
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
        ...init?.headers,
      },
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new Error(unreachable)
  }
  const body: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = isRecord(body) ? body.detail ?? body.error ?? body.message : null
    throw new Error(typeof detail === 'string' && detail ? detail : `Request failed (${response.status}). Please try again.`)
  }
  return body as T
}