import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: process.env.INCIDENT_CONSOLE_API ?? 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
