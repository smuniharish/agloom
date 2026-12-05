import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  // The OpenUI component library (charts, markdown, icons) is one large chunk.
  build: { chunkSizeWarningLimit: 2600 },
  server: {
    proxy: {
      '/api': {
        target: process.env.ANALYTICS_STUDIO_API ?? 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})