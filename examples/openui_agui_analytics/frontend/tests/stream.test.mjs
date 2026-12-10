import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createAgent, subscriber } from '../src/agui.ts'

test('the OpenUI draft receives each delta before the final program', async (t) => {
  const program = 'root = Text("Revenue")'
  const events = [
    { type: 'RUN_STARTED', threadId: 'thread', runId: 'run' },
    { type: 'TEXT_MESSAGE_START', messageId: 'report', role: 'assistant' },
    { type: 'TEXT_MESSAGE_CONTENT', messageId: 'report', delta: 'root = ' },
    { type: 'TEXT_MESSAGE_CONTENT', messageId: 'report', delta: 'Text("Revenue")' },
    { type: 'TEXT_MESSAGE_END', messageId: 'report' },
    { type: 'RUN_FINISHED', threadId: 'thread', runId: 'run', result: { answer: program } },
  ]
  const body = events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join('')
  t.mock.method(globalThis, 'fetch', async () => new Response(body, {
    headers: { 'content-type': 'text/event-stream' },
  }))
  const updates = []
  await createAgent('thread').runAgent({ runId: 'run' }, subscriber({
    event: () => {},
    topology: () => {},
    toolStarted: () => {},
    toolFinished: () => {},
    draft: (text) => { updates.push(['draft', text]) },
    answer: (text) => { updates.push(['answer', text]) },
    error: assert.fail,
  }))
  assert.deepEqual(updates, [
    ['draft', ''], ['draft', 'root = '], ['draft', program], ['answer', program],
  ])
})
