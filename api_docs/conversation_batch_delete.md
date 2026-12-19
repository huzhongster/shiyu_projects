# 对话历史批量删除接口文档

---

## 接口概述

| 项目 | 说明 |
|------|------|
| **接口名称** | 批量删除对话历史 |
| **请求方式** | `POST` |
| **接口路径** | `/conversations/batch-delete` |
| **Content-Type** | `application/json` |

---

## 功能说明

一次性删除多个会话的全部历史消息（**物理删除，不可恢复**）。

---

## 请求参数

### Request Body（JSON）

| 参数名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| `thread_ids` | `list[string]` | 是 | 待删除的会话 ID 列表，至少 1 个 |

### 参数约束

- `thread_ids` 数组长度 ≥ 1（空数组或缺失将返回 422 校验错误）
- 自动去重（重复 ID 只删一次）
- 自动过滤空字符串

### 请求示例

```json
{
  "thread_ids": [
    "thread-abc123",
    "thread-def456",
    "thread-ghi789"
  ]
}
```

---

## 响应结果

### 成功响应

**HTTP Status**: `200 OK`

```json
{
  "success": true,
  "deleted": 15,
  "requested": 3,
  "deleted_ids": [
    "thread-abc123",
    "thread-def456",
    "thread-ghi789"
  ]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `success` | `bool` | 操作是否成功 |
| `deleted` | `int` | 实际删除的 **消息总条数**（非会话数） |
| `requested` | `int` | 请求中传入的会话 ID 数量 |
| `deleted_ids` | `list[string]` | 实际被删除的会话 ID 列表（去重且过滤后） |

### 失败响应

#### 1. 无可删除的会话（404）

当所有传入的 `thread_ids` 都对应不到任何消息时：

```json
{
  "detail": "无可删除的会话（不存在或不属于当前用户）"
}
```

> HTTP Status: `400 Bad Request`

#### 2. 参数校验失败（422）

当 `thread_ids` 为空数组或未传入时：

```json
{
  "detail": [
    {
      "loc": ["body", "thread_ids"],
      "msg": "ensure this value has at least 1 items",
      "type": "value_error.list.min_items"
    }
  ]
}
```

> HTTP Status: `422 Unprocessable Entity`

#### 3. 服务器内部错误（500）

```json
{
  "detail": "具体错误信息"
}
```

---

## 使用示例

### cURL

```bash
curl -X POST http://localhost:8000/conversations/batch-delete \
  -H "Content-Type: application/json" \
  -d '{
    "thread_ids": [
      "550e8400-e29b-41d4-a716-446655440000",
      "550e8400-e29b-41d4-a716-446655440001"
    ]
  }'
```

### Python（requests）

```python
import requests

response = requests.post(
    "http://localhost:8000/conversations/batch-delete",
    json={
        "thread_ids": [
            "550e8400-e29b-41d4-a716-446655440000",
            "550e8400-e29b-41d4-a716-446655440001",
        ]
    },
)
result = response.json()
print(f"成功删除 {result['deleted']} 条消息")
print(f"涉及 {len(result['deleted_ids'])} 个会话")
```

### JavaScript（fetch）

```javascript
const response = await fetch("http://localhost:8000/conversations/batch-delete", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    thread_ids: [
      "550e8400-e29b-41d4-a716-446655440000",
      "550e8400-e29b-41d4-a716-446655440001",
    ],
  }),
});
const result = await response.json();
if (response.ok) {
  console.log(`成功删除 ${result.deleted} 条消息`);
} else {
  console.error("删除失败:", result.detail);
}
```

---

## 补充说明

1. **删除不可恢复**：该操作为物理删除，数据直接从数据库移除，请谨慎调用。
2. **单个 vs 批量**：如需删除单个会话，也可使用 `DELETE /conversations/{thread_id}` 单条接口。
3. **会话列表查询**：调用本接口前，建议先通过 `GET /conversations` 获取会话列表及对应的 `conversation_id`。
4. **去重逻辑**：同一个 `conversation_id` 在数组中重复出现时只删除一次。
5. **部分成功**：如果某个会话 ID 不存在，不会影响其他会话的删除，但不存在的 ID 不会出现在 `deleted_ids` 中。
