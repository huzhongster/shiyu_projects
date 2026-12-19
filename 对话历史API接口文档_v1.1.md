# 对话历史归档 API 接口文档（含 user_id 用户隔离）

> **Base URL**: `http://localhost:8000`  
> **版本**: v1.1.0  
> **最后更新**: 2026-06-08

---

## 目录

1. [通用说明](#通用说明)
2. [认证方式](#认证方式)
3. [权限模型](#权限模型)
4. [接口列表](#接口列表)
   - [1. 获取会话列表](#1-获取会话列表)
   - [2. 获取会话详情](#2-获取会话详情)
   - [3. 导出会话](#3-导出会话)
   - [4. 删除会话](#4-删除会话)
5. [数据模型](#数据模型)
6. [错误码](#错误码)
7. [前端集成示例](#前端集成示例)

---

## 通用说明

### 请求格式

- **Content-Type**: `application/json`（GET/DELETE 请求无 body）
- **编码**: UTF-8
- **认证**: 所有接口需要 `Authorization: Bearer <token>` 请求头

### 响应格式

成功时 `success=true`：

```json
{
  "success": true,
  "data": [...],
  "total": 100,
  "page": 1,
  "page_size": 20
}
```

失败通过 HTTP 状态码区分：
- `401` — 未认证或 Token 过期
- `403` — 无权限（如越权删除）
- `404` — 资源不存在
- `500` — 服务端错误

### 数据库字段说明

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | BIGINT | 自增主键 |
| `conversation_id` | VARCHAR(64) | 会话 ID（= thread_id） |
| `message_id` | VARCHAR(64) | 消息唯一 ID（UNIQUE） |
| `role` | VARCHAR(16) | `user` / `assistant` |
| `content` | LONGTEXT | 消息正文 |
| `metadata_json` | JSON | 扩展元数据（耗时、工具调用等）；**报告类消息**内含 `artifacts` 产物清单 |
| `user_id` | INT | **用户 ID**，`NULL` 表示未绑定用户 |
| `created_at` | DATETIME | 消息创建时间 |

> 📥 **报告下载链接**：历史消息响应含顶层字段 `artifacts`
> （由 `metadata_json.artifacts` 提取）。**仅生成了产物的对话才有值**，
> 普通问答为 `null`。前端按 `artifacts` 中是否存在 `kind === "report"` 判断是否渲染
> 主报告下载按钮，详情见 [报告 PDF 下载链接 — 前端对接文档](api_docs/report_download_frontend.md)。
>
> ⚠ 旧字段 `report_links` 已彻底移除（破坏性变更）。

---

## 认证方式

### 获取 Token（用户名 + 密码）

```
POST /auth/login/password
Content-Type: application/json

{
  "username": "your_username",
  "password": "your_password"
}
```

响应：
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiJ9...",
  "token_type": "bearer",
  "expires_in": 86400,
  "user": { "id": 1, "username": "admin", "role": "admin" },
  "roles": ["admin"],
  "menus": [...]
}
```

> 短信验证码登录参见 `/auth/login/sms/send` + `/auth/login/sms/verify`

### 在请求中使用 Token

```
Authorization: Bearer <access_token>
```

---

## 权限模型

```
请求 → JWT 解析 user_id/role
         ├─ role=admin  → user_id=None（查看/操作全部）
         └─ 普通用户    → user_id=123（仅查看/操作自己的）
```

| 操作 | 未认证 | 普通用户 | 管理员 |
|------|--------|----------|--------|
| 查看会话列表 | ❌ 401 | 仅自己的 | 全部 |
| 查看会话详情 | ❌ 401 | 仅自己的 | 全部 |
| 导出会话 | ❌ 401 | 仅自己的 | 全部 |
| 删除会话 | ❌ 401 | 仅自己的 | 全部 |

> 未绑定 `user_id` 的历史会话（`user_id=NULL`），只有管理员能检索到。

---

## 接口列表

### 1. 获取会话列表

按最近活跃时间降序，分页返回。

```
GET /conversations?page=1&page_size=20&keyword=报警
```

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `page` | int | 否 | 1 | 页码 |
| `page_size` | int | 否 | 20 | 每页条数 |
| `keyword` | string | 否 | — | 搜索关键词 |

**响应**：
```json
{
  "success": true,
  "data": [{
    "conversation_id": "abc123",
    "message_count": 5,
    "first_message_at": "2026-06-08 10:00:00",
    "last_message_at": "2026-06-08 10:05:30",
    "first_user_query": "帮我分析一下今天的报警日志...",
    "user_id": 1
  }],
  "total": 35,
  "page": 1,
  "page_size": 20,
  "total_pages": 2
}
```

### 2. 获取会话详情

获取指定会话的完整消息（按时间正序）。

```
GET /conversations/{thread_id}?page=1&page_size=100
```

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `page` | int | 否 | 1 | 页码 |
| `page_size` | int | 否 | 100 | 每页条数 |

**响应**：
```json
{
  "success": true,
  "data": [{
    "id": 1,
    "conversation_id": "abc123",
    "message_id": "msg-001",
    "role": "user",
    "content": "帮我分析一下2026-06-08的报警日志",
    "metadata_json": { "type": "chat", "elapsed_ms": null },
    "artifacts": null,
    "created_at": "2026-06-08 10:00:00",
    "user_id": 1
  }, {
    "id": 2,
    "role": "assistant",
    "content": "好的，分析结果如下...",
    "metadata_json": { "type": "chat", "elapsed_ms": 15234.5, "tool_calls": ["analyze_date"], "llm_call_count": 3 },
    "artifacts": null,
    "created_at": "2026-06-08 10:05:30",
    "user_id": 1
  }],
  "total": 2,
  "page": 1,
  "page_size": 100,
  "total_pages": 1
}
```

### 3. 导出会话

导出为 JSON 或 Markdown 文件下载。

```
GET /conversations/{thread_id}/export?format=json
GET /conversations/{thread_id}/export?format=markdown
```

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `format` | string | 否 | json | `"json"` 或 `"markdown"` |

**JSON 响应** (`Content-Type: application/json; charset=utf-8`)：
```json
{
  "conversation_id": "abc123",
  "user_id": 1,
  "messages": [
    { "role": "user", "content": "...", "created_at": "2026-06-08 10:00:00", "user_id": 1 },
    { "role": "assistant", "content": "...", "created_at": "2026-06-08 10:05:30", "user_id": 1 }
  ]
}
```

**Markdown 响应** (`Content-Type: text/markdown; charset=utf-8`)：
```markdown
# 对话记录 - abc123

## 1. 👤 用户 (2026-06-08 10:00:00)
帮我分析...

---

## 2. 🤖 助手 (2026-06-08 10:05:30)
好的...

---
```

### 4. 删除会话

物理删除指定会话的所有消息（不可恢复）。

```
DELETE /conversations/{thread_id}
```

**响应**：
```json
{ "success": true, "deleted": 8 }
```

**错误**：
- `403` → `{"detail": "无权删除该会话（不属于当前用户）"}`
- `404` → `{"detail": "会话 'xxx' 不存在"}`

---

## 错误码

| 状态码 | 含义 | 常见原因 |
|--------|------|----------|
| 200 | 成功 | — |
| 400 | 参数错误 | `format` 不合法 |
| 401 | 未认证 | 无 Token 或已过期 |
| 403 | 无权限 | 越权删除 |
| 404 | 不存在 | 会话不存在或不属于当前用户 |
| 500 | 服务端错误 | DB 异常 |

---

## 前端集成示例

```javascript
const API = 'http://localhost:8000';
const token = localStorage.getItem('token');

// 通用请求封装
async function api(path, opts = {}) {
  const res = await fetch(API + path, {
    ...opts,
    headers: { ...opts.headers, Authorization: `Bearer ${token}` }
  });
  if (res.status === 401) { window.location.href = '/login'; return; }
  if (!res.ok) { const e = await res.json(); throw new Error(e.detail); }
  return res.json();
}

// 获取会话列表（分页 + 搜索）
const list = await api('/conversations?page=1&page_size=20&keyword=报警');

// 获取会话详情
const msgs = await api('/conversations/abc123?page=1&page_size=100');

// 导出会话（触发下载）
const blob = await fetch(API + '/conversations/abc123/export?format=json', {
  headers: { Authorization: `Bearer ${token}` }
}).then(r => r.blob());
const a = document.createElement('a');
a.href = URL.createObjectURL(blob);
a.download = 'conversation_abc123.json';
a.click();

// 删除会话
const del = await api('/conversations/abc123', { method: 'DELETE' });
```

---

## 变更记录

| 日期 | 变更 |
|------|------|
| 2026-06-08 | 新增 `user_id` 字段，用户级数据隔离 |
| 2026-06-08 | 新增 `keyword` 搜索参数 |
| 初始版本 | CRUD 接口创建 |
