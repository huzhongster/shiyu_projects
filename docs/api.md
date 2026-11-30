# HTTP API

服务默认监听 `http://127.0.0.1:8021`，交互式文档 `/docs`（OpenAPI：`/openapi.json`）。

> 本篇讲**语义**（为什么这样设计、口径、流程）。逐接口的字段清单看自动生成的
> [`api-reference.md`](api-reference.md)；前端联调看 [`frontend-guide.md`](frontend-guide.md)。

## 1. 统一信封

```json
{ "code": 0, "message": "ok", "data": { }, "meta": { } }
```

```json
{ "code": 40301, "message": "SQL 未通过只读守卫", "data": null,
  "error": { "code": 40301, "symbol": "SQL_FORBIDDEN",
             "message": "…", "hint": "…", "detail": "…" } }
```

规则：**`code == 0` 一定有 `data`；失败时 `data` 恒为 `null`。**
HTTP 状态码与 `code` 并存（前端可只判 `code`，运维可看状态码）。

### 错误码表

| code | symbol | HTTP | 场景 |
|---|---|---|---|
| 40001 | `BAD_PARAM` | 400/422 | 参数缺失、类型错、未知工具、未知实参 |
| 40002 | `BAD_TIME_RANGE` | 400 | 时间格式不是 `YYYY-MM-DD` / `YYYY-MM-DD HH:MM:SS` |
| 40003 | `UNKNOWN_TABLE` | 400 | 表名不在字典里（校验类工具内部使用） |
| 40004 | `UNKNOWN_COLUMN` | 400 | 列名不在该表里 |
| 40005 | `UNKNOWN_SKILL` | 400 | 技能目录不存在 |
| 40006 | `UNKNOWN_SUBAGENT` | 400 | 子代理不存在 |
| 40101 | `UNAUTHORIZED` | 401 | 预留 |
| 40301 | `SQL_FORBIDDEN` | 403 | 非 SELECT / 写操作 / 危险关键字 |
| 40302 | `PATH_FORBIDDEN` | 403 | 下载路径越界 |
| 40401 | `NOT_FOUND` | 404 | 路由/资源不存在 |
| 40901 | `CONFLICT` | 409 | 资源冲突（如同一名字重复创建） |
| 42201 | `UNPROCESSABLE` | 422 | SOP-only 技能被要求执行 |
| 42901 | `RATE_LIMITED` | 429 | 预留 |
| 50001 | `INTERNAL` | 500 | 未捕获异常（日志里有堆栈） |
| 50101 | `NOT_IMPLEMENTED` | 501 | 依赖缺失（如未装 `python-multipart` 时的上传） |
| 50301 | `STORE_UNAVAILABLE` | 503 | 本地账本不可写 |
| 50302 | `AGENT_UNAVAILABLE` | 503 | 未配 LLM key，对话不可用 |

---

## 2. 系统

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 服务索引（名称、版本、各入口路径） |
| GET | `/health?deep=0\|1` | `deep=1` 追加 DB/技能/缓存探针（约 +10 ms） |
| GET | `/meta` | 版本、端口、LLM 配置、子代理数、工具数、表数、端点清单 |
| GET | `/skills` | `{total, executable, items[]}` |
| GET | `/subagents` | 37 个子代理的 `{name, description, tools, middleware, skills}` |
| GET | `/download?path=` | 下载 `reports/ output/ uploads/ data/ tmp/` 内的文件 |

`/health` 关键字段：`agent.ready`、`llm.configured`、`db.probe.ok`。
**`ok=false` 不等于服务挂了** —— 未配 key 时 `ok=false` 但确定性接口全部可用。

---

## 3. 对话

### `POST /chat/stream`（SSE）

```json
{ "message": "Pack_BatteryScrew 的扭矩字段叫什么？", "thread_id": "default", "history": [] }
```

响应 `text/event-stream`，每条 `data: {json}`，`type` 为 13 种之一：

