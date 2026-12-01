/**
 * 教程 / 截图专用 dev server 配置。
 *
 * 与主配置唯一的区别是 **独立缓存目录**：两个 vite 实例共用一个
 * `node_modules/.vite` 会互相覆盖预构建产物，页面表现为白屏 +
 * 控制台 "504 Outdated Optimize Dep"。这里换成 `.vite-tutorial`。
 *
 * 启动方式（后端同样要指向教学库）：
 *
 * ```bash
 * # 终端 1：教学后端（tutorial.db）
 * cd backend
 * APP_DATABASE_URL="sqlite+aiosqlite:///$PWD/tutorial.db" \
 *   python -m uvicorn app.main:app --host 0.0.0.0 --port 8031
 *
 * # 终端 2：教学前端
 * cd web
 * VITE_DEMO_TENANT=F002 \
 * VITE_DEV_API_TARGET=http://127.0.0.1:8031 \
 *   node node_modules/vite/bin/vite.js --config vite.tutorial.config.ts
 * ```
 */
import { defineConfig, mergeConfig } from 'vite'
import base from './vite.config'

export default mergeConfig(
  base,
  defineConfig({
    // 独立预构建缓存，避免与 5199 端口的主实例互踢
    cacheDir: 'node_modules/.vite-tutorial',
    server: {
      host: '0.0.0.0',
      port: 5200,
      strictPort: true,
      allowedHosts: true,
      proxy: {
        '/api': {
          target: process.env.VITE_DEV_API_TARGET ?? 'http://127.0.0.1:8031',
          changeOrigin: true,
        },
      },
    },
  }),
)
