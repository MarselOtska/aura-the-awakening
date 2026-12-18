/// <reference types="vitest/config" />
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import basicSsl from '@vitejs/plugin-basic-ssl'
import { fileURLToPath } from 'node:url'

const r = (p: string) => fileURLToPath(new URL(p, import.meta.url))
const ENGINE = 'https://127.0.0.1:8443'
const proxy = {
  '/api': { target: ENGINE, changeOrigin: true, secure: false },
  '/ws': { target: ENGINE, ws: true, changeOrigin: true, secure: false },
}

export default defineConfig({
  plugins: [react(), basicSsl()],
  server: { host: true, proxy },
  preview: { host: true, proxy },
  worker: { format: 'es' },
  build: {
    target: 'es2022',
    chunkSizeWarningLimit: 2500,
    rolldownOptions: {
      input: {
        main: r('./index.html'),
        phone: r('./phone.html'),
        site: r('./site.html'),
      },
    },
  },
  test: {
    environment: 'node',
    include: ['tests/**/*.test.ts'],
  },
})
