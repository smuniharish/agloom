import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createAgent, subscriber } from '../src/agui.ts'

test('the conversation includes all assistant and tool argument deltas', async (t) => {
  const events = [
    { type: 'RUN_STARTED', threadId: 'thread', runId: 'run' },
    { type: 'TOOL_CALL_START', toolCallId: 'logs', toolCallName: 'search_logs' },
    { type: 'TOOL_CALL_ARGS', toolCallId: 'logs', delta: '{"service":' },
    { type: 'TOOL_CALL_ARGS', toolCallId: 'logs', delta: '"checkout"}' },
    { type: 'TOOL_CALL_END', toolCallId: 'logs' },
    { type: 'TEXT_MESSAGE_START', messageId: 'answer', role: 'assistant' },
    { type: 'TEXT_MESSAGE_CONTENT', messageId: 'answer', delta: 'Database ' },
    { type: 'TEXT_MESSAGE_CONTENT', messageId: 'answer', delta: 'pool exhausted.' },
    { type: 'TEXT_MESSAGE_END', messageId: 'answer' },
    { type: 'RUN_FINISHED', threadId: 'thread', runId: 'run' },
  ]
  const body = events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join('')
  t.mock.method(globalThis, 'fetch', async () => new Response(body, {
    headers: { 'content-type': 'text/event-stream' },
  }))
  let items = []
  await createAgent('thread').runAgent({ runId: 'run' }, subscriber({
    update: (apply) => { items = apply(items) },
    fleet: () => {},
    log: () => {},
    topology: () => {},
  }))
  assert.equal(items.find((item) => item.id === 'logs').args, '{"service":"checkout"}')
  assert.deepEqual(items.find((item) => item.id === 'answer'), {
    kind: 'assistant', id: 'answer', text: 'Database pool exhausted.', streaming: false,
  })
})
