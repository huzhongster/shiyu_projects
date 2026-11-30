# 长城前端移植契约（cc-parity contract）

> 目的：把华翔的「左侧栏 + 详情页」按长城 `frontend/` 的标签与交互逻辑对齐（**照抄**），
> 同时删掉华翔独有的「质量中心」，并把华翔的数据接进长城那套页面。
> 本文是所有后续改动的验收基线；改动落地后由
> `tools/verify_cc_parity.py` 自动校验（10 组断言，全绿才允许发布）。
>
> 最近一次校验：**10/10 通过**。
>
> ```
> /root/anaconda3/envs/shiyu/bin/python tools/verify_cc_parity.py
> ```

---

## 0. 三条已确认的产品决策

| # | 决策 | 落地方式 |
|---|---|---|
| a | 左侧栏**只要**长城那 5 项 | `src/config/menu.ts` → `MENU_ITEMS` 5 项，顺序见 §1 |
| b | 平台总览并入「产线实时数据」首卡 | `views/realtimedata/deviceOverview`，不再单列一级菜单 |
| c | 删掉华翔独有页面 | 质量中心整体删除，旧书签走重定向（见 §2） |

补充约束（2026-11 更新）：**智能问答页保留华翔原生的 SSE 流式渲染与交互，但附件
链路已按长城项目对齐**。
`src/views/ask/**` 及其依赖链（`store/chat.js`、`chat/stream.js`、
`api/{chat,conversations,portal,system,http}.js`、`components/MarkdownView.vue`、
`components/ui/*`、`utils/attachment.js`、`config/askSuggests.js`）仍由华翔维护；
其中附件相关的 `file_id`、`parseStatus/summaryLine`、图片视觉解析、
`attachment_read` 按需精读与长城口径一致；报告产物也已对齐长城：回答后自动生成
Markdown/PDF，通过 `meta.artifacts` / `done.artifacts` 下发并复用 `/download` 下载。旧版「问答附件链路保持原样」的冻结条款
自本版起废止，不要再依据它阻止附件能力迭代。

---

## 1. 左侧栏：5 项，顺序即界面顺序

| # | 名称 | path | 图标 | 页面实现 |
|---|---|---|---|---|
| 1 | 智能问答 | `/ask/index` | `chat` | 华翔原生（附件链路已对齐长城） |
| 2 | Agent 用量 | `/agentCenter/index` | `chart` | 照抄长城 + `api.ts` 适配层 |
| 3 | AI 人效 | `/core/efficiencyAnalysis/index` | `report` | 照抄长城 + `api.ts` 适配层 |
| 4 | 产线实时数据 | `/realtimedata` | `factory` | 照抄长城 5 个子应用 |
| 5 | 数据底座 | `/dataFoundation/index` | `Coin` | 照抄长城 |

- 全部 `menuGroup: 'core'`（长城没有多分组）。
- `SHOW_HISTORY_PANEL = false`：长城左侧栏没有会话历史面板。
- 菜单 label 走 i18n 语义键（`menu.item_*`），文案来自 `public/data/languages.json`。
- 品牌位显示 `HX` 方块标记 + `login.title`（覆盖为「华翔 · 峰梅 MES 数据智能体」）。

---

## 2. 路由表与旧地址兼容

`src/router/index.js`，`createWebHashHistory`，根路由 `/` → `views/Home.vue`，
`redirect: '/ask/index'`。

**保留**的子路由：`ask`、`ask/index`（name `ask`）、`ask/:threadId`（name `ask-thread`）、
`agentCenter/index`、`core/efficiencyAnalysis/index`、`realtimedata`、
`dataFoundation/index`、`404`、`*` → `/ask/index`。

**旧地址重定向**（老书签不 404）：

