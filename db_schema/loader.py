# -*- coding: utf-8 -*-
"""db_schema.loader — schema JSON 统一加载器

所有路径相对本文件解析（Path(__file__)），不依赖任何环境变量或绝对路径，
随 skills/ 目录整体拷贝即可跨平台（Linux/Windows/Docker）迁移。

JSON 格式见各 schema 目录下的 _README.md（由 gen_references.py 生成）。
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# 目录定位（跨平台：全部相对 __file__）
# ---------------------------------------------------------------------------

_DB_SCHEMA_DIR = Path(__file__).resolve().parent          # <root>/db_schema
PROJECT_ROOT = _DB_SCHEMA_DIR.parent                      # <root>
SKILLS_DIR = PROJECT_ROOT / "skills"                      # <root>/skills
SHARED_DIR = SKILLS_DIR / "_shared"                         # skills/_shared
INFLUX_SCHEMA_DIR = SKILLS_DIR / "influxdb-skill" / "schema"
MYSQL_SCHEMA_DIR = SKILLS_DIR / "mysql-skill" / "schema"
MYSQL_DDL_DIR = MYSQL_SCHEMA_DIR / "generated"

# 允许环境变量覆盖根目录（极端部署场景：skills 不随代码发布时）
_ROOT_OVERRIDE = os.getenv("DB_SCHEMA_SKILLS_DIR")
if _ROOT_OVERRIDE:
    SKILLS_DIR = Path(_ROOT_OVERRIDE)
    INFLUX_SCHEMA_DIR = SKILLS_DIR / "influxdb-skill" / "schema"
    MYSQL_SCHEMA_DIR = SKILLS_DIR / "mysql-skill" / "schema"
    MYSQL_DDL_DIR = MYSQL_SCHEMA_DIR / "generated"


# ---------------------------------------------------------------------------
# 底层 JSON 读取
# ---------------------------------------------------------------------------

def _read_json(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=None)
def _load_influx_file(name: str) -> Dict[str, Any]:
    """按文件名（不含扩展名）加载 InfluxDB schema，带进程级缓存。"""
    path = INFLUX_SCHEMA_DIR / f"{name}.json"
    if not path.exists():
        raise FileNotFoundError(f"InfluxDB schema 不存在: {path}")
    return _read_json(path)


@lru_cache(maxsize=None)
def _load_mysql_file(name: str) -> Dict[str, Any]:
    """按文件名（不含扩展名）加载 MySQL schema，带进程级缓存。"""
    path = MYSQL_SCHEMA_DIR / f"{name}.json"
    if not path.exists():
        raise FileNotFoundError(f"MySQL schema 不存在: {path}")
    return _read_json(path)


@lru_cache(maxsize=None)
def load_all_influx_schemas() -> Dict[str, Dict[str, Any]]:
    """加载 skills/influxdb-skill/schema/ 下全部 schema。

    返回 {schema_name: schema_dict}；schema_name 为文件名去扩展名。
    """
    result: Dict[str, Dict[str, Any]] = {}
    if not INFLUX_SCHEMA_DIR.exists():
        return result
    for path in sorted(INFLUX_SCHEMA_DIR.glob("*.json")):
        if path.name.startswith("_"):
            continue  # 跳过 _README 等辅助文件
        result[path.stem] = _read_json(path)
    return result


@lru_cache(maxsize=None)
def load_all_mysql_schemas() -> Dict[str, Dict[str, Any]]:
    """加载 skills/mysql-skill/schema/ 下全部业务域 schema。"""
    result: Dict[str, Dict[str, Any]] = {}
    if not MYSQL_SCHEMA_DIR.exists():
        return result
    for path in sorted(MYSQL_SCHEMA_DIR.glob("*.json")):
        if path.name.startswith("_"):
            continue
        result[path.stem] = _read_json(path)
    return result


def clear_cache() -> None:
    """清除全部 schema 缓存（生成器/校验器在修改 JSON 后调用）。"""
    _load_influx_file.cache_clear()
    _load_mysql_file.cache_clear()
    load_all_influx_schemas.cache_clear()
    load_all_mysql_schemas.cache_clear()


# ---------------------------------------------------------------------------
# InfluxDB：产线 / bucket / measurement / 字段语义
# ---------------------------------------------------------------------------

def load_influx_schema(line: str) -> Dict[str, Any]:
    """按产线名加载 InfluxDB schema。

    line 别名见 schema JSON 的 aliases 字段（如 "seat" -> "seat_line"）。
    """
    schemas = load_all_influx_schemas()
    if line in schemas:
        return schemas[line]
    for schema in schemas.values():
        if line in schema.get("aliases", []):
            return schema
    raise KeyError(
        f"未知的 InfluxDB 产线 schema: {line!r}，可选: {sorted(schemas.keys())}"
    )


def list_lines() -> List[str]:
    """列出全部 InfluxDB schema 名（即产线/域标识）。"""
    return sorted(load_all_influx_schemas().keys())


def get_line_bucket(line: str) -> str:
    """产线名 -> bucket 名（如 seat_line -> seat_line_data）。"""
    return load_influx_schema(line)["bucket"]


def resolve_bucket(name: str) -> str:
    """宽松解析：入参可为 产线名 / 别名 / bucket 名，返回 bucket 名。

    这是收敛代码里 `spec.get("bucket") or "seat_line_data"` 类散点默认值的
    统一入口：不确定时回落 default_bucket()。
    """
    schemas = load_all_influx_schemas()
    for schema in schemas.values():
        if name == schema["bucket"] or name in schema.get("aliases", []) \
                or name == schema.get("line"):
            return schema["bucket"]
    # 兼容直接传 bucket 但带前后缀空格等场景
    name_s = str(name).strip()
    for schema in schemas.values():
        if name_s == schema["bucket"]:
            return schema["bucket"]
    return default_bucket()


def default_bucket() -> str:
    """默认 bucket（环境变量 SEAT_BUCKET 优先，其次 schema 标记 default=true）。

    用于收敛历史代码中 8+ 处 `or "seat_line_data"` 硬编码默认值。
    """
    env = os.getenv("SEAT_BUCKET")
    if env:
        return env
    for schema in load_all_influx_schemas().values():
        if schema.get("default"):
            return schema["bucket"]
    schemas = load_all_influx_schemas()
    if schemas:
        return next(iter(schemas.values()))["bucket"]
    raise RuntimeError("未找到任何 InfluxDB schema")


def list_measurements(line: str) -> List[str]:
    """列出产线全部 measurement（即工位/设备 ID）。"""
    return list(load_influx_schema(line)["measurements"].keys())


def get_measurement(line: str, measurement: str) -> Dict[str, Any]:
    """取某个 measurement 的完整定义（name/tags/fields/上下游等）。"""
    ms = load_influx_schema(line)["measurements"]
    if measurement not in ms:
        raise KeyError(
            f"产线 {line!r} 不存在 measurement {measurement!r}，"
            f"可选: {sorted(ms.keys())}"
        )
    return ms[measurement]


def get_measurement_fields(
    line: str,
    measurement: str,
    storage_class: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """取 measurement 的字段定义列表。

    storage_class: "tag" / "field" 时只返回对应类别；None 返回全部。
    每个元素: {name, type, storage_class, semantics, aggregation, unit,
               meaning, example, range}
    """
    m = get_measurement(line, measurement)
    items: List[Dict[str, Any]] = []
    for key in ("common_tags", "tags"):
        for tag in m.get(key, []):
            if isinstance(tag, dict):
                entry = dict(tag)
                entry.setdefault("storage_class", "tag")
            else:
                entry = {"name": tag, "storage_class": "tag"}
            items.append(entry)
    for key in ("common_fields", "fields"):
        for fld in m.get(key, []):
            if isinstance(fld, dict):
                entry = dict(fld)
                entry.setdefault("storage_class", "field")
            else:
                entry = {"name": fld, "storage_class": "field"}
            items.append(entry)
    if storage_class:
        items = [i for i in items if i["storage_class"] == storage_class]
    # 去重（common + 特有可能重复，如 foam 的 part_no）
    seen: set = set()
    uniq: List[Dict[str, Any]] = []
    for i in items:
        if i["name"] in seen:
            continue
        seen.add(i["name"])
        uniq.append(i)
    return uniq


def get_field_semantics(line: str, field: str) -> Optional[Dict[str, Any]]:
    """查某个业务字段的语义定义（semantics/unit/aggregation/meaning）。

    先查全字典 field_semantics，再逐 measurement 查；找不到返回 None。
    """
    schema = load_influx_schema(line)
    fs = schema.get("field_semantics") or {}
    if field in fs:
        return fs[field]
    for m in schema["measurements"].values():
        for group in ("tags", "fields", "common_tags", "common_fields"):
            for item in m.get(group, []):
                if isinstance(item, dict) and item.get("name") == field:
                    return item
    return None


# ---------------------------------------------------------------------------
# MySQL：业务域 / 表 / 列 / DDL
# ---------------------------------------------------------------------------

def load_mysql_schema(domain: str) -> Dict[str, Any]:
    """按业务域加载 MySQL schema（如 auth / production_scm）。"""
    schemas = load_all_mysql_schemas()
    if domain in schemas:
        return schemas[domain]
    raise KeyError(
        f"未知的 MySQL schema 域: {domain!r}，可选: {sorted(schemas.keys())}"
    )


def list_domains() -> List[str]:
    """列出全部 MySQL 业务域。"""
    return sorted(load_all_mysql_schemas().keys())


def list_tables(domain: Optional[str] = None,
                managed: Optional[bool] = None) -> List[str]:
    """列出表名。domain=None 时跨全部域；managed 过滤是否由本项目建表。"""
    domains = [domain] if domain else list(load_all_mysql_schemas().keys())
    names: List[str] = []
    for d in domains:
        for tname, tdef in load_mysql_schema(d).get("tables", {}).items():
            if managed is not None and bool(tdef.get("managed", True)) != managed:
                continue
            names.append(tname)
    return sorted(set(names))


def _find_table(table: str) -> tuple:
    """跨域查表，返回 (domain, table_def)。"""
    for d, schema in load_all_mysql_schemas().items():
        tables = schema.get("tables", {})
        if table in tables:
            return d, tables[table]
    raise KeyError(f"MySQL 表 {table!r} 不在任何 schema 域中")


def get_table(table: str) -> Dict[str, Any]:
    """取表完整定义（comment/columns/indexes/managed）。"""
    return _find_table(table)[1]


def get_table_domain(table: str) -> str:
    """查表所属业务域。"""
    return _find_table(table)[0]


def get_table_columns(table: str) -> List[Dict[str, Any]]:
    """取表列定义列表：[{name,type,nullable,key,default,comment}]"""
    return get_table(table).get("columns", [])


def get_table_column(table: str, column: str) -> Dict[str, Any]:
    """取表的单列定义。"""
    for col in get_table_columns(table):
        if col["name"] == column:
            return col
    raise KeyError(f"表 {table!r} 无列 {column!r}")


def get_table_ddl(table: str) -> str:
    """取表的 CREATE TABLE 语句。

    优先读 schema/generated/*.sql 中生成的 DDL；缺失时由列定义拼装。
    生成的 SQL 与原 models 内联 DDL 逐字节等价（由 validate_schema.py 保证）。
    """
    tdef = get_table(table)
    ddl = tdef.get("ddl")
    if ddl:
        return ddl
    sql_path = MYSQL_DDL_DIR / f"{get_table_domain(table)}.sql"
    if sql_path.exists():
        for stmt in _split_statements(sql_path.read_text(encoding="utf-8")):
            if _stmt_table_name(stmt) == table:
                return stmt
    return _build_ddl_from_columns(table, tdef)


# ---------------------------------------------------------------------------
# DDL 辅助
# ---------------------------------------------------------------------------

def _split_statements(text: str) -> List[str]:
    stmts, buf = [], []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("--") or not stripped:
            continue
        buf.append(line)
        if stripped.endswith(";"):
            stmts.append("\n".join(buf).strip())
            buf = []
    rest = "\n".join(buf).strip()
    if rest:
        stmts.append(rest)
    return stmts


def _stmt_table_name(stmt: str) -> Optional[str]:
    import re
    m = re.search(r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+`?(\w+)`?", stmt, re.I)
    return m.group(1) if m else None


def _build_ddl_from_columns(table: str, tdef: Dict[str, Any]) -> str:
    """由列定义拼装兜底 DDL（无 generated .sql 且无内嵌 ddl 时）。"""
    lines = [f"CREATE TABLE IF NOT EXISTS `{table}` ("]
    col_defs = []
    for col in tdef.get("columns", []):
        cd = f"  `{col['name']}` {col['type']}"
        if not col.get("nullable", True):
            cd += " NOT NULL"
        if col.get("default") is not None:
            cd += f" DEFAULT {col['default']}"
        if col.get("comment"):
            cd += f" COMMENT '{col['comment']}'"
        col_defs.append(cd)
    for idx in tdef.get("indexes", []):
        cols = ", ".join(f"`{c}`" for c in idx["columns"])
        prefix = "UNIQUE KEY" if idx.get("unique") else "KEY"
        col_defs.append(f"  {prefix} `{idx['name']}` ({cols})")
    lines.append(",\n".join(col_defs))
    lines.append(f") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='{tdef.get('comment', '')}';")
    return "\n".join(lines)
