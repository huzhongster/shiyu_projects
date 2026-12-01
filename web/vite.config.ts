import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  build: {
    target: 'es2022',
    sourcemap: false,
    chunkSizeWarningLimit: 500,
    rollupOptions: {
      output: {
        manualChunks: {
          'vue-vendor': ['vue', 'vue-router', 'pinia'],
        },
      },
    },
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    // 端口转发/隧道域名访问时不被拦成 403
    allowedHosts: true,
    proxy: {
      // 前端统一走相对路径 /api/v1，由 dev server 转发到本地后端，
      // 这样通过 VS Code 端口转发访问时也能连上后端。
      '/api': {
        target: process.env.VITE_DEV_API_TARGET ?? 'http://127.0.0.1:8030',
        changeOrigin: true,
      },
    },
  },
})
