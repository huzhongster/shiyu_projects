# 对话接口 `/chat` · `/chat/stream`

> 服务：长城压铸时序分析 Agent（DeepAgents）　基址：`http://<host>:8000`
> 在线调试：`/docs`（Swagger）　实现：`routes/chat_routes.py`

本模块只有两个用途：**把用户问题喂给 Agent**、**把 Agent 的过程与结论吐回客户端**。
业务语义（取数、Cpk、SPC、报告）全部在子 Agent / 工具 / 技能层，本接口不做解释。

---

## 0. 约定

| 项 | 值 |
|---|---|
| 鉴权 | **无**（内网单实例部署，无用户体系；归档 `user_id` 恒为 `NULL`） |
| 配额 | **无** |
| 请求体 | `application/json` |
| 响应体 | `/chat` → `application/json`；`/chat/stream` → `text/event-stream` |
| 会话标识 | 请求可传 `conversation_id`，其次 `thread_id`，都不传则服务端生成 UUID |
| 归档 | 一次请求 = 用户消息 + 助手消息，**两条**写入 `conversation_archive` |

**单次请求的耗时与费用**：一次问答通常触发 2 次 LLM 调用（意图/改写 + 主分析）
与若干工具调用，实测 3～10 s；`deepseek-v4-flash` 下 prompt 约 2～4 万 token
（技能清单与系统提示占大头，命中缓存的部分按 1/10 计价）。

---

## 1. `POST /chat`（非流式）

一次返回完整结论。适合脚本、离线批处理、以及不需要过程反馈的调用方。

### 1.1 请求体

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `query` | string | ✅ | 用户当前输入 |
| `history` | `[{user: string}]` | — | 最近几轮**用户输入**（从旧到新）。服务端只取最近 **5** 轮，拼成改写指令交给 `query_rewriter` 子 Agent。首轮不传或传 `[]` |
| `conversation_id` | string | — | 会话 ID，优先级最高 |
| `thread_id` | string | — | 会话 ID，`conversation_id` 未传时使用 |
| `language` | `"zh-CN"` \| `"en-US"` | — | 输出语言，默认中文 |
| `attachments` | string[] | — | 上传文件 `file_id` 列表（来自 `POST /api/chat/upload`）。服务端会把附件**解析结果注入本轮 Prompt 前缀**，并把文件移入 `data/uploads/{会话ID}/` |

```bash
curl -sS -X POST http://127.0.0.1:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"query":"设备 SP-YZ-JQ0648 在 2026-08-01 有多少条时序数据？","language":"zh-CN"}'
```

### 1.2 响应体（`ChatResponse`，17 个字段）

> ⚠️ **没有 `success` 字段**。判断成功请看 HTTP 状态码；Agent 未就绪时返回 `503`。

| 字段 | 类型 | 说明 |
|---|---|---|
| `answer` | string | 助手回复正文（Markdown） |
| `elapsed_ms` | float | 总耗时 |
| `thread_id` | string | 会话 ID，**必然已归档**，可直接查 `GET /conversations/{thread_id}` |
| `intent` | string \| null | 关键词预判意图（见 `tools/intent.py`，9 类） |
| `status` | string | `"ok"` |
| `tool_calls` | string[] | 本次调用的工具名（去重保序） |
| `llm_call_count` | int | LLM 调用次数 |
| `tool_call_count` | int | 工具调用次数 |
| `event_count` | int | 捕获的 LangGraph 事件数 |
| `message_count` | int | 解析到的消息数 |
| `debug_events` | object[] | 事件摘要，排查用 |
| `artifacts` | object[] \| null | 产物清单，见 §2.7；无产物时为 `null` |
| `metrics` | object \| null | 工具输出里的 `metrics` 字典（工具未返回则为 `null`） |
| `subagent_outputs` | object | `{子Agent名: 输出文本}` |
| `token_usage` | object \| null | 真实 token 用量，见 §3 |
| `efficiency` | object \| null | AI 人效价值，见 §4 |
| `conclusion_status` | object | 本次分析的结论状态（运行时证据判定），见 §1.5。`status=unknown` 只表示证据不足，**不代表**结论合格 |

`intent` 取值固定 9 类：`general_chat` / `ts_query` / `capability_analysis` /
`rca_analysis` / `report_generation` / `spc_control` / `shift_analysis` /
`data_quality` / `influxdb_operation`。

