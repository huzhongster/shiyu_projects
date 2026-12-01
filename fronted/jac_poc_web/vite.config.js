import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';
import { fileURLToPath, URL } from 'node:url';

export default defineConfig({
  plugins: [vue()],
  base: './',
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  server: {
    port: 5173,
    // 0.0.0.0 而不是 127.0.0.1：浏览器可能在别的机器上（远程开发机场景），
    // 绑回环地址会让端口转发后的页面白屏。
    host: '0.0.0.0',
    // Vite >=5.4.12 会校验 Host 头，用域名/公网 IP 反向访问时会直接 403。
    // POC 演示环境放开所有 Host（仅 dev server 生效，不进产物）。
    allowedHosts: true,
    // HMR 走浏览器侧同一 host/port（端口转发场景也适用），无需硬编码地址
    strictPort: false,
    proxy: {
      // 前端只认同源 /api，后端地址只在这里配置（换后端端口改这一行）
      '/api': { target: 'http://127.0.0.1:8012', changeOrigin: true },
    },
  },
  build: {
    outDir: 'dist',
    chunkSizeWarningLimit: 1500,
    rollupOptions: {
      output: {
        manualChunks: { echarts: ['echarts'], vendor: ['vue', 'vue-router'] },
      },
    },
  },
});
