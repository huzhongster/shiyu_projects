# 江淮汽车 · 产业链协同制造与质量管控平台（POC 看板 · 工程化版）

由零构建单文件版 `jac_poc_dashboard/` 改造为 **Vite + Vue 3 组合式 API + Vue Router** 的标准工程：页面按模块拆成 SFC、数据统一走 `src/api` 层（mock / http 双模式），后端业务接口就绪后改一个环境变量即可切换。

## 一、快速开始

```bash
npm install                # 首次安装（内网可用 --registry=https://registry.npmmirror.com）
npm run dev                # 开发：http://127.0.0.1:5173
npm run build              # 生产构建 → dist/
npm run preview            # 预览构建产物：http://127.0.0.1:4173
```

首屏默认进入 `#/overview`。所有页面都支持 hash 深链，刷新/分享/打印均可定位：
`#/spc/chart`、`#/trace/backward`、`#/alarm` …

## 二、目录结构

```
jac_poc_web/
├── index.html                     # Vite 入口（含首屏加载底色）
├── vite.config.js                 # 别名 @、构建分包、dev 代理位（接后端时打开）
├── .env                           # VITE_API_MODE / VITE_API_BASE
├── src/
│   ├── main.js                    # createApp + router + 全局样式
│   ├── App.vue                    # 布局壳：侧边栏菜单 / 顶栏 / 报警铃 / 弹窗宿主
│   ├── router/index.js            # hash 路由，路径与菜单 id 一一对齐
│   ├── config/menu.js             # MENU 菜单树 + 页面标题表（改菜单只改这里）
│   ├── api/
│   │   ├── http.js                # fetch 封装：超时、错误包装、{code,data} 信封拆包
│   │   └── index.js               # ★ 业务接口层（唯取数入口，mock/http 双模式）
│   ├── mock/                      # POC 数据包（由原 data/*.js 转为 ES module）
│   ├── utils/
│   │   ├── format.js              # fmtNum / lvlTag / riskTag / dimTag
│   │   └── chart.js               # ECharts 实例注册、resize、卸载销毁
│   ├── components/AlarmModal.vue   # 报警根因+追溯+整改弹窗（全局复用）
│   ├── views/                     # 11 个页面模块（与菜单一级项对应）
│   │   ├── Overview.vue  DataHub.vue  Spc.vue  RootCause.vue  Trace.vue
│   │   ├── Supplier.vue  Maintenance.vue  Rectify.vue  Knowledge.vue
│   │   └── Qa.vue  AlarmCenter.vue
│   └── assets/css/dashboard.css   # 视觉样式（沿用原看板，含 @media print）
├── scripts/
│   ├── shot.mjs                   # 桌面视口逐页截图（调试/验收）
│   └── export_pdf.mjs             # 逐页导出 PDF（无头 Edge + DevTools 协议）
└── docs/api_contract.md           # ★ 后端接口契约（字段级）
```

## 三、模块与路由对照

| 菜单 | 路由 | 组件 | 取数接口 |
|---|---|---|---|
| 总览驾驶舱 | `/overview` | `views/Overview.vue` | `getOverview()` |
| 统一质量数据中台 | `/datahub/:sub` | `views/DataHub.vue` | 静态展示（可接 `getDatahubStats()`） |
| SPC/CPK | `/spc/:sub` | `views/Spc.vue` | `getSpcPackage()` + `getAlarms()` |
| 四维根因分析 | `/rootcause/:sub` | `views/RootCause.vue` | `getKnowledge()` + `getAlarms()` |
| 质量存证与追溯 | `/trace/:sub` | `views/Trace.vue` | `getTracePackage()` / `traceByVin()` |
| 质量画像与预警 | `/supplier/:sub` | `views/Supplier.vue` | `getSuppliers()` |
| 设备预测性维护 | `/maintenance/:sub` | `views/Maintenance.vue` | `getEquipment()` |
| 协同整改闭环 | `/rectify` | `views/Rectify.vue` | `getRectify()` |
| 本体知识图谱 | `/knowledge/:sub` | `views/Knowledge.vue` | `getKnowledge()` |
| 知识问答 | `/qa` | `views/Qa.vue` | 本地规则引擎 / `askQuestion()` |
| 报警中心 | `/alarm` | `views/AlarmCenter.vue` | `getAlarms()` |

