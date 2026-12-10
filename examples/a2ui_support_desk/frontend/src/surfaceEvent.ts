import type { ProcessableMessage } from '@a2ui/web_core'

const MAX_EVENT_LENGTH = 256 * 1024
const MAX_COLLECTION_SIZE = 128
const MAX_NODES = 4096
const MAX_DEPTH = 16

export function parseSurfaceEvent(data: string): ProcessableMessage {
  if (data.length > MAX_EVENT_LENGTH) {
    throw new Error('A2UI event exceeds the transport size limit.')
  }
  const message: unknown = JSON.parse(data)
  if (!message || typeof message !== 'object' || !('version' in message) || message.version !== '1.0') {
    throw new Error('Expected one A2UI v1.0 message.')
  }

  // Bound the work before the SDK applies its recursive schemas.
  let remaining = MAX_NODES
  function check(value: unknown, depth: number): void {
    if (--remaining < 0 || depth > MAX_DEPTH) {
      throw new Error('A2UI event exceeds the structure limit.')
    }
    if (!value || typeof value !== 'object') return
    const children: readonly unknown[] = Array.isArray(value) ? value : Object.values(value)
    if (children.length > MAX_COLLECTION_SIZE) {
      throw new Error('A2UI event contains too many collection entries.')
    }
    for (const child of children) check(child, depth + 1)
  }
  check(message, 0)

  // The processor validates the message and catalog-specific properties.
  return message as ProcessableMessage
}