### 1.3 实测样例（2026-11-04）

```json
{
  "answer": "Cpk（过程能力指数）= min[(USL−均值)/3σ, (均值−LSL)/3σ] … 本点位缺少可用的已复核规范限，Cpk 目前算不出来（status = \"spec_missing\"），需先人工录入规范限。",
  "elapsed_ms": 3711.2,
  "thread_id": "a57bdd82-…",
  "intent": "capability_analysis",
  "status": "ok",
  "tool_calls": [],
  "llm_call_count": 2,
  "tool_call_count": 0,
  "token_usage": {
    "model": "deepseek-v4-flash",
    "prompt_tokens": 39706,
    "completion_tokens": 212,
    "total_tokens": 39918,
    "cache_hit_tokens": 39040,
    "llm_call_count": 2
  },
  "efficiency": {
    "saved_hours": 0.0412, "saved_value": 4.9484, "currency": "CNY",
    "multiplier": 40.0, "multiplier_key": "intent:capability_analysis",
    "hourly_rate": 120.0, "source_type": "conversation", "capped": false
  }
}
```

### 1.4 附件（`attachments`）语义

`attachments` 只传 `file_id`，**不需要**传路径或正文——上传时（`POST /api/chat/upload`）
后台已经解析过了，服务端会：

1. 取回本轮的附件记录（只认**同一会话**或尚未发送的附件，其它一律进 `missing` 并忽略）；
2. 把摘要拼成 Prompt 前缀：`## 用户本轮上传的附件…` + 每个附件的
   `### 附件 N：文件名（类型，行数）` + 表头与预览行（长表只放前
   `inline_table_rows` 行，整轮封顶 `inline_total_chars` 字符）；
3. 把附件从 `tmp` 改为 `sent`，文件移入 `data/uploads/{thread_id}/`，
   并将这些 DTO 写进会话历史（`GET /conversations/{thread_id}` 的
   `user` 消息 `attachments` 字段，前端据此渲染缩略图/下载按钮）。

几条契约：

- **解析失败也能发**。`parse_status=failed` 的附件会把失败原因写进 Prompt，
  模型应如实告知用户，而不是凭空编内容。
- **图片走多模态旁路**（`core/mm_runtime.py` 调视觉模型转成文字描述），
  主链路模型是纯文本；`_DeepSeekTextOnlyMiddleware` 会把消息里的图片块
  替换成 `[非文本内容已过滤: <mime>]`，所以**图片内容永远是文字描述**。
- **追问不必重传附件**。没传 `attachments` 的请求会带上一段
  `recent_context`（最近 2 小时、最多 800 字符的附件摘要），足够模型知道
  「刚才那个表是哪个」。
- **需要具体某一行时用工具**：`attachment_read(attachment_id, selector, offset, limit)`，
  不要在 Prompt 里塞全表。附件记录保留 `ttl_days`（默认 7 天），过期后
  `attachment_read` 会返回「请让用户重新上传」。
- 数量按类型分别限额：图片最多 5 张、文档最多 5 个（可同时传），单个文档 50 MB / 图片 10 MB
  （`conf/attachment_limits.json`）。docx 内嵌的图片也会逐张读成文字并入摘要。

### 1.5 结论状态（`conclusion_status`）

`/chat` 响应与 `/chat/stream` 的 `done` 事件都会返回。它由
`core.conclusion_guard` 根据**已经发生的**工具输出、子 Agent 文本和最终回答做纯函数判定，
不调模型。该字段仅用于服务端诊断与日志排查，不面向最终用户展示。

```json
{
  “status”: “no_valid_conclusion”,
  “answer_status”: “unknown”,
  “runtime_detected”: true,
  “trigger_codes”: [“spec_missing”],
  “reasons”: [“status=spec_missing”],
  “evidence”: [
    {“source”: “tool”, “name”: “capability_index”, “code”: “spec_missing”,
     “severity”: “hard”, “reason”: “status=spec_missing”}
  ]
}
```

`status` 取值：

| 值 | 含义 |
|---|---|
| `valid` | 有正向证据，且没有 hard 触发 |
| `partial` | 部分分支失败，但仍有可用结论 |
| `no_valid_conclusion` | 没有可用结论（回答自报无有效结论，或 hard 触发且无正向证据） |
| `unknown` | 没有足够证据判断；**不代表**合格，也不代表失败 |

说明：

