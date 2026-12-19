# 报告 PDF 下载链接 — 前端对接文档

> **更新日期**: 2026-08-17
> **Base URL**: `http://<host>:8000`
> **适用范围**: 外部聊天前端（`POST /chat/stream` SSE 流式 / `POST /chat` 非流式）
> **关联文档**: [对话历史API接口文档_v1.1.md](../对话历史API接口文档_v1.1.md)

---

## 1. 链路总览

```
分析工具（finalize_capacity_report / run_aps_stage / run_company_analysis / st10_cpk_analysis ...）
   │  1. 生成 .md/.pdf 到服务端白名单目录（data/ 或 log/output/），
   │     返回含 md/pdf 键的 JSON（或由 execute/bash 通用工具直接落盘）
   ▼
服务端 on_tool_end 处理器（/chat、/chat/stream、/api/approve 三处一致）
   │  2. 检测报告产物：
   │     a. JSON 契约：工具输出含 md/pdf 键（首选）
   │     b. 纯文本扫描兜底：execute/bash 输出中出现白名单内真实存在的
   │        白名单后缀文件路径（磁盘校验，防误报）
   │     统一收集进 artifacts（含 kind 字段）
   ▼
响应 / 归档
   │  3. /chat：ChatResponse.artifacts（非流式，或 null）
   │     /chat/stream：SSE 事件 type=done 的 artifacts 字段（流式）
   │     /api/approve：审批恢复后的 done 事件同样携带 artifacts
   │     归档：assistant 消息 metadata_json.artifacts（历史接口顶层提取）
   ▼
前端
      4a. 实时：解析 done 事件 → 按 artifacts 渲染产物卡片
      4b. 历史详情页：GET /conversations/{thread_id} → data[i].artifacts（顶层）→ 渲染产物卡片
   ▼
下载
      5. 用户点击 → 浏览器直接请求 GET /download?filename=<子路径|basename>.pdf → FileResponse
```

---

## 2. ⚠️ 条件契约（核心规则）

**只有"生成了 PDF 报告"的对话才会返回下载链接；普通问答不返回任何下载详情。**

| 场景 | 行为 |
|---|---|
| 普通问答（查数据、问答、无报告产出） | `artifacts` 为 `null`（`/chat`）或 **整个字段缺失**（SSE `done` 事件）；历史接口顶层 `artifacts` 为 `null`；AI 回复文本中不含“下载”字样 |
| 报告类对话（产能分析 / APS 排产 / 公司故障分析等生成了 PDF） | `artifacts` 为数组，主报告 PDF 的 `kind` 为 `report`，辅助文件 `kind` 为 `md`/`image`/`data`/`log` 等 |
| 仅生成 MD 未生成 PDF（少见，转换失败等） | `artifacts` 仅含 `kind="md"` 的元素，无 `kind="report"` |

**前端规则**：

- 必须按 `artifacts` 中是否存在 `kind === "report"` 的元素决定是否渲染主报告下载按钮；
- `artifacts` 为 `null` / 缺失 / 空数组时，**不得渲染任何下载占位**（按钮、灰按钮、“下载中…”等一律不显示）；
- 旧字段 `report_links` 已彻底移除（破坏性变更），前端无需再兼容。

---

## 3. 历史会话详情页（推荐：下载按钮主入口）

### 3.1 接口

```
GET /conversations/{thread_id}?page=1&page_size=100
Header: Authorization: Bearer <token>
```

### 3.2 响应结构（报告类消息）