| 旧 | 新 |
|---|---|
| `#/overview` | `/realtimedata` |
| `#/live/*` | `/realtimedata` |
| `#/quality/*` | `/realtimedata`（**质量中心已删除**） |
| `#/analysis/*` | `/realtimedata` |
| `#/data`、`#/data/*` | `/dataFoundation/index` |
| `#/ops`、`#/ops/usage`、`#/ops/*` | `/agentCenter/index` |
| `#/ops/efficiency` | `/core/efficiencyAnalysis/index` |
| `#/agent/chat`、`#/agent/*`、`#/exports` | `/ask/index` |

`views/quality/` 目录已删除；`afterEach` 负责高亮菜单与写 `document.title`
（`APP_TITLE = '华翔 · 峰梅 MES 数据智能体'`）。

---

## 3. 后端：为对齐长城页面新增的三个接口族

新增 router 全部在 `server.py` 里 `include_router`，路径与长城保持一致，
**华翔原有 `/api/*` 契约一个都没动**（`api_docs/*.md` 无需改写）。

| 文件 | prefix | 端点 | 说明 |
|---|---|---|---|
| `routes/ts_routes.py` | `/api/ts` | 13 个 GET | 时序：设备列表、测点、raw/agg 曲线、水位 |
| `routes/quality_routes.py` | `/api/quality` | 22 个端点 | 过程能力 / 规范限 / SPC 判异 / 覆盖率 |
| `routes/oee_routes.py` | `/api/oee` | 7 个 GET | OEE、可用率/性能率/合格率、停机、产量 |

合计 **42 个端点**，已全部写进 `docs/api-reference.md`（`tools/gen_api_docs.py` 的
`RESPONSE` 表），`pytest tests/test_docs_in_sync.py` 会盯住「新增接口没写文档」。
`quality` 分组复用了 `TAGS` 里原有的「规范限与过程能力」标签，`ts` / `oee` 是本轮新增分组。

配套模块：`core/device_map.py`、`core/ts_source.py`、`core/spc_rules.py`、
`services/quality_cc_service.py`、`services/oee_service.py`、`services/spec_store.py`，
配置 `conf/device_point_map.json`（4 台工位 / 50 个点位 / `LINE-PACK-01`）。

**踩过的坑（务必保留）**：`Pack_RouteProcessLifeCycle.ProcessName` 是非 UTF-8 排序规则的
`varchar`，用中文字面量比较永远匹配 0 行 —— 必须用整数 `ProcessOrder`（21 = 下线贴标）
过滤，见 `services/oee_service.py::_last_process`。

---

## 4. 前端适配层：为什么有，改哪里

长城的组件是**逐字复制**的，它们按长城的字段名取值；华翔的接口字段名不同。
解决办法一律是**在页面自己的 `api.ts` 里做一层适配**，好处是：

- 后端契约、`api_docs/*.md` 不动；
- 照抄过来的 `.vue` 组件一行都不用改，将来还能继续跟长城同步；
- 字段错位只会炸在 `api.ts`，一眼能定位。

### 4.1 `src/views/agentCenter/api.ts`

| 长城字段 | 华翔真实字段 |
|---|---|
| `request_count` | `requests` |
| `success_count` / `error_count` | `ok_count` / `failed_count` |
| `llm_call_count` | `llm_calls` |
| `stat_date` | `period` |
| `cost: { total_cost }` | `cost: number` |
| `prompt_per_million` | `input` |

另外两处**必须知道**的差异：

- `/api/usage/summary` 没有 `top_users`（华翔没有用户体系），适配层用总量**合成一行「匿名用户」**，
  否则排行榜卡片是空的；
- `/api/usage/pricing` 返回**数组** `models:[{model,input,output,cache_hit,is_default}]`，
  长城要的是**对象 map**，适配层转换并把 `is_default` 那条提到 `default`。
  华翔目前未配置价格，因此界面显示 `0.0000` 是**如实反映**，不是 bug。

### 4.2 `src/views/core/efficiencyAnalysis/api.ts`

