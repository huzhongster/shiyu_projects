# 门户状态、聊天附件与文件下载

`/api/portal/*`（服务自述）、`/api/chat/upload`、`/api/chat/files/{file_id}`（附件
暂存 + 解析）以及 `/download`（产物文件出口）。

- 附件**元数据**存 MySQL `cc_chat_attachment` 表（`core/attachment_repo.py`）；
  **文件字节**落 `data/uploads/`。历史遗留的 `data/uploads/index.json` 已不再读写。
- 附件两种生命周期状态：`tmp`（暂存）→ `sent`（已随消息发送，移入会话子目录）；
  `sent` 之后不能再删（记录已进入对话历史）。
- **上传即解析**（`core/attachment_parse.py`）：文本类抽正文并生成摘要，
  图片走多模态视觉模型（`core/mm_runtime.py`）转成文字描述，摘要写入 DB、
  全文按需重解析（工具 `attachment_read`）。
- 无鉴权（`auth: "disabled"`），`user_id` 恒为 `null`

---

## 1. `GET /api/portal/status` — 门户自述

无参数。给前端首屏用：我是谁、用什么模型、装了几个技能、能不能用。

```json
{"status":"ok",
 "service":"Changcheng Diecast Agent",
 "model":"deepseek-v4-flash",
 "skills_count":15,
 "version":"1.0.0",
 "auth":"disabled",
 "storage":{
   "store_table":"cc_chat_attachment","store_ok":true,"store_error":null,
   "upload_root":"/root/projects/changcheng_project/data/uploads",
   "legacy_index_file":"/root/projects/changcheng_project/data/uploads/index.json",
   "legacy_index_exists":true,
   "file_count":0,"staged_count":0,"sent_count":0,
   "parsed_count":0,"failed_count":0,
   "allowed_exts":[".csv",".docx",".html",".jpeg",".jpg",".json",".log",
                   ".md",".pdf",".png",".txt",".xlsx"],
   "max_size_mb":50,"max_images":5,"max_docs":5,"max_files":10},
 "limits":{"maxImages":5,"maxDocs":5,"maxFiles":10,"maxMb":50.0,"maxImageMb":10.0,
           "allowedExts":[".csv",".docx",".html",".jpeg",".jpg",".json",
                          ".log",".md",".pdf",".png",".txt",".xlsx"]}}
```

| 字段 | 说明 |
|---|---|
| `status` | 固定 `"ok"`；服务没起来时请求本身就会失败 |
| `skills_count` | 交付技能数（即 `skills/cc-*` 目录数） |
| `auth` | 固定 `"disabled"` —— 本项目**没有登录体系**，不要据此做权限判断 |
| `storage.*` | 与 §2 同源（`/api/portal/storage` 的 `success` 版） |
| `limits` | **前端上传前校验用**：`maxImages` / `maxDocs`（图片与文档各自独立计数）、`maxFiles`（总量兑底）/ `maxMb` / `maxImageMb` / `allowedExts`（`conf/attachment_limits.json` 生效值） |

另有一个运维用的 `GET /health`（同在 `routes/system_routes.py`）：

```json
{"status":"ok","service":"Changcheng Diecast Agent","version":"1.0.0",
 "model":"deepseek-v4-flash",
 "runtime":{"PROJECT_ROOT":"...","LOG_DIR":"...","OUTPUT_DIR":"...",
            "REPORT_DIR":"...","UPLOAD_DIR":"...","LLM_MODEL":"str",
            "APP_VERSION":"str","DOWNLOAD_ROOTS":"list","SERVICE_NAME":"str",
            "agent":"CompiledStateGraph","db_init_result":"dict",
            "_save_usage_record":"function","record_model_response":"function",
            "snapshot_usage":"function"}}
```

加 `?deep=1` 才会探测外部依赖（较慢，供运维使用），多出两块：

```json
{"mysql":{"...":"core.config_manager.ping() 的结果"},
 "influxdb":{"ok":true,"url":"...","org":"...","bucket":"changcheng_line_ts",
             "measurement":"equipment_ts","token":"***"}}
```