```json
{
  "success": true,
  "data": [
    {
      "id": 123,
      "conversation_id": "3b05b9b4-...",
      "message_id": "dcdb01b7-...",
      "role": "user",
      "content": "帮我做一次产能分析",
      "metadata_json": { "type": "chat", "elapsed_ms": null },
      "artifacts": null,
      "created_at": "2026-08-17 10:00:01",
      "user_id": 42
    },
    {
      "id": 124,
      "conversation_id": "3b05b9b4-...",
      "message_id": "a1b2c3d4-...",
      "role": "assistant",
      "content": "（分析报告正文...）",
      "metadata_json": {
        "type": "chat_stream",
        "elapsed_ms": 15234.5,
        "tool_calls": ["finalize_capacity_report"],
        "llm_call_count": 3,
        "artifacts": [
          {
            "name": "capacity_analysis_report_20260817.pdf",
            "ext": "pdf",
            "kind": "report",
            "size": 88213,
            "path": "log/output/conv-xxx/capacity_analysis_report_20260817.pdf",
            "url": "http://<host>:8000/download?filename=capacity_analysis_report_20260817.pdf"
          },
          {
            "name": "capacity_analysis_report_20260817.md",
            "ext": "md",
            "kind": "md",
            "size": 5120,
            "path": "log/output/conv-xxx/capacity_analysis_report_20260817.md",
            "url": "http://<host>:8000/download?filename=capacity_analysis_report_20260817.md"
          }
        ]
      },
      "artifacts": [
        {
          "name": "capacity_analysis_report_20260817.pdf",
          "ext": "pdf",
          "kind": "report",
          "size": 88213,
          "path": "log/output/conv-xxx/capacity_analysis_report_20260817.pdf",
          "url": "http://<host>:8000/download?filename=capacity_analysis_report_20260817.pdf"
        },
        {
          "name": "capacity_analysis_report_20260817.md",
          "ext": "md",
          "kind": "md",
          "size": 5120,
          "path": "log/output/conv-xxx/capacity_analysis_report_20260817.md",
          "url": "http://<host>:8000/download?filename=capacity_analysis_report_20260817.md"
        }
      ],
      "created_at": "2026-08-17 10:02:30",
      "user_id": 42
    }
  ],
  "total": 2,
  "page": 1,
  "page_size": 100,
  "total_pages": 1
}
```

### 3.3 响应结构（普通问答消息）

```json
{
  "id": 125,
  "role": "assistant",
  "content": "昨天 A 线的 OEE 是 83.4%。",
  "metadata_json": { "type": "chat_stream", "elapsed_ms": 2100.0, "tool_calls": [], "llm_call_count": 1 },
  "artifacts": null
}
```

### 3.4 字段说明

| 字段 | 类型 | 说明 |
|---|---|---|
| `data[i].artifacts` | array \| null | **顶层提取**，直接读即可，无需下钻。报告类消息为数组，普通消息为 `null` |
| `data[i].artifacts[].name` | string | 产物文件名 |
| `data[i].artifacts[].ext` | string | 后缀（`pdf`/`md`/`png`/`csv`/`xlsx`/`html`/`json`/`log`/`txt`…） |
| `data[i].artifacts[].kind` | string | **产物类别**：`report`（主报告 PDF）/`md`/`html`/`image`/`data`/`log`/`file`。前端按 `kind === "report"` 判断是否渲染主报告下载按钮 |
| `data[i].artifacts[].url` | string | 下载链接（`/download?filename=...`），直接使用即可 |
| `data[i].artifacts[].inline_url` | string \| null | 内联预览链接（图片等），可能没有 |
| `data[i].metadata_json` | object | 原样保留的完整元数据；其中也含 `artifacts`（向后兼容旧前端） |

---

## 4. 实时对话（SSE 流式，可选）

### 4.1 接口

```
POST /chat/stream
Content-Type: application/json
Body: {"query": "...", "thread_id": "可选", "language": "zh-CN"}
```

### 4.2 SSE 事件类型总览

| type | 说明 | 携带 `artifacts` |
|---|---|---|
| `token` | 回复文本增量 | 否 |
| `reasoning` | 思维链增量 | 否 |
| `status` | 阶段状态（init/thinking/tooling/generating/done） | 否 |
| `log` | 进度日志 | 否 |
| `tool_start` / `tool_end` | 工具调用起止 | 否 |
| `full_text` | 完整回复文本 | 否 |
| `interrupt` | HITL 人工审批请求 | 否 |
| `done` | 流结束（权威汇总） | **报告类/有产物对话携带** |

### 4.3 `done` 事件样例

**报告类对话**（生成了 PDF）：

```json
{
  "type": "done",
  "elapsed_ms": 15234.5,
  "thread_id": "3b05b9b4-...",
  "intent": "capacity_analysis",
  "llm_call_count": 3,
  "tool_call_count": 2,
  "tool_calls": ["finalize_capacity_report"],
  "event_count": 42,
  "artifacts": [
    {"name": "capacity_analysis_report_20260817.pdf", "ext": "pdf", "kind": "report", "size": 88213, "url": "http://<host>:8000/download?filename=capacity_analysis_report_20260817.pdf"},
    {"name": "capacity_analysis_report_20260817.md", "ext": "md", "kind": "md", "size": 5120, "url": "http://<host>:8000/download?filename=capacity_analysis_report_20260817.md"}
  ],
  "metrics": null,
  "subagent_outputs": {}
}
```

