# 删除 InfluxDB Bucket — HITL 前端接入文档

> **版本**: v1.0 · **更新日期**: 2026-07-24  
> **适用场景**: 用户在前端对话中要求删除 InfluxDB 的某个 Bucket，后端触发 HITL 人工确认流程。  
> **目标读者**: 前端工程师

---

## 一、整体交互流程

```
┌──────────────┐      SSE (POST /chat/stream)       ┌──────────────┐
│   前端 Chat   │ ──────────────────────────────────→ │  FastAPI 后端 │
│              │ ←── token / tool_start / tool_end   │              │
│              │ ←── type=interrupt (等待确认)        │  Agent 暂停   │
│   ┌────────┐ │                                     │  interrupt() │
│   │审批弹窗 │ │                                     └──────┬───────┘
│   └───┬────┘ │  POST /api/approve                         │
│       │      │ ──────────────────────────────────────────→│
│       │      │ ←── SSE: token / done                      │  Agent 恢复
│       │      │                                            │  Command(resume=...)
└───────┴──────┘                                            └──────────────┘
```

**Step-by-step:**

1. 用户输入 "删除 influxdb 的 shiyu bucket"
2. Agent 调用 `delete_influxdb_bucket("shiyu")` 工具
3. 工具先查询 Bucket 信息 → 调用 `interrupt()` 暂停 Agent
4. `/chat/stream` 的 SSE 发出 `type=interrupt` 事件
5. 前端弹出审批弹窗，展示 Bucket 详情
6. 用户点击 **批准** 或 **拒绝**
7. 前端 POST `/api/approve` 带上 `thread_id` + `decision`
8. 后端用 `Command(resume=...)` 恢复 Agent 执行
9. 恢复后的结果通过新的 SSE 流返回

---

## 二、SSE 事件规范

### 2.1 现有事件类型（不做改动）

`/chat/stream` 正常流中已存在的事件，本次 HITL 功能**不影响**它们的格式：

| type | 触发时机 | payload 关键字段 |
|------|---------|-----------------|
| `status` | 阶段变化 | `status`, `phase`, `elapsed_ms` |
| `log` | 服务端日志 | `level`, `message`, `phase` |
| `llm_start` / `llm_end` | LLM 推理起止 | `thread_id` |
| `tool_start` | 工具调用开始 | `tool_name`, `tool_input` |
| `tool_end` | 工具调用结束 | `tool_name`, `output` |
| `token` | LLM 文本增量 | `content` |
| `full_text` | 完整回复文本 | `text` |
| `done` | 一次请求完成 | `thread_id`, `elapsed_ms`, `tool_calls` |

### 2.2 新增事件：`type=interrupt` ★

**触发时机**: `/chat/stream` 的 `astream_events` 循环结束后，后端检测到 Agent 在等待人工确认，在 `done` 事件**之前**发出。

**示例 payload（删除 Bucket 场景）:**

```json
{
  "type": "interrupt",
  "thread_id": "a1b2c3d4-...",
  "elapsed_ms": 3421.5,
  "timestamp": 1753968000.123,
  "payload": {
    "question": "确认删除 InfluxDB Bucket 'shiyu'？\n\n⚠️ 删除操作不可恢复，该 Bucket 中的所有时序数据将被永久清除！",
    "tool": "delete_influxdb_bucket",
    "action": "delete_bucket",
    "args": {
      "bucket_name": "shiyu"
    },
    "bucket_info": "名称    : shiyu\nID      : abc123def456\nOrg ID  : 789ghi012jkl\n保留策略: 30 天 (2592000s)\n创建时间: 2025-01-01T00:00:00Z",
    "options": ["approve", "reject"]
  }
}
```

**`payload` 字段说明:**

| 字段 | 类型 | 说明 |
|------|------|------|
| `question` | string | 展示给用户看的确认问题（可直接渲染） |
| `tool` | string | 触发中断的工具名称 |
| `action` | string | 操作类型标识 |
| `args` | object | 工具调用参数（可展示/编辑） |
| `bucket_info` | string | Bucket 的详细信息（名称/ID/保留策略/创建时间），纯文本 |
| `options` | string[] | 可选的审批动作，固定为 `["approve", "reject"]` |

### 2.3 `done` 事件与 `interrupt` 的顺序

