import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vitest/config'

const proxy = {
  '/api': { target: process.env.HIFI_DEV_API_TARGET ?? 'http://127.0.0.1:8000' },
}

export default defineConfig({
  plugins: [vue()],
  server: { proxy },
  preview: { proxy },
  test: { environment: 'jsdom' },
})
