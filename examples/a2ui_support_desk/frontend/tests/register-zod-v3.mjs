// Mirrors the Vite alias for Node tests: A2UI's bare `zod` import resolves to
// the patched Zod release's `zod/v3` entry point.
import { registerHooks } from 'node:module'

registerHooks({
  resolve(specifier, context, nextResolve) {
    return nextResolve(specifier === 'zod' ? 'zod/v3' : specifier, context)
  },
})