- 主回答不再强制写 `【结论状态：…】`；`answer_status` 可能为 `unknown`，但工具/答案文本
  触发仍会给出 `no_valid_conclusion`。
- 服务端会在返回前用 `core.answer_policy.clean_answer()` 清理旧版来源声明、免责声明、
  状态行与 HTML 注释标记块；客户端无需再做处理。

---

## 2. `POST /chat/stream`（SSE 流式）

请求体与 `/chat` **完全相同**。响应为 `text/event-stream`，每行一个事件：

```
data: {"type":"status","status":"正在接收请求，准备分析...","phase":"init","elapsed_ms":3.1,"thread_id":"…"}\n\n
```

> **不能用 `EventSource`**：浏览器原生 `EventSource` 只支持 GET，本接口是 POST。
> 请用 `fetch` + `ReadableStream`（见 §2.5），或 `@microsoft/fetch-event-source`。

### 2.1 事件类型总表（14 种固定 + 1 种条件）

| `type` | 触发时机 | 载荷字段（除 `type`） |
|---|---|---|
| `status` | 每个阶段开始 | `status`(人类可读文案) `phase` `elapsed_ms` `thread_id` + 可选 `tool_name`/`subagent_name`/`tool_seq`/`llm_call`/`output_length` |
| `log` | 服务端每条进度日志 | `level` `message` `phase` `elapsed_ms` `thread_id` `timestamp` + 可选 `tool_name`/`subagent_name`/`llm_call`/`content_len`/`tool_calls`/`total_messages`/`token_count`/`llm_call_count`/`tool_call_count`/`event_count`/`output_len` |
| `llm_start` | 每次 LLM 调用开始 | `thread_id` `elapsed_ms` `timestamp` + 可选 `subagent_name` |
| `llm_end` | 每次 LLM 调用结束 | `thread_id` `elapsed_ms` `timestamp` + 可选 `subagent_name` |
| `tool_start` | 工具开始 | `tool_name` `tool_seq` `tool_input`(值超 200 字符截断) `elapsed_ms` `timestamp` |
| `tool_end` | 工具结束 | `tool_name` `output`(预览) `elapsed_ms` `timestamp` |
| `subagent_start` | `task` 工具被调用 | `subagent_name` `elapsed_ms` `timestamp` |
| `subagent_thinking` | 子 Agent 一次 LLM 输出完成 | `subagent_name` `content`(超 3000 字符截断) `content_length` `llm_call` `elapsed_ms` `timestamp` |
| `subagent_end` | `task` 工具结束 | `subagent_name` `output`(前 2000 字符) `output_length` `elapsed_ms` `timestamp` |
| `attachment_parse` | 上传附件解析完成（**每个附件 1 条**，在首个 `llm_start` 之前） | `file_id` `attachment_id` `name` `kind` `format` `status` `parse_status` `rows` `chars` `index` `message` `thread_id` `elapsed_ms` `timestamp` |
| `token` | 每个正文增量 | `content` `elapsed_ms` `timestamp` + 可选 `subagent_name` |
| `full_text` | 正文结束、`done` 之前 | `text`（拼接后的完整正文） |
| `done` | **正常终止** | `elapsed_ms` `thread_id` `intent` `llm_call_count` `tool_call_count` `tool_calls` `event_count` `metrics` `subagent_outputs` `conclusion_status` + 可选 `token_usage` `efficiency` `artifacts` |
| `error` | **异常终止** | `error`(异常文案) `thread_id` |
| `reasoning` | **条件事件**，仅模型返回 `reasoning_content` 时 | `content` `elapsed_ms` `timestamp` + 可选 `subagent_name` |

关于 `reasoning`：本项目 `core/llm_runtime` 显式关闭 DeepSeek thinking
（`extra_body.thinking.type=disabled`），因此**正常情况下不会出现**；保留该分支
只为将来换模型时协议不变。客户端可以忽略它。

关于 `full_text`：它是**主 Agent 的最终回答**，服务端已清理旧版来源声明/免责声明/
状态行与 HTML 注释标记块，不再混入子 Agent 正文或 reasoning。
子 Agent 的正文仍通过带 `subagent_name` 的 `token` 事件与 `subagent_thinking` 实时下发。

关于 `done.conclusion_status`：与 `/chat` 响应的 `conclusion_status` 语义一致；
`status=unknown` 只表示证据不足，不代表合格。

### 2.2 三个必须知道的坑

