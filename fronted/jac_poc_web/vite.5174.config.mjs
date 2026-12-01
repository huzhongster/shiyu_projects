/**
 * vite.5174.config.mjs —— 第二个 dev 实例（5174 端口）专用配置。
 *
 * 为什么不直接 `vite --port 5174`：
 *   1. 原始的 `vite.config.js` 里 `server.port` 写死 5173，CLI 覆盖虽然有效，
 *      但**预打包缓存目录**无法用 CLI 指定（`node_modules/.vite`）。
 *   2. 同一份源码同时跑两个 dev 实例时，共享 `.vite` 缓存会互相踩踏，
 *      症状是页面白屏 + 控制台 "504 Outdated Optimize Dep"。
 *      所以这里单独给 5174 一个 `cacheDir`。
 *
 * 其余行为（alias / base / proxy / build / manualChunks）全部继承主配置，
 * 保证 5174 与 5173 跑的是同一套代码。
 */
import { defineConfig, mergeConfig } from 'vite';
import base from './vite.config.js';

export default mergeConfig(
  base,
  defineConfig({
    // 独立缓存目录：避免与 5173 实例抢 node_modules/.vite
    cacheDir: 'node_modules/.vite-5174',
    server: {
      port: 5174,
      // 端口被占时直接失败，而不是静默漂移到 5175
      //（supervisor 会看到进程退出并重试）
      strictPort: true,
      host: '0.0.0.0',
      allowedHosts: true,
      proxy: {
        '/api': { target: 'http://127.0.0.1:8012', changeOrigin: true },
      },
    },
  }),
);
