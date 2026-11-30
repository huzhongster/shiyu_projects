# 前端对接技术文档

> 面向：负责华翔 · 峰梅 MES 数据智能体前端的同学。
> 目标：看完就能接完所有接口，不用再翻后端代码。
>
> 配套文档（三篇分工明确，别混着看）：
>
> | 文档 | 是什么 | 什么时候看 |
> |---|---|---|
> | **本篇** `frontend-guide.md` | 手写的**联调手册**：坑、协议、示例、状态机 | 动手写代码时 |
> | [`api-reference.md`](api-reference.md) | 从 OpenAPI **自动生成**的逐接口清单（106 个端点，参数/请求体/返回形状/错误码） | 查某个接口的字段名时 |
> | [`api.md`](api.md) | 语义说明：**为什么这样设计**、口径、SOP 流程 | 想搞懂业务含义时 |
> | [`openapi.json`](openapi.json) | 机器可读的 OpenAPI 3.1 | 导入 Apifox / Postman / 生成 TS 类型 |

---

## 1. 快速开始

### 1.1 地址与环境

后端是单进程 FastAPI，默认 `127.0.0.1:8021`；前端 Vite 开发服务器 `5175`。

```js
// frontend/env/.env —— 留空表示「同源相对路径」
VITE_API_BASE=
```

- **留空（推荐）**：开发态走 `vite.config.js` 的代理，生产态走网关/Nginx 转发。
  代码里所有路径都写 `/api/v1/xxx`，不带域名，**不要**硬编码 `http://ip:8021`。
- **要指定域名**：`VITE_API_BASE=https://mes.example.com`，`http.js` 会自动去掉末尾 `/`。

Vite 代理已经把四个前缀转给后端（见 `frontend/vite.config.js`）：

```js
proxy: {
  '/health': proxyTo(BACKEND),  '/chat': proxyTo(BACKEND),
  '/api': proxyTo(BACKEND),     '/download': proxyTo(BACKEND),
}
```

> `server.host = '0.0.0.0'` + `allowedHosts: true` —— 远程开发机/端口转发场景必须这样，
> 否则页面白屏或 403。别改回 `127.0.0.1`。

后端 CORS（非代理直连时才用得上）已放行并 **expose 了三个响应头**：
`Content-Disposition`、`Content-Length`、`X-Trace-Id`。
其中 `Content-Disposition` 是**下载功能的前提** —— 浏览器只有被 expose 才读得到，
读不到就只能用兜底文件名（中文名会丢）。

### 1.2 用现成的 `http.js`，别自己写 fetch

`frontend/src/api/http.js` 已经处理了超时、信封拆包、错误格式化、下载文件名、
SSE 分帧。业务代码只写 `frontend/src/api/index.js` 那样的薄封装即可。

```js
import { httpGet, httpPost, pageMeta, ApiError } from '@/api/http.js';

const rows = await httpGet('/api/v1/catalog/tables', { prefix: 'Pack_', limit: 50 });
const meta = pageMeta(rows);        // { total, page, size, offset }
```

### 1.3 超时

| 场景 | 常量 | 值 |
|---|---|---|
| 普通 GET / 小 POST | `DEFAULT_TIMEOUT` | 15 s |
| 要跑 SQL / 跑技能 / 生成 SQL / 对话 | `LONG_TIMEOUT`（`api/index.js`） | 180 s |
| 附件上传（`httpUpload`） | 默认 | 600 s |
| SSE 流（`httpStream`） | 默认 | 180 s（**总时长**，不是空闲时长） |

**默认 15 s 不够的接口**（要显式传 `{ timeout: LONG_TIMEOUT }`）：
`POST /api/v1/data/query`、`/data/bundle`、`/data/profile`、`/data/export`、`/exports`、
`/tools/{name}`、`/skills/{name}/run`、`/quality/capability`、
`/quality/fpy`、`/trace/*`、`/scaffold/*`、`/ddl/*`、`/queries/*`。

> 慢的原因往往是数据库查询或 LLM 生成，**不要**用 15 s 超时后自动重试 ——
> 会打出一堆重复的重查询，用户还看到「超时」但数据其实已经出来了。

---

## 2. 统一信封与拆包

### 2.1 形状

成功：

```json
{ "code": 0, "message": "ok", "data": { }, "meta": { } }
```

失败：

```json
{ "code": 40301, "message": "SQL 未通过只读守卫", "data": null,
  "error": { "code": 40301, "symbol": "SQL_FORBIDDEN",
             "message": "不允许的语句：UPDATE", "hint": "只支持单条 SELECT/WITH",
             "detail": null } }
```

**铁律**：

1. `code === 0` ⇒ `data` 一定存在；
2. 失败 ⇒ `data` 恒为 `null`，人话在 `error.message`，排障提示在 `error.hint`；
3. HTTP 状态码与 `code` **并存**（40301 → 403）。前端判 `code` 就够，运维看状态码。
4. `error` 段只有 400/403/404/409/422/500 这类错误才有；更老的裸接口可能只有 `message`。
   `http.js` 的 `pickError()` 两种都兼容。

### 2.2 `http.js` 已经替你做的事

```js
// request() 的拆包逻辑（节选）
if (payload.code !== 0 && payload.code !== 200) throw new ApiError(...)
return payload.data;                       // ← 你拿到的直接就是 data
```

