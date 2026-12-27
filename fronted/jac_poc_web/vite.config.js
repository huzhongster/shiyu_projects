import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';
import { fileURLToPath, URL } from 'node:url';
import fs from 'node:fs';

// 后端地址可用环境变量覆盖，便于同时起多套演示环境而不改代码
const apiTarget = process.env.VITE_API_TARGET || 'http://127.0.0.1:8012';
const tlsCert = process.env.VITE_HTTPS_CERT || '';
const tlsKey = process.env.VITE_HTTPS_KEY || '';
const httpsOptions = tlsCert && tlsKey
  ? { cert: fs.readFileSync(tlsCert), key: fs.readFileSync(tlsKey) }
  : undefined;

export default defineConfig({
  plugins: [vue()],
  base: './',
  cacheDir: 'node_modules/vite-cache',
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  server: {
    port: 5173,
    https: httpsOptions,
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
      '/api': {
        target: apiTarget,
        // 保留浏览器 Host，Origin 校验才能与页面同源匹配
        changeOrigin: false,
        configure(proxy) {
          proxy.on('proxyReq', (proxyReq) => {
            proxyReq.setHeader('X-Forwarded-Proto', httpsOptions ? 'https' : 'http');
          });
        },
      },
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
