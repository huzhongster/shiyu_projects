# 会话归档接口 `/conversations`

对话历史的分页查询、导出与删除。数据落 MySQL `conversation_archive`
（每轮问答两条：`user` + `assistant`），**与 LangGraph 的 checkpoint 相互独立**：
checkpoint 只保证多轮上下文，这里是给「历史记录」页面看的持久化视图。

- 前缀：`/conversations`（**没有** `/api` 前缀，与源项目一致）
- 共 5 个端点
- 写入时机：`POST /chat` 或 `POST /chat/stream` 结束时由
  `conversation_history` 模块落库；`done` 事件里的 `thread_id` 就是这里的
  `conversation_id`

---

## 1. `GET /conversations` — 会话列表（分页）

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `page` | int | `1` | ≥1 |
| `page_size` | int | `20` | 1–200 |
| `keyword` | str | — | 模糊匹配**消息内容**（含该关键词的会话都会命中） |

```json
{"success":true,
 "data":[
  {"conversation_id":"4d908b96-0ea8-4fd5-800d-290cfc897cdc",
   "message_count":2,
   "first_message_at":"2026-11-04 12:43:35",
   "last_message_at":"2026-11-04 12:43:37",
   "first_user_query":"用一句话说明 CPK 的含义",
   "user_id":null}],
 "total":5,"page":1,"page_size":3,"total_pages":2}
```

> 列表键名是 **`data`**（不是 `items`），与 `/api/quality/specifications` 不同；
> 前端复用时注意。
>
> 无匹配时是**空数组 + 200**，不是 404：
> `{"success":true,"data":[],"total":0,"page":1,"page_size":20,"total_pages":0}`

---

## 2. `GET /conversations/{thread_id}` — 会话消息（分页，正序）

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `thread_id` | str | 必填（路径） | 会话 ID |
| `page` | int | `1` | ≥1 |
| `page_size` | int | `100` | 1–500 |

```json
{"success":true,
 "data":[
  {"id":40,
   "conversation_id":"4d908b96-0ea8-4fd5-800d-290cfc897cdc",
   "message_id":"05934c62-7d62-43a5-a6b7-9073f09abde3",
   "role":"user","content":"用一句话说明 CPK 的含义",
   "metadata_json":{"type":"chat_stream","elapsed_ms":null},
   "created_at":"2026-11-04 12:43:35","user_id":null,
   "artifacts":null,"attachments":null},
  {"id":41,
   "conversation_id":"4d908b96-0ea8-4fd5-800d-290cfc897cdc",
   "message_id":"ab75f28e-17f9-430d-8a34-6b81d6f006c0",
   "role":"assistant",
   "content":"CPK（过程能力指数）是衡量……",
   "metadata_json":{"type":"chat_stream","elapsed_ms":2037.06,
     "tool_calls":[],
     "token_usage":{"model":"deepseek-v4-flash",
       "request_id":"c40e8458-b3bb-48ce-8439-3b05fd4ae91b",
       "models_seen":["deepseek-flash"],
       "total_tokens":20050,"prompt_tokens":19950,
       "llm_call_count":1,
       "cache_hit_tokens":19584,"cache_miss_tokens":366,
       "completion_tokens":100},
     "llm_call_count":1},
   "created_at":"2026-11-04 12:43:37","user_id":null,
   "artifacts":null,"attachments":null}],
 "total":2,"page":1,"page_size":2,"total_pages":1}
```

`metadata_json` 里 `assistant` 消息会带 `token_usage`（与
`GET /api/usage/*` 同口径，见 `api_docs/usage_api.md`）与 `tool_calls`；
`type` 区分 `chat` / `chat_stream`。

> **`artifacts` / `attachments` 在消息行顶层**（`db_archive.get_messages`
> 从 `metadata_json` 中提出来平铺），与 `done` 事件的 `artifacts` 同结构，
> 因此历史回放能直接复用产物卡片组件。
>
> 但**老数据只有 `metadata_json` 一份**，前端必须两级兜底：
>
> ```js
> artifacts:   row?.artifacts   || row?.metadata_json?.artifacts   || []
> attachments: row?.attachments || row?.metadata_json?.attachments || []
> ```
>
> 漏了这行会表现为「刚生成完能下载，刷新页面后卡片消失」。
> 产物结构与 `/download` 约定见 [`report_download_frontend.md`](./report_download_frontend.md)。

