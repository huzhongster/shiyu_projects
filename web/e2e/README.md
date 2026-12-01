# 前端浏览器 E2E（Playwright）

把「浏览器里点得通」这件事也纳入回归：后端接口有 `backend/tests/` 兜底，这里只验证
**页面能渲染、表单能提交、权限守卫能拦人、大屏能播**。

## 跑法

```bash
cd web
npm run e2e:install     # 首次：下载 Chromium（约 120MB）
npm run e2e             # 全量（自动起后端 + 前端 dev server）
npm run e2e:headed      # 想看着它点的时候
npm run e2e -- login.spec.ts          # 只跑一个文件
npm run e2e -- -g "退出登录"           # 只跑名字匹配的用例
```

失败时产物在 `web/e2e-results/`（trace / 截图），`npm run e2e:report` 看 HTML 报告。

## 端口与隔离

| 服务 | 端口 | 说明 |
| --- | --- | --- |
| 后端 | 8031 | 独立临时库 `/tmp/blacklake-e2e.db`，每次启动前 `app.cli reset --yes` |
| 前端 | 5399 | `tools/serve_web.mjs`，依赖预构建缓存目录 `.vite-e2e` |

后端日志写到 `/tmp/blacklake-e2e-api.log`（`E2E_API_LOG` 可改）：`APP_DEBUG=false` 只关 SQL，
不动 `app.access` 的每请求一行 info，不重定向的话 Playwright 的 `[WebServer]` 输出会把
真正的失败原因挤出屏幕。后端起不来时先看这个文件。

都不碰日常开发的 8030 / 5199 与 `backend/dev.db`。想复用已起好的服务（调试用）：

```bash
E2E_REUSE=1 npm run e2e
```

`reuseExistingServer` 默认关闭——复用很容易连到「上次跑崩留下的旧进程 / 旧数据」，
排查起来比重新播种慢得多。

## 用例清单

| 文件 | 覆盖 |
| --- | --- |
| `login.spec.ts` | SH-01 登录页渲染、未登录重定向带回跳、口令错误提示、登录进入业务页、退出登录清会话 |
| `permission.spec.ts` | R3 工人手敲 `WO-02` 被守门拦到 403、缺哪个权限码、403 页回跳不死循环、管理员不被拦 |
| `work-order.spec.ts` | WO-01 列表、必填校验、选产品 + 数量保存并回到列表（真实落库） |
| `mobile.spec.ts` | MOB-02 工人首页、入口跳转 MOB-04、最小权限账号整页不崩 |
| `terminal.spec.ts` | KIO-01 报工工作台、KIO-03 PDA 扫码页 |
| `screen.spec.ts` | 发布看板 → 令牌渲染大屏名称、伪造令牌显示「链接无效」、下线后旧令牌失效 |

## 写用例的三条规矩

1. **会话用注入，不要每个用例点登录页。** `loginAs(page, request, 'worker')` 会走一次
   `POST /api/v1/auth/login`，再把令牌 / 会话 / 刷新令牌塞进
   `sessionStorage['cfg.auth.token']`、`sessionStorage['cfg.auth.session']`、
   `localStorage['cfg.auth.refresh']`（与 `services/http.ts`、`stores/session.ts` 一致）。
   登录页 UI 只有 `login.spec.ts` 关心。
2. **「未登录」必须显式置空。** dev server 下 `import.meta.env.DEV === true`，前端在没有
   令牌时会用内置演示账号自动登录。`seedAnonymous(page)` 会把
   `cfg.demo.account` / `cfg.demo.password` 写成空串把这条路关掉，否则「点了退出却还在
   登录态」的假象会在用例里重现。
3. **断言优先用 `data-testid`。** 文案会改，样式类会被重构。为此在
   `Sh01Login` / `AppShell` / `Wo01List` / `Wo02Create` / `Scr01Screen` 上补了
   `data-testid`（纯属性，无行为改动）。

## 已知边界

- **只跑 Chromium**：移动端用例复用桌面视口跑移动端页面，不做真机视口矩阵。
- **不做视觉回归**：没有截图比对基线（大屏组件含 ECharts，像素差异噪声太大）。
- **慢速场景不进 E2E**：定时/并发类缺陷（幂等竞态、报工超额）留在后端
  `backend/tests/` 用 `-m slow` 覆盖，浏览器里等 30s 轮询不划算。
- **数据是共享的**：所有用例打同一套种子数据（`workers: 1` 串行）。新建的数据
  必须自己清掉（见 `screen.spec.ts` 的 `dropBoard`），否则下次跑会看到脏数据。