| 长城字段 | 华翔真实字段 |
|---|---|
| `summary.total_events` | `overview.data.event_count` |
| `total_ai_elapsed_ms` | `total_elapsed_ms` |
| `dimension_value` | `label` \|\| `key` |
| `ai_elapsed_ms` | `total_elapsed_ms` |

`/api/ai-efficiency/overview` 返回的是**扁平**结构，没有 `summary` / `by_intent` / `by_skill`
三层。适配层并发拉 `/overview` + `/by-intent` + `/by-skill` 再拼成长城的形状
（后两个失败则降级为 `null`，页面只是少两块图）。`KpiOverview.vue` 另加了 `EMPTY_SUMMARY`
兜底，任何字段缺失都不会白屏。

> 这两处都是**真实发生过的运行时崩溃**（`Cannot read properties of undefined (reading
> 'total_events')` / `(reading 'request_count')`），根因就是字段名错位。新增页面请沿用同样的
> 「`api.ts` 适配」模式，不要在 `.vue` 里塞 `?.` 硬扛。

---

## 5. 品牌

长城的品牌名不允许出现在华翔界面上，三道闸门：

1. **`CC_OVERRIDES`**（`src/i18n/index.js`）：覆盖 `login.title`、`ask.default_title`、
   `ask.intro.title`、`menu.item_data_foundation` 四条中英文词条。
   `public/data/languages.json`（746 条）里带「长城/压铸」的 3 条词条正是这三条，已被全量接管。
2. **`APP_TITLE`**（`src/config/env.ts`，可被 `VITE_TITLE` 覆盖）。
3. **`index.html`** 的 `<title>峰梅 MES 数据智能体 · 华翔</title>`。

`tools/verify_cc_parity.py` 会**剥掉注释后**再扫描 `frontend/src` + `index.html`，
命中「长城 / 压铸 / 布勒 / GWM」即失败。目前源码里约 48 处「长城」、3 处「压铸」
**全部在注释里**（用来说明某段逻辑抄自长城哪一页），属合法保留；注释外的品牌字样为零。

---

## 6. 技术栈边界

华翔前端是 Vue 3.5 + Element Plus 2.14 + ECharts 5.5 + vue-i18n 11，
**没有** axios / pinia / mitt / typescript。长城页面里用到这三样的地方已经替换：

| 长城用 | 华翔用 |
|---|---|
| axios | `src/utils/request.ts`（fetch 封装，兼容 `service.get/post`，只剩一层解包） |
| mitt | `src/utils/bus.ts`（`createBus()`，`on/off/emit/all`） |
| pinia | `src/store/index.ts`（`reactive` 单例） |

`verify_cc_parity.py` 第 9 项会拦住这三者的 import 与 `package.json` 声明。

---

## 7. 验收清单

```bash
cd /root/projects/huaxiang_project

# 1) 一致性体检（本文所有硬约束）
/root/anaconda3/envs/shiyu/bin/python tools/verify_cc_parity.py

# 2) 数据体检（mock 数据集完整性）
/root/anaconda3/envs/shiyu/bin/python tools/verify_line_dataset.py

# 3) 后端全量测试
/root/anaconda3/envs/shiyu/bin/python -m pytest -q

# 4) 前端构建 + i18n 语义键检查 + 前端自测
cd frontend && npx vite build && npm run test:i18n && npm run test
```

> `npm run test` 跑 `scripts/*.test.mjs`（Markdown 渲染、附件校验、i18n 取值等纯函数）。
> 属于已删页面的孤儿测试（`dashboard-charts` / `spc-chart` / `supplier-profile`）
> 已挪到 `frontend/_archive/frontend-2025-live/tests/`，不再参与 `npm test`。

浏览器验收要点（**必须带缓存穿透参数**，只改 hash 不会重新加载 SPA）：

```
http://127.0.0.1:5175/?t=<时间戳>#/core/efficiencyAnalysis/index
```

逐页确认：渲染有数据、控制台零报错。已验收通过的页面：
AI 人效、Agent 用量（4 个页签）、产线实时数据（5 个子应用）、数据底座、智能问答。