会话不存在：

```json
{"detail":"会话 'nope-nope' 不存在"}
```

（HTTP 404，**`detail` 是纯字符串**，不是 `{error, message}` 结构 —— 这是
FastAPI 默认形态，本模块没做统一封装。）

---

## 3. `GET /conversations/{thread_id}/export` — 导出

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `format` | str | `json` | `json` 或 `markdown` |

`format=json`：

```json
{"conversation_id":"4d908b96-0ea8-4fd5-800d-290cfc897cdc",
 "user_id":null,
 "messages":[
  {"role":"user","content":"用一句话说明 CPK 的含义",
   "created_at":"2026-11-04 12:43:35","user_id":null},
  {"role":"assistant","content":"CPK（过程能力指数）是衡量……",
   "created_at":"2026-11-04 12:43:37","user_id":null}]}
```

`format=markdown`（**纯文本**返回，不是 JSON）：

```markdown
# 对话记录 - 4d908b96-0ea8-4fd5-800d-290cfc897cdc

## 1. 👤 用户 (2026-11-04 12:43:35)

用一句话说明 CPK 的含义

---

## 2. 🤖 助手 (2026-11-04 12:43:37)

CPK（过程能力指数）是衡量……
```

会话不存在 → 404 `{"detail":"会话 'xxx' 不存在"}`。

---

## 4. `DELETE /conversations/{thread_id}` — 删除单个会话

```json
{"success":true,"deleted":2}
```

- `deleted` 是被删掉的**消息条数**。
- **幂等**：会话不存在也返回 **200** `{"success":true,"deleted":0}`。
- 只删 `conversation_archive` 里的归档行，**不动** LangGraph checkpoint；
  也就是说同 `thread_id` 若还能被 agent 复用，上下文仍在。真实「清空对话」
  必须在客户端换一个新 `thread_id`。

---

## 5. `POST /conversations/batch-delete` — 批量删除

Body：

```json
{"thread_ids":["thread-1","thread-2"]}
```

| 校验 | 结果 |
|---|---|
| 缺 `thread_ids` | 422 `Field required` |
| `thread_ids` 为空数组 | 422 `too_short`：`List should have at least 1 item after validation, not 0` |

成功：

```json
{"success":true,"deleted":4}
```

`deleted` 是所有会话的消息条数**合计**。不存在/已删的 ID 会被忽略，
不报错（批量删除天然幂等）。

---

## 6. 与其它接口的关系

| 场景 | 用哪个接口 |
|---|---|
| 历史记录页左侧列表 | `GET /conversations` |
| 点进去看消息明细 | `GET /conversations/{thread_id}` |
| 导出成文件给工艺看 | `GET /conversations/{thread_id}/export?format=markdown` |
| 清理测试数据 | `DELETE` / `POST /conversations/batch-delete` |
| 这条会话省了多少人效 | `GET /api/ai-efficiency/conversation/{thread_id}`（见 `api_docs/ai_efficiency_api.md`） |
| 这条会话花了多少 token | `GET /api/usage/records?thread_id=...`（见 `api_docs/usage_api.md`） |

附件不在这里：`GET /conversations/{thread_id}` 的 `attachments` 字段目前恒为
`null`，附件信息由 `/api/chat/files/{file_id}` 单独提供，见
`api_docs/chat_portal_api.md`。

---

## 7. 错误码

| HTTP | 形态 | 触发条件 |
|---|---|---|
| 404 | `{"detail":"会话 'x' 不存在"}` | 查消息 / 导出时 |
| 422 | FastAPI 校验结构 | `page`/`page_size` 越界、`thread_ids` 为空 |
| 200 | `deleted: 0` | 删除不存在的东西（**不是错误**） |
| 500 | `{"detail":"..."}` | 兜底 |
