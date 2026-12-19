# 草莓AI工业智能体 — 多源异构数据源接口技术文档

> **版本**: 1.0.0　|　**日期**: 2026-06-08　|　**作者**: DeepAgent PLC Team

---

## 目录

1. [架构概览](#1-架构概览)
2. [核心抽象层 (core/)](#2-核心抽象层-core)
   - 2.1 [ConfigManager — 统一配置管理](#21-configmanager--统一配置管理)
   - 2.2 [DataSourceConfig / TableSchema / ColumnInfo / QueryResult — 数据结构](#22-datasourceconfig--tableschema--columninfo--queryresult--数据结构)
   - 2.3 [DataSourceConnector — 连接器抽象基类](#23-datasourceconnector--连接器抽象基类)
   - 2.4 [ConnectorRegistry — 连接器注册中心](#24-connectorregistry--连接器注册中心)
   - 2.5 [SchemaRegistry — Schema 注册中心](#25-schemaregistry--schema-注册中心)
   - 2.6 [DynamicPromptGenerator — 动态 Prompt 生成器](#26-dynamicpromptgenerator--动态-prompt-生成器)
   - 2.7 [SQLPermissionChecker — SQL 权限校验](#27-sqlpermissionchecker--sql-权限校验)
   - 2.8 [QuotaManager — 配额管理](#28-quotamanager--配额管理)
3. [连接器实现 (connectors/)](#3-连接器实现-connectors)
   - 3.1 [MySQLConnector](#31-mysqlconnector)
   - 3.2 [PostgreSQLConnector](#32-postgresqlconnector)
   - 3.3 [MongoDBConnector](#33-mongodbconnector)
   - 3.4 [RESTAPIConnector](#34-restapiconnector)
   - 3.5 [OPCUAConnector](#35-opcuaconnector)
4. [日志解析器 (parsers/)](#4-日志解析器-parsers)
   - 4.1 [RegexLogParser](#41-regexlogparser)
   - 4.2 [AutoDetectParser](#42-autodetectparser)
5. [管理后台 API (admin/)](#5-管理后台-api-admin)
   - 5.1 [GET /admin/datasources](#51-get-admindatasources)
   - 5.2 [POST /admin/datasources](#52-post-admindatasources)
   - 5.3 [DELETE /admin/datasources/{source_id}](#53-delete-admindatasourcessource_id)
   - 5.4 [POST /admin/datasources/{source_id}/test](#54-post-admindatasourcessource_idtest)
   - 5.5 [GET /admin/datasources/{source_id}/schema](#55-get-admindatasourcessource_idschema)
   - 5.6 [GET /admin/datasources/{source_id}/sample](#56-get-admindatasourcessource_idsample)
   - 5.7 [POST /admin/datasources/refresh-schema](#57-post-admindatasourcesrefresh-schema)
6. [租户与认证 (auth/)](#6-租户与认证-auth)
7. [附录：测试矩阵](#7-附录测试矩阵)

---

## 1. 架构概览

```
┌─────────────────────────────────────────────────────────────────────┐
│                        FastAPI 服务层 (server.py)                    │
│  /chat  /chat/stream  /admin/datasources/*  /auth/*                 │
├─────────────────────────────────────────────────────────────────────┤
│                      SubAgents (subagents/)                         │
│  text2sql ← DynamicPromptGenerator ← SchemaRegistry                │
├─────────────────────────────────────────────────────────────────────┤
│                    核心抽象层 (core/)                                │
│  ┌──────────────┬──────────────────┬──────────────────────────┐    │
│  │ ConfigManager│ ConnectorRegistry│ SchemaRegistry            │    │
│  │ TenantManager│ SQLPermission    │ QuotaManager              │    │
│  │              │ PromptGenerator  │                           │    │
│  └──────────────┴──────────────────┴──────────────────────────┘    │
├─────────────────────────────────────────────────────────────────────┤
│               连接器实现层 (connectors/)                             │
│  ┌──────────┬────────────┬──────────┬──────────┬──────────┐       │
│  │ MySQL    │ PostgreSQL │ MongoDB  │ REST API │ OPC-UA   │       │
│  └──────────┴────────────┴──────────┴──────────┴──────────┘       │
├─────────────────────────────────────────────────────────────────────┤
│                    外部数据源                                       │
│  MySQL ◇ PostgreSQL ◇ MongoDB ◇ REST API ◇ OPC-UA Server          │
└─────────────────────────────────────────────────────────────────────┘
```

**核心设计原则：**
- **统一接口**: 所有异构数据源遵循 `DataSourceConnector` 的 5 个抽象方法契约
- **多租户隔离**: `(tenant_id, source_id)` 二元组标识每个数据源实例
- **动态 Schema**: 连接器自带 `discover_schema()` 能力，LLM 可自动感知表结构
- **懒加载**: 连接器首次访问时建立连接，随后缓存复用
- **向后兼容**: 无 `tenant_id` 时回退到 `"default"` 租户

---

## 2. 核心抽象层 (core/)

### 2.1 ConfigManager — 统一配置管理

**文件**: `core/config_manager.py`

| 方法 | 说明 | 返回类型 |
|------|------|----------|
| `get_db_config(name=None)` | 获取数据库配置；`name=None` 返回默认配置 | `DatabaseConfig` |
| `get_connection(name=None)` | 获取 pymysql 连接 | `pymysql.Connection` |
| `register_named_config(name, config)` | 注册命名配置 | `None` |
| `list_named_configs()` | 列出所有命名配置 | `list[str]` |

**环境变量:**

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `PLC_DB_HOST` | `127.0.0.1` | 数据库主机 |
| `PLC_DB_PORT` | `3306` | 数据库端口 |
| `PLC_DB_USER` | `root` | 数据库用户 |
| `PLC_DB_PASSWORD` | `123456` | 数据库密码 |
| `PLC_DB_NAME` | `testdb` | 默认数据库名 |

**模块级单例快捷方法:**
- `get_connection()` — 等价于 `get_default_config_manager().get_connection()`
- `get_db_config()` — 等价于 `get_default_config_manager().get_db_config()`

---

### 2.2 DataSourceConfig / TableSchema / ColumnInfo / QueryResult — 数据结构

**文件**: `core/connector_base.py`

#### DataSourceConfig

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `source_id` | `str` | ✅ | 全局唯一数据源 ID |
| `tenant_id` | `str` | ✅ | 所属租户 ID |
| `source_type` | `str` | ✅ | `"mysql"` / `"postgresql"` / `"mongodb"` / `"file"` / `"api"` / `"opcua"` |
| `connection_params` | `dict[str, Any]` | | 连接参数 |
| `label` | `str` | | 中文显示名 |
| `description` | `str` | | 数据源描述 |
| `metadata` | `dict[str, Any]` | | 扩展元数据 |

#### TableSchema

| 字段 | 类型 | 说明 |
|------|------|------|
| `table_name` | `str` | 表名/集合名 |
| `columns` | `list[ColumnInfo]` | 列信息列表 |
| `sample_data` | `list[dict]` | 样例数据（前 N 行） |
| `business_description` | `str` | 业务含义描述 |
| `join_relationships` | `list[JoinInfo]` | 表关联关系 |
| `row_count_estimate` | `int` | 行数估算 |

#### ColumnInfo

| 字段 | 类型 | 说明 |
|------|------|------|
| `column_name` | `str` | 字段名 |
| `data_type` | `str` | 数据类型 |
| `nullable` | `bool` | 是否可空 (默认 True) |
| `is_primary_key` | `bool` | 是否主键 |
| `business_meaning` | `str` | 业务含义 |
| `value_examples` | `list[str]` | 样例值 |
| `enum_values` | `list[str] \| None` | 枚举值列表 |

#### QueryResult

| 字段 | 类型 | 说明 |
|------|------|------|
| `columns` | `list[str]` | 列名列表 |
| `rows` | `list[list[Any]]` | 数据行 |
| `row_count` | `int` | 行数 |
| `elapsed_ms` | `float` | 耗时(毫秒) |
| `error` | `str \| None` | 错误信息 |

---

### 2.3 DataSourceConnector — 连接器抽象基类

**文件**: `core/connector_base.py`

所有连接器必须实现的 5 个异步抽象方法：

| 方法 | 签名 | 说明 |
|------|------|------|
| `connect()` | `async () -> bool` | 建立连接，返回 True/False |
| `execute_query()` | `async (query: str, params?) -> QueryResult` | 执行查询 |
| `discover_schema()` | `async (table_names?) -> list[TableSchema]` | 自动发现 Schema |
| `get_sample_data()` | `async (table: str, limit=5) -> list[dict]` | 获取样例数据 |
| `close()` | `async () -> None` | 关闭连接 |

**实例属性:**
- `config: DataSourceConfig` — 数据源配置
- `source_id: str` — 数据源 ID
- `source_type: str` — 数据源类型
- `health_check() -> bool` — 健康检查（默认实现）

---

### 2.4 ConnectorRegistry — 连接器注册中心

**文件**: `core/connector_registry.py`

| 方法 | 签名 | 说明 |
|------|------|------|
| `register_source()` | `(config: DataSourceConfig) -> None` | 注册数据源配置 |
| `unregister_source()` | `(tenant_id, source_id) -> None` | 注销数据源 |
| `get_connector()` | `async (tenant_id, source_id) -> DataSourceConnector` | 获取/创建连接器 |
| `get_connector_for_context()` | `async (tenant_id, source_id?) -> DataSourceConnector` | 根据上下文获取 |
| `list_sources()` | `(tenant_id?) -> list[DataSourceConfig]` | 列出数据源 |
| `close_all()` | `async () -> None` | 关闭所有连接 |

**内置连接器工厂映射:**

| source_type 值 | 连接器类 | 模块路径 |
|----------------|----------|----------|
| `"mysql"` | `MySQLConnector` | `connectors.mysql_connector` |
| `"postgresql"` | `PostgreSQLConnector` | `connectors.postgresql_connector` |
| `"mongodb"` | `MongoDBConnector` | `connectors.mongodb_connector` |
| `"rest_api"` / `"api"` | `RESTAPIConnector` | `connectors.rest_api_connector` |
| `"opcua"` | `OPCUAConnector` | `connectors.opcua_connector` |

**模块级单例**: `get_default_registry()`

---

### 2.5 SchemaRegistry — Schema 注册中心

**文件**: `core/schema_registry.py`

| 方法 | 签名 | 说明 |
|------|------|------|
| `load_from_dict_files()` | `(tenant_id="default") -> list[TableSchema]` | 从 dict/ 目录加载 JSON 元数据 |
| `merge_discovered_schemas()` | `(tenant_id, discovered, db_name) -> list[TableSchema]` | 合并自动发现的 Schema |
| `get_tenant_schemas()` | `(tenant_id="default") -> list[TableSchema]` | 获取租户所有表结构 |
| `get_table_schema()` | `(table_name, tenant_id) -> TableSchema \| None` | 获取单表 Schema |
| `get_tables_for_prompt()` | `(tenant_id, table_names?) -> list[TableSchema]` | 获取用于 Prompt 的表（可过滤） |
| `list_tenant_tables()` | `(tenant_id) -> list[str]` | 列出租户所有表名 |
| `annotate_table()` | `(tenant_id, table_name, desc?, meanings?) -> bool` | 人工标注业务含义 |

**模块级单例**: `get_schema_registry()`

---

### 2.6 DynamicPromptGenerator — 动态 Prompt 生成器

**文件**: `core/prompt_generator.py`

| 方法 | 说明 | 用途 |
|------|------|------|
| `generate_text2sql_schema_info(tenant_id, table_names?)` | 生成 Text2SQL 表结构 Prompt 段落 | 替换硬编码 `SQL_SCHEMA_INFO` |
| `generate_db_fetch_schema_info(tenant_id)` | 生成精简版表结构概览 | db-fetch 子Agent |
| `generate_full_text2sql_prompt(tenant_id, table_names?, base_prompt?)` | 生成完整 Text2SQL System Prompt | text2sql 子Agent |
| `generate_capacity_analysis_prompt(tenant_id, base_prompt?)` | 生成产能分析完整 Prompt | capacity-analysis 子Agent |
| `invalidate_cache(tenant_id?)` | 清除缓存 | Schema 变更后调用 |

**模块级单例**: `get_prompt_generator()`

---

### 2.7 SQLPermissionChecker — SQL 权限校验

**文件**: `core/sql_permission.py`

| 方法 | 签名 | 说明 |
|------|------|------|
| `check_sql_access()` | `(sql: str, tenant_id?, max_length=10000) -> str` | 校验并清洗 SQL |
| `set_allowed_tables()` | `(tables: list[str]) -> None` | 设置表白名单 |

**安全策略:**

| 检查项 | 策略 |
|--------|------|
| 语句类型白名单 | `SELECT` `SHOW` `DESC[RIBE]` `EXPLAIN` `WITH` |
| 语句类型黑名单 | `DROP` `ALTER` `DELETE` `INSERT` `UPDATE` `TRUNCATE` `CREATE` `GRANT` `REVOKE` `RENAME` `REPLACE` |
| 危险函数检测 | `SLEEP()` `BENCHMARK()` `INTO OUTFILE` `INTO DUMPFILE` `LOAD_FILE()` |
| 最大长度限制 | 默认 10,000 字符 |
| 租户表白名单 | 可选启用 |

**异常类型**: `SQLPermissionError(message, sql_fragment)`

**模块级单例**: `get_sql_permission_checker()`

---

### 2.8 QuotaManager — 配额管理

**文件**: `core/quota_manager.py`

| 方法 | 说明 | 异常 |
|------|------|------|
| `check_api_call(tenant_id)` | 检查并记录 API 调用 | `QuotaExceededError("每日 API 调用次数", ...)` |
| `check_sql_query(tenant_id, row_count)` | 检查并记录 SQL 查询 | `QuotaExceededError("每日 SQL 查询次数", ...)` |
| `check_tokens(tenant_id, token_count)` | 检查并记录 Token 消耗 | `QuotaExceededError("每日 Token 消耗", ...)` |
| `check_concurrent(tenant_id) -> int` | 检查并记录并发请求 | `QuotaExceededError("并发请求数", ...)` |
| `release_concurrent(tenant_id)` | 释放并发槽位 | — |
| `set_limits(tenant_id, limits)` | 设置配额限制 | — |
| `get_limits(tenant_id) -> QuotaLimits` | 获取配额限制 | — |
| `get_usage(tenant_id) -> QuotaUsage` | 获取当前用量 | — |
| `get_all_tenant_usage() -> dict` | 获取所有租户用量概览 | — |

**默认限制 (QuotaLimits):**

| 维度 | 默认值 |
|------|--------|
| `max_daily_api_calls` | 10,000 |
| `max_daily_sql_queries` | 1,000 |
| `max_daily_tokens` | 1,000,000 |
| `max_concurrent_requests` | 10 |
| `sql_timeout_ms` | 30,000 |
| `max_sql_rows_per_query` | 10,000 |

**模块级单例**: `get_quota_manager()`

---

## 3. 连接器实现 (connectors/)

### 3.1 MySQLConnector

**文件**: `connectors/mysql_connector.py`　|　`source_type = "mysql"`

| 连接参数 | 类型 | 默认值 | 说明 |
|----------|------|--------|------|
| `db_config_name` | `str` | `"default"` | 使用 ConfigManager 中注册的数据库名 |

**特点:**
- 基于 `pymysql` (同步，以线程方式异步化)
- `discover_schema()` 通过 `SHOW TABLES` + `DESCRIBE` 实现
- `get_sample_data()` 使用 `DictCursor` 返回
- 暴露 `raw_connection` 属性供直接使用 pymysql 连接

---

### 3.2 PostgreSQLConnector

**文件**: `connectors/postgresql_connector.py`　|　`source_type = "postgresql"`

**依赖**: `pip install asyncpg`

| 连接参数 | 类型 | 默认值 | 说明 |
|----------|------|--------|------|
| `host` | `str` | `"localhost"` | 主机地址 |
| `port` | `int` | `5432` | 端口 |
| `database` | `str` | `"postgres"` | 数据库名 |
| `user` | `str` | `"postgres"` | 用户名 |
| `password` | `str` | `""` | 密码 |

**特点:**
- 基于 `asyncpg` 连接池 (min=1, max=5)
- `discover_schema()` 通过 `information_schema.columns` 查询
- 主键检测通过 `information_schema.table_constraints`
- 行数估算通过 `pg_class.reltuples`

---

### 3.3 MongoDBConnector

**文件**: `connectors/mongodb_connector.py`　|　`source_type = "mongodb"`

**依赖**: `pip install motor`

| 连接参数 | 类型 | 默认值 | 说明 |
|----------|------|--------|------|
| `uri` | `str` | `"mongodb://localhost:27017"` | MongoDB URI |
| `database` | `str` | `"test"` | 数据库名 |

**特点:**
- 基于 `motor` (异步 MongoDB 驱动)
- `execute_query()` 接受 JSON 格式查询规范：
  ```json
  {"collection":"events","filter":{"station":"A01"},"sort":[["timestamp",-1]],"limit":100}
  ```
- `discover_schema()` 通过采样 100 个文档推断字段类型
- `__init__` → `connect()` → `execute_query` 等均为异步方法
- ObjectId 自动序列化为字符串

---

### 3.4 RESTAPIConnector

**文件**: `connectors/rest_api_connector.py`　|　`source_type = "rest_api"` / `"api"`

**依赖**: `pip install aiohttp`

| 连接参数 | 类型 | 说明 |
|----------|------|------|
| `base_url` | `str` | API 基础 URL |
| `auth_type` | `str` | `"none"` / `"basic"` / `"bearer"` / `"api_key"` |
| `auth_token` | `str` | Bearer Token |
| `username` / `password` | `str` | Basic Auth 凭据 |
| `api_key` / `api_key_name` | `str` | API Key 及 Header 名 |
| `headers` | `dict` | 自定义请求头 |
| `timeout` | `int` | 超时秒数 (默认 30) |
| `endpoints` | `dict` | 端点配置 (见下方) |

**端点配置 (endpoints):**
```json
{
  "production_orders": {
    "path": "/api/v1/orders",
    "method": "GET",
    "description": "生产订单查询",
    "result_path": "data.items"
  }
}
```

**特点:**
- 基于 `aiohttp` 异步 HTTP 会话
- 自动处理 Bearer / Basic / API-Key 认证
- `result_path` 支持点号路径提取 (如 `"data.items"`)
- 每个端点映射为一张"虚拟表"

---

### 3.5 OPCUAConnector

**文件**: `connectors/opcua_connector.py`　|　`source_type = "opcua"`

**依赖**: `pip install asyncua`

| 连接参数 | 类型 | 默认值 | 说明 |
|----------|------|--------|------|
| `endpoint` | `str` | `"opc.tcp://localhost:4840/..."` | OPC-UA 端点 |
| `timeout` | `int` | `10` | 超时秒数 |

**特点:**
- **接口存根** — 生产环境需 `pip install asyncua`
- 提供一张虚拟表 `opcua_nodes` 映射 OPC-UA 地址空间
- `execute_query()` 接受逗号分隔的 NodeId 字符串
- 健康检查读取服务器标准节点 `i=2256` (Server_ServerStatus)

---

## 4. 日志解析器 (parsers/)

### 4.1 RegexLogParser

**文件**: `parsers/__init__.py`

```python
RegexLogParser(
    name: str,
    pattern: str | re.Pattern,
    field_names: list[str],
    multiline_continuation_pattern: str | None = None,
)
```

**方法:**
- `parse(line: str) -> ParsedLogEntry | None` — 解析单行
- `can_parse(line: str) -> bool` — 快速检测
- `is_continuation(line: str) -> bool` — 判断续行

**内置解析器 (BUILTIN_PARSERS):**

| 名称 | 匹配格式示例 |
|------|------------|
| `plc_alarm` | `[2026-01-15 14:32:01] [ERROR] [Station_01] Alarm 1234: ...` |
| `python_logging` | `2026-01-15 14:32:01,123 - root - ERROR - ...` |
| `syslog` | `Jan 15 14:32:01 hostname process[1234]: ...` |
| `json_log` | `{"timestamp":"...", "level":"error", "message":"..."}` |

---

### 4.2 AutoDetectParser

**文件**: `parsers/auto_detect_parser.py`

| 方法 | 说明 |
|------|------|
| `parse(line: str) -> ParsedLogEntry \| None` | 自动选择解析器 |
| `parse_many(lines: list[str], merge_multiline=True)` | 批量解析 |
| `detect_format(sample_lines, sample_size=100) -> str` | 推断日志格式名称 |

**检测策略:** JSON 优先 → 按内置解析器顺序尝试 → 回退到 raw

**便捷工厂:** `create_parser(format_hint: str | None = None) -> LogFormatParser`

---

## 5. 管理后台 API (admin/)

**基础路径**: `/admin/datasources`

所有端点均已在 `server.py` 中注册。

### 5.1 GET /admin/datasources

**说明**: 列出已注册的数据源

**参数:**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `tenant_id` | Query | `str` | | 按租户过滤 |

**响应:**
```json
{
  "success": true,
  "count": 2,
  "sources": [{
    "source_id": "enterprise_a_main",
    "tenant_id": "enterprise_a",
    "source_type": "mysql",
    "label": "企业A主数据库",
    "description": "生产环境主库",
    "connection_params": {"db_config_name": "default"}
  }]
}
```

### 5.2 POST /admin/datasources

**说明**: 注册新数据源（注册后自动连接并发现 Schema）

**请求体:**
```json
{
  "source_id": "enterprise_a_main",
  "tenant_id": "enterprise_a",
  "source_type": "mysql",
  "label": "企业A主数据库",
  "description": "生产环境主库",
  "connection_params": {"db_config_name": "default"}
}
```

**响应:**
```json
{
  "success": true,
  "message": "数据源 enterprise_a_main 注册成功",
  "source_id": "enterprise_a_main",
  "schema_discovered": [{"table": "production_cycles", "columns": 39}]
}
```

### 5.3 DELETE /admin/datasources/{source_id}

**说明**: 注销数据源并关闭连接

**参数:**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `source_id` | Path | `str` | ✅ | 数据源 ID |
| `tenant_id` | Query | `str` | ✅ | 租户 ID |

### 5.4 POST /admin/datasources/{source_id}/test

**说明**: 测试数据源连接

**响应:**
```json
{
  "success": true,
  "source_id": "enterprise_a_main",
  "source_type": "mysql",
  "message": "连接成功",
  "elapsed_ms": 12.34
}
```

### 5.5 GET /admin/datasources/{source_id}/schema

**说明**: 获取数据源的 Schema 信息

**参数:**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `source_id` | Path | `str` | ✅ | 数据源 ID |
| `tenant_id` | Query | `str` | ✅ | 租户 ID |
| `table` | Query | `str` | | 指定表名 |

### 5.6 GET /admin/datasources/{source_id}/sample

**说明**: 获取表的样例数据

**参数:**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|------|------|------|------|------|
| `source_id` | Path | `str` | ✅ | 数据源 ID |
| `table` | Query | `str` | ✅ | 表名 |
| `limit` | Query | `int` | | 返回行数 (1-100, 默认 5) |
| `tenant_id` | Query | `str` | ✅ | 租户 ID |

### 5.7 POST /admin/datasources/refresh-schema

**说明**: 刷新所有数据源的 Schema（重新自动发现）

**参数:** `tenant_id` (Query, 可选)

---

## 6. 租户与认证 (auth/)

**TenantContext** 从 JWT 中解析，贯穿请求生命周期：

```python
@dataclass
class TenantContext:
    tenant_id: str = "default"
    tenant_name: str = ""
    workspace_id: str = ""
    user_id: int = 0
    username: str = ""
    roles: list[str] = []
    plan: str = "basic"       # basic / pro / enterprise
    data_source_ids: list[str] = []
```

**获取方式:** `get_tenant_context_from_token(user_info, tenant_id?) -> TenantContext`

**JWT 载荷** 包含 `tenant_id` 字段，`get_user_from_token()` 自动提取。

---

## 7. 附录：测试矩阵

| 模块 | 测试范围 | 关键场景 |
|------|----------|----------|
| ConfigManager | 环境变量读取, 命名配置, 连接创建 | 默认配置, 缺失配置报错 |
| DataSourceConfig 等 | 数据结构构造 | 所有字段默认值 |
| ConnectorRegistry | 注册/注销/获取/列表/关闭 | 懒加载, 重复注册, 未注册获取报错 |
| SchemaRegistry | 加载 JSON, 合并, 查询, 标注 | OEE/production 两种格式 |
| DynamicPromptGenerator | 生成 Prompt, 缓存失效 | 不同租户, 表白名单 |
| SQLPermissionChecker | 允许/拒绝/危险函数 | 子查询注入, 注释绕过 |
| QuotaManager | 每日配额, 并发, 重置 | 超额拒绝, 跨天重置 |
| RegexLogParser | 4 种格式解析 | 续行检测 |
| AutoDetectParser | 自动检测, 批量解析 | JSON 优先, 混合格式 |
| MySQLConnector (mock) | Schema 发现, 样例数据 | connect 成功/失败 |
| PostgreSQLConnector (mock) | 同上 | 未安装依赖降级 |
| MongoDBConnector (mock) | 查询规范, 类型推断 | ObjectId 序列化 |
| RESTAPIConnector (mock) | 端点配置, 认证 | Bearer/Basic/API-Key |
| OPCUAConnector (mock) | 虚拟表, NodeId 查询 | 未安装依赖降级 |
| Admin API | 6+1 个端点 | 注册→Schema→样例→刷新→注销 全流程 |
