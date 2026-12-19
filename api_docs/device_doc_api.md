# 设备文档 RAG 知识库 — API 接口技术文档

> **版本**: v1.0  
> **更新日期**: 2026-06-17  
> **Base URL**: `http://<host>:8000`  
> **API Prefix**: `/api/documents`

---

## 目录

1. [系统架构概述](#1-系统架构概述)
2. [文档处理管道](#2-文档处理管道)
3. [数据模型定义](#3-数据模型定义)
4. [API 端点详解](#4-api-端点详解)
   - [POST /api/documents/upload](#41-post-apidocumentsupload) — 上传文档
   - [GET /api/documents](#42-get-apidocuments) — 文档列表
   - [GET /api/documents/{task_id}](#43-get-apidocumentstask_id) — 文档详情
   - [DELETE /api/documents/{task_id}](#44-delete-apidocumentstask_id) — 删除文档
   - [POST /api/documents/search](#45-post-apidocumentssearch) — 混合搜索
   - [GET /api/documents/{task_id}/chunks](#46-get-apidocumentstask_idchunks) — 文本块列表
   - [GET /api/documents/{task_id}/summary](#47-get-apidocumentstask_idsummary) — LLM 摘要
5. [配置说明](#5-配置说明)
6. [错误码说明](#6-错误码说明)

---

## 1. 系统架构概述

设备文档 RAG 知识库模块（`device_management/`）提供了一套完整的文档智能处理与语义检索能力。核心组件包括：

```mermaid
flowchart LR
    A[前端上传文档] --> B[FastAPI 路由层<br/>/api/documents/*]
    B --> C[DocumentParser<br/>核心编排器]
    C --> D1[convert_document_to_images<br/>文档→图片]
    C --> D2[PP-OCRv5<br/>图片→文本]
    C --> D3[RecursiveCharacterTextSplitter<br/>文本切片]
    C --> D4[LLM Embedding<br/>向量化]
    C --> D5[Whoosh 索引<br/>全文检索]
    C --> D6[LLM Summary<br/>结构化摘要]
    D4 --> E[(SQLite<br/>向量存储)]
    D5 --> F[(Whoosh<br/>倒排索引)]
    E --> G[混合检索<br/>BM25 + 余弦相似度]
    F --> G
```

**技术栈**:

| 层级 | 技术选型 | 说明 |
|------|---------|------|
| Web 框架 | FastAPI | 异步路由、后台任务、文件上传 |
| OCR 引擎 | PP-OCRv5 (ONNX) | 检测+识别+方向分类三模型 |
| 文本切片 | RecursiveCharacterTextSplitter | 按段落/句子边界智能切分 |
| 文本嵌入 | DeepSeek V4 Pro (4096d) | LLM 实时生成向量 |
| 全文检索 | Whoosh + jieba 分词 | BM25 算法，中文友好 |
| 向量存储 | SQLite (BLOB) | L2 归一化后存储，余弦相似度检索 |
| LLM 摘要 | DeepSeek V4 Pro | 结构化 JSON 摘要生成 |

---

## 2. 文档处理管道

### 2.1 管道总览

```
原始文档 → 格式检测 → 每页切图 → PP-OCRv5 识别 → 文本切片 → 嵌入 & 索引 & 摘要
```

### 2.2 处理分支

根据文档格式，管道自动选择不同的处理路径：

| 文件类型 | 扩展名 | 处理方式 |
|---------|--------|---------|
| **PDF** | `.pdf` | pypdfium2 每页渲染为 JPG → OCR |
| **Word** | `.docx` | python-docx 转图片 → OCR |
| **PowerPoint** | `.pptx` | python-pptx 每页转图片 → OCR |
| **TXT** | `.txt` | PIL 渲染为图片 → OCR |
| **图片** | `.jpg/.png/.bmp/.gif/.tiff` | 直接作为单页图片 → OCR |
| **普通 Excel** | `.xls/.xlsx` | pandas 读表格 → 直接转文本（不 OCR） |
| **FAQ Excel** | `.xls/.xlsx` | 启发式检测 FAQ 格式 → 按行提取结构化字段 |

### 2.3 OCR 模型详情

- **模型路径**: `static/ppocr-v5/`
- **检测模型**: `ppocrv5_mobile_det_infer.onnx` — 文字区域检测
- **识别模型**: `ppocrv5_mobile_rec_infer.onnx` — 文字内容识别
- **方向分类**: `ch_ppocr_mobile_v2.0_cls_infer.onnx` — 文字方向校正
- **字符字典**: `ppocrv5_dict.txt`
- **运行时**: ONNX Runtime，CPU 推理

### 2.4 文档处理状态机

```
queued → processing → completed
                    ↘ failed → (错误信息记录)
```

| 状态 | 含义 |
|------|------|
| `queued` | 已上传，等待后台处理 |
| `processing` | 正在处理中（OCR/切片/索引） |
| `completed` | 所有处理步骤完成，可检索 |
| `failed` | 处理失败，查看 `error_message` |

---

## 3. 数据模型定义

### 3.1 请求模型

#### SearchRequest — 搜索请求

```json
{
  "query": "设备故障怎么处理？",
  "top_k": 10,
  "whoosh_weight": 0.5,
  "vector_weight": 0.5
}
```

| 字段 | 类型 | 必填 | 默认值 | 约束 | 说明 |
|------|------|------|--------|------|------|
| `query` | `string` | ✅ | — | — | 搜索查询文本 |
| `top_k` | `int` | ❌ | `10` | `1 ≤ top_k ≤ 100` | 返回结果数量 |
| `whoosh_weight` | `float` | ❌ | `0.5` | `0.0 ≤ x ≤ 1.0` | 全文检索权重 |
| `vector_weight` | `float` | ❌ | `0.5` | `0.0 ≤ x ≤ 1.0` | 向量检索权重 |

### 3.2 响应模型

#### DocumentResponse — 文档信息

```json
{
  "task_id": "550e8400-e29b-41d4-a716-446655440000",
  "original_filename": "设备维修手册.pdf",
  "status": "completed",
  "total_pages": 42,
  "total_chunks": 85,
  "error_message": null,
  "created_at": "2026-06-17T10:30:00.123456",
  "updated_at": "2026-06-17T10:32:15.654321"
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `task_id` | `string` (UUID) | 文档唯一任务标识 |
| `original_filename` | `string` | 上传时的原始文件名 |
| `status` | `enum` | `queued` / `processing` / `completed` / `failed` |
| `total_pages` | `int` | 文档总页数 |
| `total_chunks` | `int` | 文本切片总数 |
| `error_message` | `string?` | 失败时的错误信息 |
| `created_at` | `string?` (ISO 8601) | 创建时间 |
| `updated_at` | `string?` (ISO 8601) | 最后更新时间 |

#### SearchResult — 搜索结果项

```json
{
  "content": "当设备出现 E001 故障码时，应首先检查...",
  "score": 0.87,
  "source": "hybrid",
  "file_path": "/data/documents/uuid_手册.pdf",
  "file_handle_id": "550e8400-...",
  "chunk_index": 12,
  "title": "设备故障诊断手册"
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `content` | `string` | 匹配到的文本块内容 |
| `score` | `float` | 相关性分数（已加权） |
| `source` | `enum` | `whoosh` / `vector` / `hybrid`（双路命中） |
| `file_path` | `string` | 源文件存储路径 |
| `file_handle_id` | `string` | 所属文档的 `task_id` |
| `chunk_index` | `int` | 文本块在文档中的序号 |
| `title` | `string` | 文档标题（来自 LLM 摘要） |

#### ChunkResponse — 文本块

```json
{
  "id": 1,
  "content": "第一章 设备安装说明\n1.1 安装环境要求...",
  "chunk_index": 0,
  "file_handle_id": "550e8400-..."
}
```

#### SummaryResponse — LLM 摘要

```json
{
  "title": "海尔TV2024维修手册",
  "device_type": "电视机",
  "device_name": "海尔 TV2024",
  "device_id": "TV-2024-HR",
  "summary": "本文档包含海尔TV2024的故障诊断流程、常见故障码...",
  "raw": { "title": "...", "summary_list": [...] }
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `title` | `string?` | 文档标题 |
| `device_type` | `string?` | 设备类型 |
| `device_name` | `string?` | 设备名称 |
| `device_id` | `string?` | 设备编号 |
| `summary` | `string?` | 摘要文本 |
| `raw` | `object?` | LLM 原始返回的完整 JSON |

---

## 4. API 端点详解

### 4.1 POST /api/documents/upload

> **上传设备文档，后台异步处理**

#### 请求

- **Method**: `POST`
- **Content-Type**: `multipart/form-data`

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `file` | body (form) | `file` | ✅ | 文档文件 |

#### 支持的格式

`.pdf` `.docx` `.pptx` `.xls` `.xlsx` `.txt` `.jpg` `.jpeg` `.png` `.bmp` `.gif` `.tiff`

#### 响应 (200)

```json
{
  "task_id": "550e8400-e29b-41d4-a716-446655440000",
  "original_filename": "设备维修手册.pdf",
  "status": "queued",
  "message": "文档已上传，正在后台处理中"
}
```

#### 处理流程（后台异步）

1. 文件安全名校验（防路径穿越）
2. 保存到 `data/documents/{task_id}_{safe_name}`
3. `BackgroundTasks` 异步触发 `process_document()` 管道
4. 立即返回 `task_id`，处理状态通过 GET 接口轮询

#### 示例

```bash
curl -X POST http://localhost:8000/api/documents/upload \
  -F "file=@/path/to/设备手册.pdf"
```

---

### 4.2 GET /api/documents

> **列出所有已上传文档及其处理状态**

#### 请求

- **Method**: `GET`

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `status` | query | `string?` | ❌ | 按状态过滤：`queued` / `processing` / `completed` / `failed` |

#### 响应 (200)

```json
[
  {
    "task_id": "550e8400-...",
    "original_filename": "设备维修手册.pdf",
    "status": "completed",
    "total_pages": 42,
    "total_chunks": 85,
    "error_message": null,
    "created_at": "2026-06-17T10:30:00",
    "updated_at": "2026-06-17T10:32:15"
  }
]
```

#### 示例

```bash
# 列出所有文档
curl http://localhost:8000/api/documents

# 仅查看处理完成的文档
curl "http://localhost:8000/api/documents?status=completed"

# 仅查看处理失败的文档
curl "http://localhost:8000/api/documents?status=failed"
```

---

### 4.3 GET /api/documents/{task_id}

> **获取单个文档的处理详情**

#### 请求

- **Method**: `GET`

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `task_id` | path | `string` | ✅ | 文档任务 ID（上传时返回） |

#### 响应 (200)

同 [DocumentResponse](#documentresponse--文档信息)

```json
{
  "task_id": "550e8400-...",
  "original_filename": "设备维修手册.pdf",
  "status": "completed",
  "total_pages": 42,
  "total_chunks": 85,
  "error_message": null,
  "created_at": "2026-06-17T10:30:00",
  "updated_at": "2026-06-17T10:32:15"
}
```

#### 错误响应 (404)

```json
{
  "detail": "文档未找到: 550e8400-..."
}
```

---

### 4.4 DELETE /api/documents/{task_id}

> **删除文档及其所有关联数据**

#### 请求

- **Method**: `DELETE`

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `task_id` | path | `string` | ✅ | 文档任务 ID |

#### 响应 (200)

```json
{
  "message": "文档已删除",
  "task_id": "550e8400-...",
  "details": {
    "task_id": "550e8400-...",
    "whoosh_deleted": 85,
    "sqlite_deleted": 85,
    "files_removed": ["data/documents/uuid_parsed.json"]
  }
}
```

| 字段 | 说明 |
|------|------|
| `whoosh_deleted` | 从全文索引中删除的文档数 |
| `sqlite_deleted` | 从向量数据库中删除的向量条数 |
| `files_removed` | 已清理的解析中间文件列表 |

#### 删除范围

- ✅ 原始上传文件（`data/documents/`）
- ✅ Whoosh 全文索引
- ✅ SQLite 向量嵌入数据
- ✅ OCR 解析中间文件
- ✅ 任务状态记录

---

### 4.5 POST /api/documents/search

> **混合搜索文档内容（BM25 全文 + 向量语义）**

#### 请求

- **Method**: `POST`
- **Content-Type**: `application/json`

```json
{
  "query": "E001故障码怎么处理",
  "top_k": 10,
  "whoosh_weight": 0.5,
  "vector_weight": 0.5
}
```

#### 搜索算法说明

```
┌─────────────────────────────────────────────────────────────┐
│                      混合检索流程                             │
├─────────────────────────────────────────────────────────────┤
│  用户查询 "E001故障码怎么处理"                                  │
│       │                                                     │
│       ├──→ Whoosh BM25 全文检索                              │
│       │    └─ jieba 中文分词 → 倒排索引 → Top 2k 结果          │
│       │                                                     │
│       ├──→ 向量语义检索                                       │
│       │    └─ LLM 嵌入 → L2归一化 → 余弦相似度 → Top 2k 结果    │
│       │                                                     │
│       └──→ 合并去重排序                                       │
│            ├─ 同 chunk 双路命中 → source="hybrid", 分数累加     │
│            ├─ 仅全文命中 → source="whoosh"                    │
│            ├─ 仅向量命中 → source="vector"                    │
│            └─ 按加权分数降序 → 截断 Top K                       │
└─────────────────────────────────────────────────────────────┘
```

#### 权重调优建议

| 场景 | whoosh_weight | vector_weight | 说明 |
|------|:---:|:---:|------|
| 精确关键词匹配 | `0.8` | `0.2` | 搜索故障码、型号等精确术语 |
| 语义理解 | `0.2` | `0.8` | 搜索大致意思、相近概念 |
| 均衡 | `0.5` | `0.5` | 默认推荐 |

#### 响应 (200)

```json
[
  {
    "content": "当设备出现 E001 故障码时，应首先检查电源模块...",
    "score": 0.87,
    "source": "hybrid",
    "file_path": "/root/projects/.../data/documents/uuid_手册.pdf",
    "file_handle_id": "550e8400-...",
    "chunk_index": 12,
    "title": "设备故障诊断手册"
  },
  {
    "content": "E001 表示电源模块电压异常，可能原因包括...",
    "score": 0.72,
    "source": "whoosh",
    "file_path": "/root/projects/.../data/documents/uuid_手册.pdf",
    "file_handle_id": "550e8400-...",
    "chunk_index": 15,
    "title": "设备故障诊断手册"
  }
]
```

#### 示例

```bash
curl -X POST http://localhost:8000/api/documents/search \
  -H "Content-Type: application/json" \
  -d '{
    "query": "E001故障码怎么处理",
    "top_k": 5,
    "whoosh_weight": 0.5,
    "vector_weight": 0.5
  }'
```

---

### 4.6 GET /api/documents/{task_id}/chunks

> **获取某个文档的所有文本块**

#### 请求

- **Method**: `GET`

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `task_id` | path | `string` | ✅ | 文档任务 ID |

#### 响应 (200)

```json
[
  {
    "id": 1,
    "content": "第一章 设备安装说明\n1.1 安装环境要求...",
    "chunk_index": 0,
    "file_handle_id": "550e8400-..."
  },
  {
    "id": 2,
    "content": "第二章 故障诊断流程\n2.1 常见故障码一览...",
    "chunk_index": 1,
    "file_handle_id": "550e8400-..."
  }
]
```

#### 切片参数

| 参数 | 值 | 说明 |
|------|-----|------|
| `chunk_size` | 3000 字符 | 每个文本块最大长度 |
| `chunk_overlap` | 300 字符 | 相邻块之间的重叠区域 |
| 分隔符优先级 | `\n\n` → `\n` → `。` → `.` → ` ` | 优先在自然边界切分 |

---

### 4.7 GET /api/documents/{task_id}/summary

> **获取 LLM 为文档生成的结构化摘要**

#### 请求

- **Method**: `GET`

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `task_id` | path | `string` | ✅ | 文档任务 ID |

#### 响应 (200)

```json
{
  "title": "海尔TV2024维修手册",
  "device_type": "电视机",
  "device_name": "海尔 TV2024",
  "device_id": "TV-2024-HR",
  "summary": "本文档为海尔TV2024电视维修手册，涵盖故障诊断、维修流程、备件清单等内容...",
  "raw": {
    "title": "海尔TV2024维修手册",
    "device_type": "电视机",
    "device_name": "海尔 TV2024",
    "device_id": "TV-2024-HR",
    "summary_list": [
      {
        "chapter": "故障诊断流程",
        "key_points": ["电源故障检测", "屏幕故障检测", "主板故障检测"],
        "from_pages": [1, 15]
      }
    ]
  }
}
```

#### LLM 摘要 Prompt 模板

> 你是一个工业设备文档结构化摘要专家。请根据以下文档内容，提取关键信息并生成结构化 JSON。
> 输出字段包括：`title`、`device_type`、`device_name`、`device_id`、`summary_list`（含章节名、关键要点、页码范围）。

---

## 5. 配置说明

配置文件位于 `config/device_doc_config.json`：

```json
{
  "doc_storage_dir": "data/documents",
  "whoosh_index_dir": "data/documents/whoosh_index",
  "vector_db_dir": "data/documents",
  "ppocr_model_dir": "static/ppocr-v5",
  "embedding_dim": 4096,
  "chunk_size": 3000,
  "chunk_overlap": 300,
  "summary_max_workers": 50,
  "supported_formats": [
    ".pdf", ".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tiff",
    ".txt", ".docx", ".pptx", ".xls", ".xlsx"
  ]
}
```

| 配置项 | 说明 | 默认值 |
|--------|------|--------|
| `doc_storage_dir` | 上传文档和中间文件存储目录 | `data/documents` |
| `whoosh_index_dir` | Whoosh 全文索引目录 | `data/documents/whoosh_index` |
| `vector_db_dir` | SQLite 向量数据库目录 | `data/documents` |
| `ppocr_model_dir` | PP-OCRv5 ONNX 模型目录 | `static/ppocr-v5` |
| `embedding_dim` | 文本嵌入向量维度 | `4096` |
| `chunk_size` | 文本切片最大字符数 | `3000` |
| `chunk_overlap` | 相邻切片重叠字符数 | `300` |
| `summary_max_workers` | 摘要生成最大并行数 | `50` |

### 数据库表

系统启动时自动创建以下 SQLite 表（存储在 `data/documents/vectors.db`）：

| 表名 | 用途 |
|------|------|
| `device_documents` | 文档任务状态与元数据 |
| `document_chunks` | 文本块 + L2 归一化嵌入向量 (BLOB) |
| `device_doc_analysis` | FAQ 型 Excel 分析结果 |
| `device_doc_panel` | 设备面板配置提取结果 |

---

## 6. 错误码说明

| HTTP 状态码 | 含义 | 常见原因 |
|------------|------|---------|
| `200` | 成功 | — |
| `400` | 请求参数错误 | 文件名为空、参数格式错误 |
| `404` | 文档不存在 | `task_id` 无效或已被删除 |
| `500` | 服务器内部错误 | 文件保存失败、处理管道异常 |

### 错误响应格式

```json
{
  "detail": "错误描述信息"
}
```

### 常见问题

| 问题 | 排查方向 |
|------|---------|
| 上传后状态一直 `processing` | 大文档 OCR 耗时较长，检查服务器日志确认管道是否卡住 |
| 状态变为 `failed` | 查看 `error_message` 字段，常见原因：不支持的文件格式、PDF 损坏、OCR 模型缺失 |
| 搜索无结果 | 确认至少有一个文档状态为 `completed`，检查查询词是否与文档内容相关 |
| 摘要为空 | 确认 LLM API 配置正确（`config/llm_config.json`），摘要生成失败不影响检索功能 |

---

## 附录 A：完整调用示例（Python）

```python
import requests

BASE = "http://localhost:8000/api/documents"

# 1. 上传文档
with open("设备手册.pdf", "rb") as f:
    resp = requests.post(f"{BASE}/upload", files={"file": f})
task_id = resp.json()["task_id"]

# 2. 轮询处理状态
import time
while True:
    resp = requests.get(f"{BASE}/{task_id}")
    status = resp.json()["status"]
    if status in ("completed", "failed"):
        break
    time.sleep(2)

# 3. 搜索文档
resp = requests.post(f"{BASE}/search", json={
    "query": "E001故障码",
    "top_k": 5,
})
for r in resp.json():
    print(f"[{r['source']}] score={r['score']:.2f} | {r['content'][:80]}...")

# 4. 获取摘要
resp = requests.get(f"{BASE}/{task_id}/summary")
print(resp.json()["summary"])

# 5. 删除文档
resp = requests.delete(f"{BASE}/{task_id}")
print(resp.json()["message"])
```

## 附录 B：完整调用示例（curl）

```bash
# 1. 上传
TASK_ID=$(curl -s -X POST http://localhost:8000/api/documents/upload \
  -F "file=@设备手册.pdf" | python3 -c "import sys,json;print(json.load(sys.stdin)['task_id'])")

# 2. 等待完成
while true; do
  STATUS=$(curl -s "http://localhost:8000/api/documents/$TASK_ID" | python3 -c "import sys,json;print(json.load(sys.stdin)['status'])")
  [ "$STATUS" = "completed" ] || [ "$STATUS" = "failed" ] && break
  sleep 2
done

# 3. 搜索
curl -s -X POST http://localhost:8000/api/documents/search \
  -H "Content-Type: application/json" \
  -d "{\"query\":\"E001故障码\",\"top_k\":3}"

# 4. 摘要
curl -s "http://localhost:8000/api/documents/$TASK_ID/summary"

# 5. 删除
curl -s -X DELETE "http://localhost:8000/api/documents/$TASK_ID"
```
