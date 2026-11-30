# 接口参考（自动生成）

> 本文件由 `tools/gen_api_docs.py` 从 FastAPI 的 OpenAPI **自动生成**，请勿手改。
> 改接口后执行 `python tools/gen_api_docs.py` 重新生成；
> `pytest tests/test_docs_in_sync.py` 会校验文档与代码是否一致。

- 服务版本：`0.1.0`
- 端点总数：**172**（其中 `/api/v1/*` 共 103 个）
- 机器可读版本：[`openapi.json`](openapi.json)（可导入 Postman / Apifox / `openapi-typescript`）
- 面向人的联调说明与示例：[`frontend-guide.md`](frontend-guide.md)

---

## 通用约定

### 统一信封

```json
{ "code": 0, "message": "ok", "data": { }, "meta": { } }
```

```json
{ "code": 40301, "message": "SQL 未通过只读守卫", "data": null,
  "error": { "code": 40301, "symbol": "SQL_FORBIDDEN",
             "message": "…", "hint": "…", "detail": "…" } }
```

**`code == 0` 一定有 `data`；失败时 `data` 恒为 `null`，错误只在 `error` 里。**
HTTP 状态码与 `code` 并存：前端判 `code` 就够，运维看状态码。

> 少数**裸对象**接口（`/health`、`/chat/health`、`/chat/sessions*`、`/`）不带信封，
> 已在各自小节标注；其余全部走信封。

### 错误码

| code | symbol | HTTP | 含义 |
|---|---|---|---|
| 40001 | `BAD_PARAM` | 400 | 参数缺失/类型不符、未知工具或实参、`keyword` 为空、业务前置条件不满足 |
| 40002 | `BAD_TIME_RANGE` | 400 | 时间不是 `YYYY-MM-DD` 或 `YYYY-MM-DD HH:MM:SS` |
| 40003 | `UNKNOWN_TABLE` | 400 | 表名不在数据字典里 |
| 40004 | `UNKNOWN_COLUMN` | 400 | 列名不在该表里 |
| 40005 | `UNKNOWN_SKILL` | 400 | 技能不存在 |
| 40006 | `UNKNOWN_SUBAGENT` | 400 | 子代理不存在 |
| 40101 | `UNAUTHORIZED` | 401 | 未认证（当前版本未启用鉴权，预留） |
| 40301 | `SQL_FORBIDDEN` | 403 | SQL 不是只读 SELECT、含写操作或危险关键字 |
| 40302 | `PATH_FORBIDDEN` | 403 | 下载路径越界（试图跳出允许的根目录） |
| 40401 | `NOT_FOUND` | 404 | 资源不存在：表/列/会话/批次/附件 |
| 40901 | `CONFLICT` | 409 | 资源冲突（同名重复创建） |
| 42201 | `UNPROCESSABLE` | 422 | SOP-only 技能被要求直接执行 |
| 42901 | `RATE_LIMITED` | 429 | 限流（预留） |
| 50001 | `INTERNAL` | 500 | 未捕获异常，日志里有堆栈 |
| 50101 | `NOT_IMPLEMENTED` | 501 | 依赖缺失（如未装 `python-multipart` 时的上传） |
| 50301 | `STORE_UNAVAILABLE` | 503 | 本地账本（`data/store/service.sqlite3`）不可写 |
| 50302 | `AGENT_UNAVAILABLE` | 503 | 未配置 LLM key，对话不可用（确定性接口不受影响） |

### 分页与截断

- 列表接口：`data` 是数组，总数/页码在 `meta`（`total`、`page`、`size`、`offset`）。
- 结果集接口：`data.rows` 是对象数组，`data.row_count` 是**真实返回行数**，
  `truncated=true` 表示「还有更多，但被 `max_rows` 截断了」。
- `max_rows` 默认 1000，上限 20000。

### 两种返回形态

| 形态 | 端点 | 前端怎么用 |
|---|---|---|
| **结构化 JSON** | `catalog` / `data` / `exports` / `quality` / `conversations` / `portal` / `usage` / `efficiency` | 直接绑表格、图表 |
| **Markdown 文本** | `analysis`（含 `/queries`、`/trace`、`/ddl`） | 用 `MarkdownView` 渲染，**不要**当数据解析 |

### 结果集（`data` 的标准形状）

```json
{ "columns": ["Torque", "Result"],
  "column_types": [{"name":"Torque","type":"number","nullable":true,"all_null":false},
                   {"name":"Result","type":"bool","nullable":false,"all_null":false}],
  "rows": [{"Torque": 9.98, "Result": true}],
  "row_count": 1, "truncated": false, "latency_ms": 12, "driver": "pymssql",
  "sql": "SELECT …" }
```

`type` 只有 `number / bool / str / array / object / null` 六种。
整列无值时 `type="null"` 且 `all_null=true` —— 「整列没值」和「整列是 0」必须能分开。

---

## 端点索引