- `code === 0` **或** `code === 200` 都算成功（历史兼容，不用管）；
- `meta` 被挂到返回值上，属性名 `__meta`，**不可枚举** ——
  所以 `v-for` 不会多遍历出一项，`JSON.stringify` 也不会把它发出去；
- 用 `pageMeta(data)` 取，**不要**写 `data.__meta`（对象可能被冻结）；
- `httpUpload()` **不挂** `__meta`（上传接口的 `meta` 用不上）；
- `httpStream()` **没有信封**，帧就是业务数据（见 §5）。

### 2.3 裸对象接口（没有信封，无 `code`）

这几个是历史接口，`http.js` 会原样返回整个对象，**不要**当信封拆：

| 接口 | 形状 |
|---|---|
| `GET /health` | `{ok, service, time, uptime_s, agent, llm, db, skills, cache}` |
| `GET /chat/health` | `{ready, model, error, sessions}` |
| `GET /chat/sessions` | `{total, items:[{thread_id, records, bytes, updated_at}]}` |
| `GET /chat/sessions/{thread_id}` | `{thread_id, records:[原始 JSONL 行]}` |
| `GET /` | `{service, version, api, docs, health, chat}` |

另外**文件流**响应也不是 JSON：`GET /download?path=`、
`GET /api/v1/exports/{batch}/files/{name}`、`GET /api/v1/portal/files/{tid}/{name}`
—— 用 `httpDownload()`，见 §7。

> 根路径 `/meta`、`/skills`、`/subagents` 是**历史别名**，形状和 `/api/v1/*` 不一样
> （外面多包了 `{total, items}`）。新代码统一用 `/api/v1/meta`、`/api/v1/skills`、
> `/api/v1/subagents`。

---

## 3. 错误码 → UI 行为

全局错误码定义在 `core/api_errors.py`，完整表在 `api-reference.md` 的「错误码」节。
前端要区分对待的只有这些：

| code | symbol | 典型场景 | 前端应该怎么表现 |
|---|---|---|---|
| `40001` | `BAD_PARAM` | 参数缺失/类型不符、未知工具、SQL 执行失败 | **行内提示**：贴在出错的表单下方，展示 `error.message`；`error.detail` 里可能有 `{message, warnings}` |
| `40002` | `BAD_TIME_RANGE` | 时间不是 `YYYY-MM-DD[ HH:MM:SS]` | 时间选择器红框 + 提示格式 |
| `40003` / `40004` | `UNKNOWN_TABLE` / `UNKNOWN_COLUMN` | 表名/列名不在真实表清单里 | 提示改用 `GET /api/v1/catalog/tables` 列出的表（不再有跳转字典页的按钮） |
| `40101` | `UNAUTHORIZED` | 当前版本未启用鉴权（预留） | 不要实现登录跳转，先忽略 |
| `40301` | `SQL_FORBIDDEN` | 不是单条只读 SELECT、含写操作/危险关键字 | 行内黄条，展示 `error.hint` |
| `40302` | `PATH_FORBIDDEN` | 下载路径越界 | 内部错误，给通用提示即可 |
| `40401` | `NOT_FOUND` | 会话/批次/附件/规格不存在 | **空态**，不要弹错误弹窗 |
| `40901` | `CONFLICT` | 同名重复创建 | 提示改名 |
| `42201` | `UNPROCESSABLE` | SOP-only 技能被要求直接执行 | 提示「该技能只能由 Agent 调用」 |
| `42901` | `RATE_LIMITED` | 限流（预留） | 退避重试，提示稍后再试 |
| `50001` | `INTERNAL` | 未捕获异常 | 通用错误 + 「展开详情」显示 `error.message`/`hint`；**别显示堆栈** |
| `50101` | `NOT_IMPLEMENTED` | 环境缺 `python-multipart`（上传）、缺依赖 | 提示运维/环境问题，禁用对应入口 |
| `50301` | `STORE_UNAVAILABLE` | 本地账本 `data/store/service.sqlite3` 不可写 | 全局降级横幅 |
| `50302` | `AGENT_UNAVAILABLE` | 没配 LLM key | **只影响对话**：禁用问答输入框；其余接口照常工作 |

`ApiError` 上的字段：`status`、`url`、`payload`（原始响应）、`code`、`hint`、`detail`。

```js
try {
  await qualityCapability({ table, column });
} catch (e) {
  if (!(e instanceof ApiError)) throw e;
  if (e.code === 40301) sqlBanner.value = e.hint;      // 提示，不弹窗
  else if (e.code === 40401) state.value = 'empty';
  else toast(e.message);
}
```

> ⚠️ **403 不等于「没权限」**。本系统没有鉴权，`403` 只用于「SQL 被只读守卫拒绝」和
> 「下载路径越界」。看到 403 千万别跳登录页。

---

## 4. 两种返回形态（**必读**）

这是本项目最容易踩的坑：**同一个 `data` 字段，有的接口给 JSON，有的给 Markdown 字符串。**

| 形态 | 分组（tag） | 代表接口 | `data` 是什么 |
|---|---|---|---|
| **结构化 JSON** | `catalog` `data` `exports` `quality` `conversations` `portal` `usage` `efficiency` `system` | `/api/v1/catalog/tables`、`/data/*`、`/quality/*` | 对象/数组，直接绑表格和图表 |
| **Markdown 文本** | `analysis` `tools`(部分) `skills` | `/api/v1/tools/{name}`（`build_*`/`review_*`/`run_*`）、`/queries/*`、`/trace/*`、`/ddl/*` | **一个字符串** |