**普通问答**：`done` 事件**没有 `artifacts` 字段**（不是 `null`，是键不存在）。

### 4.4 HITL 审批恢复

`POST /api/approve`（审批后继续执行的 SSE 流）同样遵守条件契约：审批恢复过程中生成了产物时，其 `done` 事件含 `artifacts`；否则不含。

---

## 5. 下载端点

```
GET /download?filename=<子路径>.pdf        ← 新形态（推荐）
GET /download?filename=<报告文件名>.pdf    ← 旧形态（basename，向后兼容）
GET /download?filename=<子路径>.md
```

| 特性 | 说明 |
|---|---|
| 鉴权 | **无**（可直接 `<a href>` / `window.open` 下载，避免 CORS 与 Authorization 头问题） |
| 目录白名单 | 仅服务端 `data/` 与 `log/output/` 两个根（含各自子目录），防路径穿越 |
| 子路径形态 | `filename=log/output/st10_cpk_analysis.pdf`（相对服务端项目根，URL 中 `/` 可用 `%2F` 编码，也可原样携带） |
| basename 形态 | `filename=st10_cpk_analysis.pdf`：按 `data/` → `log/output/` 顺序递归查找（兼容历史归档链接） |
| 响应 | `Content-Type: application/pdf` 或 `text/markdown`，`Content-Disposition` 带原始文件名 |
| 中文文件名 | 服务端兼容一次/二次 URL 编码（`%E6%8A%A5...`），前端建议 `encodeURIComponent(filename)` 编码后再拼 URL |

**前端拿到 `artifacts` 中某元素的 `url` 后直接使用该完整 URL 即可，无需自行拼接。**

### 5.1 链接生成的两条检测路径

| 路径 | 触发条件 | 说明 |
|---|---|---|
| JSON 契约（首选） | 工具输出含 `md`/`pdf` 键的 JSON | 文件名需过安全过滤（拒 `...`、`{date}` 等占位模板名） |
| 纯文本扫描兜底 | 工具为 `execute`/`bash` 且尚未拿到 pdf 链接 | 从工具输出文本中提取 `.md/.pdf` 路径，**必须真实存在于白名单根内**才收录（磁盘校验，read_file 等工具不触发，防误报） |

> 背景：`st10_cpk_analysis` 等分析脚本通过通用 `execute` 工具运行，输出是纯文本（如 `[OUTPUT] saved: .../st10_cpk_analysis.md`），不走 JSON 契约；
> 兜底扫描会捕获此类真实产物，并生成子路径形态的下载链接。

### 5.2 AI 回复正文不再注入下载链接

产物下载链接统一通过 `artifacts` 字段返回，服务端**不再**在 AI 回复正文中注入或追加下载链接
（此前“正文末尾自动追加 `📥 **报告下载**` 行”的逻辑已移除，避免同一 PDF 在正文、`report_links`、
`artifacts` 多处重复出现）。前端应仅依据 `artifacts` 渲染产物卡片与下载按钮。

### 5.3 404 排查

`/download` 返回 404 的常见原因：

1. 文件尚未生成（转换失败/超时）——此时服务端不会把链接放进 `artifacts`；
2. 文件名被安全过滤器拦截（含 `...`、`{date}` 等占位符模板名）——同样不会生成链接；
3. 报告文件不在 `data/` 或 `log/output/` 白名单内。

---

## 6. 前端实现示例（Vue 3 + TypeScript）

### 6.1 历史会话详情页（推荐）

```vue
<template>
  <div v-for="msg in messages" :key="msg.message_id" class="message">
    <div class="content">{{ msg.content }}</div>
    <!-- 仅渲染产物卡片；artifacts 为 null/缺失/空数组时不渲染任何占位 -->
    <div v-if="msgArtifacts(msg).find(a => a.kind === 'report')" class="report-actions">
      <a :href="msgArtifacts(msg).find(a => a.kind === 'report')!.url" target="_blank" download class="download-btn">
        📥 下载 PDF 报告
      </a>
      <a v-if="msgArtifacts(msg).find(a => a.kind === 'md')"
         :href="msgArtifacts(msg).find(a => a.kind === 'md')!.url" target="_blank" download class="md-btn">
        下载 Markdown
      </a>
    </div>
  </div>
</template>

<script setup lang="ts">
interface Artifact {
  name: string;
  ext: string;
  kind: 'report' | 'md' | 'html' | 'image' | 'data' | 'log' | 'file';
  url: string;
  inline_url?: string;
}

interface Message {
  message_id: string;
  role: string;
  content: string;
  artifacts: Artifact[] | null;   // 后端顶层提取，可能为 null
  metadata_json: Record<string, unknown> | null;
  created_at: string;
}

const messages = ref<Message[]>([]);

// 兼容两种来源：优先顶层 artifacts，回退 metadata_json（旧消息）
function msgArtifacts(msg: Message): Artifact[] {
  if (msg.artifacts) return msg.artifacts;
  const meta = msg.metadata_json as { artifacts?: Artifact[] } | null;
  return meta?.artifacts ?? [];
}
</script>
```