1. **`done` 里没有 `answer`**。正文请取 `full_text.text`（或自己拼接 `token.content`）。
   `done` 是**收尾元数据**，不是正文载体。
2. **增量文本字段是 `content` 不是 `text`**：`token.content`、`subagent_thinking.content`、
   `reasoning.content`；只有 `full_text` 用 `text`。
3. **`subagent_thinking` 与「`token` + `subagent_name`」是两条并行通道**：
   `token` 事件在子 Agent 运行时也会带 `subagent_name`（说明这段正文出自子 Agent），
   而 `subagent_thinking` 是该子 Agent 一次完整 LLM 输出的**整体快照**。
   只想要最终答复的话，把带 `subagent_name` 的 `token` 过滤掉即可。

### 2.3 典型事件顺序

```
status(init)
log(开始 agent 事件流)
llm_start                       ← 第 1 次推理（意图 / 改写）
  status(thinking)
llm_end
  token × N                     ← 主 Agent 的思考/正文增量
tool_start(tool_name="task")     ← 委派给子 Agent
  subagent_start(subagent_name="ts_query")
  llm_start(subagent_name=…)    ← 子 Agent 推理
  subagent_thinking
  llm_end
tool_end(tool_name="task")
  subagent_end(subagent_name=…)
tool_start(tool_name="ts_stats") ← 子 Agent 调业务工具
tool_end(tool_name="ts_stats")
…
full_text                       ← 完整正文（在 done 之前）
done                            ← 终止，携带 thread_id / token_usage / efficiency
```

实测事件计数（一次「有多少条时序数据」问答，4.7 s）：

```
status 6 · log 8 · llm_start 2 · llm_end 2 · tool_start 1 · tool_end 1
· token 529 · full_text 1 · done 1
```

### 2.4 终止语义

一次请求**必然**以 `done` 或 `error` 结束，客户端据此关闭连接。

- `done.thread_id` **一定**已写入 `conversation_archive`，可直接
  `GET /conversations/{thread_id}` 复查。
- `error` 出现在模型/工具抛异常时；此时**已消耗的用量仍会落库**（`llm_usage_log.status='error'`）。
- 连接中断（客户端主动断开）不会产生 `done`，但用户消息已先行归档，所以历史里能看到提问。

### 2.5 前端接入（fetch 流式读取）

```js
const res = await fetch('/chat/stream', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ query, conversation_id: sessionId, language: 'zh-CN' }),
});
const reader = res.body.getReader();
const dec = new TextDecoder();
let buf = '', answer = '';
for (;;) {
  const { value, done } = await reader.read();
  if (done) break;
  buf += dec.decode(value, { stream: true });
  const parts = buf.split('\n\n');
  buf = parts.pop();                       // 最后一个可能不完整，留到下一轮
  for (const part of parts) {
    const line = part.trim();
    if (!line.startsWith('data:')) continue;
    const ev = JSON.parse(line.slice(5).trim());
    switch (ev.type) {
      case 'token':      if (!ev.subagent_name) answer += ev.content; break;
      case 'full_text':  answer = ev.text; break;   // 用权威全文覆盖
      case 'status':     setProgress(ev.status); break;
      case 'tool_start': addStep(ev.tool_name); break;
      case 'done':       finish(ev.thread_id, ev.token_usage, ev.efficiency); break;
      case 'error':      fail(ev.error); break;
    }
  }
}
```

### 2.6 curl 联调

```bash
curl -N -sS -X POST http://127.0.0.1:8000/chat/stream \
  -H 'Content-Type: application/json' \
  -d '{"query":"SP-YZ-JQ0648 在 2026-08-01 有多少条时序数据？"}'
```

`-N` 关掉缓冲，否则看不到增量。

### 2.7 `artifacts`（产物清单 / 报告下载入口）

`done` 事件（或 `/chat` 响应体）里的 `artifacts` 是本轮会话的产物清单，
前端据此渲染「下载报告 / 在线预览」卡片。每项固定 9 个字段：

```json
{
  "name": "压射位置分析报告.pdf",
  "ext": "pdf",
  "kind": "report",
  "size": 220467,
  "mtime": 1770000000,
  "path": "log/output/a57bdd82/r.pdf",
  "url": "http://127.0.0.1:8020/download?filename=log/output/a57bdd82/r.pdf",
  "inline_url": "http://…&inline=1",
  "is_primary": true
}
```