| 分组 | 端点数 | 方法 |
|---|---|---|
| [系统](#system) | 7 | GET |
| [对话（SSE）](#chat) | 5 | GET、POST |
| [取数与画像](#data) | 6 | GET、POST |
| [表清单（JSON）](#catalog) | 1 | GET |
| [导出批次](#exports) | 5 | DELETE、GET、POST |
| [规范限与过程能力](#quality) | 42 | DELETE、GET、POST、PUT |
| [会话历史](#conversations) | 8 | DELETE、GET、POST、PUT |
| [附件](#portal) | 6 | DELETE、GET、POST |
| [用量](#usage) | 6 | GET、POST |
| [人效](#efficiency) | 3 | GET |
| [Agent 用量（长城同名）](#usage-v2) | 7 | GET |
| [AI 人效（长城同名）](#ai-efficiency) | 10 | GET |
| [产线实时](#live) | 2 | GET |
| [生产计划达成](#plan) | 3 | GET |
| [停机智能分析](#downtime) | 6 | GET、POST |
| [例行化巡检中心](#inspect) | 20 | GET、PATCH、POST |
| [分析 SQL 生成（Markdown）](#analysis) | 9 | GET、POST |
| [确定性工具](#tools) | 3 | GET、POST |
| [技能](#skills) | 2 | GET、POST |
| [产线时序](#ts) | 13 | GET |
| [OEE 与停机](#oee) | 7 | GET |

## 系统 `system`

<a id="system"></a>
健康检查、元信息、文件下载　（7 个端点）

#### `GET /api/v1/meta` · 服务元信息与能力边界

**成功** `200` · `data`：

> `{service, llm:{model,base_url,configured,temperature,max_tokens}, subagents, subagent_load_errors, tools, tables, endpoints}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/subagents` · 子代理清单（含工具与技能声明）

**成功** `200` · `data`：

> `list<{name, description, tools:[str], middleware:[str], skills:[str]}>` + `meta.total`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /download` · 下载输出目录内的文件（限定根目录）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `path` | query | string | 是 | — | 相对项目根或输出目录的路径 |

**成功** `200` · `data`：

> 文件流（`FileResponse`），根目录限定在 reports/output/uploads/data/tmp

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /health` · 健康检查（deep=1 时探活 LLM 与数据库）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `deep` | query | integer | 否 | `0` | — |

**成功** `200` · `data`：

> **裸对象，无信封** `{ok, service, time, uptime_s, agent:{ready}, llm:{model,configured}, db:{server,port,user,database,schema,configured,password_source}, skills, cache:{entries,live}}`；`deep=1` 时 `db.probe` 带探活结果

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /meta` · 服务元信息

**成功** `200` · `data`：

> **历史别名**（建议改用 `/api/v1/meta`）`{service, llm, subagents, subagent_load_errors, tools, tables, endpoints}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /skills` · 技能清单

**成功** `200` · `data`：

> **历史别名**（建议改用 `/api/v1/skills`，那里返回数组）`{total, executable, items:[{name, executable, entry, description}]}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /subagents` · 子代理清单

**成功** `200` · `data`：

> **历史别名**（建议改用 `/api/v1/subagents`，那里返回数组）`{total, items:[{name, description, tools, middleware, skills}]}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

---

## 对话（SSE） `chat`

<a id="chat"></a>
流式问答与会话记录　（5 个端点）

#### `POST /chat` · 非流式对话（调试用，长任务仍建议用 SSE）

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `message` | string | 否 | `""` | 用户问题；允许为空（只发附件时由服务端补默认问句） |
| `thread_id` | string | 否 | `default` | 会话 id，传相同值可续聊 |
| `history` | array<object> | 否 | — | 额外的历史消息（一般不传，服务端有落盘） |
| `attachments` | array<string> | 否 | — | 已上传附件的 file_id 或旧版 stored_name（单轮最多 20 个）；留空则注入本会话最近附件的摘要 |

**成功** `200` · `data`：

> `{thread_id, text, usage, elapsed_ms, attachments:[附件 DTO], artifacts:[报告产物], report_warning}`（非流式，调试用）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /chat/health` · 对话子服务状态

**成功** `200` · `data`：

> `{ready, model, error, sessions}`（**裸对象，无信封**）；`ready=false` 不影喍其他接口

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /chat/sessions` · 会话列表（最近在前）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `limit` | query | integer | 否 | `50` | — |

**成功** `200` · `data`：

> `{total, items:[{thread_id, records, bytes, updated_at}]}`（**裸对象**）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /chat/sessions/{thread_id}` · 单个会话的历史记录

> 比 `/api/v1/conversations/{thread_id}` 更底层（原始 JSONL 行）；前端渲染对话优先用后者。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `thread_id` | path | string | 是 | — | — |
| `limit` | query | integer | 否 | `200` | — |

**成功** `200` · `data`：

> `{thread_id, records:[原始 JSONL 行]}`（**裸对象**）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /chat/stream` · SSE 流式对话

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `message` | string | 否 | `""` | 用户问题；允许为空（只发附件时由服务端补默认问句） |
| `thread_id` | string | 否 | `default` | 会话 id，传相同值可续聊 |
| `history` | array<object> | 否 | — | 额外的历史消息（一般不传，服务端有落盘） |
| `attachments` | array<string> | 否 | — | 已上传附件的 file_id 或旧版 stored_name（单轮最多 20 个）；留空则注入本会话最近附件的摘要 |

**成功** `200` · `data`：

> `text/event-stream`：每条 `data: {type, …}`，事件类型见《前端对接指南》§5

**失败**：`503 · 50302` 未配 LLM key（流内以 `error` 事件下发）

---

## 取数与画像 `data`

<a id="data"></a>
只读取数、批量执行、列画像、采样、单表导出　（6 个端点）

#### `POST /api/v1/data/bundle` · 调用生成器（或直接给语句）并执行，返回多段结果

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `tool` | string | 否 | `""` | build_* 生成器名，如 build_glue_query |
| `args` | object | 否 | — | 透传给生成器的参数 |
| `sqls` | array<string> | 否 | — | 直接给语句列表（与 tool 二选一） |
| `max_rows` | integer | 否 | `1000` | 每条语句最多返回行数 |
| `stop_on_error` | boolean | 否 | `false` | True 则首条失败即停（默认逐条容错） |

**成功** `200` · `data`：

> `{statements:[结果集 | {index, ok:false, sql, error}], statement_count, ok_count, failed_count, total_rows, elapsed_ms}`

**失败**：`400 · 40001` 既没给 `tool` 也没给 `sqls`

#### `POST /api/v1/data/export` · 一条 SQL 导出一份 CSV（便捷入口）

单文件的导出。要一次导多份请用 ``POST /api/v1/exports``（带 manifest）。

> 落盘在 `data/exports/<批次>/`，返回的 `download_url` 可直接拼到后端地址后下载。

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `sql` | string | 是 | — | 单条只读 SELECT |
| `tag` | string | 否 | `""` | 批次标签，会进目录名 |
| `filename` | string | 否 | `""` | CSV 文件名（不含扩展名） |
| `max_rows` | integer | 否 | `20000` | 最多导出多少行 |

**成功** `200` · `data`：

> 导出条目 `{name, csv, rows, columns, column_names, bytes, sha256, table, generated_at, truncated, download_url, path}` + `meta.batch`

**失败**：`403 · 40301` SQL 未通过只读守卫；`400 · 40001` 语句执行失败

#### `GET /api/v1/data/health` · 数据库可用性（不含口令）

驱动是否装好、口令是否配置、连不上时为什么。

与 ``/health?deep=1`` 的区别：这里**不做实际连接**，只回答「配置层面能否连」，
所以它可以被前端频繁轮询而不会打库。

**成功** `200` · `data`：

> `{configured, drivers:[str], reason, config:{server,port,user,database,schema,connection,timeout}}`（**不含口令**）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/v1/data/profile` · 逐列画像（非空率/去重数/常量列/数值范围）

回答「这张表里到底有没有数据」。

``constant_columns`` 与 ``all_null_columns`` 要显式看 —— 它们代表数据源根本
没采集，而不是真实的 0。

> 画像会**全量取数**（默认 `max_rows=20000`），对大表请先用 `where` 收窄。

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `sql` | string | 是 | — | 单条 SELECT / WITH |
| `max_rows` | integer | 否 | `20000` | 画像需要全量，默认放到上限 |
| `top_values` | integer | 否 | `5` | 每个列返回多少个取值样本 |

**成功** `200` · `data`：

> `{row_count, truncated, latency_ms, driver, columns:[{column, non_null, null_ratio, distinct, constant, all_null, top_values, min, max, mean}], constant_columns, all_null_columns, sql}`

**失败**：`403 · 40301`；`400 · 40001` SQL 执行失败

#### `POST /api/v1/data/query` · 执行只读 SELECT，返回结构化结果

> 只允许单条 `SELECT`/`WITH`；`max_rows` 上限 20000，超出截断并置 `truncated=true`。

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `sql` | string | 是 | — | 单条 SELECT / WITH（只读守卫会校验） |
| `max_rows` | integer | 否 | `1000` | 最多返回行数（超出会截断并置 truncated=true） |
| `title` | string | 否 | `""` | 给结果起个名字，回传给前端做标题 |

**成功** `200` · `data`：

> 结果集 `{columns, column_types, rows, row_count, truncated, latency_ms, driver, title, warnings, sql}` + `meta{row_count,truncated}`

**失败**：`403 · 40301` 写操作/危险关键字；`400 · 40001` 表列不存在（`error.hint` 指路 catalog）

#### `GET /api/v1/data/sample/{table}` · 取样本行 + 列元信息

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `table` | path | string | 是 | — | — |
| `n` | query | integer | 否 | `20` | 返回行数 |
| `order_by` | query | string | 否 | `""` | 排序子句，如 CreateTime DESC |

**成功** `200` · `data`：

> 结果集 + `table_meta:{table, comment, domain, business_key, primary_keys, column_count}`

**失败**：`400 · 40003` 表名不在字典里

---

## 表清单（JSON） `catalog`

<a id="catalog"></a>
结构化表清单；质量中心用它挑表　（1 个端点）

#### `GET /api/v1/catalog/tables` · 列出全部表（结构化，供选表用）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `prefix` | query | string | 否 | `""` | 表名前缀，如 Pack_ |
| `domain` | query | string | 否 | `""` | 业务域，如 Pack / Module / LOG |
| `keyword` | query | string | 否 | `""` | 表名或表注释关键词 |

**成功** `200` · `data`：

> `list<{table, comment, domain, domain_label, column_count, primary_keys, business_key, is_log}>` + `meta{total,prefix,domain,keyword}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

---

## 导出批次 `exports`

<a id="exports"></a>
CSV 批次的查询与下载　（5 个端点）

#### `GET /api/v1/exports` · 列出导出批次（最新在前）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `limit` | query | integer | 否 | `50` | — |

**成功** `200` · `data`：

> `list<{batch, tag, created_at, file_count, total_rows, total_bytes, legacy, dir}>` + `meta.total`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/v1/exports` · 创建导出批次（每项一份 CSV）

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `items[]` | object | 是 | — | 要导出的项，每项一份 CSV |
| `items[].name` | string | 否 | `""` | 文件名（不含扩展名），留空则按 SQL 推导 |
| `items[].sql` | string | 否 | `""` | 单条只读 SELECT |
| `items[].tool` | string | 否 | `""` | 或给 build_* 生成器名（取它生成的第一条 SQL） |
| `items[].args` | object | 否 | — | 透传给生成器的参数 |
| `items[].max_rows` | integer | 否 | `20000` | 该项最多导出多少行 |
| `items[].table` | string | 否 | `""` | 仅用于元信息标注 |
| `tag` | string | 否 | `""` | 批次标签，会进目录名，如 涂胶分析 |

**成功** `200` · `data`：

> 批次 `{batch, tag, created_at, dir, file_count, failed_count, total_rows, files:[导出条目], failed:[{name, sql, error}]}`

**失败**：`400 · 40001` 每一项都失败

#### `DELETE /api/v1/exports/{batch}` · 删除整个批次

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `batch` | path | string | 是 | — | — |

**成功** `200` · `data`：

> `{batch, deleted_files, freed_bytes, deleted_at}`

**失败**：`404 · 40401` 批次不存在

#### `GET /api/v1/exports/{batch}` · 单批次清单（文件/行数/sha256/下载链接）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `batch` | path | string | 是 | — | — |

**成功** `200` · `data`：

> 单批次清单（同上，含 `files:[导出条目]` 与 `dir`）

**失败**：`404 · 40401` 批次不存在

#### `GET /api/v1/exports/{batch}/files/{filename}` · 下载批次内的文件

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `batch` | path | string | 是 | — | — |
| `filename` | path | string | 是 | — | — |

**成功** `200` · `data`：

> 文件流 `text/csv`，带 `Content-Disposition`（文件名可能是中文）

**失败**：`404 · 40401`；`403 · 40302` 路径越界

---

## 规范限与过程能力 `quality`

<a id="quality"></a>
Cpk/Ppk、SPC 控制图、规格覆盖率　（42 个端点）

#### `POST /api/quality/capability/calculate-all` · Capability Calculate All

全量重算。逐点位算，把一个点位算炸了不影响其它点位。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device` | query | string | 否 | `""` | — |
| `index_type` | query | string | 否 | `CPK` | — |
| `phase` | query | string | 否 | `current` | — |
| `window` | query | string | 否 | `-30d` | — |
| `persist` | query | string | 否 | `""` | — |
| `only_configured` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{success, index_type, phase, window, items:[{device_id,metric_field,status,cpk_value,cp_value,ppk_value,n}], total, errors:[{device_id,param,error}]}` —— 逐点位算，**一个点位炸了不影响其它点位**（进 `errors`）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/quality/capability/calculate/{device_id}/{metric}` · Capability Calculate

参数全在 query 上（长城前端契约）。``material_batch``/``operator_id`` 只做留痕。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `metric` | path | string | 是 | — | — |
| `index_type` | query | string | 否 | `CPK` | — |
| `phase` | query | string | 否 | `current` | — |
| `window` | query | string | 否 | `""` | — |
| `start` | query | string | 否 | `""` | — |
| `end` | query | string | 否 | `""` | — |
| `persist` | query | string | 否 | `""` | — |
| `material_batch` | query | string | 否 | `""` | — |
| `operator_id` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> 同上（算完默认 `persist=true` 落一条快照）；`material_batch`/`operator_id` 只做留痕，会原样回显

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/capability/dashboard` · Capability Dashboard

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device` | query | string | 否 | `""` | — |
| `index_type` | query | string | 否 | `CPK` | — |
| `phase` | query | string | 否 | `current` | — |
| `include_missing` | query | string | 否 | `true` | — |

**成功** `200` · `data`：

> `{success, index_type, phase, items:[{device_id,metric_field,cpk_value,capability_level,capability_level_label,sample_size,status,spec_source,…}], total, status_counts:{<status>:n}, snapshot_count}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/capability/distribution/{device_id}/{metric}` · Capability Distribution

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `metric` | path | string | 是 | — | — |
| `window` | query | string | 否 | `-30d` | — |
| `bins` | query | integer \| null | 否 | — | — |
| `start` | query | string | 否 | `""` | — |
| `end` | query | string | 否 | `""` | — |
| `index_type` | query | string | 否 | `CPK` | — |

**成功** `200` · `data`：

> `{success, device_id, metric_field, index_type, status, window:{start,end,n,window_fallback}, spec:{…}, distribution:{histogram,fit,normality,stats}, capability:{cp,cpk,cpu,cpl,pp,ppk,ppu,ppl,cpm,cm,cmk,mean,sigma_short,sigma_long,sigma_mr,sigma_method_short,sigma_method_long,sigma_degraded,sigma_note,subgroup_size,n_subgroups,n,level,level_label,grade,computable,caveats,checks,confidence,short_term,status,cmk_acceptance,cmk_verdict,verdict_allowed}, lsl, usl, target}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/capability/index/{device_id}/{metric}` · Capability Index

``calculate=0`` 时只读快照，不重算 —— 列表页首屏靠它提速。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `metric` | path | string | 是 | — | — |
| `index_type` | query | string | 否 | `CPK` | — |
| `phase` | query | string | 否 | `current` | — |
| `calculate` | query | string | 否 | `""` | — |
| `persist` | query | string | 否 | `""` | — |
| `window` | query | string | 否 | `""` | — |
| `start` | query | string | 否 | `""` | — |
| `end` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{success, device_id, param, metric_field, table, column, index_type, phase, status, cp_value, cpk_value, cpu_value, cpl_value, pp_value, ppk_value, cpm_value, cm_value, cmk_value, mean_value, sigma_value, sigma_short, sigma_long, sigma_method, lsl, usl, target, spec_source, spec_has_spec, limit_class, limit_class_label, acceptance_allowed, capability_level, capability_level_label, sample_size, window_start, window_end, reference_only, suggested_limits:{lsl,usl,target,basis,acceptance_allowed,note}, caveats:[str], note}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/capability/point-profile/{device_id}/{metric}` · Capability Point Profile

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `metric` | path | string | 是 | — | — |
| `window` | query | string | 否 | `-30d` | — |
| `start` | query | string | 否 | `""` | — |
| `stop` | query | string | 否 | `""` | — |
| `bins` | query | integer \| null | 否 | — | — |
| `with_series` | query | string | 否 | `true` | — |
| `series_limit` | query | integer | 否 | `500` | — |
| `index_types` | query | string | 否 | `CPK,CMK` | — |
| `persist` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{success, device_id, param, metric_field, point:{…点位对象}, window:{…}, spec, requirement:{…}, capability:{…}, capability_cmk:{…}, distribution:{…}, control_limits:{…}, out_of_spec:{…}, suggested_limits:{…}, series:[{t,v}], series_stride, notes:[str], violations:[str]}` —— 单点位的「一页看全」聚合（过程控制页的详情抽屉用）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/capability/trend/{device_id}/{metric}` · Capability Trend

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `metric` | path | string | 是 | — | — |
| `index_type` | query | string | 否 | `CPK` | — |
| `phase` | query | string | 否 | `current` | — |
| `start` | query | string | 否 | `""` | — |
| `end` | query | string | 否 | `""` | — |
| `limit` | query | integer | 否 | `100` | — |

**成功** `200` · `data`：

> `{success, device_id, metric_field, index_type, phase, points:[{at,cpk_value,…}], items:[{…快照行}], total, start, stop}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/overview` · Overview

产线级质量概览（首页卡片 + 质量中心头部）。

**成功** `200` · `data`：

> `{success, line:{…}, device_count, point_count, analyzable_point_count, spec_configured, spec_coverage, devices:[{device_id,device_name,point_count,analyzable_point_count,spec_configured,spec_coverage,…}], capability_snapshot_count, note}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/quality/spc/calculate/{device_id}/{metric}` · Spc Calculate

注意：参数全在 **query** 上 —— 长城前端就是这么调的，别改成 body。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `metric` | path | string | 是 | — | — |
| `chart_type` | query | string | 否 | `I-MR` | — |
| `k` | query | number | 否 | `3.0` | — |
| `start` | query | string | 否 | `""` | — |
| `end` | query | string | 否 | `""` | — |
| `save` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> 与 `GET …/chart-data` 同形（多一层 `persisted`），参数走 **query**：`chart_type` / `window` / `start` / `end` / `persist`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/spc/chart-data/{device_id}/{metric}` · Spc Chart Data

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `metric` | path | string | 是 | — | — |
| `chart_type` | query | string | 否 | `I-MR` | — |
| `k` | query | number | 否 | `3.0` | — |
| `start` | query | string | 否 | `""` | — |
| `end` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{success, device_id, param, metric_field, chart_type, chart_kind, source, window:{start,end,n}, n, n_raw, subgroup_size, acf1, center, cl, sigma, sigma_method, mr_bar, ucl, lcl, k, lsl, usl, target, spec:{…}, points:[{…}], violations:[{code,name,index,at,value,severity,description,hint}], violation_count, status, caveats:[str]}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/spc/control-limits/{device_id}/{metric}` · Spc Control Limits

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `metric` | path | string | 是 | — | — |
| `source` | query | string | 否 | `calculated` | calculated=现算；history=读上次存下的 |
| `chart_type` | query | string | 否 | `I-MR` | — |
| `k` | query | number | 否 | `3.0` | — |
| `start` | query | string | 否 | `""` | — |
| `end` | query | string | 否 | `""` | — |
| `save` | query | string | 否 | `""` | — |
| `with_violations` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> 同上但 `violations` 恒为 `[]` —— 只算控制限、不做判异（图上画中心线和 UCL/LCL 用）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/spc/describe/{device_id}/{metric}` · Spc Describe

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `metric` | path | string | 是 | — | — |
| `start` | query | string | 否 | `""` | — |
| `end` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{success, device_id, param, metric_field, table, column, unit, status, n, window:{…}, requirement:{lsl,usl,target,has_spec,has_both_limits,has_target,limit_class,limit_class_label,requires_review,acceptance_allowed,unit}, stats:{…同 samples 的 summary}}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/spc/history/{device_id}/{metric}` · Spc History

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `metric` | path | string | 是 | — | — |
| `chart_type` | query | string | 否 | `""` | — |
| `limit` | query | integer | 否 | `50` | — |

**成功** `200` · `data`：

> `{success, device_id, metric_field, items:[{…一次判异计算的留痕}], total}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/spc/rules` · Spc Rules Catalog

**成功** `200` · `data`：

> `{success, chart_types:[{key,label,description}], sigma_method, items:[{code,name,short,description,chart_types,severity}], total}`（判异规则目录：`WE1…WE8` + `B1…B4`）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/specifications` · List Specifications

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device` | query | string | 否 | `""` | 按设备过滤，如 C0700A |
| `param` | query | string | 否 | `""` | 按点位名过滤 |
| `enabled_only` | query | string | 否 | `""` | 只看启用的 |
| `keyword` | query | string | 否 | `""` | 模糊搜索 |
| `page` | query | integer | 否 | `1` | — |
| `page_size` | query | integer | 否 | `20` | — |

**成功** `200` · `data`：

> `{items:[{device_id,param,metric_field,property_name,table,column,lsl,usl,target,unit,enabled,limit_class,limit_class_label,requires_review,acceptance_allowed,has_spec,has_both_limits,source,source_type,remark,material_batch,drawing_no,note,revision,updated_at}], total, page, page_size, total_pages, revision}`；`revision` 是**整表修订号**，任何写操作 +1（前端据此判断要不要重拉）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/quality/specifications` · Create Specification

**成功** `200` · `data`：

> `{item:{…同规范限记录}, revision, action:create|update, before}`；`before=null` 表示新建

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/quality/specifications/bootstrap` · Spec Bootstrap

派生试运行限。``dry_run`` 缺省为 **true** —— 必须先看清再落库。

**成功** `200` · `data`：

> **默认 `dry_run=true`**，只预览不落库：`{dry_run, candidates:[{device_id,metric_field,lsl,usl,target,sample_size,basis,note}], total, applied, revision, note}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/specifications/coverage` · Spec Coverage

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device` | query | string | 否 | `""` | 按设备过滤 |

**成功** `200` · `data`：

> `{success, devices:[{device_id,device_name,point_count,analyzable_point_count,spec_configured,spec_coverage,limit_class_counts}], totals:{…}}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `DELETE /api/quality/specifications/{device_id}/{metric}` · Delete Specification

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `metric` | path | string | 是 | — | — |

**成功** `200` · `data`：

> `{deleted:{…被删掉的记录}|null, revision}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/specifications/{device_id}/{metric}` · Get Specification

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `metric` | path | string | 是 | — | — |
| `raw` | query | string | 否 | `""` | raw=1 时只回限值字段 |

**成功** `200` · `data`：

> 规范限记录（形状同 `GET /api/quality/specifications` 的 `items[]`）；`raw=1` 时只回 `{device_id,metric_field,lsl,usl,target,unit,enabled,limit_class}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `PUT /api/quality/specifications/{device_id}/{metric}` · Update Specification

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `metric` | path | string | 是 | — | — |

**成功** `200` · `data`：

> `{item:{…}, revision, action:update|create, before:{…}|null}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/quality/storage` · Storage

数据落盘位置 —— 前端「数据底座」页面展示用，同时是运维排障入口。

**成功** `200` · `data`：

> `{success, spec_ledger:{path,exists,size_bytes,revision,rows}, snapshots:{path,rows,latest}, device_map:{path,devices,points}}` —— 「数据底座」页用它展示账本落盘情况

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/v1/quality/capability` · 计算过程能力（Cpk/Ppk），并写快照

> **算不出来不是错误**：`status` 为 `spec_missing`/`insufficient_samples`/`constant_column`/`not_analyzable` 时仍是 HTTP 200，前端画「暂无能力」而不是弹错误。

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `table` | string | 是 | — | — |
| `column` | string | 是 | — | — |
| `lsl` | number \| null | 否 | — | 不传则用规范限账本里的值 |
| `usl` | number \| null | 否 | — | — |
| `target` | number \| null | 否 | — | — |
| `group_by` | string | 否 | `""` | 逗号分隔的分组列，如 StationCode,EquipmentCode |
| `where` | string | 否 | `""` | 附加过滤条件（只允许单条 SELECT 内的表达式） |
| `start_time` | string | 否 | `""` | — |
| `end_time` | string | 否 | `""` | — |
| `max_rows` | integer | 否 | `5000` | — |
| `persist` | boolean | 否 | `true` | 是否写入能力快照（趋势图数据来源） |

**成功** `200` · `data`：

> `{table, column, status, spec:{lsl,usl,target,source,revision,unit,note}, overall:{n,mean,min,max,stdev,pstdev,cp,cpk,pp,ppk,ooc,ooc_ppm,grade,advice,cpk_ppk_gap,warnings}, groups:[…], group_by, row_count, truncated, driver, sql, message}` + `meta.status`

**失败**：`400 · 40003/40004` 表或列不存在；`400 · 40001` 未配限值且请求也没给

#### `GET /api/v1/quality/capability/dashboard` · 能力看板（每列最新快照，Cpk 升序）

> `data` 是数组，`meta.weakest` 是 Cpk 最低的几条，用于「先治哪个」卡片。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `limit` | query | integer | 否 | `100` | — |

**成功** `200` · `data`：

> `list<能力快照>` + `meta{total,page,size,weakest,snapshots}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/quality/capability/trend/{table}/{column}` · 能力趋势（读快照，不重算）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `table` | path | string | 是 | — | — |
| `column` | path | string | 是 | — | — |
| `limit` | query | integer | 否 | `100` | — |

**成功** `200` · `data`：

> `{table, column, status, message, points:[{at, n, cpk, ppk, spec_changed, …}], count, stale_points, current_spec, note}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/quality/ops/eol` · EOL 终检：首测/最终/复测/NG 测试项

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `window` | query | string | 否 | `-30d` | — |
| `start` | query | string | 否 | `""` | — |
| `stop` | query | string | 否 | `""` | — |
| `station` | query | string | 否 | `""` | — |
| `product` | query | string | 否 | `""` | — |
| `work_order` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{window, filters, kpis:{tests,packs,firstOk,firstNg,finalOk,finalNg,retestPacks,ngTests,fpy,finalYield,retestRate}, trend:[…], ngByProgram:[…], ngByProduct:[…], ngByWorkOrder:[…], recentNg:[…], recovery, quality}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/quality/ops/glue` · 涂胶：参数分布 + 规格限错配提示

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `window` | query | string | 否 | `-30d` | — |
| `start` | query | string | 否 | `""` | — |
| `stop` | query | string | 否 | `""` | — |
| `station` | query | string | 否 | `""` | — |
| `product` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{window, filters, kpis, parameters:{GlueVolume,GlueWidth,GlueRatio,GlueSpeed}, byStation:[…], specChecks:[…], specMismatch, quality}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/quality/ops/overview` · 质量运营总览（EOL/拧紧/焊接/涂胶头部 KPI）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `window` | query | string | 否 | `-30d` | 相对时间窗，如 -30d |
| `start` | query | string | 否 | `""` | — |
| `stop` | query | string | 否 | `""` | — |
| `station` | query | string | 否 | `""` | — |
| `product` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{window, eol:{packs,fpy,finalYield,retestRate,firstNg}, screw:{points,pointFirstPass,pointFinalPass,packFirstPass,firstNgPacks}, welding:{packs,pointNgRate,finalNgPackRate,finalNgPacks}, glue:{packs,ngRate,specMismatch}, quality:{empty}}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/quality/ops/screw` · 拧紧：首测/末次/重试/位置 Pareto

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `window` | query | string | 否 | `-30d` | — |
| `start` | query | string | 否 | `""` | — |
| `stop` | query | string | 否 | `""` | — |
| `station` | query | string | 否 | `""` | — |
| `product` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{window, filters, kpis:{rows,packs,positions,ngRows,points,firstNgPoints,finalNgPoints,firstNgPacks,finalNgPacks,pointFirstPass,pointFinalPass,packFirstPass}, byStation:[…], byPosition:[…], retryDistribution:[…], parameterStats:{ok,ng}, quality}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/quality/ops/welding` · 焊接：检测 NG + 参数-质量关联

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `window` | query | string | 否 | `-30d` | — |
| `start` | query | string | 否 | `""` | — |
| `stop` | query | string | 否 | `""` | — |
| `station` | query | string | 否 | `""` | — |
| `product` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{window, filters, kpis:{tests,packs,ok,ng,unknown,points,finalNgPoints,firstNgPacks,finalNgPacks,pointNgRate,finalNgPackRate}, parameterStats:{outerPower,defocus,speed,gasFlow}, riskPacks:[…], coverage, quality}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/quality/overview` · 质量总览（规格覆盖 + 能力 + 快照量）

**成功** `200` · `data`：

> `{generated_at, spec:{items,revision,numeric_columns,covered,ratio}, capability:{snapshots,columns_tracked,columns_ok,weakest}, uncovered_tables:[…]}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/v1/quality/snapshots/purge` · 清理老快照（默认 dry_run）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `days` | query | integer | 否 | `180` | — |
| `dry_run` | query | boolean | 否 | `true` | — |

**成功** `200` · `data`：

> `{keep_days, cutoff, dry_run, candidates, deleted}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/quality/spc/history/{table}/{column}` · 控制图历史快照（等同趋势接口）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `table` | path | string | 是 | — | — |
| `column` | path | string | 是 | — | — |
| `limit` | query | integer | 否 | `100` | — |

**成功** `200` · `data`：

> 控制图历史快照（结构与能力趋势一致）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/quality/spc/{table}/{column}` · I-MR 控制图（含判异）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `table` | path | string | 是 | — | — |
| `column` | path | string | 是 | — | — |
| `where` | query | string | 否 | `""` | — |
| `start_time` | query | string | 否 | `""` | — |
| `end_time` | query | string | 否 | `""` | — |
| `max_rows` | query | integer | 否 | `2000` | — |

**成功** `200` · `data`：

> `{table, column, chart:"I-MR", status, message, n, center, sigma, mr_bar, ucl, lcl, points:[{index,value,ts,mr}], violations:[…], violation_count, row_count, truncated, sql}`

**失败**：`400 · 40003/40004`；无数据时返回 200 + `status=not_analyzable`

#### `POST /api/v1/quality/spc/{table}/{column}` · I-MR 控制图（条件较长时用 POST）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `table` | path | string | 是 | — | — |
| `column` | path | string | 是 | — | — |

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `table` | string | 是 | — | — |
| `column` | string | 是 | — | — |
| `where` | string | 否 | `""` | — |
| `start_time` | string | 否 | `""` | — |
| `end_time` | string | 否 | `""` | — |
| `max_rows` | integer | 否 | `2000` | — |

**成功** `200` · `data`：

> 同 `GET` 版（条件放在请求体里）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/quality/specifications` · 规范限列表（可按表/关键词过滤）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `table` | query | string | 否 | `""` | — |
| `keyword` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `list<{table, column, lsl, usl, target, unit, note, source, updated_at}>` + `meta{total,revision,updated_at,path}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/v1/quality/specifications` · 新增/覆盖一条规范限

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `table` | string | 是 | — | — |
| `column` | string | 是 | — | — |
| `lsl` | number \| null | 否 | — | 下限，单侧规格可只给 usl |
| `usl` | number \| null | 否 | — | 上限 |
| `target` | number \| null | 否 | — | — |
| `unit` | string | 否 | `""` | — |
| `note` | string | 否 | `""` | 限值出处，如「工艺卡 QG-2026-11」 |

**成功** `200` · `data`：

> `{item:{…}, revision, action, before}`

**失败**：`400 · 40001` 上下限都为空 / `lsl>=usl` / `target` 不在区间内

#### `GET /api/v1/quality/specifications/coverage` · 规格覆盖率（数值列里有多少已配限值）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `table` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{tables:[{table, comment, numeric_columns, covered, ratio, missing_columns}], table_count, numeric_columns, covered, ratio, spec_items, revision}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/quality/specifications/history` · 限值变更历史（新→旧）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `table` | query | string | 否 | `""` | — |
| `column` | query | string | 否 | `""` | — |
| `limit` | query | integer | 否 | `100` | — |

**成功** `200` · `data`：

> `list<{revision, action, table, column, at, source, before, after}>` + `meta{total,page,size,revision,path}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `DELETE /api/v1/quality/specifications/{table}/{column}` · 删除一条规范限（留痕）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `table` | path | string | 是 | — | — |
| `column` | path | string | 是 | — | — |

**成功** `200` · `data`：

> `{item, revision, action:"delete", before}`

**失败**：`404 · 40401`

#### `GET /api/v1/quality/specifications/{table}/{column}` · 单条规范限

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `table` | path | string | 是 | — | — |
| `column` | path | string | 是 | — | — |

**成功** `200` · `data`：

> 单条规范限（同列表项）

**失败**：`404 · 40401` 没配过限值

#### `PUT /api/v1/quality/specifications/{table}/{column}` · 修改一条规范限（留痕）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `table` | path | string | 是 | — | — |
| `column` | path | string | 是 | — | — |

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `lsl` | number \| null | 否 | — | — |
| `usl` | number \| null | 否 | — | — |
| `target` | number \| null | 否 | — | — |
| `unit` | string | 否 | `""` | — |
| `note` | string | 否 | `""` | — |
| `source` | string | 否 | `manual` | — |

**成功** `200` · `data`：

> `{item:{…}, revision, action, before}`

**失败**：`400 · 40001`；`404 · 40401` 原来没配过

---

## 会话历史 `conversations`

<a id="conversations"></a>
列表、详情、重命名、导出、删除　（8 个端点）

#### `GET /api/v1/conversations` · 会话列表（标题/预览/轮数/附件数）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `limit` | query | integer | 否 | `50` | — |
| `offset` | query | integer | 否 | `0` | — |

**成功** `200` · `data`：

> `list<{thread_id, title, title_source, preview, last_role, turns, messages, bytes, attachments, updated_at}>` + `meta{total,page,size,offset}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/v1/conversations/batch-delete` · 批量删除会话

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `thread_ids` | array<string> | 是 | — | — |

**成功** `200` · `data`：

> `{deleted:[thread_id], missing:[thread_id], count}`

**失败**：`422 · 40001` `thread_ids` 为空

#### `DELETE /api/v1/conversations/{thread_id}` · 删除会话历史（附件另计）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `thread_id` | path | string | 是 | — | — |

**成功** `200` · `data`：

> `{thread_id, deleted}`

**失败**：`404 · 40401`

#### `GET /api/v1/conversations/{thread_id}` · 会话消息（时间正序，可分页）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `thread_id` | path | string | 是 | — | — |
| `limit` | query | integer | 否 | `200` | — |
| `offset` | query | integer | 否 | `0` | — |

**成功** `200` · `data`：

> `{thread_id, messages:[{ts, role, content, failed, extras}], count, total, limit, offset, turns, answers, failed_answers, attachments, attachment_bytes, created_at, updated_at}`

**失败**：`404 · 40401` 会话不存在

#### `PUT /api/v1/conversations/{thread_id}` · 重命名会话（存 sidecar，不改 jsonl）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `thread_id` | path | string | 是 | — | — |

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `title` | string | 否 | `""` | 空字符串 = 恢复自动取首句 |

**成功** `200` · `data`：

> `{thread_id, title, title_source}`（`title_source` 为 `user`/`auto`；传空串 = 恢复自动取首句）

**失败**：`404 · 40401` 会话未命名前不能改名

#### `GET /api/v1/conversations/{thread_id}/export` · 导出为 Markdown

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `thread_id` | path | string | 是 | — | — |

**成功** `200` · `data`：

> `{thread_id, markdown, chars, filename, stats:{…}}` + `meta{thread_id,chars}`

**失败**：`404 · 40401`

#### `GET /api/v1/conversations/{thread_id}/stats` · 会话统计（轮数/附件/时间范围）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `thread_id` | path | string | 是 | — | — |

**成功** `200` · `data`：

> `{thread_id, turns, messages, answers, failed_answers, attachments, attachment_bytes, created_at, updated_at}`

**失败**：`404 · 40401`

#### `GET /api/v1/conversations/{thread_id}/trace` · 会话执行过程（每轮的模型/工具/子代理步骤）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `thread_id` | path | string | 是 | — | — |
| `limit` | query | integer | 否 | `50` | 取最近多少轮（有轨迹的答复） |

**成功** `200` · `data`：

> `{thread_id, count, turns:[{ts, question, failed, ok, version, model, elapsed_ms, chars, usage:{input_tokens,output_tokens,total_tokens}, error:{code,message,hint}|null, heartbeats, truncated, steps:[{step_id, kind:llm|tool|subagent, label, name, node, state:running|done, start_ms, duration_ms, args, preview, ok, interrupted}]}]}` + `meta{thread_id,turns}`

**失败**：`404 · 40401` 会话不存在；老会话无轨迹时返回 `count=0`（不是错）

---

## 附件 `portal`

<a id="portal"></a>
上传、限额、列表、下载、清理　（6 个端点）

#### `GET /api/v1/portal/files` · 附件列表（按会话，或全部）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `thread_id` | query | string | 否 | `""` | — |
| `limit` | query | integer | 否 | `200` | — |

**成功** `200` · `data`：

> `list<附件记录>` + `meta{total,thread_id,total_bytes}`；记录含 `{file_id, name, stored_name, kind, format, mime, size, bytes, sha256, status, parseStatus, pages, sheets, rows, chars, summaryLine, summary, error, previewUrl, created_at, path}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `DELETE /api/v1/portal/files/{thread_id}/{stored_name}` · 删除附件

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `thread_id` | path | string | 是 | — | — |
| `stored_name` | path | string | 是 | — | — |

**成功** `200` · `data`：

> `{thread_id, stored_name, freed_bytes, meta_removed}`

**失败**：`404 · 40401` 附件不存在

#### `GET /api/v1/portal/files/{thread_id}/{stored_name}` · 下载/预览附件

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `thread_id` | path | string | 是 | — | — |
| `stored_name` | path | string | 是 | — | — |
| `inline` | query | boolean | 否 | `false` | true 时按内嵌方式返回（图片预览用） |

**成功** `200` · `data`：

> 文件流；`inline=true` 时用 `Content-Disposition: inline`（图片预览），否则 `attachment`

**失败**：`404 · 40401` 附件不存在

#### `GET /api/v1/portal/limits` · 当前附件限额（含被拒格式的转换建议）

> 上传前先拉这个接口做前端校验：`allowed_extensions` 就是 `<input accept>` 的来源（别在前端另写一份），`rejected_with_hint` 可直接展示成「请转成 .docx」；图片限额看 `max_image_bytes`。

**成功** `200` · `data`：

> `{max_file_bytes, max_image_bytes, max_files_per_request, max_images_per_request, max_documents_per_request, max_total_bytes, max_chars_per_file, max_chars_total, max_preview_chars, retention_days, ttl_days, inline_chars, inline_total_chars, inline_table_rows, inline_sheets, pdf_vision_enabled, pdf_vision_pages, docx_images_enabled, docx_image_max, docx_image_min_bytes, allowed_extensions, rejected_with_hint, upload_root, limits_file, multipart_available}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/v1/portal/prune` · 清理过期附件（默认 dry_run，只报告不删）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `days` | query | integer | 否 | `0` | 0 表示用配置里的 retention_days |
| `dry_run` | query | boolean | 否 | `true` | — |

**成功** `200` · `data`：

> `{keep_days, cutoff, dry_run, candidates, deleted, freed_bytes, items:[…]}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/v1/portal/upload` · 上传对话附件（multipart，字段名 files）

> 单文件失败**不拖垮整批**：格式/大小不合规进 `skipped[]`（带 `hint`），**解析失败也会落盘**并返回 `parseStatus=failed`。支持 `.csv/.tsv/.txt/.md/.log/.sql/.xlsx/.xls/.pdf/.docx/.pptx/.ppt/.json/.html` 与图片 `.png/.jpg/.jpeg/.webp/.bmp/.gif`；图片走视觉模型转文字，扫描件 PDF 自动渲染文字层缺失页走视觉识别，docx 内嵌图片自动抽取后走视觉识别；xlsx 默认摘要 3 个 sheet × 20 行，完整数据由 `attachment_read` 按行读取。文档默认单文件 100MB、图片 10MB，单请求总大小 200MB；单次最多 10 张图片 + 10 个文档（总数 20），**超出配额的个体会进 `skipped`，不会让整批失败**；同名文件会自动加 `-2/-3` 后缀保存。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `thread_id` | query | string | 否 | `default` | — |

**请求体** `multipart/form-data`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `files` | array<string> | 是 | — | 可多选，字段名统一为 files |

**成功** `200` · `data`：

> `{thread_id, saved:[附件记录], skipped:[{name, code, message, hint}]}` + `meta.total_bytes`；附件记录含 `{file_id, name, stored_name, kind:document|image, format, mime, size, bytes, status, parseStatus, pages, sheets, rows, chars, summaryLine, error, previewUrl, preview, duplicated}`

**失败**：`400 · 40001` 一个文件都没通过（全部进 `skipped`）；`501 · 50101` 环境缺 `python-multipart`

---

## 用量 `usage`

<a id="usage"></a>
请求量、token、耗时、成本　（6 个端点）

#### `GET /api/v1/usage/cost` · 按模型估算成本（未配单价时 cost 为 null）

> 单价为空时 `cost`/`total_cost` 为 `null` 且 `configured=false` —— **不要显示 0 元**，那是在编数。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `days` | query | integer | 否 | `30` | — |

**成功** `200` · `data`：

> `{days, currency, configured, models:[{model, prompts, completions, cost}], total_cost, hint}`（未配单价时 `total_cost=null`）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/usage/pricing` · 单价表（没配就只报用量）

**成功** `200` · `data`：

> `{currency, unit, models:{name:{input,output}}, default:{input,output}, configured, path, hint}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/v1/usage/purge` · 清理老用量记录（默认 dry_run）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `days` | query | integer | 否 | `180` | — |
| `dry_run` | query | boolean | 否 | `true` | — |

**成功** `200` · `data`：

> `{keep_days, cutoff, dry_run, candidates, deleted}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/usage/requests` · 用量明细（新→旧，可分页）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `limit` | query | integer | 否 | `50` | — |
| `offset` | query | integer | 否 | `0` | — |
| `thread_id` | query | string | 否 | `""` | — |
| `ok_only` | query | boolean | 否 | `false` | 只看成功 |
| `failed_only` | query | boolean | 否 | `false` | 只看失败 |
| `days` | query | integer | 否 | `0` | — |

**成功** `200` · `data`：

> `list<用量明细行>` + `meta{total,page,size}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/usage/summary` · 用量总览（默认近 30 天）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `days` | query | integer | 否 | `30` | 0 表示不限时间 |
| `thread_id` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{days, thread_id, totals:{requests,ok_requests,failed_requests,threads,prompt_tokens,completion_tokens,total_tokens,elapsed_ms,tool_calls,llm_calls,answer_chars,success_rate,tokens_per_request}, latency:{avg_ms,p95_ms,max_ms}, by_model, by_kind, daily}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/usage/trend` · 用量趋势（day/week/month/hour）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `granularity` | query | string | 否 | `day` | — |
| `days` | query | integer | 否 | `30` | — |
| `thread_id` | query | string | 否 | `""` | — |
| `kind` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `list<{bucket, requests, ok_requests, total_tokens, elapsed_ms, tool_calls}>` + `meta{granularity,days,thread_id}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

---

## 人效 `efficiency`

<a id="efficiency"></a>
等效工时与价值估算　（3 个端点）

#### `GET /api/v1/efficiency/hourly` · 24 小时使用分布（看班次）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `days` | query | integer | 否 | `30` | — |

**成功** `200` · `data`：

> `{days, points:[{hour, requests, ok_requests, total_tokens}], peak_hour, peak_requests, note}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/efficiency/summary` · AI 人效总览（含换算假设）

> `saved_*` 是估算值，务必把 `assumptions` 一起展示，否则数字经不起质询。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `days` | query | integer | 否 | `30` | — |

**成功** `200` · `data`：

> `{days, requests, ok_requests, active_threads, requests_per_day, total_tokens, tokens_per_request, tool_calls_per_request, llm_calls_per_request, success_rate, latency, ai_minutes, saved_minutes, saved_hours, saved_value, currency, leverage, leverage_note, assumptions, disclaimer}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/efficiency/threads` · 按会话的人效分布

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `days` | query | integer | 否 | `30` | — |
| `limit` | query | integer | 否 | `20` | — |

**成功** `200` · `data`：

> `list<{thread_id, requests, ok_requests, total_tokens, saved_minutes, saved_value, last_at}>` + `meta{total,page,size,days,currency,assumptions}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

---

## Agent 用量（长城同名） `usage-v2`

<a id="usage-v2"></a>
`{success, data}` 信封；日/周/月/自定义 + 审计 + 计费规则　（7 个端点）

#### `GET /api/usage/custom` · 自定义粒度用量（day/week/month）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |
| `granularity` | query | string | 否 | `day` | day / week / month |

**成功** `200` · `data`：

> 同 `/api/usage/daily`；`granularity=day|week|month`，非法值回退 `day`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/usage/daily` · 按天用量（默认近 30 天）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |

**成功** `200` · `data`：

> `{success, data:[{period, requests, ok_count, failed_count, llm_calls, tool_calls, prompt_tokens, completion_tokens, total_tokens, cache_hit_tokens, elapsed_ms, cost, avg_elapsed_ms, success_rate}], start_date, end_date, granularity, currency}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/usage/monthly` · 按月用量（默认近 365 天）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |

**成功** `200` · `data`：

> 同 `/api/usage/daily`，`granularity=month`（`2026-11`），默认窗口 365 天

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/usage/pricing` · 计费规则与模型单价

**成功** `200` · `data`：

> `{success, data:{currency, unit, models:[{model, input, output, cache_hit, is_default}], default:{input, output, cache_hit}, note}}`；`is_default=true` 那行是兼容行，不是真模型

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/usage/requests` · 请求审计（新→旧，可分页）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |
| `page` | query | integer | 否 | `1` | — |
| `page_size` | query | integer | 否 | `20` | 20 / 50 / 100 / 200 |
| `kind` | query | string | 否 | `""` | 入口，如 chat / chat_sync |
| `status` | query | string | 否 | `""` | ok / failed |
| `keyword` | query | string | 否 | `""` | 模型 / 线程 / 请求 id / 错误模糊匹配 |

**成功** `200` · `data`：

> `{success, data:[{id, created_at, thread_id, request_id, endpoint, kind, model, intent, username, status, ok, error, elapsed_ms, llm_calls, tool_calls, prompt_tokens, completion_tokens, total_tokens, cache_hit_tokens, cost, pricing_key}], total, page, page_size, pages, entrypoints, start_date, end_date}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/usage/summary` · 用量总览（请求数/Token/费用）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |

**成功** `200` · `data`：

> `{success, data:{requests, ok_count, failed_count, llm_calls, tool_calls, prompt_tokens, completion_tokens, total_tokens, cache_hit_tokens, elapsed_ms, cost, avg_elapsed_ms, success_rate, currency, days}, start_date, end_date}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/usage/weekly` · 按周用量（默认近 56 天）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |

**成功** `200` · `data`：

> 同 `/api/usage/daily`，`granularity=week`（ISO 周，`2026-W45`），默认窗口 56 天

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

---

## AI 人效（长城同名） `ai-efficiency`

<a id="ai-efficiency"></a>
`{success, data}` 信封；KPI、趋势、维度、明细、溯源、核算参数　（10 个端点）

#### `GET /api/ai-efficiency/by-intent` · 按分析类型分布

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |

**成功** `200` · `data`：

> `{success, data:[{key, label, event_count, total_elapsed_ms, total_saved_hours, total_saved_value, avg_multiplier}], dimension:'intent', …meta}`，按节省工时倒序；`key=unknown` 的 `label` 是不可分类

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ai-efficiency/by-skill` · 按技能分布

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |

**成功** `200` · `data`：

> 同 `by-intent`，`dimension:'skill'`，`label` 即技能名

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ai-efficiency/by-source` · 按来源构成

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |

**成功** `200` · `data`：

> 同 `by-intent`，`dimension:'source'`，`label` 为 对话/报告/技能调用

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ai-efficiency/by-user` · 按用户排行（华翔无用户体系，仅匿名行）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |

**成功** `200` · `data`：

> `{success, data:[{user_id:0, username:'匿名用户', is_anonymous:true, event_count, total_saved_hours, total_saved_value, avg_multiplier}], anonymous:true, …meta}`；华翔无用户体系，至多一行

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ai-efficiency/config` · 当前生效的核算参数

**成功** `200` · `data`：

> `{success, enabled, data:{enabled, currency, default_multiplier, min_elapsed_ms, max_saved_hours, default_hourly_rate, by_intent, by_skill, by_endpoint, intent_hourly_rates, skill_whitelist, skill_blacklist, aggregation, intents, disclaimer}}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ai-efficiency/conversation/{thread_id}` · 单个会话的人效溯源

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `thread_id` | path | string | 是 | — | — |

**成功** `200` · `data`：

> `{success, data:{thread_id, event_count, ai_elapsed_ms, saved_hours, saved_value, avg_multiplier, currency, records:[…]}, disclaimer}`；只取主记录，不与技能级明细相加

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ai-efficiency/overview` · 人效概览（含启停状态与配置摘要）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |

**成功** `200` · `data`：

> 同 `summary`，`data` 额外多 `enabled`、`event_total`、`sources:[{key,label,event_count,total_saved_hours,total_saved_value}]`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ai-efficiency/records` · 人效明细（新→旧，可分页）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |
| `page` | query | integer | 否 | `1` | — |
| `page_size` | query | integer | 否 | `20` | 20 / 50 / 100 / 200 |
| `order_by` | query | string | 否 | `created_at` | created_at / saved_hours / saved_value / ai_elapsed_ms / id |
| `order` | query | string | 否 | `desc` | asc / desc |
| `intent` | query | string | 否 | `""` | — |
| `skill` | query | string | 否 | `""` | — |
| `source_type` | query | string | 否 | `""` | — |
| `status` | query | string | 否 | `""` | — |
| `thread_id` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{success, items:[…], data:[…], total, page, page_size, pages, …meta}`（`items` 与 `data` 同内容，长城两代页面各读一个）；行含 `id, event_id, source_type, user_id, username, is_anonymous, endpoint, intent, skill_name, thread_id, request_id, ai_elapsed_ms, multiplier, multiplier_key, hourly_rate, saved_hours, saved_value, currency, capped, status, metadata, created_at`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ai-efficiency/summary` · 人效总览（KPI 五件套）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |

**成功** `200` · `data`：

> `{success, data:{event_count, total_elapsed_ms, total_saved_hours, total_saved_value, avg_multiplier}, start_date, end_date, days, currency, disclaimer}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ai-efficiency/timeline` · 人效趋势（day/week/month）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_date` | query | string \| null | 否 | — | 开始日期 YYYY-MM-DD（含） |
| `end_date` | query | string \| null | 否 | — | 结束日期 YYYY-MM-DD（含） |
| `granularity` | query | string | 否 | `day` | day / week / month |

**成功** `200` · `data`：

> `{success, data:[{period, event_count, total_elapsed_ms, total_saved_hours, total_saved_value, avg_multiplier}], granularity, start_date, end_date, days, currency, disclaimer}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

---

## 产线实时 `live`

<a id="live"></a>
双锚时钟 + 工位/设备/事件快照，前端定时轮询；口径全部在服务端　（2 个端点）

#### `GET /api/v1/live/snapshot` · 产线实时快照（工位/设备/事件/趋势一次拿全）

> **先看 `anchor.is_stale`**：`true` 表示业务数据落后数据库时钟超过 15 分钟，页面必须把「数据时刻」和「第 N 次刷新」一起显示，否则用户会把冻结的历史当成实时。服务端有 1.5s 单飞缓存，前端最短 3s 轮询，不要低于 1s（每轮 5 条 SQL，每条一个新连接）。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `anchor` | query | string | 否 | `auto` | 时间锚点：`auto` = 取 5 张表各自最新一条业务时间的最大值（演示数据冻结时也能看到真实分布）；`now` = 用数据库 `GETDATE()`（库若是实时库，两者等价）。 |
| `window_min` | query | integer | 否 | `1440` | 取数窗口（分钟），只接受 480=8h / 1440=24h / 4320=3d / 10080=7d，其它值吸附到最近的档位。实测顶层已完成工序只有 ~33 条/天，1~2 小时的窗口里常常一条都没有，所以最小档位是 8 小时。 |
| `parts` | query | string | 否 | `all` | 只返回指定段落，逗号分隔：`kpis,stations,series,events,devices`；默认全给。总览页顶部的实时带只要 `kpis` 即可，省一次全量聚合。 |
| `bust` | query | boolean | 否 | `false` | 为 true 时绕过 1.5s 单飞缓存 |

**成功** `200` · `data`：

> `{anchor:{mode,at,source,db_now,latest_data_at,data_lag_seconds,window_lag_seconds,is_stale,candidates:[{key,at}]}, window:{minutes,start,end,buckets,bucket_minutes}, kpis:{steps,packs,ng,ng_rate,avg_cycle_s,p90_cycle_s,crossings,done_packs,wip_packs,rework_packs,ng_packs,stations_total,stations_active,devices_total,devices_online,devices_offline,devices_auto}, stations:[{code,name,devices,devices_offline,devices_auto,steps,ng,ng_rate,packs,processes,avg_cycle_s,p90_cycle_s,crossings,last_step_at,last_cross_at,last_step_age_s,last_cross_age_s,idle_minutes,level:offline|idle|sparse|normal|busy}], devices:[{code,station,work_station,outline,auto,mes_control,model,at,age_s,state:online|offline}], events:[{kind:step|ng|call,at,station,pack,code,name,result,cycle_s,exec,attempt,call_type,caller}], series:{labels,steps,ng,avg_cycle_s}, degraded:[{section,code,message,hint}], parts:[str]}` + `meta{anchor, window, parts, cache_seconds}`；`parts` 未包含的段落整段省略，对应 KPI 为 `null`

**失败**：`503 · 50301` 数据库不可用（5 张表的最新业务时间一个都取不到）

#### `GET /api/v1/live/stations/{code}` · 单个工位实时明细（下钻页）

> 口径与 `/live/snapshot` 完全一致（同一批 SQL 构造器），同窗口下两边的 `steps`必定相等。`p90_cycle_s` 用最近秩法、不插值，样本少时等于最大值。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `code` | path | string | 是 | — | 工位编号，如 `ST001`；大小写不敏感 |
| `anchor` | query | string | 否 | `auto` | 时间锚点：`auto` = 取 5 张表各自最新一条业务时间的最大值（演示数据冻结时也能看到真实分布）；`now` = 用数据库 `GETDATE()`（库若是实时库，两者等价）。 |
| `window_min` | query | integer | 否 | `1440` | 取数窗口（分钟），只接受 480=8h / 1440=24h / 4320=3d / 10080=7d，其它值吸附到最近的档位。实测顶层已完成工序只有 ~33 条/天，1~2 小时的窗口里常常一条都没有，所以最小档位是 8 小时。 |
| `bust` | query | boolean | 否 | `false` | 为 true 时绕过 1.5s 单飞缓存 |

**成功** `200` · `data`：

> `{anchor:{…同快照}, window:{…}, station:{code,name,devices,devices_offline,devices_auto,steps,ng,ng_rate,packs,processes,avg_cycle_s,p90_cycle_s,crossings,last_step_at,last_cross_at,last_step_age_s,last_cross_age_s,idle_minutes,level}, kpis:{steps,packs,ng,ng_rate,avg_cycle_s,p90_cycle_s,crossings,processes,last_cross_age_s,devices,devices_offline}, devices:[{…同快照}], processes:[{code,name,steps,ng,ng_rate,avg_cycle_s}], series:{labels,steps,ng,avg_cycle_s}, recent:[{at,pack,code,name,result,cycle_s,exec,attempt}], degraded:[…]}`

**失败**：`400 · 40001` 工位号不合法（只允许字母/数字/`_`/`-`，最长 32）；`404 · 40401` 该工位窗口内没有任何工序、过站与设备记录

---

## 生产计划达成 `plan`

<a id="plan"></a>
工单/工位双维度达成、瓶颈识别、未到期风险外推；计划量口径可选工单或定额　（3 个端点）

#### `GET /api/v1/plan/board` · 计划达成看板（KPI/趋势/工位/瓶颈/风险一次拿全）

> **先看 `anchor.is_stale`**：演示数据是冻结的（最新业务时间停在 2026-11-25），`anchor=auto` 会把窗口平移到数据末尾，`anchor=now` 会看到空页面。**工位计划量是派生量**：库里只有工单级 `RequiredQty`，工位级是「每包过四站」的推论；`plan_basis=takt` 时四站定额都是 700 s，分摊出来是四个相同数字，所以 `gapComparable=false` 且 `gapQty=null`，前端必须显示 `—`。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start` | query | string | 否 | `""` | 起始时间，如 `2026-11-01` 或 `2026-11-01 08:00`；与 stop 一起可覆盖默认窗口。 |
| `stop` | query | string | 否 | `""` | 结束时间；留空表示到锚点为止。 |
| `window` | query | string | 否 | `""` | 相对锚点的回溯窗口，如 `-7d` / `-4w` / `-30d`；留空默认 30 天。 |
| `station` | query | string | 否 | `""` | 只看某个工位，如 `C0700A`；留空表示全线。 |
| `plan_basis` | query | string | 否 | `wo` | 计划量口径：`wo`（默认）= 工单计划量按「每包过四站」摊到工位，与工单可对账；`takt` = 按工序定额秒数分摊 —— 本库四站定额相同（700 s），分摊结果是四个相同数字且与实测节拍不自洽，仅作演示，响应里 `gapComparable=false`。 |
| `anchor` | query | string | 否 | `auto` | 时间锚点：`auto` = 取业务数据最新时刻（演示数据冻结时的正确选择）；`now` = 用数据库当前时间。 |
| `parts` | query | string | 否 | `all` | 只返回指定段落，逗号分隔：`kpis,trend,stations,bottleneck,risk,orders,split`；默认全给。 |
| `bust` | query | boolean | 否 | `false` | 为 true 时绕过 30s 缓存 |

**成功** `200` · `data`：

> `{anchor:{at,source,db_now,latest_data_at,lag_seconds,lag_text,is_stale}, window:{start,stop,seconds,days,hours,label,defaultDays}, scope:{station,stationName,planBasis,parts,productiveSeconds,productiveText,dayCount,workMinutesPerDay,orderCount,woPacks,flowNext}, caliber:{stationNaming,items:[{key,label,formula,source,note}],planBasis,productiveWindow,shiftDefinition}, gates:[{id,name,status,statusText,source,sourceText,value,proxyValue,formula,needs,have,missing,unlock,caveats}], caveats:[str], degraded:[{section,code,message,hint}], kpis:{attainment:{value,producedQty,goodQty,requiredQty,ngQty,qualityOrderCount,orderCount,text}, progress:{orderCode,qtyProgress,timeProgress,producedQty,goodQty,requiredQty,healthy}, shortfall:{value,unit,orderCount}, onTimeClose:{value,onTime,due,avgOverdueMinutes,text}, takt:{lineSeconds,theorySeconds,attainment,requiredSeconds,text}}, trend:[{day,requiredQty,producedQty,goodQty,ngQty,attainment,shortfallQty,unplannedSec,plannedSec}], stations:[{station,stationName,planQty,planDerived,planBasis,planFormula, gapComparable,quotaSeconds,quotaShare,processCount,actualPacks,procPacks,gapQty, loadVariance,procRows,ngRows,ngRate,runSeconds,runText,idleRatio,idleText, taktSeconds,taktTheory,taktAttainment,packsIn,packsOut,crossPassRate, flowPassRate,flowNextPacks,unplannedDownSec,plannedDownSec,downEvents, firstAt,lastAt}], bottleneck:{station,stationName,taktSeconds,nextTaktSeconds, imbalance,lossPacks,note}, risk:{counts:{high,mid,low,overdue,onTime,done,unknown}, openCount,items:[…],overdue:[…],model,caveats}, orders:[…], split:{total, downtime,scrap,material,basis,method,reconcile}, capacityLoss:{downtimePacks, scrapPacks,totalPacks,taktSeconds,note}}` + `meta{anchor,window,scope,cache_seconds}`；`plan_basis=takt` 时 `gapComparable=false`、`gapQty=null`（四站定额相同，分摊不自洽）

**失败**：`400 · 40001` `plan_basis` 不是 wo/takt，或 `parts` 里有未知段落

#### `GET /api/v1/plan/caliber` · 口径字典（工位命名差异 / 指标公式 / 生产日锚点）

**成功** `200` · `data`：

> `{stationNaming:{source,differs:[{code,dbName,docName}],note,names:{code:name}}, items:[{key,label,formula,source,note}], planBasis:{wo,takt}, productiveWindow, shiftDefinition:{shifts,workMinutesPerDay,dayAnchorHour,note}}`（静态字典，无 DB 访问）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/plan/orders` · 工单明细（分页，含欠产与风险等级）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start` | query | string | 否 | `""` | 起始时间，如 `2026-11-01` 或 `2026-11-01 08:00`；与 stop 一起可覆盖默认窗口。 |
| `stop` | query | string | 否 | `""` | 结束时间；留空表示到锚点为止。 |
| `window` | query | string | 否 | `""` | 相对锚点的回溯窗口，如 `-7d` / `-4w` / `-30d`；留空默认 30 天。 |
| `anchor` | query | string | 否 | `auto` | 时间锚点：`auto` = 取业务数据最新时刻（演示数据冻结时的正确选择）；`now` = 用数据库当前时间。 |
| `page` | query | integer | 否 | `1` | 页码，从 1 开始 |
| `size` | query | integer | 否 | `50` | 每页条数 |

**成功** `200` · `data`：

> `list<{orderCode,orderType,orderTypeLabel,customerPartNo,planStart,planEnd,requiredQty, producedQty,mesQty,productionQty,productionSource,productionSourceLabel,qualityKnown,qtyMismatch, goodQty,ngQty,shortfallQty,attainment,qtyProgress,timeProgress,actualStart,actualEnd, overdueMinutes,onTime,orderStatus,planner,stationPacks,bottleneckTakt, risk:{level,phase,reason,projectedEnd,delayMinutes,…}}>` + `meta{total,page,size,anchor,window}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

---

## 停机智能分析 `downtime`

<a id="downtime"></a>
计划/非计划双口径、时长分桶、Pareto、重复故障、改善建议与状态账本　（6 个端点）

#### `GET /api/v1/downtime/advice` · 改善建议（8 条规则现算 + 账本状态）

> 建议由 8 条固定规则现算（阈值在 `services/advice_engine.py` 顶部），**不是模型输出**；`expected.savedSec` 是「按某压缩比例能省多少」的情景测算，且多条建议可能指向同一段停机，**不能相加**（`summary.nettedNote` 同此意）。状态存 `conf/improvement_advices.json`，换窗口重算不会丢。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start` | query | string | 否 | `""` | 起始时间，如 `2026-11-01` 或 `2026-11-01 08:00`。 |
| `stop` | query | string | 否 | `""` | 结束时间；留空表示到锚点为止。 |
| `window` | query | string | 否 | `""` | 相对锚点的回溯窗口，如 `-7d` / `-4w` / `-30d`；留空默认 30 天。 |
| `station` | query | string | 否 | `""` | 只看某个工位，如 `C0700A`；留空表示全线。 |
| `anchor` | query | string | 否 | `auto` | 时间锚点：`auto` = 取业务数据最新时刻（演示数据冻结时的正确选择）；`now` = 用数据库当前时间。 |
| `bust` | query | boolean | 否 | `false` | 为 true 时绕过 20s 缓存 |

**成功** `200` · `data`：

> `{anchor, window, scope:{station,anchorMode,taktSeconds,adviceCount}, items:[{id,rule,title,detail,severity,severityText,priority,station,stationName, code,codeName,metric:{label,value,text}, evidence:[{label,value}], actions:[str], expected:{basis,savedSec,savedText,savedPacks,note}, owner, status,statusText, note,updatedAt,tracked}], summary:{count,bySeverity,byStatus,trackedCount, potentialSavedSec,potentialSavedText,potentialSavedPacks,nettedNote}, store:{revision,updatedAt,tracked,counts,countsText,path}, caliber:{rules:[{id,name,trigger,saveRatio}],note}, caveats:[str], degraded:[…]}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/downtime/advice/history` · 建议流转历史（谁在什么时候改了什么）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `advice_id` | query | string | 否 | `""` | 只看某条建议；留空返回全部 |
| `limit` | query | integer | 否 | `200` | 最多返回多少条 |

**成功** `200` · `data`：

> `list<{at,by,id,title,before:{status,note},after:{status,note},revision}>` + `meta{total}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/v1/downtime/advice/{advice_id}/review` · 评审建议（状态 + 结论 + 责任人一次提交）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `advice_id` | path | string | 是 | — | 建议 id |

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `status` | string | 是 | — | 目标状态 |
| `note` | string | 否 | `""` | 评审结论 |
| `owner` | string | 否 | `""` | 指定责任人 |
| `actor` | string | 否 | `""` | 操作人 |
| `title` | string | 否 | `""` | 建议标题 |

**成功** `200` · `data`：

> `{id,title,status,statusText,owner,note,updatedAt,changed,revision}`（与 /status 同形，但允许「状态不变、只改结论/责任人」）

**失败**：`400 · 40001` 同 /status；状态没变但改了结论时返回 200 + `changed=true`

#### `POST /api/v1/downtime/advice/{advice_id}/status` · 改建议状态（落盘 + 留痕）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `advice_id` | path | string | 是 | — | 建议 id，来自 `GET /downtime/advice` 的 `items[].id` |

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `status` | string | 是 | — | 目标状态，见 `improvement_store.STATUSES` |
| `note` | string | 否 | `""` | 结论 / 备注 |
| `owner` | string | 否 | `""` | 责任人 |
| `actor` | string | 否 | `""` | 操作人（写进历史） |
| `title` | string | 否 | `""` | 建议标题（账本里存一份，便于离线查看） |

**成功** `200` · `data`：

> `{id,title,status,statusText,owner,note,updatedAt,changed,revision}`

**失败**：`400 · 40001` 建议 id 为空 / 状态值不认识 / **非法状态跳转**（`error.hint` 列出允许的下一状态）

#### `GET /api/v1/downtime/board` · 停机智能分析看板（KPI/Pareto/工位/重复故障一次拿全）

> **两个分母都要显示**：`unplannedSeconds` 是逐条累加（Pareto 需逐条归因），`mergedUnplannedSeconds` 是区间并集（与 `/api/oee/downtime/summary` 对齐）。本数据集重叠报警约 25%，两者相差明显，只给一个会被质疑。**计划/非计划是声明的**：库里没有这个字段，分类写在 `conf/downtime_classification.json`，`caliber.classification.disclaimer` 必须原样展示。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start` | query | string | 否 | `""` | 起始时间，如 `2026-11-01` 或 `2026-11-01 08:00`。 |
| `stop` | query | string | 否 | `""` | 结束时间；留空表示到锚点为止。 |
| `window` | query | string | 否 | `""` | 相对锚点的回溯窗口，如 `-7d` / `-4w` / `-30d`；留空默认 30 天。 |
| `station` | query | string | 否 | `""` | 只看某个工位，如 `C0700A`；留空表示全线。 |
| `anchor` | query | string | 否 | `auto` | 时间锚点：`auto` = 取业务数据最新时刻（演示数据冻结时的正确选择）；`now` = 用数据库当前时间。 |
| `parts` | query | string | 否 | `all` | 只返回指定段落，逗号分隔：`kpis,classification,buckets,pareto,stations,repeat,trend,events,gates`；默认全给。 |
| `bust` | query | boolean | 否 | `false` | 为 true 时绕过 30s 缓存 |

**成功** `200` · `data`：

> `{anchor, window, scope:{station,stationName,parts,eventCount,unplannedEvents, plannedEvents,productiveSeconds,productiveText,dayCount,callCount}, dataSources:{alarmTable,alarmRows,callTable,callRows,available,note}, kpis:{totalEvents,unplannedEvents,plannedEvents,totalSeconds,totalText, unplannedSeconds,unplannedText,unplannedShare,mergedSeconds,mergedText, mergedUnplannedSeconds,mergedUnplannedShare,overlapSeconds,overlapShare, plannedSeconds,plannedShare,productiveSeconds,dayCount,lossPacks,taktSeconds, mttrSeconds,mttrMedianSeconds,mtbfHours,eventsPerDay,callCount,callPerKPack, callAlignedRate}, classification:{source,version,plannedCodes,planned, disclaimer,measured,unplannedHint,notes}, buckets:[{key,name,count,sec,secText,share}], pareto:{byCode,byGroup,byStation,byHour,byKind,bySeverity} 每个都是 `[{key,name,events,sec,secText,share,cumulative}]`（**未截断**，Σ 等于 totalSeconds）， stations:[{station,stationName,unplannedSec,unplannedText,events,mttrSeconds, mttrText,lossPacks,topCode,topCodeName,topShare,mergedSec,share,mtbfHours}], repeat:{items:[{station,code,name,group,groupName,severity,severityText,count, sec,secText,avgGapHours,minGapHours,firstAt,lastAt,rule}],count,rule}, trend:[{prodDay,unplannedSec,plannedSec,events,unplannedShare}], eventsPreview:[…], caliber:{classification,items:[{key,label,formula,source,note}]}, gates:[…], caveats:[str], degraded:[…]}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/downtime/events` · 报警明细（分页，可按性质/严重度/大类/码过滤）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start` | query | string | 否 | `""` | 起始时间，如 `2026-11-01` 或 `2026-11-01 08:00`。 |
| `stop` | query | string | 否 | `""` | 结束时间；留空表示到锚点为止。 |
| `window` | query | string | 否 | `""` | 相对锚点的回溯窗口，如 `-7d` / `-4w` / `-30d`；留空默认 30 天。 |
| `station` | query | string | 否 | `""` | 只看某个工位，如 `C0700A`；留空表示全线。 |
| `group` | query | string | 否 | `""` | 报警大类：MAN / MAC / MAT / MET / ENV / MEA / PWR |
| `code` | query | string | 否 | `""` | 报警码，如 `MAC_CV_FAULT` |
| `kind` | query | string | 否 | `""` | 性质：`planned` 计划 / `unplanned` 非计划 / 留空全部 |
| `severity` | query | string | 否 | `""` | 严重度：`critical` / `high` / `mid` / `low` / `unknown` |
| `anchor` | query | string | 否 | `auto` | 时间锚点：`auto` = 取业务数据最新时刻（演示数据冻结时的正确选择）；`now` = 用数据库当前时间。 |
| `page` | query | integer | 否 | `1` | 页码，从 1 开始 |
| `size` | query | integer | 否 | `50` | 每页条数 |

**成功** `200` · `data`：

> `list<{startAt,endAt,station,code,name,group,groupName,kind,severity,severityText, bucket,bucketName,sec,secText,rawSec,prodDay,hour}>` + `meta{total,page,size,anchor,window}`；按 sec 降序

**失败**：`400 · 40001` `kind` 不是 planned/unplanned，或 `severity` 不是 critical/high/mid/low/unknown

---

## 例行化巡检中心 `inspect`

<a id="inspect"></a>
Cron 计划与调度、执行台账、告警闭环（确认/静默/派单/闭环）、邮件短信通知自检　（20 个端点）

#### `GET /api/v1/inspect/alarms` · 告警台账（分页，按等级排序，可按种类/状态/对象/关键字过滤）

> **巡检只更新观测列**（`occur_count`/`last_seen_at`/`value`），**绝不覆盖人工状态**（`status`/`ack_*`/`mute_*`/`rectify_no`/`closed_*`）。所以一轮重扫之后，「已确认」的告警还是「已确认」，只是 `occur_count` +1。`nextStatuses` 是后端给的状态机出口，前端按钮直接照着渲染，不要自己写一份。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `kind` | query | string | 否 | `""` | 巡检种类：`spc` / `cpk` / `plan` / `downtime` / `alarm_repeat` / `spec_gap` |
| `level` | query | string | 否 | `""` | 等级：`红灯` / `判异` / `预警` |
| `status` | query | string | 否 | `""` | 状态：`待处理` / `已确认` / `已静默` / `已派单` / `已闭环` |
| `subject` | query | string | 否 | `""` | 只看某个对象（工位号 / 工单号 / 参数名） |
| `keyword` | query | string | 否 | `""` | 在标题/详情/编号里模糊匹配 |
| `task_id` | query | string | 否 | `""` | 只看某条计划产生的告警 |
| `page` | query | integer | 否 | `1` | 页码，从 1 开始 |
| `page_size` | query | integer | 否 | `20` | 每页条数 |

**成功** `200` · `data`：

> `list<{alarmId,fingerprint,kind,kindName,level,status,source,subject,title,detail,metric,value,threshold,unit,ruleCode,ruleName,bucket,occurCount,firstSeenAt,lastSeenAt,ackBy,ackAt,ackNote,muteUntil,muteBy,rectifyNo,dispatchDept,dispatchPerson,dispatchMeasure,planFinish,dispatchedAt,closedAt,closedBy,closeNote,autoResolved,notifyCount,lastNotifyAt,nextStatuses:[str],payload}>` + `meta{total,page,size,pages,stats:{total,pending,byStatus,byLevel,byKind,latestSeen,generatedAt}}`；按等级 → 最近命中时间降序

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/inspect/alarms/stats` · 告警汇总（按状态 / 等级 / 种类）

**成功** `200` · `data`：

> `{total,pending,byStatus:{待处理,已确认,已静默,已派单,已闭环},byLevel:{红灯,判异,预警},byKind:{…},latestSeen,generatedAt}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/inspect/alarms/{alarm_id}` · 单条告警详情（含流转记录）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `alarm_id` | path | string | 是 | — | 告警编号，如 `ALM-DOWNTIME-1a2b3c4d5e` |

**成功** `200` · `data`：

> 告警行 + `actions:[{id,alarmId,taskId,action,operator,note,at,meta}]` 流转时间线

**失败**：`404 · 40401` 告警不存在

#### `POST /api/v1/inspect/alarms/{alarm_id}/ack` · 确认告警（待处理 → 已确认）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `alarm_id` | path | string | 是 | — | 告警编号，如 `ALM-DOWNTIME-1a2b3c4d5e` |

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `operator` | string | 否 | `""` | 操作人（写进 `inspect_action` 留痕，便于追溯） |
| `note` | string | 否 | `""` | 确认说明 |

**成功** `200` · `data`：

> 改完的完整告警行（`status=已确认`、`ackBy`/`ackAt`/`ackNote` 已填、`nextStatuses` 已收缩）

**失败**：`404 · 40401`；`409 · 40901` **非法状态跳转**（已闭环是终态，`error.hint` 列出允许的下一状态）

#### `GET /api/v1/inspect/alarms/{alarm_id}/actions` · 告警流转记录（只增不改的留痕）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `alarm_id` | path | string | 是 | — | 告警编号，如 `ALM-DOWNTIME-1a2b3c4d5e` |
| `limit` | query | integer | 否 | `200` | 最多返回多少条 |

**成功** `200` · `data`：

> `list<{id,alarmId,taskId,action,operator,note,at,meta}>` + `meta.total`；只增不改

**失败**：`404 · 40401` 告警不存在

#### `POST /api/v1/inspect/alarms/{alarm_id}/close` · 闭环告警（需给出结论）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `alarm_id` | path | string | 是 | — | 告警编号，如 `ALM-DOWNTIME-1a2b3c4d5e` |

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `operator` | string | 否 | `""` | 操作人（写进 `inspect_action` 留痕，便于追溯） |
| `note` | string | 否 | `""` | 闭环结论 |

**成功** `200` · `data`：

> 改完的完整告警行（`status=已闭环`、`closedBy`/`closedAt`/`closeNote`、`nextStatuses=[]`）

**失败**：`404 · 40401`；`409 · 40901` 已经闭环还再关一次

#### `POST /api/v1/inspect/alarms/{alarm_id}/dispatch` · 派单整改（生成 RW-INS- 编号）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `alarm_id` | path | string | 是 | — | 告警编号，如 `ALM-DOWNTIME-1a2b3c4d5e` |

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `dept` | string | 否 | `""` | 责任部门 |
| `person` | string | 否 | `""` | 责任人，**必填** |
| `measure` | string | 否 | `""` | 整改措施 |
| `plan_finish` | string | 否 | `""` | 计划完成时间，如 `2026-12-01 18:00` |
| `operator` | string | 否 | `""` | 操作人（写进 `inspect_action` 留痕，便于追溯） |
| `note` | string | 否 | `""` | 备注 |

**成功** `200` · `data`：

> 改完的完整告警行（`status=已派单`、`rectifyNo=RW-INS-xxxxxxxx`、`dispatchDept`/`dispatchPerson`/`dispatchMeasure`/`planFinish`/`dispatchedAt`）；同一告警重复派单复用同一个号

**失败**：`404 · 40401`；`400 · 40001` 未指定责任人 `person`；`409 · 40901` 非法状态跳转

#### `POST /api/v1/inspect/alarms/{alarm_id}/mute` · 静默告警 N 分钟（0 表示立即失效）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `alarm_id` | path | string | 是 | — | 告警编号，如 `ALM-DOWNTIME-1a2b3c4d5e` |

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `minutes` | integer | 否 | `60` | 静默分钟数，0 合法（立即失效），上限 43200 |
| `operator` | string | 否 | `""` | 操作人（写进 `inspect_action` 留痕，便于追溯） |
| `note` | string | 否 | `""` | 静默原因 |

**成功** `200` · `data`：

> 改完的完整告警行（`status=已静默`、`muteUntil`/`muteBy` 已填）；`minutes=0` 表示立即解除

**失败**：`404 · 40401`；`400 · 40001` 静默时长不在 0~43200；`409 · 40901` 非法状态跳转

#### `GET /api/v1/inspect/notify/channels` · 通知通道自检（邮件/短信/Webhook 是否可用及原因）

> **配置分两层**：业务路由在 `conf/notify_channels.json`（谁收、什么等级起发），凭据在 `config/notify_config.json` 或 `NOTIFY_*` 环境变量（不进仓库）。`ready=false` 的 `reason` 是给运维看的下一步动作，前端原样展示即可。**静默优先级高于通道**：告警一旦「已静默」或 `mute_until` 未到期，邮件和短信一起不发。

**成功** `200` · `data`：

> `{enabled,dedupeMinutes,maxPerRun,channels:[{channel,name,enabled,ready,reason,minLevel,kinds:[str],recipients:[str],cc:[str]}],routes:[{kind,channels:[str],min_level}],ready}`；`ready=false` 的 `reason` 直接展示给运维，不含任何密钥

**失败**：`503 · 50301` 本地账本不可读时通道自检仍返回 200，`ready=false` + `reason`（不报错）

#### `POST /api/v1/inspect/notify/test` · 发一条测试通知，验证凭据是否配通

> 自检**绕过**通道的「启用」开关（只校验凭据与收件人），所以可以「先配好再打开」。发送失败不会抛出 5xx，而是 200 + `sent=false` + `reason`，避免前端把自检失败当成服务挂了。

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `channel` | string | 否 | `email` | `email` / `sms` / `webhook` |
| `to` | string | 否 | `""` | 临时收件人；留空用配置里的名单 |
| `note` | string | 否 | `""` | 测试内容 |

**成功** `200` · `data`：

> `{channel,sent,ready,reason,to:[str],elapsedMs,note}`；`sent=false` 时 `reason` 说明是凭据缺失还是发送失败

**失败**：`400 · 40001` `channel` 不是 email/sms/webhook；发不出去仍是 200 + `sent=false` + `reason`（自检不是发信成功保证）

#### `GET /api/v1/inspect/overview` · 巡检中心总览（KPI / 24h 执行 / 趋势 / 下次执行）

> 三个页面共用的头部 KPI。**先看 `scheduler.running`**：`false` 时 `nextRunAt` 只是cron 推算值，不代表真会执行（`scheduler.error` 说明原因）。`lastRun.status=skipped` 是**正常**的：同一 cron 槽位只跑一次，手工点了两次就会看到它。

**成功** `200` · `data`：

> `{serverTime, timezone, scheduler:{enabled,running,timezone,workers,syncSeconds,startedAt,error,jobCount,jobs:[{jobId,taskId,name,nextRunAt}],nextRunAt}, tasks:{total,enabled,paused,kinds,invalidCron:[str]}, lastRun:{runId,taskId,kind,kindName,trigger,scheduledAt,startedAt,finishedAt,elapsedMs,status,scanned,hits,newHits,resolved,notified,error,meta}, nextRun:{taskId,name,at}, runs24h:{hours,since,total,ok,failed,skipped,hits,newHits}, alarms:{total,pending,byStatus,byLevel,byKind,latestSeen}, trend:[{date,runs,failed,hits,newHits}]}` + `meta{scheduler, generated_at}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/inspect/plans` · 巡检计划清单（含 cron 合法性 / 下次执行 / 上次结果）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `kind` | query | string | 否 | `""` | 巡检种类：`spc` / `cpk` / `plan` / `downtime` / `alarm_repeat` / `spec_gap` |
| `enabled_only` | query | boolean | 否 | `false` | 只看启用的计划 |

**成功** `200` · `data`：

> `{items:[{taskId,kind,kindName,name,cron,cronValid,enabled,params:{…},lastRunAt,lastStatus,lastHits,lastError,nextRunAt,revision,createdAt,updatedAt}], total, enabled, kinds:[{kind,name}]}` —— `nextRunAt` 优先取调度器注册表算出的真实时间，未启动调度器时退化为 cron 推算

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/inspect/plans/{task_id}` · 单个巡检计划

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `task_id` | path | string | 是 | — | 计划编号，如 `INS-DT-10M`（来自 `GET /inspect/plans` 的 `taskId`） |

**成功** `200` · `data`：

> `{taskId,kind,kindName,name,cron,cronValid,enabled,params,lastRunAt,lastStatus,lastHits,lastError,nextRunAt,revision,createdAt,updatedAt}`

**失败**：`404 · 40401` 计划不存在（`error.hint` 指向 `/plans`）

#### `PATCH /api/v1/inspect/plans/{task_id}` · 改计划（cron / 启停 / 参数 / 名称）

> 改完立刻重挂 job（不等 60s 对账），`revision` 自增 —— 调度器靠它发现「计划变了」。`params` 是**整份替换**不是深合并，前端要回传完整对象。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `task_id` | path | string | 是 | — | 计划编号，如 `INS-DT-10M`（来自 `GET /inspect/plans` 的 `taskId`） |

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `cron` | string \| null | 否 | — | 5 段 cron，写库前真解析，非法返回 40001 |
| `enabled` | boolean \| null | 否 | — | 是否启用 |
| `params` | object \| null | 否 | — | 扫描参数（整份替换） |
| `name` | string \| null | 否 | — | 计划名称 |
| `operator` | string | 否 | `""` | 操作人（写进 `inspect_action` 留痕，便于追溯） |

**成功** `200` · `data`：

> 同上（改完的完整计划）+ `meta.scheduler` 为重新挂载结果`{registered,added,removed,skipped,running}`

**失败**：`404 · 40401` 计划不存在；`400 · 40001` cron 不是 5 段 / 字段值非法（日历合法性写库前真解析，不等到调度时才炸）；`params` 不是 JSON 对象

#### `POST /api/v1/inspect/plans/{task_id}/run` · 立即试跑一条计划（同槽位重复调用返回 skipped）

> **幂等键是 `(task_id, scheduled_at)`**，手动跑和 cron 跑各占一个槽；同一槽内重复调用返回 `status=skipped`，**不重复写告警、不重复发通知**（页面要把它当成功处理）。`dry_run=1` 零写入：不占槽位、不落库、不发通知，只返回 `findings`，适合改完参数先预览。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `task_id` | path | string | 是 | — | 计划编号，如 `INS-DT-10M`（来自 `GET /inspect/plans` 的 `taskId`） |
| `trigger` | query | string | 否 | `manual` | 触发来源，写进 `inspect_run.trigger_kind` |
| `dry_run` | query | boolean | 否 | `false` | 只扫描不落库（页面「预览命中」用） |
| `notify` | query | boolean | 否 | `true` | 是否发通知；dry_run 时恒不发 |

**成功** `200` · `data`：

> 成功：`{status:"ok", taskId, kind, trigger, scheduledAt, runId, scanned, hits, newHits, resolved, notified, alarmIds:[str], meta:{levels:{红灯,判异,预警},violationsWritten, resolved, notified, notifyFailed, suppressed, watermarkFrom, note, scanned, channels:[str]}}`；`dry_run=1`：`{status:"dry-run", dryRun:true, taskId, kind, trigger, scheduledAt, scanned, hits, findings:[…], note, elapsedMs}`（零写入）；同槽位重复调用：`{status:"skipped", taskId, kind, note}`

**失败**：`404 · 40401` 计划不存在

#### `POST /api/v1/inspect/run-all` · 立即跑所有启用的计划（一轮巡检）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `kinds` | query | string | 否 | `""` | 只跑这几类，逗号分隔；留空全部 |
| `trigger` | query | string | 否 | `manual` | 触发来源 |
| `dry_run` | query | boolean | 否 | `false` | 只扫描不落库 |

**成功** `200` · `data`：

> `{items:[…同 /plans/{id}/run 的单条结果], total, ok, skipped, failed, dry, kinds:[str]}`；`ok+skipped+failed+dry == total`

**失败**：`400 · 40001` `kinds` 里有未知巡检种类（`error.hint` 列出 6 个可选值）

#### `GET /api/v1/inspect/runs` · 巡检执行台账（分页，可按计划/种类/状态过滤）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `task_id` | query | string | 否 | `""` | 只看某条计划 |
| `kind` | query | string | 否 | `""` | 巡检种类：`spc` / `cpk` / `plan` / `downtime` / `alarm_repeat` / `spec_gap` |
| `status` | query | string | 否 | `""` | 执行状态：`ok` / `failed` / `skipped` / `running` |
| `page` | query | integer | 否 | `1` | 页码，从 1 开始 |
| `page_size` | query | integer | 否 | `20` | 每页条数 |

**成功** `200` · `data`：

> `list<{runId,taskId,kind,kindName,trigger,scheduledAt,startedAt,finishedAt,elapsedMs,status,scanned,hits,newHits,resolved,notified,error,meta}>` + `meta{total,page,size,pages,statuses}`；按 `scheduled_at` 降序

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/inspect/runs/latest` · 每条计划最近一次执行（计划页右侧「上次结果」列）

**成功** `200` · `data`：

> `{items:[…同上，每条计划一行], total}`；`total` 是本轮有执行的计划数

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/inspect/runs/{run_id}` · 单次执行详情（含本轮命中的告警）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `run_id` | path | string | 是 | — | 运行编号，如 `RUN-1a2b3c4d5e6f` |

**成功** `200` · `data`：

> `{runId,taskId,kind,kindName,trigger,scheduledAt,startedAt,finishedAt,elapsedMs,status,scanned,hits,newHits,resolved,notified,error,meta, alarms:[…告警行]}`

**失败**：`404 · 40401` 运行记录不存在

#### `GET /api/v1/inspect/scheduler` · 调度器注册表（是否在跑 / 每个计划的下次执行时间）

> `running=false` 且 `error` 为空 = 被 `INSPECT_SCHEDULER=0` 关掉，或是 pytest 进程内（`is_enabled()` 恒为 False）。**不要用这个接口判断「巡检有没有在跑」**：已经注册的 job 在容器重启后仍然按 cron 触发的前提是进程活着，看 `startedAt` 更可靠。

**成功** `200` · `data`：

> `{enabled,running,timezone,workers,syncSeconds,startedAt,error,jobCount,jobs:[{jobId,taskId,name,nextRunAt}],nextRunAt}`；`running=false` 时看 `error`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

---

## 分析 SQL 生成（Markdown） `analysis`

<a id="analysis"></a>
**返回 Markdown 文本**：OEE、追溯、FPY、脚手架、DDL 影响面　（9 个端点）

#### `POST /api/v1/ddl/impact` · 列变更影响面（哪些表/工步会被波及）

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `table` | string | 是 | — | — |
| `column` | string | 是 | — | — |

**成功** `200` · `data`：

> **string（Markdown）**：影响面清单

#### `POST /api/v1/ddl/migration` · 生成迁移脚本骨架（仅供评审）

> 脚本仅用于评审，**禁止直接在生产库执行**（`meta.warning` 同此意）。

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `table` | string | 是 | — | — |
| `change` | string | 是 | — | 变更描述，如 add nullable column StationNo |

**成功** `200` · `data`：

> **string（Markdown 代码块）**：迁移脚本骨架 + `meta.warning`

#### `POST /api/v1/quality/fpy` · 一次通过率（首测事件口径）

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `test_table` | string | 是 | — | 六张结构兼容测试表之一 |
| `start_time` | string \| null | 否 | — | — |
| `end_time` | string \| null | 否 | — | — |

**成功** `200` · `data`：

> **string（Markdown）**：FPY SQL

#### `GET /api/v1/queries/dashboard` · 看板 KPI SQL 起步包

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `domain` | query | string | 否 | `quality` | — |

**成功** `200` · `data`：

> **string（Markdown）**

#### `GET /api/v1/queries/integration` · 接口集成健康 SQL 起步包

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_time` | query | string \| null | 否 | — | — |
| `end_time` | query | string \| null | 否 | — | — |

**成功** `200` · `data`：

> **string（Markdown）**

#### `GET /api/v1/queries/oee` · OEE / 节拍 / 瓶颈 SQL 起步包

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `start_time` | query | string \| null | 否 | — | — |
| `end_time` | query | string \| null | 否 | — | — |

**成功** `200` · `data`：

> **string（Markdown）**：多段带编号的 SQL + `meta.range`

#### `POST /api/v1/scaffold/entity` · 生成实体类骨架（按真实列）

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `table` | string | 是 | — | — |
| `language` | string | 否 | `python` | — |
| `namespace` | string | 否 | `FengMei.Mes` | — |

**成功** `200` · `data`：

> **string（Markdown 代码块）**：实体类源码

#### `POST /api/v1/trace/module` · 模组全链路追溯 SQL 包

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `code` | string | 是 | — | 条码（电池包/模组） |

**成功** `200` · `data`：

> **string（Markdown）**：多步 SQL

#### `POST /api/v1/trace/pack` · 电池包全链路追溯 SQL 包

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `code` | string | 是 | — | 条码（电池包/模组） |

**成功** `200` · `data`：

> **string（Markdown）**：多步 SQL

---

## 确定性工具 `tools`

<a id="tools"></a>
58 个工具的统一调用入口　（3 个端点）

#### `GET /api/v1/tools` · 列出全部确定性工具

**成功** `200` · `data`：

> `list<{name, summary, args:[{name, description, required, default}]}>` + `meta.total`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/v1/tools/{name}` · 查看单个工具的参数 schema

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `name` | path | string | 是 | — | — |

**成功** `200` · `data`：

> `{name, description, args:[…]}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/v1/tools/{name}` · 调用工具（参数原样透传）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `name` | path | string | 是 | — | — |

**成功** `200` · `data`：

> 工具原生返回（**string 或 dict 都可能**，按 `GET /tools/{name}` 的说明取用）+ `meta.tool`

**失败**：`400 · 40001` 实参名不认识（多传一个就报）；`400 · 40003/40004` 表列不存在

---

## 技能 `skills`

<a id="skills"></a>
30 个 MES 技能的目录与执行　（2 个端点）

#### `GET /api/v1/skills` · 技能清单（是否可执行 / 覆盖范围）

**成功** `200` · `data`：

> `list<{name, executable, entry, description}>` + `meta{total,executable}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `POST /api/v1/skills/{name}/run` · 执行技能脚本

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `name` | path | string | 是 | — | — |

**请求体** `application/json`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `argv` | array<string> | 否 | — | 命令行参数尾部 |
| `stdin_text` | string | 否 | `""` | 写入子进程 stdin 的内容（可选） |
| `timeout_s` | integer | 否 | `60` | — |

**成功** `200` · `data`：

> `{ok, kind, duration_ms, stdout, stderr, message}`

**失败**：`400 · 40005` 技能不存在

---

## 产线时序 `ts`

<a id="ts"></a>
`/api/ts/*`：工位与点位、原始/聚合曲线、统计、可统计性体检　（13 个端点）

#### `GET /api/ts/config` · 时序源配置：产线、设备粒度、行数上限

**成功** `200` · `data`：

> **裸对象** `{line:{code,name,workshop,timezone,dayAnchorHour,taktSeconds,shifts:[{code,name,startMinutes,endMinutes,start,end}]}, deviceGranularity, generatedAt, devices:[{deviceId,deviceName,deviceKind,…}], limits:{maxRows,defaultRows}, windows:[str], configPath}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ts/devices` · 设备清单

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `keyword` | query | string | 否 | `""` | 按设备号/名称/设备类型模糊匹配 |
| `kind` | query | string | 否 | `""` | 按设备类型过滤 |

**成功** `200` · `data`：

> `{devices:[{deviceId,deviceName,deviceKind,deviceKindName,vendor,workstationCode,lineCode,workshop,pointCount,rowCount,tsdbSeries}], summary:{device_count,point_count,row_count}, line:{…同 /api/ts/line}}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ts/devices/{device_id}` · 设备详情（含点位清单）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `live` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{deviceId,deviceName,deviceKind,deviceKindName,vendor,workstationCode,lineCode,workshop,pointCount,rowCount,tsdbSeries,note,equipment:[…],processes:[…],line:{…},points:[{deviceId, deviceName, param, paramCode, propertyName, category, physicalQuantity, dataType, valueMode, semantics, aggregation, decimals, unit, lsl, usl, target, limitSource, meaning, dataQuality, usableForStatistics, has_spec, has_both_limits, has_target, limit_class, limit_class_label, requires_review, acceptance_allowed, spec_source, spec_source_label, guard:{skip,code,reason,hint}, limits:{lsl,usl,target,unit}, spec, stats:{count,n,min,max,mean,firstTs,lastTs,firstTsMs,lastTsMs,intervalP50Ms,unit}, source:{table,column,timeColumn,timeJoin}, rowCount, samples:[…]},…]}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ts/devices/{device_id}/aggregate` · 按时间桶聚合

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `params` | query | string | 否 | `""` | — |
| `start` | query | string | 否 | `""` | — |
| `end` | query | string | 否 | `""` | — |
| `window` | query | string | 否 | `-1h` | 桶宽，如 -1h / -30min / -1d |
| `fn` | query | string | 否 | `avg` | avg/min/max/sum/count/last |

**成功** `200` · `data`：

> `{deviceId, window, fn, start, stop, series:{<param>:{unit, points:[{t,v,n}], n}}}`；`window` 形如 `-1h` / `-30min` / `-1d`，`fn` 取 avg/min/max/sum/count/last

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ts/devices/{device_id}/data` · 多点位原始曲线

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `params` | query | string | 否 | `""` | 逗号分隔的点位名；为空取该设备全部 |
| `start` | query | string | 否 | `""` | YYYY-MM-DD HH:MM:SS |
| `end` | query | string | 否 | `""` | — |
| `limit` | query | integer \| null | 否 | — | 每个点位的最大行数，上限 20000 |

**成功** `200` · `data`：

> `{deviceId, series:{<param>:{unit, points:[{t,v}], n}}, start, stop, n}`；`n` 是所有点位行数之和，`limit` 上限 20000（每个点位各自受限）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ts/devices/{device_id}/latest` · 多点位最新读数

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `params` | query | string | 否 | `""` | — |
| `start` | query | string | 否 | `""` | — |
| `end` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{deviceId, latest:{<param>:{t,v,unit}|null}, at}`；区间内没有读数时该点位为 `null`（**不是 0**）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ts/devices/{device_id}/points` · 设备点位清单

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `keyword` | query | string | 否 | `""` | 按 param / 中文名 / 来源列模糊匹配 |
| `usable_only` | query | string | 否 | `""` | 只要可统计的点位 |
| `live` | query | string | 否 | `""` | 附带每个点位的最新读数 |

**成功** `200` · `data`：

> `{deviceId,deviceName,points:[{deviceId, deviceName, param, paramCode, propertyName, category, physicalQuantity, dataType, valueMode, semantics, aggregation, decimals, unit, lsl, usl, target, limitSource, meaning, dataQuality, usableForStatistics, has_spec, has_both_limits, has_target, limit_class, limit_class_label, requires_review, acceptance_allowed, spec_source, spec_source_label, guard:{skip,code,reason,hint}, limits:{lsl,usl,target,unit}, spec, stats:{count,n,min,max,mean,firstTs,lastTs,firstTsMs,lastTsMs,intervalP50Ms,unit}, source:{table,column,timeColumn,timeJoin}, rowCount, samples:[…]},…], summary:{point_count,analyzable_point_count,shown,row_count}}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ts/devices/{device_id}/points/{param}` · 单点位详情（含最近 20 个读数）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `param` | path | string | 是 | — | — |

**成功** `200` · `data`：

> 单个点位对象（形状见 `GET …/points` 的 `points[]`）+ `samples:[{ts,ts_ms,value,t,v}]`（最近 20 个读数）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ts/devices/{device_id}/readiness` · 点位可统计性体检

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `param` | query | string | 是 | — | 点位名 |
| `start` | query | string | 否 | `""` | — |
| `end` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{deviceId, param, status, usable, n, skip, reason, hint, summary:{…同 samples 的 summary}}`；`skip=true` 表示这个点位**不该进统计**（`reason`/`hint` 是给人看的原因与建议）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ts/devices/{device_id}/samples` · 单点位原始读数（趋势图用）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `param` | query | string | 是 | — | 点位名 |
| `start` | query | string | 否 | `""` | — |
| `end` | query | string | 否 | `""` | — |
| `limit` | query | integer \| null | 否 | — | — |
| `profile` | query | string | 否 | `raw` | raw = 原样；spc = 相邻重复值合并 |
| `with_values` | query | string | 否 | `""` | 附带原始字符串值 |

**成功** `200` · `data`：

> `{deviceId, param, unit, profile, samples:[{ts,ts_ms,value,t,v[,raw]}], n, summary:{n,count,mean,min,max,stdev,unit,first,last}, analysis:{status,center,sigma,mr_bar,ucl,lcl}, start, stop}`；`profile=spc` 会把相邻重复值合并（控制图用），`with_values=1` 才带 `raw`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ts/devices/{device_id}/stats` · 多点位统计摘要

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device_id` | path | string | 是 | — | — |
| `params` | query | string | 否 | `""` | — |
| `start` | query | string | 否 | `""` | — |
| `end` | query | string | 否 | `""` | — |

**成功** `200` · `data`：

> `{deviceId, start, stop, stats:{<param>:{count,n,min,max,mean,firstTs,lastTs,firstTsMs,lastTsMs,intervalP50Ms,unit}}}`；取不到数时该点位是全 `null` 的 `_empty_stats()` 而不是缺键

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ts/line` · 产线元信息（班次、节拍、工位清单）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `live` | query | string | 否 | `""` | 传 true 时附带各设备最新读数 |

**成功** `200` · `data`：

> `{code,name,workshop,timezone,dayAnchorHour,taktSeconds,shifts:[{…}]}`；`live=1` 时追加 `devices:[{…同 /api/ts/devices}]`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/ts/range` · 全库真实有数的时间范围（OEE 页首屏用它定窗口）

**成功** `200` · `data`：

> `{first,last,rows,devices:{<deviceId>:{first,last,rows}},now,ttl_seconds}`（全库真实有数的范围，OEE 页首屏用它定窗口；服务端缓存 60s）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

---

## OEE 与停机 `oee`

<a id="oee"></a>
`/api/oee/*`：三要素、门禁解锁、损失树、停机事件与 MTBF　（7 个端点）

#### `GET /api/oee/downtime/events` · Downtime Events

停机事件清单。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device` | query | string | 否 | `""` | — |
| `start` | query | string | 否 | `""` | — |
| `stop` | query | string | 否 | `""` | — |
| `source` | query | string | 否 | `auto` | auto / mes / inferred |

**成功** `200` · `data`：

> `{source, sourceRequested, sourceFallback, device, deviceName, param, medianCycleSec, events:[{start,end,startAt,endAt,durationSec,durationMin,kind,reason,source}], totals:{…}, quality:{…}, prepare:{…}, sources:[…], truncated, note}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/oee/downtime/mtbf` · Downtime Mtbf

MTBF / MTTR（只统计长停与中停）。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device` | query | string | 否 | `""` | — |
| `start` | query | string | 否 | `""` | — |
| `stop` | query | string | 否 | `""` | — |
| `source` | query | string | 否 | `auto` | — |

**成功** `200` · `data`：

> `{ok, count, downSec, runSec, windowSec, mtbfSec, mttrSec, mtbfHours, mttrMin, source, confidence, device}`；`confidence` 为 `low` 时样本太少，只做参考

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/oee/downtime/summary` · Downtime Summary

停机总览：分档 / 分班次 / MTBF / 损失影响 / 六大损失映射。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device` | query | string | 否 | `""` | — |
| `start` | query | string | 否 | `""` | — |
| `stop` | query | string | 否 | `""` | — |
| `source` | query | string | 否 | `auto` | — |
| `takt` | query | number | 否 | `0.0` | — |

**成功** `200` · `data`：

> `{source, sourceRequested, sourceFallback, device, deviceName, param, medianCycleSec, totals:{count,downSec,downHours,share}, quality:{…}, prepare:{…}, sources:[{…}], mtbf:{mtbfSec,mttrSec,…}, impact:{…}, lossTree:{…}, window:{…}}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/oee/gap` · Gap

某个 KPI 被哪些缺失采集项卡住。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `kpi` | query | string | 否 | `oee` | KPI 标识 |

**成功** `200` · `data`：

> `{kpi, requirements:[{component,key,label,required,actual,unit,satisfied,hint}], satisfied:[str], unlock:[str], blocking_components:{…}}`（`kpi=oee|availability|performance|quality`，解释「为什么 OEE 算不出来/为什么没达标」）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/oee/loss-tree` · Loss Tree

六大损失结构。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device` | query | string | 否 | `""` | — |
| `start` | query | string | 否 | `""` | — |
| `stop` | query | string | 否 | `""` | — |
| `takt` | query | number | 否 | `0.0` | 覆盖配置节拍（秒） |

**成功** `200` · `data`：

> `{ok, nodes:[{code,label,hours,share,quantified,source,children:[…]}], groups:[…], quantifiedCount, attributedCount, quantifiedHours, coverage, source, caveat}`；`coverage` 是**可归因时长占比**，低于 1 时`caveat` 必须显示 —— 别把覆盖不全的损失树当成 100% 的解释

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/oee/readiness` · Readiness

三要素就绪度 + 整值门禁 + 六大损失 + 统计窗口。

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `device` | query | string | 否 | `""` | 设备号；空 / auto 取瓶颈工位 |
| `start` | query | string | 否 | `""` | 开始时间，YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS |
| `stop` | query | string | 否 | `""` | 结束时间 |
| `with_proxy` | query | boolean | 否 | `true` | 是否附循环时间代理（保留字段） |

**成功** `200` · `data`：

> `{oee:{composite,availability,performance,quality}, elements:[{key,label,actual,theoretical,value,unit,measured,gap_reason,gap_hint}], availability:{…}, lossTree:{…}, downtime:{…}, window:{start,stop,hours}, device, source, caveats:[str], staleWarning, prepare:{…}, production:{…}}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

#### `GET /api/oee/unlock` · Unlock

「补到哪些数据就能把口径升级到标准」的清单。

**成功** `200` · `data`：

> `{oeeAllowed, reason, elements:[{key,label,value,measured,gap_reason,gap_hint}], order:[str], orderNote, note}`

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误

---

## 其他

#### `GET /api/v1/dashboard/overview` · 平台总览看板（制造 KPI 一次拿全）

| 参数 | 位置 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|---|
| `days` | query | integer | 否 | `7` | 时间窗：1=今日，7=近 7 天，30=近 30 天；其它值回落到 7 |
| `bust` | query | boolean | 否 | `false` | 为 true 时绕过 60s 服务端缓存 |

**成功** `200` · `data`：

> `{generated_at, window:{days,start,end,previous,comparable}, data_span:{first,last,days}, kpis:[{key:output|uph|yield|rework, value, unit, prev, delta:{diff,ratio}, better, tone, comparable, note}], oee:{quality:{status,value,proxy,reason}, time:{status,value,proxy,note,slots_used,slots_total,reason}, performance:{status,value,reason}, composite:{status,value,reason}}, sections:{trend:{status,rows,has_data}, stations_ng:{status,rows,min_sample}, stations_cycle:{status,rows}, stations_gap:{status,rows,proxy,window_minutes,shift_hours}, wip:{status,rows}}, platform:{tables,tools,subagents,skills}, degraded:[{section,code,message,hint}]}` + `meta{window, cache_seconds}`；数值缺失一律 `null`（不返回 0 冒充）

**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误


## 附录：端点清单（可复制）

```text
GET    /api/ai-efficiency/by-intent
GET    /api/ai-efficiency/by-skill
GET    /api/ai-efficiency/by-source
GET    /api/ai-efficiency/by-user
GET    /api/ai-efficiency/config
GET    /api/ai-efficiency/conversation/{thread_id}
GET    /api/ai-efficiency/overview
GET    /api/ai-efficiency/records
GET    /api/ai-efficiency/summary
GET    /api/ai-efficiency/timeline
GET    /api/oee/downtime/events
GET    /api/oee/downtime/mtbf
GET    /api/oee/downtime/summary
GET    /api/oee/gap
GET    /api/oee/loss-tree
GET    /api/oee/readiness
GET    /api/oee/unlock
POST   /api/quality/capability/calculate-all
POST   /api/quality/capability/calculate/{device_id}/{metric}
GET    /api/quality/capability/dashboard
GET    /api/quality/capability/distribution/{device_id}/{metric}
GET    /api/quality/capability/index/{device_id}/{metric}
GET    /api/quality/capability/point-profile/{device_id}/{metric}
GET    /api/quality/capability/trend/{device_id}/{metric}
GET    /api/quality/overview
POST   /api/quality/spc/calculate/{device_id}/{metric}
GET    /api/quality/spc/chart-data/{device_id}/{metric}
GET    /api/quality/spc/control-limits/{device_id}/{metric}
GET    /api/quality/spc/describe/{device_id}/{metric}
GET    /api/quality/spc/history/{device_id}/{metric}
GET    /api/quality/spc/rules
GET    /api/quality/specifications
POST   /api/quality/specifications
POST   /api/quality/specifications/bootstrap
GET    /api/quality/specifications/coverage
DELETE /api/quality/specifications/{device_id}/{metric}
GET    /api/quality/specifications/{device_id}/{metric}
PUT    /api/quality/specifications/{device_id}/{metric}
GET    /api/quality/storage
GET    /api/ts/config
GET    /api/ts/devices
GET    /api/ts/devices/{device_id}
GET    /api/ts/devices/{device_id}/aggregate
GET    /api/ts/devices/{device_id}/data
GET    /api/ts/devices/{device_id}/latest
GET    /api/ts/devices/{device_id}/points
GET    /api/ts/devices/{device_id}/points/{param}
GET    /api/ts/devices/{device_id}/readiness
GET    /api/ts/devices/{device_id}/samples
GET    /api/ts/devices/{device_id}/stats
GET    /api/ts/line
GET    /api/ts/range
GET    /api/usage/custom
GET    /api/usage/daily
GET    /api/usage/monthly
GET    /api/usage/pricing
GET    /api/usage/requests
GET    /api/usage/summary
GET    /api/usage/weekly
GET    /api/v1/catalog/tables
GET    /api/v1/conversations
POST   /api/v1/conversations/batch-delete
DELETE /api/v1/conversations/{thread_id}
GET    /api/v1/conversations/{thread_id}
PUT    /api/v1/conversations/{thread_id}
GET    /api/v1/conversations/{thread_id}/export
GET    /api/v1/conversations/{thread_id}/stats
GET    /api/v1/conversations/{thread_id}/trace
GET    /api/v1/dashboard/overview
POST   /api/v1/data/bundle
POST   /api/v1/data/export
GET    /api/v1/data/health
POST   /api/v1/data/profile
POST   /api/v1/data/query
GET    /api/v1/data/sample/{table}
POST   /api/v1/ddl/impact
POST   /api/v1/ddl/migration
GET    /api/v1/downtime/advice
GET    /api/v1/downtime/advice/history
POST   /api/v1/downtime/advice/{advice_id}/review
POST   /api/v1/downtime/advice/{advice_id}/status
GET    /api/v1/downtime/board
GET    /api/v1/downtime/events
GET    /api/v1/efficiency/hourly
GET    /api/v1/efficiency/summary
GET    /api/v1/efficiency/threads
GET    /api/v1/exports
POST   /api/v1/exports
DELETE /api/v1/exports/{batch}
GET    /api/v1/exports/{batch}
GET    /api/v1/exports/{batch}/files/{filename}
GET    /api/v1/inspect/alarms
GET    /api/v1/inspect/alarms/stats
GET    /api/v1/inspect/alarms/{alarm_id}
POST   /api/v1/inspect/alarms/{alarm_id}/ack
GET    /api/v1/inspect/alarms/{alarm_id}/actions
POST   /api/v1/inspect/alarms/{alarm_id}/close
POST   /api/v1/inspect/alarms/{alarm_id}/dispatch
POST   /api/v1/inspect/alarms/{alarm_id}/mute
GET    /api/v1/inspect/notify/channels
POST   /api/v1/inspect/notify/test
GET    /api/v1/inspect/overview
GET    /api/v1/inspect/plans
GET    /api/v1/inspect/plans/{task_id}
PATCH  /api/v1/inspect/plans/{task_id}
POST   /api/v1/inspect/plans/{task_id}/run
POST   /api/v1/inspect/run-all
GET    /api/v1/inspect/runs
GET    /api/v1/inspect/runs/latest
GET    /api/v1/inspect/runs/{run_id}
GET    /api/v1/inspect/scheduler
GET    /api/v1/live/snapshot
GET    /api/v1/live/stations/{code}
GET    /api/v1/meta
GET    /api/v1/plan/board
GET    /api/v1/plan/caliber
GET    /api/v1/plan/orders
GET    /api/v1/portal/files
DELETE /api/v1/portal/files/{thread_id}/{stored_name}
GET    /api/v1/portal/files/{thread_id}/{stored_name}
GET    /api/v1/portal/limits
POST   /api/v1/portal/prune
POST   /api/v1/portal/upload
POST   /api/v1/quality/capability
GET    /api/v1/quality/capability/dashboard
GET    /api/v1/quality/capability/trend/{table}/{column}
POST   /api/v1/quality/fpy
GET    /api/v1/quality/ops/eol
GET    /api/v1/quality/ops/glue
GET    /api/v1/quality/ops/overview
GET    /api/v1/quality/ops/screw
GET    /api/v1/quality/ops/welding
GET    /api/v1/quality/overview
POST   /api/v1/quality/snapshots/purge
GET    /api/v1/quality/spc/history/{table}/{column}
GET    /api/v1/quality/spc/{table}/{column}
POST   /api/v1/quality/spc/{table}/{column}
GET    /api/v1/quality/specifications
POST   /api/v1/quality/specifications
GET    /api/v1/quality/specifications/coverage
GET    /api/v1/quality/specifications/history
DELETE /api/v1/quality/specifications/{table}/{column}
GET    /api/v1/quality/specifications/{table}/{column}
PUT    /api/v1/quality/specifications/{table}/{column}
GET    /api/v1/queries/dashboard
GET    /api/v1/queries/integration
GET    /api/v1/queries/oee
POST   /api/v1/scaffold/entity
GET    /api/v1/skills
POST   /api/v1/skills/{name}/run
GET    /api/v1/subagents
GET    /api/v1/tools
GET    /api/v1/tools/{name}
POST   /api/v1/tools/{name}
POST   /api/v1/trace/module
POST   /api/v1/trace/pack
GET    /api/v1/usage/cost
GET    /api/v1/usage/pricing
POST   /api/v1/usage/purge
GET    /api/v1/usage/requests
GET    /api/v1/usage/summary
GET    /api/v1/usage/trend
POST   /chat
GET    /chat/health
GET    /chat/sessions
GET    /chat/sessions/{thread_id}
POST   /chat/stream
GET    /download
GET    /health
GET    /meta
GET    /skills
GET    /subagents
```