| type | 关键字段 |
|---|---|
| `start` | `thread_id`、`model`、`at_ms=0` |
| `step` | `step_id`、`kind(llm/tool)`、`state(running/done)`、`duration_ms?` |
| `token` | `text`（增量）——**只承载最终答案**，见下注 |
| `tool_start` | `step_id`、`name`、`args`（截断 160 字）、`node` |
| `tool_end` | `step_id`、`name`、`ok`、`preview`（≤400 字）、`duration_ms` |
| `subagent_start/end` | `name`（`mes-` 前缀） |
| `usage` | `input_tokens`/`output_tokens`/`total_tokens` |
| `message` | `text`（全文） |
| `error` | `code`、`message`、`hint` |
| `done` | `chars` |
| `heartbeat` | 15 s 无事件时推送 |
| `meta` | 预留 |

头：`Content-Type: text/event-stream`、`X-Accel-Buffering: no`。

> **`token` 与旁白**：模型在「带工具调用的回合」里写的文字是调度旁白（「我先查一下…」），
> 不会被推成 `token`；只有最后一轮（无工具调用）的文本会以 `token` 事件下发，且通常在
> 该轮结束时**一次性**到达。`message.data.text` 与 `token` 文本一致，`done.chars` 等于其长度。

> **技能预算**：`run_mes_skill` 每轮最多 6 次，超限返回终止语，防止模型陷入技能连调。

### 其他

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/chat` | 非流式；内部 `asyncio.to_thread(collect_answer)` |
| GET | `/chat/health` | agent 是否就绪 |
| GET | `/chat/sessions` | 会话列表（按 mtime 倒序） |
| GET | `/chat/sessions/{thread_id}` | 该会话的 JSONL 记录 |

`thread_id` 会被压平（禁止 `..`、`/`），落盘在 `conversation_history/`。

---

## 4. 工具

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/tools` | `[{name, summary, args}]`，共 58 项 |
| GET | `/api/v1/tools/{name}` | 单个工具的 `{name, description, args}` |
| POST | `/api/v1/tools/{name}` | 参数原样透传，**校验实参名**（多传一个就 40001） |

58 个工具按前缀分四类：`search_/list_/describe_/find_`（字典）、`build_/validate_/review_/run_`（SQL）、
`analyze_/summarize_/export_`（离线分析）、`run_mes_skill`/`list_mes_skills`（技能）；
另有 `attachment_read`（问答附件按行精读）。

---

## 5. 表清单

| 方法 | 路径 | 参数 | 说明 |
|---|---|---|---|
| GET | `/api/v1/catalog/tables` | `prefix`、`domain`、`keyword` | 真实表清单（JSON），质量中心用它填选表下拉 |

> 数据字典 / 关系推断 / SQL 工作台三个页面已下线，对应的
> `/api/v1/dict/*` 与 `/api/v1/sql/*` 端点、以及 `/catalog/{overview,domains,search,tables/{t}}`
> 一并删除。**能力没有丢**：这些逻辑仍在工具层（`list_mes_tables`、`describe_mes_table`、
> `find_mes_relationships`、`build_mes_select`、`validate_mes_sql`、`review_mes_sql`、
> `run_readonly_sql`），可通过 `GET|POST /api/v1/tools/{name}` 调用，也是 agent 的取数通道。

---

## 6. 分析

| 方法 | 路径 | 参数 |
|---|---|---|
| GET | `/api/v1/queries/oee` | `start_time?`、`end_time?`（默认近 7 天） |
| GET | `/api/v1/queries/dashboard` | `domain` ∈ quality/oee/integration/trace/print |
| GET | `/api/v1/queries/integration` | `start_time?`、`end_time?` |
| POST | `/api/v1/trace/pack` | `{code}` |
| POST | `/api/v1/trace/module` | `{code}` |
| POST | `/api/v1/quality/fpy` | `{test_table, start_time?, end_time?}` |
| POST | `/api/v1/scaffold/entity` | `{table, language ∈ python/typescript/csharp/java, namespace?}` |
| POST | `/api/v1/ddl/impact` | `{table, column}` |
| POST | `/api/v1/ddl/migration` | `{table, change}`（返回带 `warning`，仅评审） |