子页 id：`ingest|govern|service`、`chart|alarm3|report`、`engine|suggest`、`forward|backward|chain`、`profile|risk`、`health|tsanomaly`、`graph|fmea`。

## 四、接后端业务逻辑（重点）

1. **契约先行**：按 `docs/api_contract.md` 实现接口，返回结构 = `src/mock/*` 的结构（也支持 `{code,data,message}` 信封）。
2. **切模式**：`.env` 改
   ```
   VITE_API_MODE=http
   VITE_API_BASE=http://127.0.0.1:8030
   ```
   跨域调试时也可在 `vite.config.js` 打开 `server.proxy['/api']`，把 `VITE_API_BASE` 留空走同源代理。
3. **灰度**：`src/api/index.js` 里每个域是一个独立函数，可单独改某一域先走 http，其余仍用 mock。
4. **鉴权**：`src/api/http.js` 的 `request()` 里加 `Authorization` 头即可（已留注释位）。

组件只 `import { getXxx } from '@/api'`，不出现任何 URL / fetch，因此后端切换零侵入。

## 五、二次开发约定

- **加一个页面**：`views/Xxx.vue` → `router/index.js` 加路由 → `config/menu.js` 加菜单项（含子页就写 `children`）。
- **加一个接口**：`api/index.js` 加函数（mock 分支 + http 分支）→ 页面上 `await` 取数。
- **图表**：用 `utils/chart.js` 的 `mountChart(el, option)`，容器用 `ref`；`useChartCleanup()` 自动销毁，避免路由切换内存泄漏。
- **子页切换**：图表容器会重建，`watch(() => props.sub)` 里先 `dispose()` 再 `nextTick()` 重挂（`Spc.vue` / `Knowledge.vue` / `Maintenance.vue` 已有范例）。
- **样式**：仍是单份 `dashboard.css`，若要拆分可按 `styles/layout.css`、`styles/components.css`、`styles/views/*.css` 渐进迁移；主题变量已集中在 `:root`。
- **视觉规范**：按 `docs/UI规范_主题二_JAC红_科技蓝.html`（《应用系统 UI 设计规范》V1.0 主题二）实现——白色卡片 + 1px 描边分层、蓝色主色（`--c-primary`）承担结构与操作、品牌红（`--c-brand`）只做页面顶部 6px 色条与关键告警点缀。`--bg-deep` / `--text-dim` / `--accent` 等历史变量名保留为别名（映射到新令牌），所以模板里的内联样式无需逐个改。

## 六、与旧版（`jac_poc_dashboard/`）的差异

| 项 | 旧版 | 新版 |
|---|---|---|
| 依赖 | CDN 下载的 vue.global / echarts.min 本地文件 | npm 依赖，Vite 打包（echarts 单独分包） |
| 结构 | 单文件 `app.js` 1044 行 | 11 个 view + 1 个公共弹窗 + 4 个工具/配置模块 |
| 路由 | 手写 location.hash 监听 | Vue Router（hash 模式），路径格式与旧版一致 |
| 取数 | `window.POC_*` 全局变量 | `src/api` 异步接口层，mock/http 可切 |
| 首屏 | 一次性加载全部数据（含 2MB SPC 包） | 路由懒加载 + mock 动态分包（首屏 JS 13.7KB） |
| 全局函数 | `app.config.globalProperties` 挂 fmtNum 等 | 组合式函数直接 import，模板显式引用 |

## 七、辅助工具

```bash
node scripts/shot.mjs http://127.0.0.1:18082      # 逐页桌面截图 → .shots/
node scripts/export_pdf.mjs http://127.0.0.1:4173  # 逐页导出 PDF → pdf_export/
```
两者都用无头 Edge/Chrome + DevTools 协议，零 npm 依赖；PDF 版按内容高度自适应纸张，一页一图不裁切。
