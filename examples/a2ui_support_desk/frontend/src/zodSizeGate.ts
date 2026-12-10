// Backport of the GHSA-mrhx-c7xc-m3w5 fix (colinhacks/zod@a0ebf97) to the
// Zod 3 API that the A2UI renderer uses. Zod 4.6.6+ patches only its v4 core;
// its bundled `zod/v3` still parses every element of a collection that has
// already exceeded its upper size bound. Here an oversized bounded array or set
// fails with a single `too_big` issue before any element is parsed.
import {
  INVALID,
  ZodArray,
  ZodIssueCode,
  ZodSet,
  addIssueToContext,
  type ParseInput,
  type ParseReturnType,
} from 'zod/v3'

type Bound = { value: number; message?: string }

const GATED = Symbol.for('agloom.a2ui.zodSizeGate')

function rejectOversized(
  schema: ZodArray<any> | ZodSet<any>,
  input: ParseInput,
  type: 'array' | 'set',
  size: number,
  bounds: Array<[Bound | null, boolean]>,
): ParseReturnType<any> | undefined {
  for (const [bound, exact] of bounds) {
    if (bound !== null && size > bound.value) {
      const { ctx } = schema._processInputParams(input)
      addIssueToContext(ctx, {
        code: ZodIssueCode.too_big,
        maximum: bound.value,
        type,
        inclusive: true,
        exact,
        message: bound.message,
      })
      return INVALID
    }
  }
  return undefined
}

export function installZodSizeGate(): void {
  const arrayProto = ZodArray.prototype as ZodArray<any> & { [GATED]?: true }
  if (arrayProto[GATED]) return
  const parseArray = arrayProto._parse
  arrayProto._parse = function (this: ZodArray<any>, input: ParseInput) {
    if (Array.isArray(input.data)) {
      const def = this._def
      const rejected = rejectOversized(this, input, 'array', input.data.length, [
        [def.exactLength, true],
        [def.maxLength, false],
      ])
      if (rejected) return rejected
    }
    return parseArray.call(this, input)
  }
  arrayProto[GATED] = true

  const setProto = ZodSet.prototype as ZodSet<any>
  const parseSet = setProto._parse
  setProto._parse = function (this: ZodSet<any>, input: ParseInput) {
    if (input.data instanceof Set) {
      const rejected = rejectOversized(this, input, 'set', input.data.size, [[this._def.maxSize, false]])
      if (rejected) return rejected
    }
    return parseSet.call(this, input)
  }
}

installZodSizeGate()
