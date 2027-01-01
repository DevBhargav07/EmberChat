import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'
import path from 'path'
import { fileURLToPath } from 'url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))

// Optional dev proxy. Set VITE_API_PROXY_TARGET=http://127.0.0.1:8000 together
// with VITE_API_BASE_URL=/api to call the API on the same origin (for example
// in a cloud preview or on a remote dev machine). Without the variable, the
// frontend keeps calling VITE_API_BASE_URL directly as before.
const apiProxyTarget = process.env.VITE_API_PROXY_TARGET;

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: apiProxyTarget
    ? {
        proxy: {
          "/api": {
            target: apiProxyTarget,
            // Keep the browser's Origin header: the API checks CORS and the
            // WebSocket origin against it. Rewriting it breaks the chat socket.
            changeOrigin: false,
            ws: true, // the chat socket runs on the same path
            rewrite: (requestPath) => requestPath.replace(/^\/api/, ""),
          },
        },
      }
    : undefined,
})