# 聊天门户后端 API 接口文档（会话/流式对话/上传/产物卡片）

> 版本：v1.0（2026-08-19）
> 适用前端：参考 `docs/index.html` 原型（豆包风格聊天页 v2）开发的正式前端
> Base URL：`http://<host>:8000`
> 鉴权：除特别说明外，全部接口需携带 `Authorization: Bearer <JWT>`（登录接口见 `auth/` 模块文档）

---

## 目录

1. [总体架构与原型功能映射](#1-总体架构与原型功能映射)
2. [鉴权约定](#2-鉴权约定)
3. [会话状态：GET /api/portal/status](#3-会话状态)
4. [文件上传：POST /api/chat/upload](#4-文件上传)
5. [上传文件查询/移除](#5-上传文件查询移除)
6. [流式对话：POST /chat/stream](#6-流式对话)
7. [非流式对话：POST /chat](#7-非流式对话)
8. [会话列表与历史：/conversations*](#8-会话列表与历史)
9. [产物下载与预览：GET /download](#9-产物下载与预览)
10. [会话产物目录隔离机制](#10-会话产物目录隔离机制)
11. [上传文件作为技能输入的约定](#11-上传文件作为技能输入的约定)
12. [错误码汇总](#12-错误码汇总)

---

## 1. 总体架构与原型功能映射

原型界面（`docs/index.html`）展示的能力与后端 API 的对应关系：

| 原型功能 | 前端行为 | 后端 API |
|---|---|---|
| 会话侧边栏（列表/搜索/切换/删除） | 加载/搜索/删除会话 | `GET /conversations`、`DELETE /conversations/{thread_id}`、`POST /conversations/batch-delete` |
| 消息气泡 + 思考中动画 | 流式接收 token 与过程事件 | `POST /chat/stream`（SSE，`type=thinking_start/thinking_token/token/tool_start/...`） |
| 输入框附件上传（进度条） | XHR `upload.onprogress` 上传，消息区显示文件 chip | `POST /api/chat/upload`（multipart） |
| 附件随消息发送 | 消息体携带 `attachments: [file_id]` | `POST /chat/stream` / `POST /chat` 请求体 |
| 产物卡片（文件名/类型图标/大小） | 解析 done 事件 `artifacts` 数组渲染卡片 | done 事件 `data.artifacts`（或历史 `metadata_json.artifacts`） |
| 产物右键：下载 | `window.open(url)` 或 `<a download>` | `GET /download?filename=...` |
| 产物右键：预览 | 弹窗内 `<img>/<iframe>` 内联展示 | `GET /download?filename=...&inline=1` |
| 产物右键：复制 | 前端复制内容（文本类可直接 fetch） | `GET /download?...&inline=1`（`token` 参数可选） |
| 产物右键：删除 | 从消息卡片移除（本地） | 无需调用后端；文件随会话删除清理 |
| 历史会话恢复产物卡片 | 从历史消息读取产物清单 | `GET /conversations/{thread_id}` → `data[i].artifacts` / `metadata_json.artifacts` |

### 产物对象结构（artifacts 数组元素）

```json
{
  "name": "oee_trend.png",                     // 文件名（渲染标题）
  "ext": "png",                                // 小写扩展名（映射类型图标）
  "size": 48213,                               // 字节数（渲染 KB/MB）
  "mtime": 1766083200,                         // 修改时间戳（秒）
  "path": "log/output/<thread_id>/oee_trend.png", // 项目内相对路径
  "url": "http://host:8000/download?filename=log%2Foutput%2F<thread_id>%2Foee_trend.png",       // 下载
  "inline_url": "http://host:8000/download?filename=log%2Foutput%2F<thread_id>%2Foee_trend.png&inline=1"  // 预览
}
```

- 图标映射建议（与原型一致）：`pdf→📕、png/jpg/jpeg→🖼️、csv→📊、xlsx→📊、md→📝、html→🌐、json/ log/txt→📄`
- `size` 前端格式化：`<1024 → B`，`<1024² → KB`，否则 `MB`

---

## 2. 鉴权约定

- 除 `POST /auth/login` 等登录接口外，本文档所有接口均要求 Bearer JWT。
- 未携带/无效 Token：
  - 普通 REST 接口（`/api/portal/*`、`/api/chat/*`）→ `401 {"detail": "..."}`
  - `POST /chat/stream` → **不返回 401**，而是 HTTP 200 的 SSE 流中以 `{"type":"error","error":"unauthorized",...}` 事件返回（保持 SSE 连接语义统一），匿名用户仍可对话（历史不归档到用户）。
- `<a href>` / `<iframe>` 等无法携带 Header 的下载/预览场景，可在 URL 追加 `&token=<JWT>` 可选校验（见 §9）。

---

## 3. 会话状态

### `GET /api/portal/status`

前端初始化时调用：确认登录态、展示当前模型/技能数/版本。

**请求**

```http
GET /api/portal/status
Authorization: Bearer <JWT>
```

**响应 200**

```json
{
  "status": "ok",
  "service": "DeepAgent PLC",
  "model": "deepseek-chat",
  "skills_count": 41,
  "version": "1.0.0",
  "user": {"user_id": 1001, "username": "zhangsan"}
}
```

**错误**：未登录/Token 失效 → `401`。

---

## 4. 文件上传

### `POST /api/chat/upload`

multipart/form-data，字段名 `files`（可同时多文件）。前端建议用 XHR 以获得上传进度（`upload.onprogress`），与原型进度条一致。

**约束**

| 项 | 值 |
|---|---|
| 单文件大小 | ≤ 50 MB |
| 后缀白名单 | `.md .pdf .png .jpg .jpeg .csv .xlsx .log .txt .html .json .docx` |
| 暂存位置 | `data/uploads/tmp/{file_id}_{name}`（服务端内部，前端无感知） |

**请求示例（curl）**

```bash
curl -X POST "http://host:8000/api/chat/upload" \
  -H "Authorization: Bearer <JWT>" \
  -F "files=@产线数据.csv" \
  -F "files=@报警截图.png"
```

**响应 200**

```json
{
  "success": true,
  "files": [
    {
      "file_id": "3f2a9c1b7d84-1001",
      "name": "产线数据.csv",
      "ext": ".csv",
      "size": 20480,
      "url": "http://host:8000/download?filename=data%2Fuploads%2Ftmp%2F3f2a9c1b7d84-1001_%E4%BA%A7%E7%BA%BF%E6%95%B0%E6%8D%AE.csv"
    }
  ],
  "failures": [
    {"name": "视频.mp4", "reason": "不支持的文件类型: .mp4"}
  ]
}
```

- 上传成功后，前端在消息区渲染文件 chip（图标+文件名+大小），并暂存 `file_id`；
- 发送消息时把 `file_id` 列表放入对话请求体 `attachments` 字段（见 §6/§7），服务端此时才把文件移入会话目录；
- 上传但未随消息发送的文件，可用 §5 的 DELETE 接口移除（chip 上的 × 按钮）。

**前端 XHR 进度上传参考**

```js
function uploadWithProgress(file, token, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/chat/upload");
    xhr.setRequestHeader("Authorization", "Bearer " + token);
    xhr.upload.onprogress = e => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => resolve(JSON.parse(xhr.responseText));
    xhr.onerror = reject;
    const fd = new FormData();
    fd.append("files", file);
    xhr.send(fd);
  });
}
```

**错误**：`401` 未登录；`400` 无文件；单个文件非法仅记入 `failures`，不阻塞其他文件。

---

## 5. 上传文件查询/移除

### `GET /api/chat/files/{file_id}`

查询单个上传文件元信息（属主可见）。

```json
{
  "success": true,
  "file_id": "3f2a9c1b7d84-1001",
  "name": "产线数据.csv",
  "ext": ".csv",
  "size": 20480,
  "user_id": 1001,
  "status": "tmp",              // tmp=未发送 / sent=已随消息发送
  "thread_id": null,            // 发送后为其会话 ID
  "path": "data/uploads/tmp/3f2a9c1b7d84-1001_产线数据.csv",
  "created_at": "2026-08-19 10:23:45",
  "url": "http://host:8000/download?filename=..."
}
```

### `DELETE /api/chat/files/{file_id}`

移除**尚未发送**的暂存文件。响应 `{"success": true, "file_id": "...", "message": "已移除"}`。
已发送（`status=sent`）→ `400 "文件已随消息发送，无法移除"`；不存在 → `404`；非属主 → `403`。

---

## 6. 流式对话

### `POST /chat/stream`

SSE（`Content-Type: text/event-stream`），每个事件为 `data: {JSON}\n\n`，按 `type` 字段分发。

**请求体**

```json
{
  "query": "分析这份产线数据的 OEE 趋势",
  "history": [
    {"user": "上次分析了 3 号线"}
  ],
  "conversation_id": "conv-20260819-001",
  "thread_id": "conv-20260819-001",
  "language": "zh-CN",
  "attachments": ["3f2a9c1b7d84-1001"]
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| query | string | 用户输入（必填） |
| history | list[{user}] | 多轮历史（可选，最近 5 轮参与改写） |
| conversation_id / thread_id | string | 会话 ID；二者其一，缺省自动生成。**产物目录、附件目录均以它隔离** |
| language | string | `zh-CN`/`en-US`，默认中文 |
| attachments | list[string] | 上传文件 file_id（可选）。服务端将文件移入 `data/uploads/{会话ID}/` 并注入路径指令 |

**SSE 事件类型与前端行为映射**

| type | 触发时机 | 前端行为（原型对照） |
|---|---|---|
| `status` | 阶段推进（含 `phase`: thinking/tooling/subagent…） | 顶部/气泡内的状态行（"正在执行 xx..."） |
| `thinking_start` | 深度思考开始 | 显示"思考中"折叠区 |
| `thinking_token` | 思考增量文本 | 追加到思考区（可折叠动画） |
| `reasoning` | 兼容别名（思考增量） | 同上 |
| `token` | 回答增量文本 | 逐字追加到回答气泡 |
| `tool_start` | 工具开始（`tool_name`/`tool_input`） | 消息内显示工具步骤条 |
| `tool_end` | 工具结束（`output` 预览） | 步骤条打勾 |
| `subagent_start` / `subagent_end` | 子Agent 生命周期 | 显示"子任务"分组 |
| `chain_start` / `chain_end` | 子图进出 | 一般仅调试用 |
| `llm_start` / `llm_end` | LLM 调用边界 | 可用于统计调用次数 |
| `log` | 过程日志（`level`/`message`） | 开发者面板 |
| `interrupt` | HITL 人工介入请求 | 弹出确认/编辑 UI（按需） |
| `full_text` | 完成前的完整回答（已注入下载链接） | 用它整体替换气泡内容（纠偏流式拼接） |
| **`done`** | 本轮完成 | 结束加载态；**读取 `artifacts` 渲染产物卡片**（含 `kind` 区分主报告与辅助文件） |
| `error` | 出错/配额超限（`error=quota_exceeded`） | 错误气泡提示 |

**done 事件示例**

```json
{
  "type": "done",
  "elapsed_ms": 18342.5,
  "thread_id": "conv-20260819-001",
  "intent": "oee_capacity",
  "llm_call_count": 6,
  "tool_call_count": 4,
  "tool_calls": ["execute", "analyze_date"],
  "event_count": 57,
  "metrics": null,
  "subagent_outputs": {},
  "token_usage": {"total_tokens": 12043, "prompt_tokens": 9800, "completion_tokens": 2243},
  "artifacts": [
    {"name": "oee_report.pdf", "ext": "pdf", "kind": "report", "size": 88213, "mtime": 1766083200,
     "path": "log/output/conv-20260819-001/oee_report.pdf",
     "url": "http://host:8000/download?filename=log%2Foutput%2Fconv-20260819-001%2Foee_report.pdf",
     "inline_url": "http://host:8000/download?filename=...&inline=1"},
    {"name": "oee_trend.png", "ext": "png", "kind": "image", "size": 48213, "mtime": 1766083200,
     "path": "log/output/conv-20260819-001/oee_trend.png",
     "url": "http://host:8000/download?filename=log%2Foutput%2Fconv-20260819-001%2Foee_trend.png",
     "inline_url": "http://host:8000/download?filename=...&inline=1"},
    {"name": "oee_summary.csv", "ext": "csv", "kind": "data", "size": 3120, "mtime": 1766083201,
     "path": "log/output/conv-20260819-001/oee_summary.csv",
     "url": "http://host:8000/download?filename=...",
     "inline_url": "http://host:8000/download?filename=...&inline=1"}
  ]
}
```

- `artifacts`：本轮生成的**全部结构化产物**（见 §10 收集规则），无产物时省略该字段；
- `artifacts[i].kind`：产物类别 `report`（主报告 PDF）/`md`/`html`/`image`/`data`/`log`/`file`，前端据此区分主报告与辅助文件；
- 所有文件字段已统一到 `artifacts`，旧字段 `report_links` 已移除（**破坏性变更**）；
- 配额超限：HTTP 200，SSE `{"type":"error","error":"quota_exceeded","message":"..."}`。

---

## 7. 非流式对话

### `POST /chat`

请求体与 §6 完全一致（含 `attachments`）。返回单 JSON：

```json
{
  "answer": "...(已含报告下载链接)",
  "elapsed_ms": 9123.4,
  "thread_id": "conv-20260819-001",
  "intent": "oee_capacity",
  "tool_calls": ["execute"],
  "llm_call_count": 5,
  "tool_call_count": 3,
  "event_count": 40,
  "message_count": 12,
  "artifacts": [ {同 §6 done.artifacts 元素} ],
  "metrics": null,
  "subagent_outputs": {},
  "token_usage": {"total_tokens": 9876}
}
```

配额超限 → HTTP `429`，`detail: {"error":"quota_exceeded","message":"..."}`。

---

## 8. 会话列表与历史

均为既有接口（用户隔离），此处列出门户所需的子集：

| 接口 | 说明 | 门户用途 |
|---|---|---|
| `GET /conversations?page=1&page_size=20&keyword=xx` | 分页会话列表 | 侧边栏 |
| `GET /conversations/{thread_id}` | 消息明细（正序分页） | 恢复会话内容与产物 |
| `GET /conversations/{thread_id}/export?format=json\|markdown` | 导出 | 导出按钮 |
| `DELETE /conversations/{thread_id}` | 删除会话 | 右键删除（**同时清理产物/附件目录**） |
| `POST /conversations/batch-delete` `{"thread_ids":[...]}` | 批量删除 | 多选删除（同上清理） |

**历史消息中的产物/附件字段**（`GET /conversations/{thread_id}` 响应，每条消息顶层）：

```json
{
  "id": 123,
  "role": "assistant",
  "content": "...",
  "metadata_json": {
    "type": "chat_stream",
    "artifacts": [ {同 §6 done.artifacts 元素} ],
    "attachments": null
  },
  "artifacts": [ ... ],        // 顶层快捷字段（无则 null）
  "attachments": null,         // 用户消息携带的附件清单（无则 null）
  "created_at": "2026-08-19 10:30:00"
}
```

- `role=user` 的消息：`attachments` 为
  `[{file_id, name, size, path: "data/uploads/{tid}/{name}", vpath: "/data/uploads/{tid}/{name}"}]`；
- `role=assistant` 的消息：`artifacts` 为产物卡片数组。
- 恢复历史时注意：产物文件随会话删除会被清理，`url` 失效（404）时前端降级显示"文件已清理"。

---

## 9. 产物下载与预览

### 基础 URL 解析规则（重要）

产物链接中的 host（`url`、`inline_url`）按以下优先级解析，
**与环境无关地保持公网可达**：

| 优先级 | 来源 | 说明 |
|---|---|---|
| 1 | 环境变量 `PUBLIC_BASE_URL` | 部署时在 `start_monitor.sh` 固定 `http://<公网IP>:8000`，**永久生效**，与请求来源无关 |
| 2 | `X-Forwarded-Host` / `X-Forwarded-Proto` | 反向代理透传原始访问地址（未设环境变量时） |
| 3 | 请求 Host 头（`request.base_url`） | 直连场景（如前端直连公网 IP:8000） |

> 背景：若仅按请求 Host 解析，前端经 nginx/本机转发访问服务时，
> 链接会变成 `http://127.0.0.1:8000/...`，在用户浏览器不可达。
> 当前部署已固定 `PUBLIC_BASE_URL=http://121.196.159.135:8000`。

### `GET /download`

| 参数 | 说明 |
|---|---|
| `filename` | URL 编码的项目内相对路径，如 `log%2Foutput%2F{tid}%2Fchart.png`；兼容旧的纯文件名形式（在白名单根内递归匹配） |
| `inline` | `1` 时浏览器内联展示（`Content-Disposition: inline`），用于预览弹窗 `<img>/<iframe>` |
| `token` | 可选 JWT。`<a>/<iframe>` 等无法携带 Header 的场景使用；不传则保持历史行为 |

- 允许后缀：`.md .pdf .png .jpg .jpeg .csv .xlsx .log .txt .html .json`；
- MIME：pdf→`application/pdf`、png→`image/png`、csv→`text/csv`、xlsx→ooxml 表格、md→`text/markdown`、log/txt→`text/plain`、html→`text/html`、json→`application/json`；
- 下载（默认）：`Content-Disposition: attachment`；预览：`inline=1`；
- 白名单根：`data/`、`log/output/`、`data/uploads/`、技能兼容数据目录。

**错误**：404 文件不存在；400 后缀不在白名单；401（仅当显式传入无效 `token`）。

---

## 10. 会话产物目录隔离机制

每个会话（`thread_id`）拥有两个专属目录，删除会话时一并清理：

| 目录 | 用途 |
|---|---|
| `log/output/{thread_id}/` | 本会话生成的**产物**（图表/数据/报告，`artifacts` 的主要来源） |
| `data/uploads/{thread_id}/` | 本会话**上传的输入文件**（`attachments` 落位处） |

**实现方式**：每次 `/chat` 与 `/chat/stream` 请求，服务端都会向 Agent 注入工作区指令——

> 本轮生成的所有文件必须保存到 `log/output/{thread_id}/`：
> ① 脚本支持 `--output_dir/--output` 参数时传入该目录；② 输出目录写死时，执行后把新产物 `mv` 进该目录；③ 禁止写入 /tmp 或脚本目录。

**artifacts 收集规则**（done 事件 / ChatResponse.artifacts）：

1. `log/output/{thread_id}/` 内、**本次请求时间窗内**新增/修改的白名单文件（兜底全集）；
2. 工具输出 JSON 契约（`md`/`final_md`/`pdf` 键）解析出的路径；
3. `execute`/`bash` 工具输出文本扫描出的白名单内真实路径。

三来源去重合并，按修改时间升序，单轮上限 50 项。

---

## 11. 上传文件作为技能输入的约定

附件随消息发送时，服务端完成两件事：

1. **落位**：`data/uploads/tmp/{fid}_{name}` → `data/uploads/{thread_id}/{name}`（同目录重名自动加 `{fid}-` 前缀；跨会话复用同一附件时复制）；
2. **注入路径指令**（Agent 可见）：

```
- 产线数据.csv（20480 字节）
  - 技能脚本/execute 使用相对路径：data/uploads/conv-20260819-001/产线数据.csv
  - read_file 等文件工具使用虚拟路径：/data/uploads/conv-20260819-001/产线数据.csv
调用技能脚本时请把上述路径作为输入参数传入（如 --csv/--input/--file）；
需要查看内容时用 read_file 读取。不要自行复制或移动这些文件。
```

- 技能脚本（execute/bash）的工作目录即项目根，**相对路径可直接用**；
- `read_file/write_file` 等文件工具使用虚拟路径；
- 前端无需感知路径，只负责展示 `attachments` 元数据（文件名/大小）。

---

## 12. 错误码汇总

| HTTP | 场景 | 说明 |
|---|---|---|
| 401 | 门户/上传/文件接口未带或无效 JWT | SSE 对话接口除外（以 error 事件返回） |
| 403 | 访问/操作非本人上传文件 | |
| 404 | 会话/文件不存在；产物已被会话删除清理 | |
| 400 | 上传字段缺失、发送后移除附件、不支持的后缀 | |
| 413/超限 | 单文件 > 50MB（记入 failures 不整体报错）；对话配额超限 429 | |
| 429 | 非流式对话配额超限 | `detail.error = "quota_exceeded"` |

---

*变更记录*

| 日期 | 版本 | 说明 |
|---|---|---|
| 2026-08-19 | v1.0 | 初版：门户状态/上传/附件指令/产物卡片/预览下载/目录隔离契约 |
