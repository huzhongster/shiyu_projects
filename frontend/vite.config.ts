import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'node:path'

// 后端 API 基地址来自环境变量，绝不硬编码在组件里
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { '@': path.resolve(__dirname, './src') },
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: false,
    proxy: {
      // 开发期同源代理，规避 CORS；生产由后端托管 dist 静态资源
      '/api': {
        target: process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8710',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 900,
  },
})
