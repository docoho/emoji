import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// https://vite.dev/config/
export default defineConfig({
  plugins: [vue()],
  server: {
    host: true,
    allowedHosts: ["emoji.undov.com"],
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        // Append the real peer to X-Forwarded-For. Without this a client-supplied
        // header passes through untouched and defeats per-IP rate limiting.
        xfwd: true,
      },
    },
  },
})
