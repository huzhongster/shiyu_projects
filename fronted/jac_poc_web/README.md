# 江淮汽车 · 产业链协同制造与质量管控平台（POC 看板 · 工程化版）

由零构建单文件版 `jac_poc_dashboard/` 改造为 **Vite + Vue 3 组合式 API + Vue Router** 的标准工程：页面按模块拆成 SFC、数据统一走 `src/api` 层（唯一取数入口），全部来自后端 `/api/v1/*` 真实接口。业务口径为**车门拧紧**（拧紧点/工艺参数 SPC、车门拧紧追溯与 PFMEA/知识图谱）；**涂装业务仅保留在设备预测性维护（PdM）模块**。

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
├── .env                           # VITE_API_BASE（留空 = 同源 /api 代理）
├── src/
│   ├── main.js                    # createApp + router + 全局样式
│   ├── App.vue                    # 布局壳：侧边栏菜单 / 顶栏 / 报警铃 / 弹窗宿主
│   ├── router/index.js            # hash 路由，路径与菜单 id 一一对齐
│   ├── config/menu.js             # MENU 菜单树 + 页面标题表（改菜单只改这里）
│   ├── api/
│   │   ├── http.js                # fetch 封装：超时、错误包装、{code,data} 信封拆包
│   │   └── index.js               # ★ 业务接口层（唯一取数入口）
│   ├── utils/
│   │   ├── format.js              # fmtNum / lvlTag / riskTag / dimTag
│   │   └── chart.js               # ECharts 实例注册、resize、卸载销毁
│   ├── components/AlarmModal.vue   # 报警根因+追溯+整改弹窗（全局复用）
│   ├── views/                     # 页面模块（左侧栏一级菜单 12 项 + 独立路由页）
│   │   ├── Overview.vue  DataHub.vue  RootCause.vue  Trace.vue  Supplier.vue
│   │   ├── Rectify.vue  Inspect.vue  Knowledge.vue  Vision.vue  Ask.vue
│   │   ├── Spc.vue  DataFoundation.vue  AlarmCenter.vue  Login.vue
│   │   ├── tightening/            # 过程质量追溯 5 页（Realtime/SpcChart/Stats/Detail/RootCause）
│   │   ├── maintenance/           # 设备预测性维护 3 页（WorkshopHealth/HealthScore/TsAnomaly）
│   │   ├── trace/                 # 正向/反向追溯与明细组件
│   │   ├── blockchain/            # 区块链存证（保留路由，不在侧栏展示）
│   │   └── datafoundation/        # 数据底座点位网格 / 趋势
│   └── assets/css/dashboard.css   # 视觉样式（沿用原看板，含 @media print）
├── scripts/
│   ├── shot.mjs                   # 桌面视口逐页截图（调试/验收）
│   └── export_pdf.mjs             # 逐页导出 PDF（无头 Edge + DevTools 协议）
└── docs/api_contract.md           # ★ 后端接口契约（字段级）
```

## 三、模块与路由对照

| 菜单 | 路由 | 组件 | 取数接口 |
|---|---|---|---|
| 总览驾驶舱 | `/overview` | `views/Overview.vue` | `getOverview()` + 各模块统计接口 |
| 统一质量数据底座 | `/datahub/:sub` | `views/DataHub.vue` | `getDataHub()` |
| 过程质量追溯 | `/tightening/:sub` | `views/tightening/Realtime.vue` 等 5 页 | `getTighteningFilters()` / `getTighteningSeries()` / `getTighteningStats()` 等 |
| 四维根因分析 | `/rootcause/:sub` | `views/RootCause.vue` | `getKnowledge()` + `getAlarms()` |
| 质量智能质检赋能 | `/vision/:sub` | `views/Vision.vue` | 视觉任务 / 样本相关接口 |
| 供应商质量画像与风险预警 | `/supplier/baolong` | `views/Supplier.vue` | `getSuppliers()` / `getSupplier*()` |
| 质量数据存证与追溯 | `/trace/:sub` | `views/Trace.vue` | `getTracePackage()` / `traceByVin()` |
| 设备预测性维护 | `/maintenance/:sub` | `views/maintenance/WorkshopHealth.vue` 等 | `getPdmOverview()` / `getEquipment()` / `getTs*()` |
| 协同整改闭环管理 | `/rectify` | `views/Rectify.vue` | `getRectify()` |
| 例行巡检中心 | `/inspect/:sub` | `views/Inspect.vue` | `getInspect*()` |
| 本体知识库 | `/knowledge/:sub` | `views/Knowledge.vue` | `getKnowledge()` / `getFmea*()` |
| 全AI智能问答 | `/qa`（`/maintenance/qa` 共用 `Ask.vue`） | `views/Ask.vue` | `getQaSuggests()` + `askQuestionStream()` |

补充路由（不在左侧栏单独展示）：`/spc/:sub`（`views/Spc.vue`，顶部“质量”页签入口）、`/blockchain`（`views/blockchain/Blockchain.vue`，由“质量数据存证与追溯”承接）、`/alarm`（`views/AlarmCenter.vue`，设备预测性维护子菜单入口）、`/login`（`views/Login.vue`）。

子页 id：`ingest|govern|service`、`realtime|cpk|stats|detail|rootcause`、`engine|suggest`、`detect|samples`、`baolong`、`forward|backward|chain`、`workshop|health|tsanomaly|foundation|qa|alarm`、`plan|run|result`、`graph|fmea`；顶部“质量”页签保留 `chart|alarm3|report`（SPC/CPK）。

## 四、后端接口联调（重点）

1. **契约先行**：按 `docs/api_contract.md` 与后端 `routes/api_v1/*` 的字段实现/核对接口；统一 `{code,data,message,meta}` 信封，`http.js` 自动拆包。
2. **地址**：`.env` 的 `VITE_API_BASE` 留空（默认）时走 `vite.config.js` 的 `/api` 代理（开发态指向 `http://127.0.0.1:8012`）；跨域部署时设为后端地址。
3. **鉴权**：`src/api/http.js` 的 `request()` 里加 `Authorization` 头即可（已留注释位）。

组件只 `import { getXxx } from '@/api'`，不出现任何 URL / fetch，接口调整不影响页面。

## 五、二次开发约定

- **加一个页面**：`views/Xxx.vue` → `router/index.js` 加路由 → `config/menu.js` 加菜单项（含子页就写 `children`）。
- **加一个接口**：`api/index.js` 加一个 `httpGet/httpPost` 封装函数 → 页面上 `await` 取数。
- **图表**：用 `utils/chart.js` 的 `mountChart(el, option)`，容器用 `ref`；`useChartCleanup()` 自动销毁，避免路由切换内存泄漏。
- **子页切换**：图表容器会重建，`watch(() => props.sub)` 里先 `dispose()` 再 `nextTick()` 重挂（`Spc.vue` / `Knowledge.vue` / `HealthScore.vue` 已有范例）。
- **样式**：设计令牌集中在 `src/assets/css/tokens.css`，`dashboard.css` 保留为全局兼容入口；`--bg-deep` / `--text-dim` / `--accent` 等历史变量名仍作为别名存在，模板无需逐个改。
- **视觉规范**：按 `docs/JAC-基础设计规范.md`（以 12-1 首页 / 12-2 列表页为基准）实现——48px `#DAE6F4` 顶栏、250px 侧栏（主菜单完整名称可容纳 12 个汉字，超长自动换行）、内容区最大宽 1329（1512 基准下 X=263/Y=60/宽 1239）、主色 `#52779E`、字号闭集 40/24/20/16/14/12/10、大卡 8px / 小卡 4px 圆角。官方 LOGO 资产到位后放到 `public/assets/jac-group-logo.png`；当前缺失时自动回落占位 SVG。

## 六、与旧版（`jac_poc_dashboard/`）的差异

| 项 | 旧版 | 新版 |
|---|---|---|
| 依赖 | CDN 下载的 vue.global / echarts.min 本地文件 | npm 依赖，Vite 打包（echarts 单独分包） |
| 结构 | 单文件 `app.js` 1044 行 | 14 个顶层 view + 子页组件目录 + 1 个公共弹窗 + 4 个工具/配置模块 |
| 路由 | 手写 location.hash 监听 | Vue Router（hash 模式），路径格式与旧版一致 |
| 取数 | `window.POC_*` 全局变量 | `src/api` 异步接口层，统一走后端 `/api/v1/*` |
| 首屏 | 一次性加载全部数据（含 2MB SPC 包） | 路由懒加载 + 按需取数（SPC 首屏 `include_series=0`） |
| 全局函数 | `app.config.globalProperties` 挂 fmtNum 等 | 组合式函数直接 import，模板显式引用 |

## 七、辅助工具

```bash
node scripts/shot.mjs http://127.0.0.1:18082      # 逐页桌面截图 → .shots/
node scripts/export_pdf.mjs http://127.0.0.1:4173  # 逐页导出 PDF → pdf_export/
```
两者都用无头 Edge/Chrome + DevTools 协议，零 npm 依赖；PDF 版按内容高度自适应纸张，一页一图不裁切。