| 约定 | 说明 |
|---|---|
| `kind` | `report`(pdf) / `html` / `md` / `image` / `data` / `log` / `file` |
| `is_primary` | 主报告，**有且只有一个**；pdf → html → md 优先。没有报告类产物时全为 `false` |
| 顺序 | 主报告恒在 `index 0`，其余按 `(mtime, name)` 升序 |
| `path` | 相对项目根，配合 `GET /download?filename=` 取字节 |
| 无产物 | 该字段可能**整个缺失**或为 `null`，前端不要渲染空占位 |

> ⚠️ **前端必须用 `path`，不要用 `url`。** `url` 的 host 取自请求头，经开发代理
> （`changeOrigin: true`）会变成 `127.0.0.1:8020`，远程浏览器打不开。
> 完整链路、`/download` 参数、前端实现与排查表见
> **[`api_docs/report_download_frontend.md`](./report_download_frontend.md)**。

前端最小实现：

```js
case 'done':
  finish(ev.thread_id, ev.token_usage, ev.efficiency);
  artifacts.value = ev.artifacts || [];        // 交给 ArtifactList 渲染
  break;
```

---

## 3. `token_usage` 字段

由 `core/usage_tracker.py::TokenUsageMiddleware` 在**模型侧**采集中间件钩子里累加，
不是模型自报。

| 字段 | 说明 |
|---|---|
| `model` | 请求配置的模型名（`deepseek-v4-flash`） |
| `models_seen` | 本次实际产生用量的模型名列表（供应商可能回显 `deepseek-flash`） |
| `prompt_tokens` / `completion_tokens` / `total_tokens` | 累加值 |
| `cache_hit_tokens` / `cache_miss_tokens` | 缓存命中/未命中（DeepSeek 缓存命中按 1/10 计价） |
| `llm_call_count` | 产生用量的模型调用次数 |
| `request_id` | 关联 `llm_usage_log.request_id` |

> 同一个 `request_id` 也会出现在 `GET /api/usage/requests` 里，可据此对账。

---

## 4. `efficiency` 字段（AI 人效价值）

口径：`saved_hours = ai_elapsed_ms / 3600000 × multiplier`，
`saved_value = saved_hours × hourly_rate`。

| 字段 | 说明 |
|---|---|
| `source_type` | 恒为 `"conversation"`（本接口产生的记录） |
| `ai_elapsed_ms` | 本次 AI 实际耗时 |
| `multiplier` / `multiplier_key` | 倍率与来源键，如 `intent:ts_query` / `skill:cc-spc` |
| `hourly_rate` / `rate_key` | 工时单价与来源键 |
| `saved_hours` / `saved_value` / `currency` | 等效节省工时 / 价值 / 币种（`CNY`） |
| `capped` | 是否被 `max_saved_hours`（默认 40 h）截断 |
| `status` | `ok` / `error` |

倍率与单价全在 `config/ai_efficiency_config.json`；**改配置即时生效**，无需重启。
另见 `api_docs/ai_efficiency_api.md`。

- 耗时低于 `min_elapsed_ms`（默认 3000 ms）的请求不计入人效（避免「一句话闲聊」虚增）。
- 无用户体系，`user_id` 恒为 `NULL`，报表中显示为「匿名用户」。

---

## 5. 错误码

| HTTP | 场景 |
|---|---|
| `503` | Agent 尚未初始化（启动中或构造失败）；`detail` 为中文提示 |
| `422` | 请求体校验失败（如 `query` 缺失） |
| `500` | 服务端异常（SSE 场景下改为推 `type=error` 事件） |

SSE 的异常**不会**改变 HTTP 状态码（此时响应头早已下发 200），
必须以是否收到 `done` 判断成功。

---

## 6. 相关接口

| 接口 | 用途 |
|---|---|
| `GET /conversations/{thread_id}` | 复读本次会话消息（含 `artifacts`/`attachments`） |
| `GET /conversations/{thread_id}/export?format=markdown` | 导出会话 |
| `POST /api/chat/upload` | 上传附件，拿 `file_id` 传给 `attachments` |
| `GET /download?filename=…` | 取产物字节（`inline=1` 浏览器内预览），见 `report_download_frontend.md` |
| `GET /api/usage/requests` | 按 `request_id`/`thread_id` 对账 token 用量 |
| `GET /api/ai-efficiency/conversation/{thread_id}` | 按会话汇总人效 |
