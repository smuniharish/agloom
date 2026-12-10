import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  resolve: {
    // A2UI 0.17 is written against the Zod 3 API; serve it from the patched Zod
    // release's `zod/v3` entry point (see src/zodSizeGate.ts).
    alias: [{ find: /^zod$/, replacement: 'zod/v3' }],
  },
  server: {
    proxy: {
      '/api': {
        target: process.env.SUPPORT_DESK_API ?? 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
