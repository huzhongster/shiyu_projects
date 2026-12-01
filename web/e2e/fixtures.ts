/**
 * E2E 公共设施：接口登录 + 会话注入 + 前端异常收集。
 *
 * 为什么用「接口登录 + 注入会话」而不是每个用例都点登录页：
 *  - 登录页 UI 本身只有 `login.spec.ts` 关心，其它用例关心的是登录**之后**的页面；
 *  - 点登录页要走一次真实登录 + 路由重定向，慢且和权限矩阵耦合；
 *  - 注入会话后可以直接落到目标 URL，失败信息更干净。
 *
 * 注入的三个键必须与前端存储实现一致（改动时同步这里）：
 *  - `sessionStorage['cfg.auth.token']`     访问令牌（`services/http.ts` TOKEN_KEY）
 *  - `sessionStorage['cfg.auth.session']`   用户 / 权限 / 字段权限 / 数据范围（`stores/session.ts`）
 *  - `localStorage['cfg.auth.refresh']`     刷新令牌（`services/auth.ts` REFRESH_KEY）
 *
 * 另一个坑：dev server 下 `import.meta.env.DEV === true`，前端在**没有令牌**时会用
 * 内置演示账号自动登录（`services/auth.ts` 的 `credentials()`）。所以「未登录」状态
 * 必须把 `cfg.demo.account` / `cfg.demo.password` 显式置成空串，否则页面会自己登回去。
 */
import { test as base, expect, type APIRequestContext, type Page } from '@playwright/test'

export { expect }

/** 后端直连地址（绕过前端 dev server 的 /api 代理，失败信息更直观）。 */
export const API_ORIGIN =
  process.env.E2E_API_URL ?? `http://127.0.0.1:${process.env.E2E_API_PORT ?? 8031}`

export const TENANT_CODE = 'F001'
export const STAFF_PASSWORD = 'Aa123456'
export const ADMIN_PASSWORD = 'Admin@123'

/** 与 `backend/app/cli.py` 的种子账号一一对应（角色见 `ROLE_PERMISSIONS`）。 */
export const ACCOUNTS = {
  /** R1 系统管理员：全模块权限 */
  admin: { account: 'admin', password: ADMIN_PASSWORD },
  /** R2 生产主管 */
  planner: { account: 'planner', password: STAFF_PASSWORD },
  /** R3 车间工人：只有任务/报工/我的工资等移动端权限，没有 work_order 模块 */
  worker: { account: 'worker', password: STAFF_PASSWORD },
  /** R4 仓管 */
  keeper: { account: 'keeper', password: STAFF_PASSWORD },
  /** R5 质检 */
  qc: { account: 'qc', password: STAFF_PASSWORD },
  /** R6 财务 */
  finance: { account: 'finance', password: STAFF_PASSWORD },
} as const

export type AccountRole = keyof typeof ACCOUNTS

/** 登录响应体（`POST /api/v1/auth/login` 的 `data`）。 */
export interface LoginPayload {
  accessToken: string
  refreshToken?: string
  user: Record<string, unknown> | null
  permissions: string[]
  fieldPermissions: Record<string, unknown>
  dataScope: Record<string, unknown>
}

/** 接口登录，返回可注入的会话数据。 */
export async function loginApi(
  request: APIRequestContext,
  role: AccountRole,
): Promise<LoginPayload> {
  const { account, password } = ACCOUNTS[role]
  const resp = await request.post(`${API_ORIGIN}/api/v1/auth/login`, {
    data: { tenantCode: TENANT_CODE, account, password },
    headers: { 'Content-Type': 'application/json' },
  })
  const text = await resp.text()
  expect(resp.ok(), `登录接口失败 ${resp.status()}: ${text}`).toBeTruthy()
  const body = JSON.parse(text) as { code: number; message?: string; data: LoginPayload }
  expect(body.code, `登录业务码异常: ${body.message ?? text}`).toBe(0)
  expect(body.data?.accessToken, '登录响应缺少 accessToken').toBeTruthy()
  return body.data
}

