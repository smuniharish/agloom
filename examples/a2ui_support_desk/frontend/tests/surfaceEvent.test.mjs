import assert from 'node:assert/strict'
import { test } from 'node:test'
import { MessageProcessor } from '@a2ui/web_core'
import { basicCatalog } from '@a2ui/web_core/catalogs/basic/v1'
import { parseSurfaceEvent } from '../src/surfaceEvent.ts'

const snapshot = {
  version: '1.0',
  createSurface: {
    surfaceId: 'run_1',
    catalogId: basicCatalog.id,
    components: [{ id: 'root', component: 'Text', text: { '@path': '/answer' } }],
    dataModel: { answer: 'Working' },
  },
}

test('a bounded snapshot and update pass through the real A2UI processor', (t) => {
  const processor = new MessageProcessor([basicCatalog])
  t.after(() => processor.dispose())
  processor.processMessages(parseSurfaceEvent(JSON.stringify(snapshot)))
  processor.processMessages(parseSurfaceEvent(JSON.stringify({
    version: '1.0',
    updateDataModel: { surfaceId: 'run_1', path: '/answer', value: 'Finished' },
  })))
  const surface = processor.model.surfacesMap.get('run_1')
  assert.ok(surface)
  assert.equal(surface.dataModel.get('/answer'), 'Finished')
})

test('the frame limit is applied before parsing JSON', () => {
  const data = JSON.stringify(snapshot).padEnd(256 * 1024, ' ')
  assert.deepEqual(parseSurfaceEvent(data), snapshot)
  assert.throws(() => parseSurfaceEvent(`${data} `), /transport size limit/)
})

test('the transport bounds collection width and total structure before schema validation', () => {
  const update = (value) => JSON.stringify({
    version: '1.0',
    updateDataModel: { surfaceId: 'run_1', path: '/history', value },
  })
  const entries = Array.from({ length: 128 }, (_, index) => `Entry ${index}`)
  assert.doesNotThrow(() => parseSurfaceEvent(update(entries)))
  assert.throws(() => parseSurfaceEvent(update([...entries, 'Extra'])), /collection entries/)
  assert.throws(() => parseSurfaceEvent(update(Array(32).fill(entries))), /structure limit/)
  const nested = Array.from({ length: 17 }).reduce((child) => [child], 'Entry')
  assert.throws(() => parseSurfaceEvent(update(nested)), /structure limit/)
})