Markdown 接口统一这样用：

```js
const md = await httpPost('/api/v1/tools/review_mes_sql', { sql });
// md 是 "## 审查结果\n\n| 严重级别 | ..." 这样的字符串
markdownView.value = md;   // 交给 MarkdownView 渲染
```

**不要**：

- ❌ `JSON.parse(md)`（会抛异常，或者更糟：字符串刚好是 `"通过"`）；
- ❌ `md.rows` / `md.total`（`undefined`，然后页面空白但**不报错**）；
- ❌ 把 Markdown 字符串当表格数据去 `v-for`（会按字符渲染）。

判断清单（生成器里叫 `_is_markdown_endpoint`）：`/tools/{name}`（除了少数结构化工具）、
`/queries/*`、`/trace/*`、`/scaffold/*`、`/ddl/*`、`/quality/fpy`。

### 4.1 工具层 Markdown 的两个特例

1. **`build_mes_select` 失败也返回 200**
   `data` 会是 `"生成 SQL 失败：列不存在：Code；…"` 这样的字符串。
   → 用「是否以 `生成 SQL 失败` 开头」判断，而不是靠 HTTP 状态码。
2. **`run_readonly_sql` 返回的是 Markdown 表格**，不是结构化结果集。
   → 要绑表格/导出请改用 `POST /api/v1/data/query`（同一份 SQL，返回标准结果集）。

`validate_mes_sql` 通过时 `data === "通过"`。

### 4.2 运营分析两组接口**不用** `{code,message,data}`

`/api/usage/*`（7 个）和 `/api/ai-efficiency/*`（10 个）照长城原样回
`{ success: true, data: … }`，**没有 `code`**。`http.js` 只在
`'code' in payload && 'data' in payload` 时才拆包，所以这两组会原样透传到页面，
页面读 `res.data` / `res.total` / `res.entrypoints`（
详见 [`usage_api.md`](usage_api.md) 与 [`ai_efficiency_api.md`](ai_efficiency_api.md)）。

错误仍然是华翔统一格式（`{code, message, error:{…}}`，HTTP 4xx/5xx），
所以 `pickError()` 两套都能读 —— **判断成功只判 `success`，失败只靠 catch**。

---

## 5. 结果集协议（`/data/*`）

凡是给你绑表格的接口，`data` 都是这个形状：

```json
{
  "columns": ["Torque", "Result", "DeviceId"],
  "column_types": [
    {"name": "Torque",   "type": "number", "nullable": true,  "all_null": false},
    {"name": "Result",   "type": "bool",   "nullable": false, "all_null": false},
    {"name": "DeviceId", "type": "str",    "nullable": true,  "all_null": true}
  ],
  "rows": [{"Torque": 9.98, "Result": true, "DeviceId": null}],
  "row_count": 1,
  "truncated": false,
  "latency_ms": 12,
  "driver": "pymssql",
  "title": "扭矩明细",
  "warnings": [],
  "sql": "SELECT …"
}
```

要点：

1. **`rows` 是对象数组**（`{列名: 值}`），不是二维数组。用 `columns` 决定列顺序，
   不要依赖 `Object.keys(rows[0])`（缺列的行不会带那个 key）。
2. **`type` 只有 6 种**：`number` / `bool` / `str` / `array` / `object` / `null`。
   - `null` = 整列都没有任何非空值（`all_null: true`）。这种列**没有类型信息**，
     要么整列隐藏，要么按字符串渲染；
   - 「整列是 `0`」和「整列没值」是两件事，**必须**能区分 —— 指标卡不要都显示 `0`。
3. **`null` ≠ `0`**。所有数值展示走一个统一的 `formatNum()`，
   `null/undefined` 显示 `—`，`0` 显示 `0`。
4. **`truncated: true`** ⇒ 结果被 `max_rows`（默认 1000，上限 20000）截断。
   必须显示「已截断，仅显示前 N 行」，否则用户会以为是全量做结论。
5. `meta.row_count` 与 `data.row_count` 一般相同；以 `data.row_count` 为准。
6. `sql` 字段是**实际执行的 SQL**，建议放进「查看 SQL」折叠区 —— 排查口径争议全靠它。

### 5.1 一次取多份

`POST /api/v1/data/bundle`，body 传 `{sqls: [...]}` 或 `{tool: "build_xxx", args: {}}`
（**不是** `text`）：

```json
{ "statements": [
    {"index": 0, "ok": true, "columns": [], "rows": [], "row_count": 3},
    {"index": 1, "ok": false, "sql": "…", "error": "列不存在：XX"}
  ],
  "statement_count": 2, "ok_count": 1, "failed_count": 1,
  "total_rows": 3, "elapsed_ms": 40 }
```

**单条失败不影响其他条** —— 前端要按 `ok` 分别渲染，别整块报错。

---

## 6. 对话流（SSE）

### 6.1 为什么不能用 `EventSource`

`EventSource` 只能 GET，而接口是 `POST /chat/stream`（要传 message/thread_id/attachments）。
必须用 `fetch` + `response.body.getReader()`。`http.js` 的 `httpStream()` 已经写好，
直接复用：

