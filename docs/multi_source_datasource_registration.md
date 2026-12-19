# 多源异构数据源动态注册 — 接口技术文档

> **版本**: v1.0 | **更新日期**: 2026-06-12 | **项目**: DeepAgent PLC 草莓AI工业智能体

---

## 目录

1. [架构概览](#1-架构概览)
2. [设计原则](#2-设计原则)
3. [数据源类型与连接参数](#3-数据源类型与连接参数)
4. [API 接口参考](#4-api-接口参考)
5. [P2 自动解析流水线](#5-p2-自动解析流水线)
6. [安全模型](#6-安全模型)
7. [技能固化与复用](#7-技能固化与复用)
8. [多租户隔离](#8-多租户隔离)
9. [接入示例](#9-接入示例)

---

## 1. 架构概览

系统通过 **统一连接器契约 + 注册中心 + P2 自动解析流水线** 实现多企业、多业务、多格式异构数据源的动态注册与智能解析。

```mermaid
flowchart TB
    subgraph 注册冷路径
        API["POST /admin/datasources"]
        Registry["ConnectorRegistry<br/>统一注册中心"]
        Raw["raw 文件/目录"]
        Structured["结构化资产<br/>(MySQL/PG/Mongo/API/OPCUA)"]
        Perceive["AssetProfiler<br/>感知探索 + 分层抽样"]
        Gen["CodeGenAgent<br/>LLM 生成 Python 解析代码"]
        Sandbox["CodeSandbox<br/>AST扫描 → 子进程隔离验证"]
        Skill["SkillMaterializer<br/>固化为 skills/ 目录"]
        SkillReg["ParserSkillRegistry<br/>指纹+目录索引复用"]

        API --> Registry
        Registry --> Raw
        Registry --> Structured
        Raw --> Perceive --> Gen --> Sandbox --> Skill --> SkillReg
        Structured --> Skill
    end

    subgraph 对话热路径
        Chat["用户对话 /chat"]
        Intent["IntentAgent 意图识别"]
        LoadSkill["skill_load 匹配已固化技能"]
        Execute["执行 parser.py / 查询资产"]
        Chat --> Intent --> LoadSkill --> Execute
    end

    style Sandbox fill:#f8d7da
    style Skill fill:#d4edda
```

**两层分类**：

| 层级 | 说明 |
|------|------|
| **数据源类型** (`source_type`) | 物理连接器类型：`mysql` / `postgresql` / `mongodb` / `file` / `api` / `opcua` |
| **数据资产形态** | raw（需解析） / structured（已结构化） |

---

## 2. 设计原则

### 2.1 统一连接器契约

所有数据源实现同一抽象接口 `DataSourceConnector`：

```python
class DataSourceConnector(ABC):
    async def connect(self) -> bool: ...
    async def execute_query(self, query, params) -> QueryResult: ...
    async def discover_schema(self, table_names=None) -> list[TableSchema]: ...
    async def get_sample_data(self, table, limit=5) -> list[dict]: ...
    async def close(self) -> None: ...
    async def health_check(self) -> bool: ...
```

### 2.2 双通道注册分流

| 资产状态 | 通道 | 解析策略 |
|---------|------|---------|
| **Raw 文件/目录**（格式未知） | P2 生成通道 | 感知 → LLM 生成自由 Python 代码 → 沙箱验证 → 固化为 Skill |
| **结构化资产**（已知 Schema） | 模板通道 | 直接按资产类型固化调用型 Skill（无解析代码） |

### 2.3 先复用后生成

同一格式或同一目录，绝不重复调用 LLM。双索引判定：

1. **目录路径索引**：同一 `(tenant_id, dir_path)` 已注册 → 直接复用
2. **格式指纹索引**：不同目录但格式指纹相同 → 跨目录复用同一脚本

---

## 3. 数据源类型与连接参数

### 3.1 `file` — 文件/日志（raw）

#### 单文件模式

```json
{
  "source_id": "production_log_202606",
  "source_type": "file",
  "connection_params": {
    "file_path": "/data/logs/production_20260608.log",
    "encoding": "utf-8",
    "max_parse_lines": 50000
  }
}
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `file_path` | string | ★ | — | 日志文件绝对路径 |
| `encoding` | string | 否 | `utf-8` | 文件编码（utf-8/gbk/latin-1） |
| `max_parse_lines` | int | 否 | 100000 | 最大解析行数（0=不限制） |

#### 目录模式（推荐）

```json
{
  "source_id": "cloud_logs_dir",
  "source_type": "file",
  "connection_params": {
    "dir_path": "/mnt/cloud/enterprise_a/logs",
    "file_glob": "*.log",
    "recursive": false,
    "max_files": 200,
    "encoding": "utf-8",
    "max_parse_lines": 100000
  }
}
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `dir_path` | string | ★ | — | 日志目录绝对路径 |
| `file_glob` | string | 否 | `*.log` | 文件匹配通配符 |
| `recursive` | bool | 否 | `false` | 是否递归扫描子目录 |
| `max_files` | int | 否 | 200 | 最多扫描文件数 |
| `encoding` | string | 否 | `utf-8` | 文件编码 |
| `max_parse_lines` | int | 否 | 100000 | 全部文件合计最大解析行数 |

### 3.2 `mysql` — MySQL 数据库

```json
{
  "source_id": "enterprise_a_main",
  "source_type": "mysql",
  "connection_params": {
    "db_config_name": "default"
  }
}
```

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `db_config_name` | string | 否 | 配置名称（对应 `db_config.py` 或环境变量 `PLC_DB_*`） |
| `host` / `port` / `user` / `password` / `database` | — | 否 | 也可直接传连接参数覆盖配置 |

### 3.3 `postgresql` — PostgreSQL 数据库

```json
{
  "source_id": "analytics_pg",
  "source_type": "postgresql",
  "connection_params": {
    "host": "10.0.1.50",
    "port": 5432,
    "user": "analytics",
    "password": "...",
    "database": "metrics_db"
  }
}
```

### 3.4 `mongodb` — MongoDB

```json
{
  "source_id": "mongo_logs",
  "source_type": "mongodb",
  "connection_params": {
    "uri": "mongodb://10.0.1.60:27017",
    "database": "plc_logs",
    "collection": "events"
  }
}
```

### 3.5 `api` — REST API

```json
{
  "source_id": "erp_api",
  "source_type": "api",
  "connection_params": {
    "base_url": "https://erp.internal.example.com/api/v1",
    "auth_type": "bearer",
    "auth_token": "eyJ..."
  }
}
```

| 参数 | 类型 | 说明 |
|------|------|------|
| `base_url` | string | API 根地址 |
| `auth_type` | string | `none` / `bearer` / `basic` / `api_key` |
| `auth_token` | string | Bearer token |
| `auth_username` / `auth_password` | string | Basic Auth 凭据 |
| `headers` | object | 自定义请求头 |

### 3.6 `opcua` — OPC-UA 工业协议

```json
{
  "source_id": "plc_opcua",
  "source_type": "opcua",
  "connection_params": {
    "endpoint": "opc.tcp://192.168.1.10:4840",
    "namespace": 2
  }
}
```

---

## 4. API 接口参考

所有接口前缀：`/admin/datasources`

### 4.1 注册数据源

```
POST /admin/datasources
```

**请求体**：

```json
{
  "source_id": "enterprise_a_logs",
  "tenant_id": "enterprise_a",
  "source_type": "file",
  "label": "A企业MES产线日志",
  "description": "A企业 MES 生产线 PLC 日志目录，包含每日报警与节拍日志",
  "connection_params": {
    "dir_path": "/mnt/cloud/enterprise_a/logs",
    "file_glob": "*.log",
    "recursive": true
  }
}
```

**响应**（200）：

```json
{
  "success": true,
  "message": "数据源 enterprise_a_logs 注册成功",
  "source_id": "enterprise_a_logs",
  "schema_discovered": [
    {"table": "logs_logs", "columns": 8}
  ]
}
```

### 4.2 列出数据源

```
GET /admin/datasources?tenant_id=enterprise_a
```

**响应**（200）：

```json
{
  "success": true,
  "count": 3,
  "sources": [
    {
      "source_id": "enterprise_a_logs",
      "tenant_id": "enterprise_a",
      "source_type": "file",
      "label": "A企业MES产线日志",
      "description": "...",
      "connection_params": {"dir_path": "/mnt/cloud/enterprise_a/logs", "file_glob": "*.log"}
    }
  ]
}
```

> 注意：`connection_params` 中的敏感字段（`password`/`secret`）不会返回。

### 4.3 测试连接

```
POST /admin/datasources/{source_id}/test?tenant_id=enterprise_a
```

**响应**（200）：

```json
{
  "success": true,
  "source_id": "enterprise_a_logs",
  "source_type": "file",
  "message": "连接成功",
  "elapsed_ms": 12.5
}
```

### 4.4 获取 Schema

```
GET /admin/datasources/{source_id}/schema?tenant_id=enterprise_a
```

**响应**（200）：

```json
{
  "success": true,
  "source_id": "enterprise_a_logs",
  "tables": [
    {
      "table_name": "logs_logs",
      "column_count": 8,
      "business_description": "日志目录 logs (共 42 个文件, 格式: plc_alarm)",
      "row_count_estimate": 125000,
      "columns": [
        {"name": "timestamp", "type": "DATETIME", "nullable": false, "is_primary_key": false, "business_meaning": ""},
        {"name": "level", "type": "VARCHAR(20)", "nullable": false, "is_primary_key": false, "business_meaning": ""}
      ]
    }
  ]
}
```

### 4.5 获取样例数据

```
GET /admin/datasources/{source_id}/sample?table=logs_logs&limit=3&tenant_id=enterprise_a
```

### 4.6 注销数据源

```
DELETE /admin/datasources/{source_id}?tenant_id=enterprise_a
```

### 4.7 刷新所有 Schema

```
POST /admin/datasources/refresh-schema?tenant_id=enterprise_a
```

重新自动发现所有已注册数据源的 Schema 并清除 Prompt 缓存。

---

## 5. P2 自动解析流水线

> 当注册进来的数据源类型为 `file`（raw 文件/目录），且无可复用解析技能时，自动触发此流水线。

```mermaid
flowchart LR
    A["注册 raw 资产"] --> B["① Perceive<br/>感知/探索/抽样"]
    B --> C{"③ Registry<br/>复用判定"}
    C -- "命中" --> R["复用已有 Skill"]
    C -- "未命中" --> D["② CodeGen<br/>LLM 生成 parser.py"]
    D --> E["③ Sandbox Validate<br/>AST扫描 + 子进程执行 + 结果验证"]
    E -- "失败 (≥3次)" --> F["人工 Review<br/>降级 raw"]
    E -- "失败 (<3次)" --> G["带反馈重试"]
    G --> D
    E -- "通过" --> H["④ Materialize<br/>创建 skills/&lt;name&gt;/"]
    H --> I["⑤ Register Index<br/>目录+指纹双索引"]

    style E fill:#f8d7da
    style H fill:#d4edda
```

### 阶段详解

#### ① Perceive — 感知探索

- **编码探测**：用 `chardet` + 逐编码试解码，确定 utf-8 / gbk / latin-1
- **命名规律识别**：`log_2026-02-19.log.1` → 归纳为 `log_<DATE>.log.<N>`
- **分层抽样**：头部30% + 最长5行 + 最短5行 + 随机填充 → 最多60行样本
- **格式指纹**：结构签名 → SHA256 前16位 → 复用判定

#### ② CodeGen — LLM 生成

调用 DeepSeek V4（temperature=0），按强制接口契约生成 `parse_file()` + `parse_directory()` 函数。

**契约**：生成的代码必须暴露两个标准接口，每条记录含 `timestamp` / `level` / `message` 字段。

#### ③ Sandbox Validate — 沙箱验证（安全核心）

三重隔离：

| 层级 | 机制 |
|------|------|
| **AST 静态扫描** | 黑名单拦截 `subprocess`/`socket`/`os.system`/`eval`/`exec`/写模式 `open`/沙箱逃逸 dunder |
| **子进程隔离** | 独立 Python `-I` 解释器、`RLIMIT_CPU`/`RLIMIT_AS` 资源限制、墙钟超时强杀、受限环境变量 |
| **结果验证** | 非空 list[dict]、命中率≥50%、关键字段填充率≥60%、时间戳可解析率≥50% |

验证失败时，将 `reason` + `stderr` 回灌给 LLM 重试（最多3次）。

#### ④ Materialize — 技能固化

验证通过 → 创建标准 Skill 目录：

```
skills/log-parser-<tenant>-<domain>/
├── SKILL.md          ← YAML frontmatter + 调用说明 + 字段表 + 元信息
└── scripts/
    └── parser.py     ← LLM 生成且沙箱验证通过的代码（含 CLI 入口）
```

#### ⑤ Register Index

写入 `config/parser_skill_index.json`，建立目录+指纹双索引。

---

## 6. 安全模型

执行 LLM 生成的自由 Python 代码属于**任意代码执行**风险，系统采用以下多重防护：

| 风险 | 对策 |
|------|------|
| 远程代码执行 (RCE) | AST 黑名单 + 子进程隔离 + 禁网 |
| 死循环 / 资源耗尽 | `setrlimit` CPU/内存 + 超时强杀 |
| 文件系统破坏 | 受限临时目录 + 禁写模式 |
| 数据外泄 | 子进程禁网（无 `socket`/`urllib`/`requests`） |
| 沙箱逃逸 | AST 扫描 `__subclasses__`/`__globals__`/`__builtins__` |

**重要**：生成的解析代码**仅在隔离子进程中执行**，绝不在主进程 `exec()`。

---

## 7. 技能固化与复用

### 7.1 Raw 资产 → 解析型 Skill

```markdown
---
name: log-parser-enterprise_a-mes
description: >
  解析 enterprise_a / mes 业务日志的专用技能。
  自动遍历日志目录，调用 parser.py 提取结构化记录。
  适用于已注册的日志资产: /mnt/cloud/enterprise_a/logs
metadata:
  skill_kind: log_parser
  tenant_id: enterprise_a
  business_domain: mes
  source_path: /mnt/cloud/enterprise_a/logs
  fingerprint: a1b2c3d4e5f6
  validated: true
---
```

### 7.2 结构化资产 → 调用型 Skill

```markdown
---
name: query-enterprise_a-orders
description: >
  mysql 结构化数据资产 orders 的查询/分析技能。
  当对话中识别到针对 orders 的查询意图时加载。
metadata:
  skill_kind: structured_query
  tenant_id: enterprise_a
  source_type: mysql
  source_id: orders
---
```

### 7.3 复用判定

每次注册 raw 资产时：

1. 先查 `ParserSkillRegistry.resolve(tenant_id, dir_path, fingerprint)`
2. 目录命中 → 直接返回已有 Skill
3. 指纹命中 → 跨目录复用（格式相同）
4. 都未命中 → 触发 P2 生成

---

## 8. 多租户隔离

- 每个数据源绑定 `tenant_id`
- `ConnectorRegistry` 以 `(tenant_id, source_id)` 为键隔离连接器
- `ParserSkillRegistry` 以 `(tenant_id, fingerprint)` 为键隔离解析技能
- Schema 发现结果按租户隔离存储
- 对话权限上下文注入 `PermissionChecker` 提供行级约束

---

## 9. 接入示例

### 9.1 接入云端日志目录（raw 文件，自动解析）

```bash
curl -X POST http://localhost:8000/admin/datasources \
  -H "Content-Type: application/json" \
  -d '{
    "source_id": "enterprise_a_mes_logs",
    "tenant_id": "enterprise_a",
    "source_type": "file",
    "label": "A企业MES产线日志",
    "description": "A企业 MES 产线日报日志目录",
    "connection_params": {
      "dir_path": "/mnt/cloud/enterprise_a/logs",
      "file_glob": "*.log",
      "recursive": true,
      "encoding": "utf-8"
    }
  }'
```

系统自动完成：目录扫描 → 编码探测 → 分层抽样 → LLM 生成解析代码 → 沙箱验证 → 固化为 `skills/log-parser-enterprise_a-mes_logs/`

### 9.2 接入 MySQL 数据库（结构化资产）

```bash
curl -X POST http://localhost:8000/admin/datasources \
  -H "Content-Type: application/json" \
  -d '{
    "source_id": "enterprise_b_erp",
    "tenant_id": "enterprise_b",
    "source_type": "mysql",
    "label": "B企业ERP数据库",
    "connection_params": {
      "host": "10.0.2.100",
      "port": 3306,
      "user": "analytics",
      "password": "secure_pwd",
      "database": "erp_prod"
    }
  }'
```

系统自动完成：连接 → Schema 自动发现 → 固化调用型 Skill `skills/query-enterprise_b-erp/SKILL.md`

### 9.3 接入 MongoDB 日志集合

```bash
curl -X POST http://localhost:8000/admin/datasources \
  -H "Content-Type: application/json" \
  -d '{
    "source_id": "mongo_events",
    "tenant_id": "enterprise_a",
    "source_type": "mongodb",
    "connection_params": {
      "uri": "mongodb://10.0.1.60:27017",
      "database": "factory_logs",
      "collection": "equipment_events"
    }
  }'
```

### 9.4 验证注册结果

```bash
# 列出所有数据源
curl http://localhost:8000/admin/datasources?tenant_id=enterprise_a

# 测试连接
curl -X POST http://localhost:8000/admin/datasources/enterprise_a_mes_logs/test?tenant_id=enterprise_a

# 查看自动发现的 Schema
curl http://localhost:8000/admin/datasources/enterprise_a_mes_logs/schema?tenant_id=enterprise_a
```

### 9.5 Python SDK 调用

```python
import httpx

async def register_log_directory():
    async with httpx.AsyncClient(base_url="http://localhost:8000") as client:
        # 注册云端日志目录
        resp = await client.post("/admin/datasources", json={
            "source_id": "enterprise_c_logs",
            "tenant_id": "enterprise_c",
            "source_type": "file",
            "label": "C企业产线日志目录",
            "connection_params": {
                "dir_path": "/mnt/cloud/enterprise_c/logs",
                "file_glob": "*.log",
                "recursive": True,
            }
        })
        result = resp.json()
        print(f"注册结果: {result['message']}")
        print(f"自动发现 Schema: {result['schema_discovered']}")

        # 获取样例数据
        sample_resp = await client.get(
            "/admin/datasources/enterprise_c_logs/sample",
            params={"table": "logs_logs", "limit": 5, "tenant_id": "enterprise_c"}
        )
        print(f"样例数据: {sample_resp.json()}")
```

---

## 附录 A：完整数据流

```
用户/系统调用 POST /admin/datasources
  │
  ├─ source_type=file (raw)
  │   ├─ ConnectorRegistry.register_source(config)
  │   ├─ FileConnector.connect()     ← 解析日志行
  │   ├─ FileConnector.discover_schema() ← 自动发现字段
  │   └─ parser_orchestrator.onboard_raw_asset()
  │       ├─ asset_profiler.profile_asset()
  │       ├─ parser_skill_registry.resolve()  ← 复用判定
  │       ├─ code_generator.generate_parser_code()  ← LLM 生成
  │       ├─ code_sandbox.validate_generated_code() ← 沙箱验证
  │       ├─ skill_materializer.materialize_parser_skill() ← 固化
  │       └─ parser_skill_registry.register() ← 登记
  │
  └─ source_type ∈ {mysql, postgresql, mongodb, api, opcua} (structured)
      ├─ ConnectorRegistry.register_source(config)
      ├─ ConnectorRegistry.get_connector() ← 建立连接
      ├─ Connector.discover_schema() ← Schema 自动发现
      └─ parser_orchestrator.onboard_structured_asset()
          └─ skill_materializer.materialize_structured_skill() ← 固化调用型 Skill
```

## 附录 B：文件清单

| 模块 | 文件 | 职责 |
|------|------|------|
| 连接器契约 | `core/connector_base.py` | `DataSourceConnector` ABC + 数据结构 |
| 注册中心 | `core/connector_registry.py` | 连接器生命周期 + 工厂 |
| 文件连接器 | `connectors/file_connector.py` | 单文件/目录模式解析 |
| API 路由 | `admin/datasource_routes.py` | REST 端点 |
| 感知探索 | `parsers/asset_profiler.py` | 编码/命名/抽样/指纹 |
| 代码生成 | `parsers/code_generator.py` | LLM 调用 + 去围栏 |
| 代码沙箱 | `parsers/code_sandbox.py` | AST扫描 + 子进程隔离 + 结果验证 |
| 技能固化 | `parsers/skill_materializer.py` | SKILL.md + scripts/parser.py |
| 技能注册 | `parsers/parser_skill_registry.py` | 目录/指纹双索引 |
| 编排器 | `parsers/parser_orchestrator.py` | 端到端流水线 |
| 子 Agent | `subagents/code_generator.py` | Multi-agent 框架接入 |
| Prompt | `prompts/code_generator_prompt.md` | 接口契约 + 安全约束 |
| 格式解析 | `parsers/__init__.py` | `RegexLogParser` / `AutoDetectParser` / `ParsedLogEntry` |
