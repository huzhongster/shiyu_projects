# 华翔 · 峰梅 MES 数据智能体 前端

后端为 `huaxiang_project` 里的 FastAPI 数据智能体服务（默认 `127.0.0.1:8021`，
由 `.env` 的 `MES_PORT` 决定）。
本前端是从 Jac POC 前端（`jac_mock_project/fronted/jac_poc_web`，注意源目录名拼写为 `fronted`）
拷贝出厂壳层后**重写导航与 API 层**得到的，脚手架、主题、Markdown 渲染、SSE 问答流式
渲染等基础设施沿用原工程。

## 快速开始

```bash
npm install
npm run dev        # 开发：http://127.0.0.1:5174（后端需先起在 8021）
npm run build      # 生产构建 → dist/
```

`vite.config.js` 里 `BACKEND` 一项就是后端地址（默认读环境变量 `HX_BACKEND`，
未设置时为 `http://127.0.0.1:8021`）；代理路径为
`/health`、`/chat/*`、`/api/*`、`/download`。

> 与同机运行的 Jac 前端共用 `node_modules` 时，本工程用 `cacheDir: node_modules/.vite-hx`，
> 避免两个 Vite 实例互相覆盖预构建缓存导致「504 Outdated Optimize Dep」白屏。

## 页面与后端接口对应

| 页面 | 路由 | 后端接口 |
| --- | --- | --- |
| 平台总览 | `#/overview` | `GET /health?deep=1`、`GET /api/v1/meta`、`GET /api/v1/dashboard/overview`、`GET /api/v1/live/snapshot` |
| 产线实时 · 实时看板 / 工位状态 / 设备状态 / 事件流 | `#/live/{board,stations,equipment,events}` | `GET /api/v1/live/snapshot`（`parts` 分段取）、`GET /api/v1/live/stations/{code}` |
| 数据底座 · 工位设备 | `#/data/devices` | `GET /api/v1/live/snapshot`（只要 `stations`/`events` 段） |
| 质量中心 · 总览 / 规格限 / 过程能力 / 控制图 | `#/quality/{overview,specs,capability,spc}` | `GET /api/v1/quality/*`、`GET /api/v1/catalog/tables`（选表） |
| 智能问答 | `#/ask` | `POST /chat/stream`（SSE）、`GET /chat/sessions*` |
| 附件与导出 | `#/exports` | `GET|POST /api/v1/portal/*`、`GET|POST|DELETE /api/v1/exports*` |
| 技能目录 | `#/agent/skills` | `GET /api/v1/skills`、`POST /api/v1/skills/{name}/run` |
| 子代理 | `#/agent/subagents` | `GET /api/v1/subagents` |
| 工具目录 | `#/agent/tools` | `GET /api/v1/tools`、`POST /api/v1/tools/{name}` |
| 运营分析 · Agent 用量 | `#/ops/usage` | `GET /api/usage/*` |
| 运营分析 · AI 人效 | `#/ops/efficiency` | `GET /api/ai-efficiency/*` |

> 数据字典 / 关系推断 / SQL 工作台三个页面已下线，`#/data/dict`、`#/data/relations`、
> `#/sql` 会落到兜底路由回到总览；对应的 `/api/v1/dict/*`、`/api/v1/sql/*` 也已删除。

## 与 Jac 版的差异（已移除的能力）

Jac 前端的业务页面（SPC / 根因 / 供应商 / 维修 / 整改 / 巡检 / 报警中心 / 知识库 /
DataHub）与其专属接口在本工程不存在，路由也不引用。

华翔后端没有以下能力，因此对应 UI 入口已移除，API 层保留会抛中文错误的占位函数：

- 会话重命名 / 删除（只保留「列出 / 读取 / 导出」）
- 附件上传与解析（`uploadAttachments`、`deleteAttachment`）
- 服务端问答建议（`getQaSuggests` 改为前端内置静态建议）

## 目录说明

```
src/api/http.js      传输层（超时、{code,message,data} 拆包、SSE 分帧）—— 沿用原工程
src/api/index.js     华翔接口清单 + SSE 事件到旧版事件的适配（toLegacyEvent）
src/config/menu.js   左侧菜单
src/router/index.js  hash 路由
src/views/           Overview / DataFoundation / Analysis / SqlWorkbench / AgentCenter / Qa
src/components/      MarkdownView、LangSwitch
```