> `runtime` 是 `core/app_runtime.snapshot()` 的内容，**值位置显示的是类型名**
> （`"str"` / `"list"` / `"PosixPath"`），不是具体值——这是刻意避免泄露
> 路径与密钥。token 恒为 `"***"`。

---

## 2. `GET /api/portal/storage` — 附件存储现状

```json
{"success":true,
 "store_table":"cc_chat_attachment","store_ok":true,"store_error":null,
 "upload_root":"/root/projects/changcheng_project/data/uploads",
 "legacy_index_file":"/root/projects/changcheng_project/data/uploads/index.json",
 "legacy_index_exists":true,
 "file_count":1,"staged_count":1,"sent_count":0,
 "parsed_count":1,"failed_count":0,
 "allowed_exts":[".csv",".docx",".html",".jpeg",".jpg",".json",".log",
                 ".md",".pdf",".png",".txt",".xlsx"],
 "max_size_mb":50,"max_files":5}
```

- `file_count == 0` 与 `staged_count == 0` 是**正常状态**（干净部署）。
- `staged_count` 长期不为 0 说明前端上传后没随消息发送，附件会一直占着
  `data/uploads/tmp/`（超过 `ttl_days`（默认 7 天）会被惰性清理）。
- `store_ok=false` / `store_error` 非空 = MySQL 不可用，此时上传直接 **503**。
- `legacy_*` 只是把旧的 `index.json` 现状报出来供对比，**不再作为数据源**。

---

## 3. `POST /api/chat/upload` — 上传附件

`multipart/form-data`，字段名 **`files`**（复数，可一次传多个）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `files` | file[] | ✅ | 缺这个字段 → **422** `Field required`（`loc: ["body","files"]`） |
| `thread_id` | str | ❌ | 关联会话 id；带上后同一会话内同名同内容文件不会重复存（返回已有记录） |

成功（**部分成功也是 200**）：

```json
{"success":true,
 "files":[{"file_id":"b6fe9fdbda66","attachmentId":"b6fe9fdbda66",
           "thread_id":null,"name":"cc_small.csv","ext":".csv",
           "kind":"document","mime":"text/csv; charset=utf-8",
           "size":300000,"path":"data/uploads/tmp/b6fe9fdbda66_cc_small.csv",
           "status":"tmp",
           "parseStatus":"ready","format":"csv","pages":0,"sheets":0,
           "rows":975,"chars":280106,"summaryLine":"CSV 表格 · 975 行",
           "error":null,
           "previewUrl":"/download?filename=data/uploads/tmp/b6fe9fdbda66_cc_small.csv&inline=1",
           "url":"http://localhost:8000/download?filename=data/uploads/tmp/b6fe9fdbda66_cc_small.csv",
           "createdAt":"2026-11-20 15:52:09","duplicated":false}],
 "failures":[],
 "limits":{"maxImages":5,"maxDocs":5,"maxFiles":10,"maxMb":50.0,"maxImageMb":10.0,"allowedExts":[".csv","…"]}}
```

> `path` 与 `url` **都要返回**：`path` 是相对项目根的真路径，前端必须用它
> 配自己的请求封装取字节；`url` 里的 host 经开发代理（`changeOrigin: true`）
> 会被写成 `127.0.0.1:8000`，远程浏览器打不开。`previewUrl` 是同源相对路径，
> 图片缩略图直接用它即可。

> ⚠️ **`path` / `previewUrl` 会随发送而失效。** 上传后文件在
> `data/uploads/tmp/{file_id}_{name}`，附件随消息发送时会被移入
> `data/uploads/{thread_id}/{name}`（见 §6），此时上传响应里拿到的 `path`
> 与 `previewUrl` 立刻 404。前端有两条正确做法：
> 1. 聊天气泡里的图片缩略图优先用**本地 `URL.createObjectURL(file)`**（页面存活
>    期内一直有效），不要把上传响应的 `previewUrl` 传给气泡；
> 2. 点下载时先 `GET /api/chat/files/{file_id}` 拿最新 `path`，再拼
>    `/download?filename=`。
> 历史回放场景直接读数据库里的 `stored_path`，不存在这个问题。