```js
import { httpStream } from '@/api/http.js';
import { LONG_TIMEOUT } from '@/api/index.js';

const ctrl = new AbortController();

await httpStream('/chat/stream', {
  message: 'Pack 线的 OEE 怎么算？',
  thread_id: 'default',      // 同一 thread_id = 续聊，服务端有落盘历史
  history: [],               // 一般不用传
  attachments: [],           // 见 §7；空 = 自动带本会话最近一个附件
}, {
  timeout: LONG_TIMEOUT,     // 总时长，不是空闲超时
  signal: ctrl.signal,       // 用户点「停止」时 ctrl.abort()
  onEvent: (ev) => { /* 见下表 */ },
});
```

### 6.2 帧格式

```
data: {"type":"start","thread_id":"default","model":"deepseek-v4-flash","at_ms":0}

data: {"type":"token","at_ms":3120,"text":"OEE 由"}

```

- 每帧 `data: {json}\n\n`，**没有 `event:` 行** —— 类型在 JSON 的 `type` 字段里，
  所以只需要一个处理函数，不用注册命名事件。
- `\r\n` 也兼容（某些代理会改写换行），`httpStream()` 两种都切。
- **每个事件都带 `at_ms`**（相对流开始的毫秒数）。做时间轴请用 `at_ms`，
  不要用「到达时间做差」—— 事件可能批量到达，差值全是 0。

### 6.3 13 类事件

| `type` | 载荷字段 | 说明 |
|---|---|---|
| `start` | `thread_id`, `model`, `at_ms:0` | 流水开始，先渲染「正在思考」 |
| `step` | `step_id`, `kind`(`llm`/`tool`), `state`(`running`/`done`), `label`, `duration_ms?`, `at_ms` | 执行过程时间轴。**同一 `step_id` 先 `running` 后 `done`** |
| `tool_start` | `step_id`, `name`, `args`(≤160 字), `node`, `at_ms` | 开始调工具 |
| `tool_end` | `step_id`, `name`, `ok`, `preview`(≤400 字), `duration_ms`, `at_ms` | 工具结束；`ok=false` 时 `preview` 里是错误文本 |
| `subagent_start` | `name`（`mes-` 前缀）, `at_ms` | 委派子 Agent |
| `subagent_end` | `name`, `ok`, `duration_ms`, `at_ms` | 子 Agent 返回 |
| `token` | `text`, `at_ms` | **只承载最终答案**的增量文本 |
| `usage` | `input_tokens`, `output_tokens`, (及其他记账字段), `at_ms` | 用量，放在 `message` 之前 |
| `message` | `text`（全文）, `at_ms` | 完整答案，**用它收口** |
| `error` | `code`, `message`, `hint`, `at_ms` | 流中途出错，之后流结束 |
| `done` | `chars`, `at_ms` | 正常结束，`chars === message.text.length` |
| `heartbeat` | `at_ms` | 15 s 无事件时推一次，**只表示连接活着** |
| `meta` | — | 预留，忽略 |

### 6.4 token 与「调度旁白」（最大的坑）

模型在**带工具调用的回合**里写的文字是调度旁白（「我先查一下字典…」），
**不会**以 `token` 下发；只有最后一轮（无工具调用）的文本才推 `token`，
而且通常是该轮结束时**一次性**到达。

推论：

- ❌ 不要用「`token` 攒够 N 个字」判断答案完成；
- ❌ 不要用「容器文本里没有『正在』」判断完成（旁白变了就失效）；
- ✅ **以 `done` 事件为准**收口；`message.text` 是权威全文，
  `done.chars` 应该等于它的 `length`（可用来对账）；
- ✅ 打字机效果可以拿 `token` 做，但 `message` 到达时要**整体替换**，
  避免 token 丢帧导致内容不一致。

另外 `token` 里可能出现 `reset: true`（前端旧契约会清空气泡），
**当前后端不发这个字段**，不要依赖。

### 6.5 骨架实现

```js
let answer = '';
let steps = [];                 // [{ step_id, kind, label, state, duration_ms }]

await httpStream('/chat/stream', body, {
  signal: ctrl.signal,
  onEvent: (ev) => {
    switch (ev.type) {
      case 'start':   busy.value = true; threadId.value = ev.thread_id; break;
      case 'step': {
        const i = steps.findIndex((s) => s.step_id === ev.step_id);
        if (i >= 0) steps[i] = { ...steps[i], ...ev };
        else steps.push({ ...ev });
        break;
      }
      case 'tool_start': /* 时间轴加一行「调用 xxx」 */ break;
      case 'tool_end':   /* 同一 step_id 收口，ok=false 标红 */ break;
      case 'token':      answer += ev.text; typing.value = answer; break;
      case 'message':    answer = ev.text; typing.value = answer; break;   // 权威
      case 'error':      toast(`${ev.message}${ev.hint ? '；' + ev.hint : ''}`); break;
      case 'done':       busy.value = false; break;
      case 'heartbeat':  /* 只刷新 lastSeenAt，别动 UI */ break;
    }
  },
});
```

### 6.6 出错的两种形态

1. **流已建立，中途出错** → 收到 `type: "error"` 帧，然后流正常关闭（HTTP 仍是 200）。
2. **流还没建立就失败**（没配 LLM、参数非法）→ 返回 **非 2xx + JSON 信封**，
   `httpStream()` 已经把它转成 `ApiError` 抛出。`50302` = 未配置 LLM。