```
...正常 token 流...
→ data: {"type":"full_text", ...}
→ data: {"type":"interrupt", ...}   ← 如果被中断，在 done 之前发出
→ data: {"type":"done", ...}
```

**前端判断逻辑**: 如果收到了 `interrupt` 事件，则不要以 `done` 为结束信号——Agent 还在等待审批，需要弹出审批 UI。审批通过后 `/api/approve` 会有新的 `done`。

---

## 三、审批回复接口

### POST `/api/approve`

**请求 (JSON body):**

```json
{
  "thread_id": "a1b2c3d4-...",
  "decision": "approve",
  "reason": ""
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `thread_id` | string | ✅ | 与 `/chat/stream` 返回的 `thread_id` 完全一致 |
| `decision` | string | ✅ | `"approve"` 批准 或 `"reject"` 拒绝 |
| `reason` | string | ❌ | 拒绝原因（仅 `decision=reject` 时可填） |

**响应**: SSE 流 (`text/event-stream`)，格式与主 `chat/stream` 一致，包含两类事件：

| 事件 | 说明 |
|------|------|
| `{"type":"token","content":"..."}` | 恢复后 Agent 的文本输出 |
| `{"type":"done","elapsed_ms":...,"thread_id":"...","decision":"approve"}` | 恢复执行完成 |

### 请求示例

**批准删除:**
```bash
curl -X POST http://localhost:8000/api/approve \
  -H "Content-Type: application/json" \
  -d '{"thread_id":"a1b2c3d4-...","decision":"approve"}'
```

**拒绝删除:**
```bash
curl -X POST http://localhost:8000/api/approve \
  -H "Content-Type: application/json" \
  -d '{"thread_id":"a1b2c3d4-...","decision":"reject","reason":"这是生产环境 Bucket，不能删除"}'
```

### 错误响应

| HTTP Status | 场景 |
|-------------|------|
| `400` | `decision` 不是 `"approve"` 或 `"reject"` |
| `200` + SSE `type=error` | Agent 恢复执行过程中出错（如 Bucket 已被删除） |

---

## 四、前端实现参考

### 4.1 状态管理（TypeScript 类型）

```typescript
// interrupt 事件 payload 类型
interface InterruptPayload {
  question: string;
  tool: string;
  action: string;
  args: Record<string, any>;
  bucket_info?: string;          // 删除 Bucket 场景
  options: string[];
}

