<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# MySQL `device_docs` 域表结构

- **引擎**: sqlite　**表数**: 4
- **说明**: 设备文档解析库（SQLite 本地文件库，不走 MySQL 连接；DDL 仅供阅读）

## 表清单

| 表 | 说明 | 列数 | 索引 | 管理 |
|---|---|---|---|---|
| [`device_documents`](#device_documents) | - | 12 | 0 | ✅ |
| [`device_doc_analysis`](#device_doc_analysis) | - | 13 | 0 | ✅ |
| [`device_doc_panel`](#device_doc_panel) | - | 10 | 0 | ✅ |
| [`document_chunks`](#document_chunks) | - | 7 | 0 | ✅ |

## device_documents

> ⚠️ SQLite 表（data/ 下本地 .db 文件），不走 MySQL 连接池

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `task_id` | TEXT | ✓ | 🔴PRI | - | - | - |
| `original_filename` | TEXT | ✗ |  | - | - | - |
| `original_file_path` | TEXT | ✗ |  | - | - | - |
| `image_paths` | TEXT | ✓ |  | - | - | - |
| `parsed_text_path` | TEXT | ✓ |  | - | - | - |
| `summary_json` | TEXT | ✓ |  | - | - | - |
| `status` | TEXT | ✓ |  | 'queued' | - | - |
| `total_pages` | INTEGER | ✓ |  | 0 | - | - |
| `total_chunks` | INTEGER | ✓ |  | 0 | - | - |
| `error_message` | TEXT | ✓ |  | - | - | - |
| `created_at` | TEXT | ✓ |  | - | - | - |
| `updated_at` | TEXT | ✓ |  | - | - | - |


## device_doc_analysis

> ⚠️ SQLite 表（data/ 下本地 .db 文件），不走 MySQL 连接池

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `模版ID` | TEXT | ✓ |  | - | - | - |
| `模板名字` | TEXT | ✓ |  | - | - | - |
| `指标名称` | TEXT | ✓ |  | - | - | - |
| `单位` | TEXT | ✓ |  | - | - | - |
| `报警内容` | TEXT | ✓ |  | - | - | - |
| `报警具体描述` | TEXT | ✓ |  | - | - | - |
| `触发形式` | TEXT | ✓ |  | - | - | - |
| `一级预警阈值` | TEXT | ✓ |  | - | - | - |
| `二级预警阈值` | TEXT | ✓ |  | - | - | - |
| `三级预警阈值` | TEXT | ✓ |  | - | - | - |
| `元素ID` | TEXT | ✓ |  | - | - | - |
| `文档名字` | TEXT | ✓ |  | - | - | - |
| `created_at` | TEXT | ✓ |  | - | - | - |


## device_doc_panel

> ⚠️ SQLite 表（data/ 下本地 .db 文件），不走 MySQL 连接池

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `模版ID` | TEXT | ✓ |  | - | - | - |
| `模板名字` | TEXT | ✓ |  | - | - | - |
| `指标名称` | TEXT | ✓ |  | - | - | - |
| `指标描述` | TEXT | ✓ |  | - | - | - |
| `时间滑动窗口大小` | TEXT | ✓ |  | - | - | - |
| `指标计算公式` | TEXT | ✓ |  | - | - | - |
| `图表类型` | TEXT | ✓ |  | - | - | - |
| `元素ID` | TEXT | ✓ |  | - | - | - |
| `文档名字` | TEXT | ✓ |  | - | - | - |
| `created_at` | TEXT | ✓ |  | - | - | - |


## document_chunks

> ⚠️ SQLite 表（data/ 下本地 .db 文件），不走 MySQL 连接池

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | INTEGER | ✓ | 🔴PRI | - | - | - |
| `file_path` | TEXT | ✗ |  | - | - | - |
| `file_handle_id` | TEXT | ✗ |  | - | - | - |
| `content` | TEXT | ✗ |  | - | - | - |
| `embedding` | BLOB | ✗ |  | - | - | - |
| `metadata` | BLOB | ✓ |  | - | - | - |
| `created_at` | TIMESTAMP | ✓ |  | CURRENT_TIMESTAMP | - | - |