前 3 个与后 4 个里的追溯接口返回 **SQL 文本**（多步、编号），不是执行结果。

---

## 7. 技能

| 方法 | 路径 | 请求体 |
|---|---|---|
| GET | `/api/v1/skills` | — → 30 项 `{name, executable, entry, description}` |
| POST | `/api/v1/skills/{name}/run` | `{argv?: string[], stdin_text?: string, timeout_s?: 1..300}` |

```json
{ "code": 0, "message": "ok",
  "data": { "ok": true, "kind": "ok", "duration_ms": 31,
            "stdout": "…", "stderr": "", "message": "fmg-mes-dict 执行成功" } }
```

失败语义见 [`sop-flows.md`](sop-flows.md#1-技能执行-soprun_mes_skill)。

---

## 8. 结果集与导出

### `POST /api/v1/data/query`

```json
{ "sql": "SELECT TOP 20 * FROM Pack_BatteryScrew", "max_rows": 100 }
```

返回**标准结果集**（`/data/query`、`/data/bundle`、`/data/sample`、`/quality/*` 共用同一形状）：

```json
{ "columns": ["Code", "Torque"],
  "column_types": [{"name": "Code", "type": "str", "nullable": false, "all_null": false},
                   {"name": "Torque", "type": "number", "nullable": true, "all_null": false}],
  "rows": [{"Code": "P001", "Torque": 9.98}], "row_count": 1,
  "truncated": false, "latency_ms": 12, "driver": "pymssql",
  "sql": "SELECT …" }
```

类型只有 `number/bool/str/array/object/null` 六种，**整列无值给 `null` 并标 `all_null`** ——
「整列没值」和「整列是 0」必须能区分，否则前端会把空列画成贴底的一条线。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/data/health` | 驱动、库、读写状态一次看全 |
| POST | `/api/v1/data/query` | 任意只读 SELECT（守卫 + 截断） |
| POST | `/api/v1/data/bundle` | 把 `build_*` 返回的 Markdown 拆成多条语句并执行 |
| POST | `/api/v1/data/profile` | 列画像：空值率、基数、min/max、Top 值 |
| GET | `/api/v1/data/sample/{table}` | `n` 行样例（走字典校验） |
| POST | `/api/v1/data/export` | 生成 CSV 批次，返回下载链接 |

`max_rows` 上限 20000；超出服务端截断并置 `truncated=true`。

### 表清单（质量中心选表）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/catalog/tables` | `prefix` / `domain` / `keyword` 过滤，返回 `[{table, comment, domain, column_count, primary_keys, …}]` |

字典总览 / 业务域 / 单表详情 / 跨表检索四个端点已随页面下线（服务层
`catalog_service` 仍在，`services/spec_store.py` 与质量中心用它校验真实表名）。

### 导出批次

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/exports` | `{items:[{sql|table, tag}], tag?}` → 一批 CSV |
| GET | `/api/v1/exports` | 批次列表（`legacy:true` 为历史遗留目录） |
| GET | `/api/v1/exports/{batch}` | 批次清单（含 sha256 / 行数 / 列名） |
| GET | `/api/v1/exports/{batch}/files/{filename}` | 下载单个 CSV |
| DELETE | `/api/v1/exports/{batch}` | 删除整批 |

落盘在 `data/exports/<YYYYmmdd-HHMMSS>-<tag>/`，每批一个 `manifest.json`。

---

## 9. 会话与附件

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/conversations` | `limit`/`offset`，含标题、预览、轮数 |
| GET | `/api/v1/conversations/{thread_id}` | 消息列表（`limit`/`offset`） |
| GET | `/api/v1/conversations/{thread_id}/stats` | 轮数、附件数、字节数、首末时间 |
| GET | `/api/v1/conversations/{thread_id}/export` | 导出 Markdown |
| PUT | `/api/v1/conversations/{thread_id}` | `{title}` 重命名（空串恢复自动标题） |
| POST | `/api/v1/conversations/batch-delete` | `{thread_ids: […]}` |
| DELETE | `/api/v1/conversations/{thread_id}` | 删除单个会话 |

### 附件

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/portal/limits` | 大小/数量/扩展名白名单（`conf/attachment_limits.json`） |
| POST | `/api/v1/portal/upload` | `multipart/form-data`，字段名 **`files`**，query `thread_id` |
| GET | `/api/v1/portal/files` | `thread_id` 的附件列表（新→旧） |
| GET | `/api/v1/portal/files/{thread_id}/{stored_name}` | 下载原件；`?inline=1` 内嵌预览 |
| DELETE | `/api/v1/portal/files/{thread_id}/{stored_name}` | 删除附件（文件 + SQLite 索引） |
| POST | `/api/v1/portal/prune` | `days`、`dry_run` 清理过期上传 |

上传后把附件记录的 `file_id` 传给 `POST /chat/stream` 的 `attachments` 数组即可注入
对话；旧前端传 `stored_name` 也继续支持。不传附件时只注入本会话最近 2 小时附件的
**摘要**，不会把历史全文重新塞进 Prompt。只发附件、`message` 为空也可以（后端补默认
问句）。

支持的格式（白名单见 `conf/attachment_limits.json`，改文件即生效）：

| 类别 | 扩展名 | 解析方式 |
|---|---|---|
| 图片 | `.png .jpg .jpeg .webp .bmp .gif` | 视觉模型转文字（`config/llm_config.json` 的 `multimodal` 段） |
| 文本 | `.txt .md .log .sql` | 编码嗅探（utf-8 / gbk / gb18030 …） |
| 表格 | `.csv .tsv` | 分隔符嗅探 → 表头 + 预览行 |
| 表格 | `.xlsx .xls` | openpyxl / xlrd；摘要默认 3 个 sheet × 20 行，完整数据由 `attachment_read` 按行读 |
| 文档 | `.pdf` | pypdf 抽文字层；无文字层的页自动渲染走视觉识别（默认前 3 页） |
| 文档 | `.docx` | python-docx，段落 + 表格 + 内嵌图片（图片走视觉模型转文字） |
| 演示文稿 | `.pptx` | python-pptx，逐页文本 + 表格 + 备注；图片/图表只统计 |
| 演示文稿 | `.ppt` | LibreOffice 可用时先转 pptx；否则 olefile 兼容抽取文本（版式/表格可能不完整） |
| 结构化 | `.json .html .htm` | 语法校验 / 去标签 |

单文件默认文档 **100MB**、图片 **10MB**；单次最多 **10 张图片 + 10 个文档（总数 20）**，单请求总大小 200MB。超出配额的文件进 `skipped`，其余正常上传；同名文件自动加 `-2/-3` 后缀。`.doc .zip .rar .exe` 会返回带
`hint` 的拒绝。单文件失败不会拖垮整批：格式/大小不合规进 `skipped[]`；**解析失败
仍会落盘**并返回 `parseStatus=failed`，用户可以在会话里看到「这份读不出来」。解析
在**线程池**里跑，大 Excel/视觉调用不会卡住同进程正在推流的 SSE。

每个附件记录含
`{file_id, name, stored_name, kind:document|image, format, mime, size, bytes, status,
parseStatus, pages, sheets, rows, chars, summaryLine, summary, error, previewUrl,
created_at}`；`kind` 只有 `document|image`，解析类型在 `format`。

---

---

## 9.5 报告产物下载

当用户命中「报告/报表/导出/生成文档/PDF/Word」等意图，且最终回答长度达到阈值时，
服务端会自动把回答落成 Markdown + PDF，通过 SSE `meta.kind="artifacts"` 和
`done.artifacts` 下发；历史会话从 assistant 记录的 `extras.artifacts` 恢复。

报告文件落盘在 `log/output/<thread_id>/reports/`，下载复用现有 `/download`：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/download?path=<相对路径>` | 下载报告文件（`Content-Disposition: attachment`） |

产物对象：

```json
{
  "id": "rep_<hash>",
  "name": "质量分析报告_20261127-153000.pdf",
  "title": "质量分析报告",
  "ext": "pdf",
  "kind": "report",
  "mime": "application/pdf",
  "size": 220467,
  "mtime": 1770000000,
  "path": "log/output/<tid>/reports/质量分析报告_20261127-153000.pdf",
  "is_primary": true,
  "status": "ready"
}
```

- PDF 为主报告；PDF 渲染失败时只返回 Markdown，并把 Markdown 标为 `is_primary`；
- `kind`: `report`（PDF）/ `md`（Markdown）；
- 前端使用 `path` 调 `/download`，不要用绝对 URL 或 `window.open`；
- 配置在 `conf/report_config.json`：`enabled`、`min_answer_chars`、`trigger_keywords`、
  `pdf_enabled`、`pdf_timeout_s`、`pdf_format`、`pdf_margin_mm`。

---

## 10. 规范限与过程能力

> 与 `POST /api/v1/quality/fpy`（返回 SQL 文本）不同，这一组返回**算好的数字**。
> Cpk/Ppk 直接调 `skills/fmg-mes-spc-cpk` 的 `meslib.cpk()`，与技能同源。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/quality/specifications` | `table`/`keyword` 过滤的限值列表 |
| GET | `/api/v1/quality/specifications/coverage` | 数值列里已配限值的比例（按表） |
| GET | `/api/v1/quality/specifications/history` | 变更历史（who/when/before→after） |
| GET | `/api/v1/quality/specifications/{table}/{column}` | 单条 |
| POST | `/api/v1/quality/specifications` | `{table, column, lsl?, usl?, target?, unit?, note?}` |
| PUT | `/api/v1/quality/specifications/{table}/{column}` | 整体替换（`PUT` 语义） |
| DELETE | `/api/v1/quality/specifications/{table}/{column}` | 删除（仍留痕） |
| POST | `/api/v1/quality/capability` | 算 Cpk/Ppk，可 `group_by`，默认写快照 |
| GET | `/api/v1/quality/capability/dashboard` | 每列最新快照，Cpk 升序 |
| GET | `/api/v1/quality/capability/trend/{table}/{column}` | 历史快照（旧限值的点标 `spec_changed`） |
| GET/POST | `/api/v1/quality/spc/{table}/{column}` | I-MR 控制图 + 判异（超 3σ、连续 7 点同侧） |
| GET | `/api/v1/quality/spc/history/{table}/{column}` | 控制图历史 |
| GET | `/api/v1/quality/overview` | 覆盖率 + 能力 + 快照量 |
| POST | `/api/v1/quality/snapshots/purge` | 清理老快照（默认 `dry_run`） |

**算不出来不是错误**：以下都返回 HTTP 200 + `status`，便于前端画"暂无能力"而不是报错。

| status | 含义 |
|---|---|
| `spec_missing` | 没有规格限，先去配 |
| `insufficient_samples` | n < 2，标准差无定义（< 30 会额外给 warning） |
| `constant_column` | 标准差为 0 |
| `not_analyzable` | 列里没有可用数值 |
| `insufficient_history` | 趋势图还没快照 |

```bash
curl -s localhost:8021/api/v1/quality/specifications -H 'content-type: application/json' \
     -d '{"table":"Pack_BatteryScrew","column":"Torque","lsl":8,"usl":12,"unit":"N·m"}'
curl -s localhost:8021/api/v1/quality/capability -H 'content-type: application/json' \
     -d '{"table":"Pack_BatteryScrew","column":"Torque","start_time":"2026-01-01"}'
```

限值存在 `conf/spec_limits.json`（`revision` 单调递增），历史存
`conf/spec_limits_history.jsonl`，快照存 `data/store/service.sqlite3`。**MES 库始终只读。**

---

## 11. 用量与人效

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/usage/summary` | 次数/成功率/token/耗时 p95/分模型/分天 |
| GET | `/api/v1/usage/trend` | `granularity` ∈ `day`/`week`/`month`/`hour` |
| GET | `/api/v1/usage/requests` | 明细分页（`ok_only` / `failed_only`） |
| GET | `/api/v1/usage/pricing` | 单价表；没配就 `configured=false` 并给出 path |
| GET | `/api/v1/usage/cost` | 按模型估成本；单价为空时 `cost=null`（**不猜**） |
| POST | `/api/v1/usage/purge` | 清理老记录（默认 `dry_run`） |
| GET | `/api/v1/efficiency/summary` | 等效工时/价值/杠杆比（含 `assumptions`） |
| GET | `/api/v1/efficiency/threads` | 按会话的人效分布 |
| GET | `/api/v1/efficiency/hourly` | 24 小时分布（看班次） |

每次 `/chat/stream` 结束（含客户端断开、异常）都会往
`usage_events` 落一行；记账失败只打 warning，**绝不影响对话**。

> `saved_minutes` 是**估算**：成功请求数 × `minutes_saved_per_success` +
> 工具调用数 × `minutes_saved_per_tool_call`，系数在 `conf/efficiency_model.json`。
> 响应里必定带 `assumptions` —— 对外汇报时连口径一起给，否则这个数字经不起质询。

---

## 12. curl 速查

```bash
curl -s localhost:8021/health | jq
curl -s 'localhost:8021/api/v1/catalog/tables?prefix=Pack_' | jq '.data[0]'
curl -sN localhost:8021/chat/stream -H 'content-type: application/json' \
     -d '{"message":"你好","thread_id":"demo"}'

# 结构化取数（只读守卫 + 截断）/ 采样 / 导出
curl -s 'localhost:8021/api/v1/data/sample/Pack_BatteryScrew?n=5' | jq '.data.rows'
curl -s localhost:8021/api/v1/data/query -H 'content-type: application/json' \
     -d '{"sql":"SELECT TOP 3 name FROM sys.tables ORDER BY name"}' | jq '.data.rows'
curl -s localhost:8021/api/v1/data/export -H 'content-type: application/json' \
     -d '{"items":[{"table":"Pack_BatteryScrew","tag":"screw"}]}' | jq '.data.files'

# 工具层（原字典 / SQL 页面的能力仍从这里可达）
curl -s localhost:8021/api/v1/tools/list_mes_tables | jq '.data' | head -20
curl -s localhost:8021/api/v1/tools/run_readonly_sql -H 'content-type: application/json' \
     -d '{"sql":"SELECT TOP 3 name FROM sys.tables ORDER BY name","max_rows":3}' | jq -r '.data'

# 附件上传后带着问
curl -s -F 'files=@data/sample.csv' 'localhost:8021/api/v1/portal/upload?thread_id=demo' | jq '.data.saved'
curl -sN localhost:8021/chat/stream -H 'content-type: application/json' \
     -d '{"message":"这份数据里扭矩的Cpk是多少","thread_id":"demo"}'

# 用量
curl -s 'localhost:8021/api/v1/usage/summary?days=7' | jq '.data.totals'
curl -s 'localhost:8021/api/v1/efficiency/summary?days=7' | jq '.data | {saved_hours, leverage}'
```

---

## 13. 端点清单自检

`routes/api_v1/envelope.py` 里的 `REQUIRED_ENDPOINTS` 记录了全部 77 个
`/api/v1/*` 路径；`tests/test_routes_contract.py` 逐条比对 OpenAPI，
少一个或路径写错都会失败。新增接口时**同时**补这里和文档，否则契约测试会红。