```js
try {
  await httpStream('/chat/stream', body, { onEvent });
} catch (e) {
  if (e.code === 50302) chatDisabled.value = true;   // 问答整体不可用
  else toast(e.message);
}
```

### 6.7 停止生成

`ctrl.abort()`。后端 `StreamingResponse` 在客户端断开时会取消任务。
`httpStream` 的 abort 会抛 `ApiError('请求已取消')`，**不要**当成失败弹红条。

### 6.8 已知时序特性

- `llm` 类型的 `step` 是「第 N 次推理」，编号 `llm-1`、`llm-2`…；
  工具类的编号是 `{工具名}-{N}`。**两次并行调用同名工具会有两个不同 step_id**。
- 子 Agent 内部的工具**也会**推 `tool_start`/`tool_end`（`node` 字段能看出层级），
  要不要折叠由你决定。
- `usage` 一定在 `message` **之前**、`done` 之前到达，可以放心在那里记账。
- `run_mes_skill` 每轮最多 6 次，超限后端会返回终止语 —— 时间轴会出现连续 6 个技能步骤，
  这是正常的。

---

## 7. 附件上传与注入对话

附件链路已按长城项目的成熟实现对齐：**上传即落盘 + 解析摘要落库**，对话时只注入
摘要，长表/长文档靠 `attachment_read` 工具按行精读。图片走视觉模型，扫描件 PDF 的
文字层缺失页会自动渲染成图片再识别。

### 7.1 先拉限额（推荐）

```js
const lim = await httpGet('/api/v1/portal/limits');
// { max_file_bytes: 104857600, max_image_bytes: 10485760,
//   max_files_per_request: 20, max_images_per_request: 10, max_documents_per_request: 10,
//   allowed_extensions: ['.csv', '.tsv', '.txt', '.md', …, '.xlsx', '.xls', '.pdf',
//                        '.docx', '.pptx', '.ppt', '.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif'],
//   rejected_with_hint: { '.doc': '需要 antiword，请另存为 .docx…' },
//   inline_chars: 6000, inline_total_chars: 12000,
//   inline_table_rows: 20, inline_sheets: 3,
//   pdf_vision_enabled: true, pdf_vision_pages: 3,
//   retention_days: 14, ttl_days: 7, multipart_available: true, … }
```

- `multipart_available === false` ⇒ 后端缺 `python-multipart`，**直接禁用上传按钮**；
- **`accept` 不要写死**：用 `limitsFromApi(lim)` 收口成
  `{allowedExts, maxMb, maxImageMb, maxFiles, maxImageFiles, maxDocFiles, hints}`，再 `acceptAttr(limits)` 生成
  `<input accept>`。前端写一份、后端认另一份，用户选完文件必然被 400 拒掉；
- 拖进来不支持的格式时，优先用 `rejected_with_hint[ext]` 给建议。

### 7.2 上传

```js
const fd = new FormData();
files.forEach((f) => fd.append('files', f));       // 字段名固定 files，可重复
const res = await httpUpload(`/api/v1/portal/upload?thread_id=${encodeURIComponent(tid)}`,
                             fd, { onProgress: (r) => (pct.value = r * 100) });

// res = { thread_id, saved: [附件记录], skipped: [{name, code, message, hint}] }
```

**不要**手写 `Content-Type: multipart/form-data` —— 浏览器要自己补 `boundary`。

**部分成功是正常返回值，不是错误**：

- `saved.length > 0` 且 `skipped.length > 0` → 绿色「成功 N 个」，同时列出被跳过的；
- `saved.length === 0`（格式/大小全被拒）→ 后端返回 **400 / 40001**，走 `catch`；
- **解析失败不算上传失败**：文件照常进 `saved`，`parseStatus === 'failed'`，
  `error` 是原因（损坏、加密、扫描件没文字层…）。前端要显示「未解析」，但仍允许发送
  —— 模型会看到失败原因，不会假装看过内容。

附件记录（`saved[i]` / `GET /portal/files` 的元素）：

```json
{ "file_id": "310dbbeb4009", "attachmentId": "310dbbeb4009",
  "name": "扭矩.xlsx", "stored_name": "20261124-153012-扭矩.xlsx",
  "ext": ".xlsx", "kind": "document", "format": "xlsx",
  "mime": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  "size": 20481, "bytes": 20481, "sha256": "…", "status": "sent",
  "parseStatus": "ready", "pages": 0, "sheets": 3, "rows": 48, "chars": 12000,
  "summaryLine": "Excel 工作簿 · 3 张表 · 48 行",
  "summary": "- 表「扭矩」：4 列 × 30 行\n\n| 工位 | … |\n…",
  "error": null, "previewUrl": "/api/v1/portal/files/<tid>/<stored_name>?inline=1",
  "preview": "前 2000 字…", "createdAt": "2026-11-24T15:30:12", "duplicated": false }
```

- **`kind` 只有两个值**：`document` / `image`；解析类型在 `format`
  （`text / markdown / csv / tsv / json / html / docx / xlsx / xls / pdf / pptx / ppt / image`）。
  旧会话里的 `kind: "table"/"pdf"` 由 `utils/attachment.js` 的
  `normalizeAttachment()` 自动转成 `format`，不要自己再判一次；
