# 对话历史归档 API 接口技术文档

> **服务名称**：DeepAgent PLC 产线智能分析系统  
> **服务地址**：`http://<host>:8000`  
> **数据库**：MySQL `testdb.conversation_archive`  
> **更新日期**：2026-06-04  

---

## 目录

1. [概述](#概述)
2. [数据库表结构](#数据库表结构)
3. [接口列表](#接口列表)
   - [GET /conversations — 会话列表](#1-get-conversations--会话列表)
   - [GET /conversations/{thread_id} — 会话详情](#2-get-conversationsthread_id--会话详情)
   - [GET /conversations/{thread_id}/export — 导出会话](#3-get-conversationsthread_idexport--导出会话)
   - [DELETE /conversations/{thread_id} — 删除会话](#4-delete-conversationsthread_id--删除会话)
4. [会话归档机制](#会话归档机制)
5. [客户端集成示例](#客户端集成示例)

---

## 概述

系统在每次 `/chat` 或 `/chat/stream` 对话完成后，自动将用户问题与 AI 回复存入 MySQL。提供 RESTful API 供客户端浏览、搜索、导出和删除历史对话。

**核心特性**：
- 对话完成自动归档，无需手动调用
- 支持全文关键词搜索
- 支持 JSON / Markdown 双格式导出
- 按会话分组，按时间正序展示消息

---

## 数据库表结构

| 字段名 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | BIGINT | PK, AUTO_INCREMENT | 自增主键 |
| `conversation_id` | VARCHAR(64) | NOT NULL, INDEX | 会话 ID（对应 API 返回的 thread_id） |
| `message_id` | VARCHAR(64) | NOT NULL, UNIQUE | 消息唯一 ID（UUID） |
| `role` | VARCHAR(16) | NOT NULL, INDEX | 角色：`user` / `assistant` |
| `content` | LONGTEXT | NOT NULL | 消息正文 |
| `metadata_json` | JSON | NULLABLE | 扩展元数据（耗时、工具调用等） |
| `created_at` | DATETIME | INDEX, DEFAULT CURRENT_TIMESTAMP | 消息创建时间 |

`metadata_json` 字段示例：
```json
{
  "type": "chat",
  "elapsed_ms": 2345.67,
  "tool_calls": ["analyze_date", "execute_sqls"],
  "llm_call_count": 3
}
```

---

## 接口列表

### 1. GET /conversations — 会话列表

分页查询所有会话，按最近活跃时间降序排列。

**请求参数**（Query String）：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `page` | int | 否 | 1 | 页码，从 1 开始 |
| `page_size` | int | 否 | 20 | 每页条数 |
| `keyword` | string | 否 | 无 | 搜索关键词，匹配对话内容 |

**返回示例**：
```json
{
  "success": true,
  "data": [
    {
      "conversation_id": "a1b2c3d4-...",
      "message_count": 6,
      "first_message_at": "2026-06-04 10:15:30",
      "last_message_at": "2026-06-04 10:16:45",
      "first_user_query": "根因分析：昨天产线有什么故障？"
    },
    {
      "conversation_id": "e5f6g7h8-...",
      "message_count": 4,
      "first_message_at": "2026-06-03 14:20:00",
      "last_message_at": "2026-06-03 14:21:30",
      "first_user_query": "最近一周OEE趋势如何？"
    }
  ],
  "total": 25,
  "page": 1,
  "page_size": 20,
  "total_pages": 2
}
```

**返回字段说明**：

| 字段 | 类型 | 说明 |
|---|---|---|
| `conversation_id` | string | 会话 ID（即 thread_id） |
| `message_count` | int | 该会话的消息总数（用户 + AI） |
| `first_message_at` | string | 首条消息时间 |
| `last_message_at` | string | 最后一条消息时间 |
| `first_user_query` | string | 该会话第一条用户提问（截取前 100 字符） |

**错误响应**：
```json
// HTTP 500
{ "detail": "数据库连接失败" }
```

---

### 2. GET /conversations/{thread_id} — 会话详情

获取指定会话的全部消息，按时间正序排列。

**请求参数**（Path）：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `thread_id` | string | 是 | 会话 ID |

**请求参数**（Query String）：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `page` | int | 否 | 1 | 页码 |
| `page_size` | int | 否 | 100 | 每页条数 |

**返回示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": 1,
      "conversation_id": "a1b2c3d4-...",
      "message_id": "m1-uuid-...",
      "role": "user",
      "content": "根因分析：昨天产线有什么故障？",
      "metadata_json": { "type": "chat", "elapsed_ms": null },
      "created_at": "2026-06-04 10:15:30"
    },
    {
      "id": 2,
      "conversation_id": "a1b2c3d4-...",
      "message_id": "m2-uuid-...",
      "role": "assistant",
      "content": "好的，根据对 2026-06-03 日志的分析...",
      "metadata_json": {
        "type": "chat",
        "elapsed_ms": 2345.67,
        "tool_calls": ["analyze_date"],
        "llm_call_count": 3
      },
      "created_at": "2026-06-04 10:16:45"
    }
  ],
  "total": 2,
  "page": 1,
  "page_size": 100,
  "total_pages": 1
}
```

**错误响应**：
```json
// HTTP 404
{ "detail": "会话 'xxx' 不存在" }
```

---

### 3. GET /conversations/{thread_id}/export — 导出会话

导出指定会话为 JSON 或 Markdown 格式文件。

**请求参数**（Path）：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `thread_id` | string | 是 | 会话 ID |

**请求参数**（Query String）：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `format` | string | 否 | `json` | 导出格式：`json` 或 `markdown` |

**返回**：
- `format=json`：返回 `application/json`，触发浏览器下载 `.json` 文件
- `format=markdown`：返回 `text/markdown`，触发浏览器下载 `.md` 文件

**JSON 导出格式示例**：
```json
{
  "conversation_id": "a1b2c3d4-...",
  "messages": [
    {
      "role": "user",
      "content": "根因分析：昨天产线有什么故障？",
      "created_at": "2026-06-04 10:15:30"
    },
    {
      "role": "assistant",
      "content": "好的，根据对 2026-06-03 日志的分析...",
      "created_at": "2026-06-04 10:16:45"
    }
  ]
}
```

**Markdown 导出格式示例**：
```markdown
# 对话记录 - a1b2c3d4-...

## 1. 👤 用户 (2026-06-04 10:15:30)

根因分析：昨天产线有什么故障？

---

## 2. 🤖 助手 (2026-06-04 10:16:45)

好的，根据对 2026-06-03 日志的分析...

---
```

**错误响应**：
```json
// HTTP 404
{ "detail": "会话 'xxx' 不存在" }

// HTTP 400
{ "detail": "format 参数仅支持 'json' 或 'markdown'" }
```

---

### 4. DELETE /conversations/{thread_id} — 删除会话

物理删除指定会话的全部消息（不可恢复）。

**请求参数**（Path）：

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `thread_id` | string | 是 | 会话 ID |

**返回示例**：
```json
{
  "success": true,
  "deleted": 6
}
```

---

## 会话归档机制

### 归档触发时机

`/chat` 和 `/chat/stream` 两个端点均在 AI 生成回复后**自动**执行以下操作：

1. 生成唯一的 `message_id`（UUID v4）
2. 以 `role="user"` 保存用户的 `query`
3. 以 `role="assistant"` 保存 AI 的 `answer`
4. `metadata_json` 中记录耗时、工具调用、LLM 调用次数等统计信息

### 归档失败处理

归档操作包裹在 `try/except` 中，失败时仅记录 WARNING 日志，**不影响主对话流程**。

### 对话历史与多轮改写

客户端传入的 `history` 参数（`/chat` 请求中的 `ChatHistoryItem[]`）仅供 Agent 进行多轮对话改写，**不会重复归档**。只有当前轮次的 `query` 和最终 `answer` 会被保存。

---

## 客户端集成示例

### curl 示例

```bash
# 查询会话列表
curl -s "http://localhost:8000/conversations?page=1&page_size=10" | python -m json.tool

# 搜索含"根因"的会话
curl -s "http://localhost:8000/conversations?keyword=%E6%A0%B9%E5%9B%A0" | python -m json.tool

# 查看某会话详情
curl -s "http://localhost:8000/conversations/a1b2c3d4-e5f6-..." | python -m json.tool

# 导出 JSON
curl -s -o conversation.json "http://localhost:8000/conversations/a1b2c3d4-e5f6-.../export?format=json"

# 导出 Markdown
curl -s -o conversation.md "http://localhost:8000/conversations/a1b2c3d4-e5f6-.../export?format=markdown"

# 删除会话
curl -s -X DELETE "http://localhost:8000/conversations/a1b2c3d4-..."
```

### Python 客户端

参见项目根目录下的 `test_archive_client.py`。
