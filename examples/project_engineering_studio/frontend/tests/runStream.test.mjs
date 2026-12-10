import assert from 'node:assert/strict'
import { test } from 'node:test'
import { reconcileRunEvent } from '../src/evidence/runStream.ts'

const pending = {
  status: 'awaiting_approval',
  execution_status: 'paused',
  approval: { action_id: 'first-review', decision: null },
}

test('replaying the original pause does not stop a resumed or published run', async () => {
  const event = { type: 'awaiting_approval', run: pending }
  const resumed = {
    ...pending, execution_status: 'queued', approval: { ...pending.approval, decision: 'approve' },
  }
  const published = {
    ...resumed, status: 'approved', execution_status: 'completed', published_at: '2026-01-01T00:00:00Z',
  }
  assert.deepEqual(await reconcileRunEvent(event, async () => resumed), { current: resumed, finished: false })
  assert.deepEqual(await reconcileRunEvent(event, async () => published), { current: published, finished: false })
  assert.deepEqual(await reconcileRunEvent({ type: 'decision', run: resumed }, async () => published), {
    current: published, finished: false,
  })
  assert.deepEqual(await reconcileRunEvent({ type: 'completed' }, async () => published), {
    current: published, finished: true,
  })
})

test('only the current unresolved approval pauses replay', async () => {
  const current = { ...pending, approval: { action_id: 'new-review', decision: null } }
  assert.deepEqual(await reconcileRunEvent({ type: 'awaiting_approval', run: pending }, async () => current), {
    current, finished: false,
  })
  assert.deepEqual(await reconcileRunEvent({ type: 'awaiting_approval', run: current }, async () => current), {
    current, finished: true,
  })
})