### 6.2 实时流（可选）

```typescript
const response = await fetch(`${baseUrl}/chat/stream`, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
  body: JSON.stringify({ query, thread_id }),
});

const reader = response.body!.getReader();
const decoder = new TextDecoder();
let artifacts: Artifact[] = [];

while (true) {
  const { done, value } = await reader.read();
  if (done) break;
  const chunk = decoder.decode(value, { stream: true });
  for (const line of chunk.split('\n')) {
    if (!line.startsWith('data: ')) continue;
    const event = JSON.parse(line.slice(6));
    if (event.type === 'token') {
      appendToken(event.content);
    } else if (event.type === 'done') {
      // 普通问答无该字段；有产物对话才有
      artifacts = event.artifacts ?? [];
      const report = artifacts.find(a => a.kind === 'report');
      if (report) showDownloadButton(report.url);
    } else if (event.type === 'interrupt') {
      showApprovalDialog(event.payload);
    }
  }
}
```

---

## 7. 非流式接口（`POST /chat`）

```json
{
  "answer": "（报告正文...）",
  "artifacts": [
    {"name": "xxx.pdf", "ext": "pdf", "kind": "report", "url": "http://<host>:8000/download?filename=xxx.pdf"},
    {"name": "xxx.md", "ext": "md", "kind": "md", "url": "http://<host>:8000/download?filename=xxx.md"}
  ],
  ...
}
```

- 报告类对话：`artifacts` 为数组，`answer` 正文不再注入任何下载链接；
- 普通问答：`artifacts` 为 `null`，`answer` 中无任何下载字样。

---

## 8. 部署注意

1. **Nginx 反代**：链接里的域名来自服务端生成时刻的 `request.base_url`。若 Nginx 未正确传递 `Host` / `X-Forwarded-Proto`，历史消息中归档的链接域名可能与实际不符。建议 Nginx 配置 `proxy_set_header Host $host;` 与 `proxy_set_header X-Forwarded-Proto $scheme;`。
2. **域名迁移**：`artifacts` 中的 `url` 存的是生成时刻的绝对 URL，域名变更后旧消息的链接会失效；前端可对失效链接做兜底（如从 URL 提取 filename 后按当前 base_url 重建）。
3. **直链风险**：`/download` 无鉴权，链接可被分享；文件仅限 `data/`、`log/output/` 白名单目录下的 `.md`/`.pdf` 报告。
4. **SSE 代理**：`/chat/stream` 建议 Nginx 关闭缓冲：`proxy_buffering off;`。

---

## 9. curl 验证命令

```bash
# 1. 历史详情：查看报告类消息的顶层 artifacts
curl -s -H "Authorization: Bearer <token>" \
  "http://<host>:8000/conversations/<thread_id>?page=1&page_size=100" | python3 -m json.tool

# 2. 下载 PDF（中文文件名需 URL 编码）
curl -I "http://<host>:8000/download?filename=capacity_analysis_report_20260817.pdf"
# 期望: HTTP/1.1 200 OK  Content-Type: application/pdf

# 2b. 子路径形态（log/output/ 下产物，斜杠可原样携带或编码为 %2F）
curl -I "http://<host>:8000/download?filename=log/output/st10_cpk_analysis.pdf"
curl -I "http://<host>:8000/download?filename=log%2Foutput%2Fst10_cpk_analysis.pdf"
# 期望: HTTP/1.1 200 OK  Content-Type: application/pdf

# 3. 普通问答的 done 事件（应无 artifacts 字段）
curl -N -s -X POST "http://<host>:8000/chat/stream" \
  -H "Content-Type: application/json" \
  -d '{"query": "昨天 A 线 OEE 是多少？"}' | grep '"type": "done"'
```
