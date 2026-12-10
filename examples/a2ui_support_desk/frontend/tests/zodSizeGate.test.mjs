import assert from 'node:assert/strict'
import { test } from 'node:test'
import '../src/zodSizeGate.ts'
import { z } from 'zod'
import * as v3 from 'zod/v3'

test('A2UI bare zod import resolves to the gated zod/v3 module of the patched release', async () => {
  assert.equal(z.ZodArray, v3.ZodArray)
  const { createRequire } = await import('node:module')
  const pkg = createRequire(import.meta.url)('zod/package.json')
  const [major, minor, patch] = pkg.version.split('.').map(Number)
  assert.ok(major > 4 || (major === 4 && (minor > 6 || (minor === 6 && patch >= 6))), pkg.version)
})

test('an upper size bound fails before any element is parsed', async () => {
  let parsed = 0
  const el = z.string().refine(() => ++parsed > 0)
  let refined = 0
  const schema = z.array(el).max(2, 'too many').refine(() => ++refined > 0)

  assert.deepEqual(
    schema.safeParse([1, 2, 3]).error.issues.map(({ code, path, message }) => ({ code, path, message })),
    [{ code: 'too_big', path: [], message: 'too many' }],
  )
  assert.partialDeepStrictEqual(z.array(el).length(2).safeParse(['a', 'b', 'c']).error.issues, [
    { code: 'too_big', exact: true, maximum: 2 },
  ])
  assert.partialDeepStrictEqual(z.object({ a: z.array(el).max(1) }).safeParse({ a: [1, 2] }).error.issues, [
    { code: 'too_big', path: ['a'] },
  ])
  assert.partialDeepStrictEqual(z.set(el).max(1).safeParse(new Set([1, 2])).error.issues, [
    { code: 'too_big', type: 'set' },
  ])
  assert.partialDeepStrictEqual((await z.array(el).max(1).safeParseAsync([1, 2])).error.issues, [
    { code: 'too_big' },
  ])
  assert.deepEqual([parsed, refined], [0, 0])
})

test('collections within their bounds are still fully validated', () => {
  let parsed = 0
  const el = z.string().refine(() => ++parsed > 0)
  assert.deepEqual(z.array(el).max(2).parse(['a', 'b']), ['a', 'b'])
  assert.equal(parsed, 2)
  assert.partialDeepStrictEqual(z.array(z.string()).max(3).min(2).safeParse([1]).error.issues, [
    { code: 'too_small' },
    { code: 'invalid_type', path: [0] },
  ])
  assert.deepEqual(z.set(z.number()).max(2).parse(new Set([1, 2])), new Set([1, 2]))
  assert.partialDeepStrictEqual(z.array(z.string()).max(1).safeParse('x').error.issues, [{ code: 'invalid_type' }])
})