/** 把会话注入浏览器的三个存储位置（在页面脚本执行前生效）。 */
export async function seedSession(page: Page, payload: LoginPayload): Promise<void> {
  const session = JSON.stringify({
    user: payload.user,
    permissions: payload.permissions ?? [],
    fieldPermissions: payload.fieldPermissions ?? {},
    dataScope: payload.dataScope ?? payload.user?.dataScope ?? {},
  })
  await page.addInitScript(
    ([token, sessionJson, refresh]) => {
      sessionStorage.setItem('cfg.auth.token', token)
      sessionStorage.setItem('cfg.auth.session', sessionJson)
      if (refresh) localStorage.setItem('cfg.auth.refresh', refresh)
      else localStorage.removeItem('cfg.auth.refresh')
      // dev 自动登录开关：保持关闭，避免用例之间被内置演示账号「救活」
      localStorage.setItem('cfg.demo.account', '')
      localStorage.setItem('cfg.demo.password', '')
      localStorage.setItem('cfg.demo.tenant', 'F001')
    },
    [payload.accessToken, session, payload.refreshToken ?? ''] as const,
  )
}

/** 以某个账号身份打开应用（会话已就绪，可直接 goto 任意有权页面）。 */
export async function loginAs(
  page: Page,
  request: APIRequestContext,
  role: AccountRole,
): Promise<LoginPayload> {
  const payload = await loginApi(request, role)
  await seedSession(page, payload)
  return payload
}

/** 置为「未登录」：清空令牌/刷新令牌，并关掉 dev 自动登录。 */
export async function seedAnonymous(page: Page): Promise<void> {
  await page.addInitScript(() => {
    sessionStorage.removeItem('cfg.auth.token')
    sessionStorage.removeItem('cfg.auth.session')
    localStorage.removeItem('cfg.auth.refresh')
    localStorage.setItem('cfg.demo.account', '')
    localStorage.setItem('cfg.demo.password', '')
    localStorage.setItem('cfg.demo.tenant', 'F001')
  })
}

/** 打开应用内页面，带上时间戳避免命中浏览器缓存（见记忆里的「模块图缓存」坑）。 */
export async function gotoApp(page: Page, path: string): Promise<void> {
  const sep = path.includes('?') ? '&' : '?'
  await page.goto(`${path}${sep}t=${Date.now()}`, { waitUntil: 'domcontentloaded' })
}

/**
 * 前端运行期异常收集器。
 *
 * 只收集**页面级**错误：`pageerror`（未捕获异常 / Vue 渲染崩溃）、`console.error`
 * （组件内部报错、ECharts 尺寸告警等）、以及 5xx 响应。
 *
 * 两类噪声要滤掉：
 *  - 4xx 的「Failed to load resource」是浏览器对任意非 2xx 响应的通用提示，不含接口
 *    细节。未登录/无权限时这类 401/403 是**预期**的（登录页落地前会探测会话），
 *    断言它只会让用例变脆；
 *  - 5xx 由 `response` 监听单独捕获，带得上 URL，比这条通用文案有用得多。
 */
const RESOURCE_4XX = /Failed to load resource: the server responded with a status of 4\d\d/

export const test = base.extend<{ problems: string[] }>({
  problems: async ({ page }, use) => {
    const problems: string[] = []
    page.on('pageerror', (err) => problems.push(`pageerror: ${err.message}`))
    page.on('console', (msg) => {
      if (msg.type() !== 'error') return
      const text = msg.text()
      if (RESOURCE_4XX.test(text)) return
      problems.push(`console: ${text}`)
    })
    page.on('response', (resp) => {
      if (resp.status() >= 500) problems.push(`http ${resp.status()}: ${resp.url()}`)
    })
    await use(problems)
  },
})
