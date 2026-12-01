/**
 * 前端浏览器 E2E（Playwright）配置。
 *
 * 跑法：`npm run e2e`（等价于 `npx playwright test`）。
 * 首次需 `npm run e2e:install` 下载 Chromium。
 *
 * 设计要点：
 *  - **两个 webServer**：`e2e/start-backend.sh` 起后端（独立临时库 + 重置种子），
 *    `tools/serve_web.mjs` 起前端 dev server。都监听独立端口（8031 / 5399），
 *    不与日常开发的 8030 / 5199 抢端口。
 *  - 就绪探测用 `port` 而不是 `url`：后端 `/api/v1/health` 需要鉴权，用 url 探测会
 *    因为 401 一直等到超时。
 *  - 前端必须用 `serve_web.mjs` 起（它把 `allowedHosts` 放开，并允许独立依赖缓存
 *    目录 `.vite-e2e`，避免与开发中的 Vite 抢 `node_modules/.vite` 导致白屏）。
 *  - `workers: 1` + `fullyParallel: false`：用例会读改写同一套种子数据（建工单、
 *    发布看板），并行会互相干扰。
 */
import { defineConfig, devices } from '@playwright/test'

const WEB_PORT = Number(process.env.E2E_WEB_PORT ?? 5399)
const API_PORT = Number(process.env.E2E_API_PORT ?? 8031)

export default defineConfig({
  testDir: './e2e',
  testIgnore: ['**/fixtures.ts'],
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  forbidOnly: Boolean(process.env.CI),
  reporter: process.env.CI
    ? [['list'], ['html', { open: 'never', outputFolder: 'e2e-report' }]]
    : [['list']],
  outputDir: 'e2e-results',
  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
    viewport: { width: 1440, height: 900 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: [
    {
      command: 'bash e2e/start-backend.sh',
      port: API_PORT,
      timeout: 180_000,
      // 端口上已有服务时默认报错，避免误连到「上一次跑的旧进程/旧数据」。
      // 想复用已起好的服务（调试用）就设 E2E_REUSE=1。
      reuseExistingServer: Boolean(process.env.E2E_REUSE),
      stdout: 'pipe',
      stderr: 'pipe',
      env: { E2E_API_PORT: String(API_PORT) },
    },
    {
      command: 'node ../tools/serve_web.mjs',
      port: WEB_PORT,
      timeout: 120_000,
      reuseExistingServer: Boolean(process.env.E2E_REUSE),
      stdout: 'pipe',
      stderr: 'pipe',
      env: {
        PORT: String(WEB_PORT),
        HOST: '127.0.0.1',
        WEB_CACHE_DIR: '.vite-e2e',
        VITE_DEV_API_TARGET: `http://127.0.0.1:${API_PORT}`,
      },
    },
  ],
})
