import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Dev only: `npm run dev` proxies /api to a gateway on this machine. In the
// container nginx proxies /api, so the bundle never contains a backend URL.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true, rewrite: (p) => p.replace(/^\/api/, '') } },
  },
  build: { outDir: 'dist', sourcemap: false },
})