**上传即解析**，所以 `files[]` 里同时带了解析结果（详见 §6）：

| 字段 | 说明 |
|---|---|
| `kind` | `"image"` / `"document"`（前端据此选图标 / 缩略图） |
| `parseStatus` | `ready` 解析成功 / `failed` 失败（**失败也能发**，AI 会看到失败原因） |
| `format` | `text` `markdown` `csv` `json` `html` `docx` `xlsx` `pdf` `image` |
| `pages` / `sheets` / `rows` / `chars` | 页数 / 表数 / 数据行数 / 字符数（`rows` 对外是 `rows`，DB 列叫 `row_count`） |
| `summaryLine` | 一行摘要（前端 chip 的 tooltip）；失败时是错误原因首行 |
| `error` | 解析失败原因（`parseStatus=failed` 时非空） |
| `limits` | 与 `/api/portal/status` 的 `limits` 同源 |

被拒的文件放 `failures`，不影响其它文件（**图片/文档各自超额时**，多出的文件进这里）：

```json
{"success":true,"files":[],
 "failures":[{"name":"x.exe","reason":"不支持的文件类型: .exe"},
             {"name":"6.png","reason":"单次最多上传 5 张图片"},
             {"name":"6.docx","reason":"单次最多上传 5 个文档"}]}
```

### 约束

| 项 | 值 | 依据 |
|---|---|---|
| 后缀白名单 | `.md .pdf .png .jpg .jpeg .csv .xlsx .log .txt .html .json .docx` | `core/attachments.py::ALLOWED_UPLOAD_EXTS` |
| 单文件大小 | 文档 50 MB / 图片 10 MB | `MAX_UPLOAD_SIZE` / `max_image_mb`，超出抛 `UploadTooLarge` → 进 `failures` |
| 图片数量 | 5 | `max_images`（`conf/attachment_limits.json`），与文档分开计数 |
| 文档数量 | 5 | `max_docs`（`conf/attachment_limits.json`），与图片分开计数 |
| 总量兑底 | 10 | `max_files`，仅防止单次请求塞进过多文件 |
| docx 内嵌图片 | 最多解析 10 张，单张说明 ≤ 500 字 | `max_doc_images` / `doc_image_chars`；小于 `doc_image_min_bytes`（2KB）视为图标跳过，EMF/WMF 跳过 |
| **刻意不收** | `.py` / `.sh` / `.zip` / `.webp` / `.bmp` | 技能脚本只需读数据文件，不需要执行用户代码 |
| 落盘位置 | `data/uploads/tmp/{file_id}_{原名}` | 状态 `tmp` |
| 存储不可用 | 所有文件都失败 → **503** | MySQL 连不上（`StoreUnavailable`） |

`file_id` 是 12 位十六进制串；`url` 前缀由
`routes/chat_portal_routes.py::get_public_base_url()` 解析，优先顺序：

1. 环境变量 `PUBLIC_BASE_URL`（无尾斜杠）
2. 反向代理头 `X-Forwarded-Host` + `X-Forwarded-Proto`
3. 请求自身的 `request.base_url`

> 部署到别的端口/域名时**必须**设 `PUBLIC_BASE_URL`，否则前端拿到的下载链接
> 指向错误的主机。本地开发常设为 `PUBLIC_BASE_URL=http://localhost:8000`。

---

## 4. `GET /api/chat/files/{file_id}` — 查询附件

返回的 DTO 与 §3 的 `files[]` 元素**完全一致**，外层包一层：