- `parseStatus`：`ready` / `failed`；`summaryLine` 给 chip 的 tooltip 用；
- `previewUrl` 是**同源相对路径**；如果 `VITE_API_BASE` 指向别的 host，渲染 `<img>`
  前要补前缀（见 `AskMessageUser.vue` 的 `fileUrl()`）；
- `duplicated: true` 表示同会话同内容已存在，后端复用了旧记录（磁盘不重复保存）。

**发送时传 `file_id`**（长城同款）；旧前端传 `stored_name` 也继续支持：

```js
attachments: saved.map((x) => x.file_id)   // 推荐
// attachments: saved.map((x) => x.stored_name)  // 兼容旧记录
```

### 7.3 把附件带进对话

```js
await httpStream('/chat/stream', {
  message: '',                              // 允许为空：只发附件时后端补默认问句
  thread_id: tid,
  attachments: ['310dbbeb4009'],
}, { onEvent });
```

- `message` 与 `attachments` **至少一个非空**，否则 400 / 40001；
- 传了不存在的引用 ⇒ 不整轮失败，Prompt 里会写「以下附件未找到或不属于本会话」；
- 传了附件 ⇒ 只注入这批附件的**摘要**（表头 + 前 `inline_table_rows` 行 + 正文开头，
  每份受 `inline_chars` 限制、整轮受 `inline_total_chars` 限制）；
- 没传附件 ⇒ 注入本会话最近 2 小时附件的摘要（`recent_context*` 可配），
  不再把历史附件全文重塞一遍；
- 流开始后，后端会在首个 `start` 帧之后补一组
  `{"type":"meta","kind":"attachment_parse","attachment":{file_id,name,format,parse_status,message}}`
  帧，前端可用来做「已解析附件 N」的轻提示；未知 `meta` 直接忽略也不会崩；
- 需要长表靠后行时，主 Agent 会调用 `attachment_read(attachment_id, selector, offset, limit)`；
  `attachment_id` 就是 `file_id`，`selector` 是 Excel 工作表名。工具只认本轮活跃附件
  （30 分钟 TTL），编造别的会话 ID 读不到。

### 7.4 下载、预览与删除

| 操作 | 接口 | 说明 |
|---|---|---|
| 下载 | `GET /api/v1/portal/files/{thread_id}/{stored_name}` | 文件流，`Content-Disposition: attachment` |
| 预览 | 同上 + `?inline=1` | `Content-Disposition: inline`，图片可直接放 `<img src>` |
| 删除 | `DELETE /api/v1/portal/files/{thread_id}/{stored_name}` | 返回 `{thread_id, stored_name, freed_bytes, meta_removed}` |
| 清理过期 | `POST /api/v1/portal/prune?days=14&dry_run=true` | **默认 dry_run**，返回候选清单；管理页才传 `dry_run=false` |

图片/扫描件解析依赖 `config/llm_config.json` 的 `multimodal` 段（缺省继承主 LLM）。
没配视觉模型时图片仍可上传，只是 `parseStatus=failed`、摘要写「请勿根据图片内容下结论」。

---

### 7.5 报告下载卡片

回答结束后，如果命中报告/导出意图，后端会生成 PDF + Markdown，并在 SSE 里下发：

```json
{"type":"meta","kind":"artifacts","artifacts":[{"id":"rep_x","name":"报告.pdf","title":"报告","ext":"pdf","kind":"report","size":1024,"path":"log/output/<tid>/reports/报告.pdf","is_primary":true}]}
```

`done.artifacts` 里也会带同一份列表；历史会话从 assistant 的
`extras.artifacts` 恢复。前端 `AskReportCard.vue` 的处理约定：

- `is_primary` 决定主报告大卡，不要自己按 `ext === 'pdf'` 猜；
- 下载统一 `httpDownload('/download', { path: item.path }, { fallbackName: item.name })`，
  不要 `window.open`，否则拿不到「文件不存在/路径不允许」的真实错误；
- PDF 生成失败时 `warning` 有值，Markdown 会升为主报告，卡片下方显示提示；
- 报告文件在 `log/output/<thread_id>/reports/`，会随会话输出目录保留，不做附件 TTL 清理。

---

## 8. 导出与下载

### 8.1 创建批次（一次请求 = 一个目录）

```js
const batch = await httpPost('/api/v1/exports', {
  tag: '涂胶分析',
  items: [
    { sql: 'SELECT …', name: '涂胶明细', max_rows: 20000, table: 'Pack_Glue' },
    { tool: 'build_screw_query', args: { … }, name: '拧紧明细' },
  ],
}, { timeout: LONG_TIMEOUT });
// { batch: "20261124-154315-涂胶分析", tag, created_at,
//   file_count, failed_count, total_rows,
//   files: [{ name, csv, rows, columns, column_names, bytes, sha256,
//             table, generated_at, truncated, download_url, path }],
//   failed: [] }
```

- 每项一份 CSV，**单项失败不拖垮整批**：`failed: [{name, error}]`；
- `download_url` 已经是可直接 GET 的路径（`/api/v1/exports/{batch}/files/{csv}`），
  **不要**自己拼路径，`name` 里的中文/空格已经被 URL 编码过；
- 批次名带 `tag`，中文会保留在目录名里。

### 8.2 下载文件（blob）

