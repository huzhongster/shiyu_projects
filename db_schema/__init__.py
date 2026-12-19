# -*- coding: utf-8 -*-
"""db_schema — 数据库 Schema 统一真相源（跨技能共享库）

职责：
  1. 加载 InfluxDB / MySQL 的 schema JSON（单一事实源）
  2. 为代码提供统一的访问 API（bucket 解析 / 字段语义 / DDL 获取）
  3. 生成 LLM 渐进式加载的 reference 文档与 MySQL 建表 DDL（gen_references.py）
  4. 校验各处 schema 表示的一致性（validate_schema.py）

目录约定（全部相对本文件解析，跨平台安全）：
  skills/influxdb-skill/schema/*.json     InfluxDB 真相源（按产线/域一份）
  skills/mysql-skill/schema/*.json        MySQL 真相源（按业务域一份）
  skills/mysql-skill/schema/generated/    生成的建表 DDL .sql（勿手改）

用法：
  # 服务端代码 / 技能脚本内
  import sys, os
  sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
  from db_schema import default_bucket, get_line_bucket

  # 命令行
  python db_schema/gen_references.py      # 重新生成 MD + SQL
  python db_schema/validate_schema.py     # 一致性校验
"""

from .loader import (
    SKILLS_DIR,
    INFLUX_SCHEMA_DIR,
    MYSQL_SCHEMA_DIR,
    MYSQL_DDL_DIR,
    clear_cache,
    # InfluxDB
    load_influx_schema,
    load_all_influx_schemas,
    get_line_bucket,
    resolve_bucket,
    default_bucket,
    get_measurement,
    get_measurement_fields,
    get_field_semantics,
    list_lines,
    list_measurements,
    # MySQL
    load_mysql_schema,
    load_all_mysql_schemas,
    get_table,
    get_table_columns,
    get_table_column,
    get_table_ddl,
    get_table_domain,
    list_tables,
    list_domains,
)

__version__ = "1.0.0"
__all__ = [
    "SKILLS_DIR", "INFLUX_SCHEMA_DIR", "MYSQL_SCHEMA_DIR", "MYSQL_DDL_DIR",
    "clear_cache",
    "load_influx_schema", "load_all_influx_schemas",
    "get_line_bucket", "resolve_bucket", "default_bucket",
    "get_measurement", "get_measurement_fields", "get_field_semantics",
    "list_lines", "list_measurements",
    "load_mysql_schema", "load_all_mysql_schemas",
    "get_table", "get_table_columns", "get_table_column",
    "get_table_ddl", "get_table_domain", "list_tables", "list_domains",
]