```json
{"success":true,"file_id":"b6fe9fdbda66","attachmentId":"b6fe9fdbda66",
 "name":"cc_small.csv","ext":".csv","kind":"document","mime":"text/csv",
 "size":300000,"bytes":300000,"status":"tmp","thread_id":null,
 "path":"data/uploads/tmp/b6fe9fdbda66_cc_small.csv",
 "parseStatus":"ready","format":"csv","rows":975,"chars":280106,
 "summaryLine":"CSV 表格 · 975 行","error":null,
 "previewUrl":"/download?filename=data/uploads/tmp/b6fe9fdbda66_cc_small.csv&inline=1",
 "url":"http://localhost:8000/download?filename=data/uploads/tmp/b6fe9fdbda66_cc_small.csv",
 "createdAt":"2026-11-20 15:52:09"}
```

| 字段 | 说明 |
|---|---|
| `status` | `tmp` 暂存 / `sent` 已随消息发送（此时 `thread_id` 非空，`path` 在会话子目录下） |
| `path` | 相对项目根的路径，可直接拼进 `/download?filename=` |
| `rows` | 表格/文本数据行数（DB 列 `row_count`，命名避开 MySQL 保留字 `ROWS`） |

不存在 → **404** `{"detail":"文件不存在或已被移除"}`（**纯字符串 detail**）。

---

## 5. `DELETE /api/chat/files/{file_id}` — 移除附件

```json
{"success":true,"file_id":"b6fe9fdbda66","message":"已移除"}
```

删完再查 → 404 `文件不存在或已被移除`。删除是**物理删除**（DB 记录 + 落盘文件），
不可恢复。已随消息发送（`status=sent`）的附件**不能删** → **400**
`文件已随消息发送，无法移除`（它已经是对话历史的一部分）。

---

## 6. 附件解析管线（上传即解析）

```mermaid
flowchart LR
    A[POST /api/chat/upload] --> B[落盘 data/uploads/tmp/]
    B --> C{kind}
    C -->|document| D[core/doc_parse.py\n抽正文 / 表格 / 页数]
    C -->|image| E[core/mm_runtime.py\n视觉模型转文字描述]
    D --> F[生成摘要 summary\n（表头 + 前 N 行）]
    E --> F
    F --> G[(cc_chat_attachment\nsummary / parse_status)]
    G --> H[POST /chat\n注入 Prompt 前缀]
    H --> I[attachment_read\n按行精读全文]
```

| 环节 | 文件 | 要点 |
|---|---|---|
| 格式分派 | `core/doc_parse.py::parse_file` | **永不抛异常**：失败一律 `ok=false` + `error`，上传仍算成功 |
| 摘要 | `core/attachment_parse.py::parse_row` | 长表只放表头 + `inline_table_rows` 行，正文截断到 `inline_chars` |
| 图片 | `core/mm_runtime.py::describe_image` | 走独立的视觉模型（`config/llm_config.json` 的 `multimodal` 块）；主链路模型是纯文本，**图片不进 Agent 消息** |
| 注入 | `core/attachment_parse.py::build_context` | 本轮附件拼成 Prompt 前缀（`inline_total_chars` 封顶），并产出 SSE 的 `attachment_parse` 事件 |
| 精读 | 工具 `attachment_read(id, selector, offset, limit)` | 需要具体某行时按行区间读全文，避免预先把大表塞进 Prompt |
| 清理 | `purge_expired()` | 超过 `ttl_days` 的 `tmp` 附件惰性清理（每次上传最多清一次） |

限额来源：`conf/attachment_limits.json`（可热改，每次调用重读）。

---

## 7. `GET /download` — 产物文件出口

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `filename` | str | 必填 | 两种形态：`data/uploads/tmp/x.txt`（相对项目根的子路径，推荐）或 `x.txt`（basename，旧链接兼容） |
| `inline` | int | `0` | `1` = 浏览器内预览（`Content-Disposition: inline`），`0` = 下载 |

支持的后缀（`core/paths.py::DOWNLOAD_ALLOWED_EXTS`）：
`.md .pdf .png .jpg .jpeg .csv .xlsx .log .txt .html .json .docx`