```js
import { httpDownload } from '@/api/http.js';

// file.download_url 后端已经 URL 编码好，直接用
const { filename, blob } = await httpDownload(file.download_url, null, {
  fallbackName: '导出.csv',
});

const a = document.createElement('a');
a.href = URL.createObjectURL(blob);
a.download = filename;          // 已按 RFC 5987 从 Content-Disposition 解出中文
a.click();
URL.revokeObjectURL(a.href);
```

`httpDownload()` 的关键行为：

- 从 `Content-Disposition` 解析文件名，**优先** `filename*=UTF-8''…`（中文安全），
  退化到 `filename="…"`，都没有才用 `fallbackName`；
- 非 2xx 时后端返回的是 **JSON 信封**而不是文件，它会先 `text()` 解析再抛 `ApiError`
  —— 避免把一段错误 JSON 存成 `.csv`；
- 需要 CORS `expose_headers` 里有 `Content-Disposition`（后端已配）。

> 前端**不要**用 `window.open(url)` 下载：拿不到错误信息，失败时用户只看到一片空白。
> 也不要 `page.waitForEvent('download')` 一类假设 —— 用 blob + 显式文件名最稳。

CSV 编码是 **UTF-8 with BOM**（`utf-8-sig`），Excel 直接双击不乱码。

---

## 9. 规范限与过程能力：`status` 状态机

`quality` 这一组**所有「算不出来」都返回 HTTP 200**，靠 `data.status` 区分。
别把 `status != "ok"` 当请求失败。

| `status` | 含义 | UI |
|---|---|---|
| `ok` | 算出来了 | 展示 Cp/Cpk、直方图 |
| `spec_missing` | 没配规格限 | 引导去配置（`POST /api/v1/quality/specifications`） |
| `insufficient_samples` | 样本太少 | 显示「样本不足（n=…）」+ 当前 n |
| `constant_column` | 整列同值，σ=0 | 显示「整列同值，Cp/Cpk 无定义」 |
| `not_analyzable` | 列里没有可用数值 | 提示换列 |
| `insufficient_history` | 快照不够（趋势图） | 显示「历史不足」，禁用趋势 Tab |

`data.message` 已经是给用户看的中文（如「样本不足，无法计算」），直接展示即可；
`meta.status` 与 `data.status` 相同，方便分页场景。

其它注意点：

- `overall.grade`（如「不足」）、`overall.advice`、`overall.warnings[]` 都要展示 ——
  只给一个 Cpk 数字而不给建议，用户会误判；
- `cpk_ppk_gap` 大说明过程不稳定（组间偏移），要提示；
- `groups: []` 表示没按 `group_by` 分组；有分组时按 `cpk` 升序展示（最差在前）；
- `spec` 里的 `source`/`revision` 要显示在标题旁 —— 同一列可能有多版规格限。

`GET /api/v1/quality/overview` 是仪表盘入口，一次拿到覆盖率 + 最弱项 + 未覆盖表清单。

---

## 10. 用量与人效：`null` 不等于 `0`

### 10.1 成本

```json
// GET /api/v1/usage/cost
{ "days": 30, "currency": "CNY", "configured": false,
  "models": [], "total_cost": null, "hint": "conf/usage_pricing.json 未配置单价" }
```

- `configured === false` ⇒ **不要显示「¥0.00」**，显示「未配置单价」或 `—`；
- `models[].cost` 也可能是 `null`（只配了部分模型）；
- 单价表在 `GET /api/v1/usage/pricing`，`unit` 是 `per_1m_tokens`。

### 10.2 人效

`GET /api/v1/efficiency/summary` 返回的 `saved_hours` / `saved_value` / `leverage`
是**估算值**，必须同时展示 `assumptions` 和 `disclaimer`：

```json
{ "saved_hours": 12.5, "currency": "CNY",
  "assumptions": { "hourly_rate": 80, "minutes_saved_per_success": 6,
                   "minutes_saved_per_tool_call": 0.5, "counted_kinds": […] },
  "leverage": 3.4, "leverage_note": "…", "disclaimer": "…" }
```

页面底部固定一行小字：`按 ¥80/小时、每次成功节省 6 分钟估算`。**别把这行藏起来。**

---

## 11. 分页、截断与性能

| 场景 | 参数 | 读总数 |
|---|---|---|
| 列表接口（`conversations`/`usage/requests`/`exports`/`efficiency/threads`） | `limit` + `offset` | `pageMeta(list).total` |
| 会话列表 | `limit` | `data.total`（裸对象，没有 `meta`） |
| 结果集 | `max_rows` | `data.row_count` + `data.truncated` |

约定：

- `limit` 上限一般 500，`max_rows` 上限 20000；
- `offset` 分页在**数据增长时**会重复/漏行（新数据插到前面）。会话列表用它是可以接受的
  （用户不会边看边聊同一个列表），但**不要**用它做「实时日志拉取」，那种用 `since`/`days`；
- 表格超过 1000 行建议虚拟滚动；
- `POST /data/query` 与 `/data/bundle` 是最慢的接口，加上 180 s 超时、加 loading、
  别在输入框 `input` 事件上自动触发（用「执行」按钮或 debounce 800 ms 以上）。

---

## 12. 类型声明

`frontend/src/types/api.ts` 已经把高频接口的入参/出参写成了 TypeScript 声明
（**纯类型，零运行时**，esbuild 解析通过）。

⚠️ **当前前端是纯 JavaScript**（没有 `tsconfig.json`，也没装 `typescript`），
所以这个文件**不参与构建、不做类型校验**。它有两个用途：