interface InterruptEvent {
  type: "interrupt";
  thread_id: string;
  elapsed_ms: number;
  timestamp: number;
  payload: InterruptPayload;
}
```

### 4.2 SSE 读取器集成要点

```
// 伪代码：在现有 SSE reader 的 for 循环中加一条分支
for (const line of lines) {
  const data = JSON.parse(line.slice(6));  // 去掉 "data: " 前缀

  switch (data.type) {
    case "token":
      // ... 现有逻辑：追加到消息流 ...
      break;

    case "interrupt":    // ← 新增
      // 1. 保存 threadId
      // 2. 弹出审批弹窗，传入 data.payload
      setInterrupt({
        threadId: data.thread_id,
        payload: data.payload,
      });
      break;

    case "done":
      // 如果当前有未处理的 interrupt，等待审批，不要结束对话
      if (interrupt) {
        // 不标记流结束，Agent 还在等待确认
      } else {
        // 正常结束
        setIsStreaming(false);
      }
      break;
  }
}
```

### 4.3 审批弹窗 UI 建议

```
┌──────────────────────────────────────────┐
│  ⚠️  需要人工确认                         │
│                                          │
│  确认删除 InfluxDB Bucket 'shiyu'？       │
│                                          │
│  ⚠️ 删除操作不可恢复，该 Bucket 中的      │
│  所有时序数据将被永久清除！                │
│                                          │
│  ┌─ Bucket 详情 ──────────────────────┐  │
│  │ 名称    : shiyu                    │  │
│  │ ID      : abc123def456             │  │
│  │ Org ID  : 789ghi012jkl             │  │
│  │ 保留策略: 30 天 (2592000s)          │  │
│  │ 创建时间: 2025-01-01T00:00:00Z     │  │
│  └────────────────────────────────────┘  │
│                                          │
│  [ ✅ 批准执行 ]   [ ❌ 拒绝 ]            │
└──────────────────────────────────────────┘
```

渲染要点：
- `payload.question` → 弹窗标题/正文
- `payload.bucket_info` → 下半部分灰色面板（等宽字体展示）
- `payload.args.bucket_name` → 可在标题中高亮
- 批准按钮：主色调绿色，拒绝按钮：红色

### 4.4 审批后恢复流程

```typescript
async function handleApproval(decision: "approve" | "reject", reason?: string) {
  // 1. 关闭审批弹窗
  setInterrupt(null);

  // 2. 向当前消息流追加一条系统提示（可选，告知用户"正在执行..."）
  appendSystemMessage(decision === "approve"
    ? "⏳ 正在执行删除操作..."
    : "❌ 已取消删除操作。"
  );

  // 3. 调用审批接口，获取新的 SSE 流
  const response = await fetch("/api/approve", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      thread_id: savedThreadId,
      decision,
      reason: reason || "",
    }),
  });

  // 4. 复用现有的 SSE reader 逻辑解析 token 流
  await readSSEStream(response, {
    onToken: (text) => appendToMessage(text),
    onDone: () => setIsStreaming(false),
    onError: (err) => showError(err),
  });
}
```

---

## 五、完整时序图

```mermaid
sequenceDiagram
    participant U as 用户
    participant F as 前端
    participant B as 后端 /chat/stream
    participant A as Agent
    participant T as delete_influxdb_bucket

    U->>F: 输入 "删除 shiyu bucket"
    F->>B: POST /chat/stream {query, thread_id}
    B->>A: agent.astream_events(...)
    A->>T: 调用工具
    T->>T: 阶段1: 查询 Bucket 信息
    T-->>A: interrupt({question, bucket_info, ...})
    A-->>B: Agent 暂停
    B-->>F: SSE: type=interrupt {payload: {...}}
    B-->>F: SSE: type=done

    F->>F: 弹出审批弹窗
    U->>F: 点击"批准执行"

    F->>B: POST /api/approve {thread_id, decision:"approve"}
    B->>A: Command(resume={action:"approve"})
    A->>T: 恢复执行
    T->>T: 阶段3: manage_bucket.py delete --yes
    T-->>A: "✅ 已成功删除 Bucket: 'shiyu'"
    A-->>B: 生成回复文本
    B-->>F: SSE: type=token (逐字)
    B-->>F: SSE: type=done

    F->>F: 展示删除结果
```

---

## 六、注意事项

| # | 要点 | 说明 |
|---|------|------|
| 1 | **`thread_id` 必须一致** | 审批回复的 `thread_id` 必须与 `interrupt` 事件中的完全相同，否则找不到中断状态 |
| 2 | **`interrupt` 在 `done` 之前** | 收到 `interrupt` 后不要立即关闭 SSE 连接，正常等待 `done` 即可 |
| 3 | **审批超时处理** | 建议设置 5 分钟超时，超时后自动调用 `/api/approve` 发送 `decision=reject` + `reason="审批超时"` |
| 4 | **不支持修改参数** | 当前版本 `options` 仅有 `["approve", "reject"]`，暂不支持修改 bucket_name 后再删除 |
| 5 | **生产环境持久化** | 当前使用 `InMemorySaver`（内存级），服务重启后中断状态丢失。后续切换 `PostgresSaver` 后会另行通知 |
| 6 | **多条审批队列** | 同一线程在一次对话中理论上可能出现多次 interrupt。建议前端维护 `interruptQueue` 按顺序处理 |

---

## 七、快速自测

```bash
# 终端 1: 启动服务
cd /root/projects/shiyu_project/deepagent_plc
python server.py

# 终端 2: 发起对话（SSE 流式）
curl -N -X POST http://localhost:8000/chat/stream \
  -H "Content-Type: application/json" \
  -d '{"query":"删除 influxdb 的 test_hitl 这个 bucket"}'

# 观察输出，找到 type=interrupt 事件，记下 thread_id

# 终端 3: 发起审批
curl -N -X POST http://localhost:8000/api/approve \
  -H "Content-Type: application/json" \
  -d '{"thread_id":"<上面记下的 thread_id>","decision":"reject","reason":"测试拒绝"}'
```

---

> **扩展说明**: 本模式可复用到所有 HITL 场景（MySQL 写/删、生产计划下发、重排确认、告警通知等）。  
> 每个场景的 `interrupt.payload` 结构遵循统一约定：`{question, tool, action, args, options}`，  
> 前端审批弹窗组件只需遍历 `payload` 字段渲染即可做到通用。