白名单根（`DOWNLOAD_ROOTS`，按优先级）：

1. `log/reports/` —— 预留的结构化报告目录（目前为空壳，保留兼容）
2. `tmp/skills_report/` —— 技能脚本默认产出目录
3. `log/output/` —— 会话产物（**`finalize_report` 写这里**）
4. `data/uploads/` —— 会话上传附件
5. `data/` —— 历史产物兼容

### 安全规则

- 子路径形态必须**落在某个白名单根内**，且拒绝绝对路径、含 `..` 的路径、
  任何以 `.` 开头的路径段。
- basename 形态按根目录顺序 `rglob` 查找（旧链接兼容）。
- 后缀不在白名单 → **403** `不支持的文件类型: .exe，仅允许 ...`
- 找不到 / 越界 → **404** `File not found: <原样回显>`

> **报告产物不要再手拼 `log/reports/` 的链接。** `finalize_report(md_path, title)`
> 会把 Markdown 写成三件套并落在**本次会话目录** `log/output/{thread_id}/`：
> `r.md` + `r.html`（`markdown2` 渲染，CJK 字体栈）+ `r.pdf`（weasyprint CLI，
> 引擎缺失时自动跳过），并把路径写进工具返回的契约
> `{"result":true,"md":…,"html":…,"pdf":…}`。
> 这些路径由 `collect_artifacts()` 汇总成 `artifacts[]`，前端按其中的
> `path` / `is_primary` 渲染下载卡片即可 —— 完整契约见
> [`report_download_frontend.md`](./report_download_frontend.md)。
>
> 中文文件名交给 Starlette 编码（RFC 5987 的 `filename*=utf-8''…`）。
> **不要**手写 `Content-Disposition`：头部只允许 latin-1，中文会抛
> `UnicodeEncodeError` → 500。

---

## 8. 典型前端流程

```mermaid
sequenceDiagram
    participant U as 用户
    participant FE as 前端
    participant BE as 服务端
    U->>FE: 选择 / 拖拽 / 粘贴文件
    FE->>BE: POST /api/chat/upload (files + thread_id)
    BE->>BE: 落盘 + 解析（文档抽文 / 图片视觉）
    BE-->>FE: {file_id, parseStatus, summaryLine, limits}
    U->>FE: 发送问题（可只传附件）
    FE->>BE: POST /chat/stream (+ attachments)
    BE-->>FE: SSE attachment_parse（每个附件 1 条）
    BE-->>FE: SSE llm_start / tool_* / token …
    BE->>BE: 附件 tmp → sent，移入会话目录
    U->>FE: 点开图片缩略图 / 下载附件
    FE->>BE: GET /download?filename=data/uploads/{tid}/x.png&inline=1
    BE-->>FE: 文件字节（Blob）
```

（`attachments` 的传参与 `POST /chat` / `POST /chat/stream` 的入参见
`api_docs/chat_api.md`；未随消息发送的附件可用
`DELETE /api/chat/files/{file_id}` 清理。）

---

## 9. 错误码

| HTTP | 形态 | 触发条件 |
|---|---|---|
| 404 | `{"detail":"文件不存在或已被移除"}` | 附件 id 不存在 |
| 400 | `{"detail":"文件已随消息发送，无法移除"}` | 删除 `status=sent` 的附件 |
| 503 | `{"detail":"附件存储暂不可用…"}` | MySQL 不可用（`StoreUnavailable`） |
| 404 | `{"detail":"File not found: x"}` | `/download` 找不到或越界 |
| 403 | `{"detail":"不支持的文件类型: .exe，仅允许 ..."}` | `/download` 后缀白名单 |
| 422 | FastAPI 结构 | 上传缺 `files` 字段 |
| 200 | `files:[]` + `failures:[...]` | 上传被业务规则拒绝（**不是错误响应**） |
| 200 | `parseStatus:"failed"` | 解析失败（仍可发送，AI 会看到失败原因） |