1. **编辑器提示**（现在就能用）：

   ```js
   /** @typedef {import('@/types/api').ResultSet} ResultSet */

   /** @type {ResultSet} */
   const rs = await httpPost('/api/v1/data/query', body);
   rs.rows[0].Torque;   // ← 有补全，写错字段名有波浪线
   ```

2. **将来接 TS** 时直接 `import type { … } from '@/types/api'`，不用重写。

想拿**机器生成**的全量类型（106 个端点、字段最全）：

```bash
npx openapi-typescript docs/openapi.json -o frontend/src/types/openapi.d.ts
```

手写版更适合人读（有注释、有 `status` 之类的语义联合类型），
生成版更适合严格校验。两者可以共存。

覆盖率高的几个类型：

- `Envelope<T>` / `PageMeta` —— 信封与分页；
- `ResultSet<Row>` / `ColumnType` —— §5 的结果集协议；
- `ChatEvent` —— §6.3 那 13 类事件的**可辨识联合**，`ev.type` 收窄后字段全齐：

  ```ts
  function onEvent(ev: ChatEvent) {
    if (ev.type === 'tool_end') ev.ok;      // ✅ 收窄成功
    if (ev.type === 'token')    ev.text;
  }
  ```

- `CapabilityStatus` —— §9 的状态机；
- `PortalLimits` / `AttachmentRecord` / `UploadResult` —— §7；
- `EfficiencySummary` / `CostResult` —— §10（`cost: number | null`）。

注意：`http.js` 是 JS 且做了拆包，函数返回类型是 `any`。**自己断言**：

```js
/** @type {import('@/types/api').TableSummary[]} */
const rows = await httpGet('/api/v1/catalog/tables', { prefix: 'Pack_' });
```

---

## 13. 联调 checklist

启动顺序：

```bash
# 1. 后端（8021）
cd /root/projects/huaxiang_project && /root/anaconda3/envs/shiyu/bin/python server.py
# 2. 前端（5175）
cd frontend && npm run dev
# 3. 冒烟
curl -s localhost:8021/health | head -c 200
curl -s localhost:8021/api/v1/catalog/overview
```

> **改了后端代码必须重启 `server.py`** —— 它是 `uvicorn` 单进程无 reload，
> 旧进程不会自动加载新路由，表现为新接口全 404。
> 想确认跑的是不是新代码：`curl -s localhost:8021/openapi.json | grep -c '/api/v1/catalog'`。

自查清单：

- [ ] 所有请求都走 `@/api/http.js`，没有裸 `fetch`（SSE 除外，用 `httpStream`）；
- [ ] 路径都以 `/api/v1` 开头（对话/健康检查除外），没有硬编码 IP；
- [ ] 慢接口都传了 `{ timeout: LONG_TIMEOUT }`；
- [ ] Markdown 接口用 `MarkdownView` 渲染，没有 `JSON.parse`；
- [ ] 数值展示 `null` → `—`，不显示 `0`；
- [ ] `truncated` 有提示；
- [ ] `pageMeta()` 取分页总数；
- [ ] 403 不跳登录页，404 不弹错误弹窗；
- [ ] 对话以 `done` 收口，`message.text` 覆盖已渲染文本；
- [ ] `ctrl.abort()` 的「请求已取消」不当失败提示；
- [ ] 上传不手写 `Content-Type`，`skipped[]` 有回显；
- [ ] 成本页 `configured=false` 时显示「未配置单价」；
- [ ] 人效页展示了 `assumptions`；
- [ ] 过程能力 `status != ok` 时有对应空态，不是报错。

错误提示文案建议（可直接用）：

| 场景 | 文案 |
|---|---|
| `40001` | 「参数有误：{message}」 |
| `40301` | 「SQL 被拒绝：{hint}」 |
| `40401` | （不提示，走空态） |
| `50301` | 「本地数据目录不可写，请联系管理员」 |
| `50302` | 「AI 服务未配置密钥，问答暂不可用（其它功能正常）」 |
| 网络/超时 | 「请求超时，请缩小查询范围后重试」 |

---

## 14. 常见问题

**Q：`data` 是 `undefined`，但接口 200？**
A：那个接口返回的是裸对象（§2.3），`http.js` 原样返回了整个响应，没有 `data` 字段。
或者你把 Markdown 接口当 JSON 用了（§4）。

**Q：`/api/v1/catalog/*` 全 404？**
A：后端进程是旧的，重启 `server.py`。

**Q：SSE 一直不来数据，最后一起出来？**
A：中间有反向代理在缓冲。后端已发 `X-Accel-Buffering: no`，还需要 Nginx
`proxy_buffering off;`。Vite 代理默认不缓冲，本地不会出现这个问题。

**Q：`meta` 里有 `total` 但 `list.length` 只有 20？**
A：正常，那是分页。`list.length` 是当前页条数。

**Q：`/api/v1/tools/run_readonly_sql` 返回一坨 Markdown，怎么画表格？**
A：换 `/api/v1/data/query`，同一个 `sql`，返回标准结果集。

**Q：导出文件下载后中文名变成 `download`？**
A：用 `httpDownload()`（它解 `Content-Disposition`），别自己 `fetch().blob()`；
另外确认跨域时后端 `expose_headers` 生效（走 Vite 代理则天然同源，无此问题）。
