#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""数据库备份 / 还原工具（SQL Server，自包含，不读任何配置文件）。

两个子命令::

    # 1) 备份：把所有表的结构 + 数据 dump 成一个 .sql 文件
    python tools/dump_db.py dump -o backups/x.sql

    # 2) 还原：把 .sql 导进另一个库（新库名）
    python tools/dump_db.py restore -i backups/x.sql --target-db HSMES_COPY --create-db

dump 做了什么
-------------
* 逐表生成 ``CREATE TABLE``：字段类型 / 长度 / 精度 / 可空 / IDENTITY / 计算列 /
  默认值约束 / 主键 & 唯一约束，一条不落。
* 逐表逐行生成批量 ``INSERT``（默认 200 行一条语句），能流式处理上百万行。
* IDENTITY 列用 ``SET IDENTITY_INSERT`` 包裹，导回去 ID 值不变。
* 字符串统一 ``N'...'``，二进制 ``0x...``，字符串里的单引号自动转义。
* 可选 ``--foreign-keys``：外键放在**所有数据之后**生成，避免插入顺序问题。
* 可选 ``--include-views``：附上视图定义。
* 生成的文件用 ``GO`` 分批，因此既能让本工具的 ``restore`` 吃，
  也能直接丢给 ``sqlcmd -i x.sql -d newdb``。

配置来源
--------
默认读取 ``config/db_config.json``（按 profile 合并），可用 ``MES_DB_*`` 环境变量
覆盖；源文件不再保存生产口令。还原目标默认同一台服务器，用
``--host/--port/--user/--password`` 覆盖即可导到别的实例。

安全说明
--------
* dump 侧只做 SELECT（``sys.*`` 元数据 + ``SELECT *``），会话设成 READ UNCOMMITTED
  避免锁生产表（``--no-dirty-read`` 可关闭）。
* restore 侧是写操作，请自带可建库/建表的账号；默认的 ``read_user`` 只够 dump。
"""
from __future__ import annotations

import argparse
import datetime as dt
import decimal
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Iterable, Iterator

# ─────────────────────────────────────────────────────────────────────────────
# 连接参数：默认从 config/db_config.json 读取，环境变量可覆盖；不再硬编码口令。
# ─────────────────────────────────────────────────────────────────────────────
def _load_source() -> dict[str, Any]:
    root = Path(__file__).resolve().parents[1]
    raw: dict[str, Any] = {}
    try:
        loaded = json.loads((root / "config" / "db_config.json").read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            raw = loaded
    except (OSError, json.JSONDecodeError):
        raw = {}
    profile = str(os.getenv("MES_DB_PROFILE") or raw.get("profile") or "local").strip().lower()
    profiles = raw.get("profiles") if isinstance(raw.get("profiles"), dict) else {}
    block = profiles.get(profile) if isinstance(profiles, dict) else {}
    merged = {**raw, **(block if isinstance(block, dict) else {})}
    return {
        "server": os.getenv("MES_DB_SERVER") or merged.get("server") or "127.0.0.1",
        "port": int(os.getenv("MES_DB_PORT") or merged.get("port") or 1433),
        "user": os.getenv("MES_DB_USER") or merged.get("user") or "read_user",
        "password": os.getenv("MES_DB_PASSWORD") or merged.get("password") or "",
        "database": os.getenv("MES_DB_NAME") or merged.get("database") or "HSMES_FengMei_SH_MP",
        "timeout": int(merged.get("timeout_s") or 30),
        "encrypt": "yes",
        "trust_server_certificate": "yes",
    }


SOURCE: dict[str, Any] = _load_source()

#: 每条 INSERT 最多带多少行；同时按字符长度兜底，避免单条语句过大。
ROWS_PER_INSERT = 200
MAX_STATEMENT_CHARS = 400_000
FETCH_SIZE = 2000

#: 大表导出时每多少行报一次进度（写进日志，便于判断是否卡住）。
PROGRESS_EVERY_ROWS = 50_000

#: 视为“时间列”的类型；--latest 靠它判断哪一行最新。
TIME_TYPES = {
    "datetime", "datetime2", "smalldatetime", "date", "datetimeoffset", "time",
}

#: 时间列名优先级（名字命中越靠前的越可信，防止误把业务日期当成行时间）。
TIME_NAME_HINTS: tuple[tuple[str, int], ...] = (
    ("modifytime", 100), ("modify_time", 100), ("modifydate", 100),
    ("updatetime", 100), ("update_time", 100), ("updatedate", 100),
    ("update_date", 98), ("gmt_modified", 96), ("lastupdate", 94),
    ("last_update", 94), ("modified", 92), ("updated", 92),
    ("createtime", 80), ("create_time", 80), ("createdate", 80),
    ("create_date", 80), ("created", 78), ("gmt_create", 78),
    ("inserttime", 70), ("insert_time", 70), ("insertdate", 70),
)


# ─────────────────────────────────────────────────────────────────────────────
# 日志（控制台 stderr + 日志文件双写）
# ─────────────────────────────────────────────────────────────────────────────
_log_handle: Any = None


def open_log(path: Path | None) -> Path | None:
    """把后续 log() 同时写进文件；path=None 表示只打控制台。"""
    global _log_handle
    close_log()
    if path is None:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    _log_handle = path.open("w", encoding="utf-8", newline="\n")
    return path


def close_log() -> None:
    global _log_handle
    if _log_handle is not None:
        try:
            _log_handle.flush()
            _log_handle.close()
        except Exception:
            pass
        _log_handle = None


def log(message: str = "") -> None:
    """每行加时间戳，同时写 stderr 和日志文件（若有）。"""
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for line in str(message).splitlines() or [""]:
        text = f"[{stamp}] {line}" if line else ""
        print(text, file=sys.stderr)
        if _log_handle is not None:
            _log_handle.write(text + "\n")
    if _log_handle is not None:
        _log_handle.flush()


def human_bytes(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


class _Unavailable(Exception):
    """某个驱动不可用（未安装 / 无 ODBC 驱动）——可以继续试下一个。"""


# ─────────────────────────────────────────────────────────────────────────────
# 连接
# ─────────────────────────────────────────────────────────────────────────────
def _try_pyodbc(cfg: dict[str, Any]):
    try:
        import pyodbc
    except Exception as exc:
        raise _Unavailable(f"pyodbc 不可用：{exc}") from exc
    if not pyodbc.drivers():
        raise _Unavailable("pyodbc 已安装但系统没有 ODBC 驱动")
    driver = next((d for d in pyodbc.drivers() if "SQL Server" in d), pyodbc.drivers()[0])
    conn_str = (
        f"DRIVER={{{driver}}};"
        f"SERVER={cfg['server']},{cfg['port']};"
        f"DATABASE={cfg['database']};"
        f"UID={cfg['user']};PWD={cfg['password']};"
        f"Encrypt={cfg['encrypt']};TrustServerCertificate={cfg['trust_server_certificate']};"
        "MARS_Connection=yes;"
    )
    return pyodbc.connect(conn_str, timeout=cfg["timeout"], autocommit=False), f"pyodbc ({driver})"


def _try_pymssql(cfg: dict[str, Any]):
    try:
        import pymssql
    except Exception as exc:
        raise _Unavailable(f"pymssql 不可用：{exc}") from exc
    conn = pymssql.connect(
        server=cfg["server"],
        port=str(cfg["port"]),
        user=cfg["user"],
        password=cfg["password"],
        database=cfg["database"],
        timeout=cfg["timeout"],
        login_timeout=min(15, cfg["timeout"]),
        charset="UTF-8",
        appname="mes-dump",
    )
    return conn, "pymssql"


def connect(cfg: dict[str, Any]):
    """返回 (conn, 驱动描述)。优先 pyodbc，不可用则 pymssql。"""
    errors: list[str] = []
    for attempt in (_try_pyodbc, _try_pymssql):
        try:
            return attempt(cfg)
        except _Unavailable as exc:
            errors.append(str(exc))
    raise RuntimeError("没有可用的 SQL Server 驱动：" + "；".join(errors))


def close_quietly(conn) -> None:
    for op in (lambda: conn.rollback(), lambda: conn.close()):
        try:
            op()
        except Exception:
            pass


def set_autocommit(conn) -> None:
    """CREATE DATABASE 不能跑在显式事务里，建库连接必须开 autocommit。"""
    try:
        conn.autocommit = True          # pyodbc
        return
    except Exception:
        pass
    try:
        conn.autocommit(True)           # pymssql
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# SQL 字面量 / 类型格式化
# ─────────────────────────────────────────────────────────────────────────────
def qi(name: str) -> str:
    """方括号标识符转义。"""
    return "[" + str(name).replace("]", "]]") + "]"


def sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (decimal.Decimal, float)):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "0x" + bytes(value).hex().upper()
    if isinstance(value, dt.datetime):
        # ⚠️ datetime 类型最多认 3 位小数，'....123456' 会直接报
        #    "Conversion failed when converting date and/or time"。
        #    用带 T 的 ISO 格式 + 3 位毫秒，既避开 DATEFORMAT/LANGUAGE 差异，
        #    也能被 datetime / datetime2 / date 全部接受。
        base = value.strftime("%Y-%m-%dT%H:%M:%S") + f".{value.microsecond // 1000:03d}"
        if value.tzinfo is not None:
            offset = value.strftime("%z")
            base += (offset[:3] + ":" + offset[3:]) if len(offset) == 5 else offset
        return "'" + base + "'"
    if isinstance(value, dt.date):
        return "'" + value.strftime("%Y-%m-%d") + "'"
    if isinstance(value, dt.time):
        return "'" + value.strftime("%H:%M:%S") + f".{value.microsecond:06d}" + "'"
    if isinstance(value, dt.timedelta):
        total = int(value.total_seconds())
        return f"'{total // 3600:02d}:{total // 60 % 60:02d}:{total % 60:02d}'"
    if isinstance(value, uuid.UUID):
        return "'" + str(value) + "'"
    text = str(value).replace("'", "''")
    return "N'" + text + "'"


def format_type(col: dict[str, Any]) -> str:
    """把 sys.columns 一行还原成 DDL 里的类型片段。"""
    dtype = str(col["data_type"])
    low = dtype.lower()
    if col.get("is_user_defined") and col.get("type_schema"):
        base = f"{qi(col['type_schema'])}.{qi(dtype)}"
    else:
        base = dtype
    max_len = int(col["max_length"])
    precision = int(col["precision"])
    scale = int(col["scale"])

    if low in ("varchar", "char", "varbinary", "binary"):
        return f"{base}(max)" if max_len == -1 else f"{base}({max_len})"
    if low in ("nvarchar", "nchar"):
        return f"{base}(max)" if max_len == -1 else f"{base}({max_len // 2})"
    if low in ("decimal", "numeric"):
        return f"{base}({precision},{scale})"
    if low in ("datetime2", "datetimeoffset", "time"):
        return f"{base}({scale})"
    if low == "float":
        return f"{base}({precision})"
    return base


def identity_int(value: Any, default: int = 1) -> int:
    """把 sys.identity_columns 的 seed/increment 转成 int。

    这两列是 ``sql_variant``：pymssql 对 bigint 变体直接回传 8 字节原始值
    （``b'\\x01\\x00\\x00\\x00\\x00\\x00\\x00\\x00'``），对 decimal 变体回传
    ``Decimal``，pyodbc 则可能回传字符串。这里统一兜底。
    """
    if value is None:
        return default
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        if len(raw) in (1, 2, 4, 8):
            return int.from_bytes(raw, "little", signed=True)
        value = raw.decode("latin-1", "replace")
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, (decimal.Decimal, float)):
        return int(value)
    text = str(value).strip()
    if not text:
        return default
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return int(decimal.Decimal(text))
    except Exception:
        return default


def format_column(col: dict[str, Any]) -> str:
    """CREATE TABLE 里的单列定义。"""
    parts = [qi(col["name"])]
    if col.get("is_computed"):
        parts.append(f"AS {col['computed_def']}")
        if col.get("is_persisted"):
            parts.append("PERSISTED")
        return " ".join(parts)

    parts.append(format_type(col))
    if col.get("collation_name") and str(col["collation_name"]) not in ("", "None"):
        low = str(col["data_type"]).lower()
        if low in ("varchar", "char", "nvarchar", "nchar", "text", "ntext"):
            parts.append(f"COLLATE {col['collation_name']}")
    if col.get("is_identity"):
        seed = identity_int(col.get("identity_seed"), 1)
        step = identity_int(col.get("identity_increment"), 1)
        parts.append(f"IDENTITY({seed},{step})")
    parts.append("NULL" if col.get("is_nullable") else "NOT NULL")
    if col.get("default_def"):
        if col.get("default_name"):
            parts.append(f"CONSTRAINT {qi(col['default_name'])} DEFAULT {col['default_def']}")
        else:
            parts.append(f"DEFAULT {col['default_def']}")
    return " ".join(parts)


# ─────────────────────────────────────────────────────────────────────────────
# 元数据查询
# ─────────────────────────────────────────────────────────────────────────────
def fetch_all(cursor, sql: str) -> list[dict[str, Any]]:
    cursor.execute(sql)
    headers = [d[0] for d in cursor.description]
    return [dict(zip(headers, row)) for row in cursor.fetchall()]


def list_objects(cursor, include_views: bool, like: str) -> list[dict[str, Any]]:
    types = "'U','V'" if include_views else "'U'"
    like_clause = ""
    if like:
        like_clause = "AND o.name LIKE N'" + like.replace("'", "''") + "'"
    return fetch_all(cursor, f"""
        SELECT s.name AS schema_name, o.name AS object_name, o.object_id,
               CASE o.type WHEN 'U' THEN 'table' ELSE 'view' END AS object_type
        FROM sys.objects AS o
        JOIN sys.schemas AS s ON s.schema_id = o.schema_id
        WHERE o.is_ms_shipped = 0 AND o.type IN ({types}) {like_clause}
        ORDER BY s.name, o.name
    """)


def columns_of(cursor, ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    if not ids:
        return {}
    rows = fetch_all(cursor, f"""
        SELECT c.object_id, c.column_id, c.name, ty.name AS data_type,
               ty.is_user_defined, ts.name AS type_schema,
               c.max_length, c.precision, c.scale, c.is_nullable,
               c.is_identity, c.is_computed, c.collation_name,
               CONVERT(nvarchar(64), ic.seed_value) AS identity_seed,
               CONVERT(nvarchar(64), ic.increment_value) AS identity_increment,
               cc.definition AS computed_def, cc.is_persisted,
               dc.definition AS default_def, dc.name AS default_name
        FROM sys.columns AS c
        JOIN sys.types AS ty ON ty.user_type_id = c.user_type_id
        LEFT JOIN sys.schemas AS ts ON ts.schema_id = ty.schema_id
        LEFT JOIN sys.identity_columns AS ic
               ON ic.object_id = c.object_id AND ic.column_id = c.column_id
        LEFT JOIN sys.computed_columns AS cc
               ON cc.object_id = c.object_id AND cc.column_id = c.column_id
        LEFT JOIN sys.default_constraints AS dc
               ON dc.parent_object_id = c.object_id AND dc.parent_column_id = c.column_id
        WHERE c.object_id IN ({",".join(str(i) for i in ids)})
        ORDER BY c.object_id, c.column_id
    """)
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(int(row["object_id"]), []).append(row)
    return grouped


def keys_of(cursor, ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """主键 / 唯一约束（含列顺序与升降序）。"""
    if not ids:
        return {}
    rows = fetch_all(cursor, f"""
        SELECT i.object_id, i.index_id, i.name AS constraint_name,
               i.is_primary_key, i.is_unique_constraint, i.type_desc,
               c.name AS column_name, ic.key_ordinal, ic.is_descending_key
        FROM sys.indexes AS i
        JOIN sys.index_columns AS ic
             ON ic.object_id = i.object_id AND ic.index_id = i.index_id
        JOIN sys.columns AS c
             ON c.object_id = ic.object_id AND c.column_id = ic.column_id
        WHERE i.object_id IN ({",".join(str(i) for i in ids)})
          AND ic.is_included_column = 0
          AND (i.is_primary_key = 1 OR i.is_unique_constraint = 1)
        ORDER BY i.object_id, i.index_id, ic.key_ordinal
    """)
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(int(row["object_id"]), []).append(row)
    return grouped


def fks_of(cursor, ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    if not ids:
        return {}
    rows = fetch_all(cursor, f"""
        SELECT fk.parent_object_id AS object_id, fk.object_id AS fk_id, fk.name,
               fk.delete_referential_action_desc, fk.update_referential_action_desc,
               ps.name AS parent_schema, pt.name AS parent_table, pc.name AS parent_col,
               rs.name AS ref_schema, rt.name AS ref_table, rc.name AS ref_col
        FROM sys.foreign_keys AS fk
        JOIN sys.foreign_key_columns AS fkc
             ON fkc.constraint_object_id = fk.object_id
        JOIN sys.tables AS pt ON pt.object_id = fk.parent_object_id
        JOIN sys.schemas AS ps ON ps.schema_id = pt.schema_id
        JOIN sys.columns AS pc
             ON pc.object_id = fkc.parent_object_id AND pc.column_id = fkc.parent_column_id
        JOIN sys.tables AS rt ON rt.object_id = fkc.referenced_object_id
        JOIN sys.schemas AS rs ON rs.schema_id = rt.schema_id
        JOIN sys.columns AS rc
             ON rc.object_id = fkc.referenced_object_id AND rc.column_id = fkc.referenced_column_id
        WHERE fk.parent_object_id IN ({",".join(str(i) for i in ids)})
        ORDER BY fk.parent_object_id, fk.object_id, fkc.constraint_column_id
    """)
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(int(row["object_id"]), []).append(row)
    return grouped


def view_definitions(cursor, ids: list[int]) -> dict[int, str]:
    if not ids:
        return {}
    rows = fetch_all(cursor, f"""
        SELECT m.object_id, m.definition
        FROM sys.sql_modules AS m
        WHERE m.object_id IN ({",".join(str(i) for i in ids)})
    """)
    return {int(r["object_id"]): str(r["definition"] or "") for r in rows}


# ─────────────────────────────────────────────────────────────────────────────
# 生成 DDL / DML 文本
# ─────────────────────────────────────────────────────────────────────────────
def create_table_sql(obj: dict[str, Any], cols: list[dict[str, Any]],
                     keys: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for col in cols:
        lines.append("    " + format_column(col))

    # 同一个约束的多列按 constraint_name 归并，再按 key_ordinal 排序
    by_name: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for row in keys:
        name = str(row["constraint_name"])
        if name not in by_name:
            order.append(name)
        by_name.setdefault(name, []).append(row)
    for name in order:
        rows = sorted(by_name[name], key=lambda r: int(r["key_ordinal"]))
        first = rows[0]
        cols_sql = ", ".join(
            qi(r["column_name"]) + (" DESC" if r["is_descending_key"] else " ASC") for r in rows
        )
        kind = "PRIMARY KEY" if first["is_primary_key"] else "UNIQUE"
        clustered = "CLUSTERED" if str(first["type_desc"]).startswith("CLUSTERED") else "NONCLUSTERED"
        lines.append(f"    CONSTRAINT {qi(name)} {kind} {clustered} ({cols_sql})")

    body = ",\n".join(lines)
    return (
        f"CREATE TABLE {qi(obj['schema_name'])}.{qi(obj['object_name'])} (\n"
        f"{body}\n"
        ");\n"
    )


def build_insert_prefix(obj: dict[str, Any], cols: list[dict[str, Any]]) -> str:
    names = ", ".join(qi(c["name"]) for c in cols)
    return f"INSERT INTO {qi(obj['schema_name'])}.{qi(obj['object_name'])} ({names}) VALUES\n"


def iter_rows(
    cursor,
    obj: dict[str, Any],
    cols: list[dict[str, Any]],
    *,
    top: int = 0,
    order_by: str = "",
) -> Iterator[list[Any]]:
    names = ", ".join(qi(c["name"]) for c in cols)
    target = f"{qi(obj['schema_name'])}.{qi(obj['object_name'])}"
    sql = f"SELECT {'TOP (' + str(int(top)) + ') ' if top else ''}{names} FROM {target}"
    if order_by:
        sql += f" ORDER BY {order_by}"
    cursor.execute(sql)
    while True:
        chunk = cursor.fetchmany(FETCH_SIZE)
        if not chunk:
            return
        for row in chunk:
            yield row


def time_column_score(col: dict[str, Any]) -> int:
    """给时间列打分；非时间类型返回 -1。"""
    if str(col.get("data_type", "")).lower() not in TIME_TYPES:
        return -1
    name = str(col.get("name", "")).replace(" ", "").lower()
    score = 10
    for hint, bonus in TIME_NAME_HINTS:
        if hint in name:
            score = max(score, bonus)
    if name.endswith("time") or name.endswith("date") or name.endswith("at"):
        score = max(score, 40)
    return score


def pick_latest_order(
    cols: list[dict[str, Any]],
    keys: list[dict[str, Any]] | None,
) -> tuple[str, str]:
    """为 --latest 选排序键，返回 (ORDER BY 子句, 说明)；无法判断时子句为空。"""
    available = {str(c["name"]).lower() for c in cols}
    candidates = [(time_column_score(c), c) for c in cols]
    candidates = [(s, c) for s, c in candidates if s >= 0]
    candidates.sort(key=lambda pair: (-pair[0], str(pair[1]["name"]).lower()))

    pk_cols = [str(k["column_name"]) for k in (keys or [])
               if k.get("is_primary_key") and str(k["column_name"]).lower() in available]

    if candidates:
        best = candidates[0][1]
        parts = [f"{qi(best['name'])} DESC"]
        parts += [f"{qi(c)} DESC" for c in pk_cols
                  if str(c).lower() != str(best["name"]).lower()]
        return ", ".join(parts), f"按 {best['name']} 倒序"

    if pk_cols:
        clause = ", ".join(f"{qi(c)} DESC" for c in pk_cols)
        return clause, f"无时间列，按主键 {','.join(pk_cols)} 倒序"

    return "", "无时间列也无主键，无法判断新旧"


def dump_table_data(
    handle,
    cursor,
    obj: dict[str, Any],
    cols: list[dict[str, Any]],
    *,
    on_progress=None,
    top: int = 0,
    order_by: str = "",
) -> int:
    """把一个表的数据写成若干条批量 INSERT，返回行数。

    on_progress(count)：大表每涨 PROGRESS_EVERY_ROWS 行回调一次。
    top / order_by：给了 top 就只取排序后的前 top 行（--latest）。
    """
    if not cols:
        return 0
    has_identity = any(c.get("is_identity") for c in cols)
    target = f"{qi(obj['schema_name'])}.{qi(obj['object_name'])}"
    prefix = build_insert_prefix(obj, cols)

    if has_identity:
        handle.write(f"SET IDENTITY_INSERT {target} ON;\nGO\n")

    count = 0
    reported = 0
    values: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal values, size, reported
        if not values:
            return
        handle.write(prefix + ",\n".join(values) + ";\nGO\n")
        values = []
        size = 0
        if on_progress is not None and count - reported >= PROGRESS_EVERY_ROWS:
            reported = count
            on_progress(count)

    for row in iter_rows(cursor, obj, cols, top=top, order_by=order_by):
        literal = "(" + ", ".join(sql_literal(v) for v in row) + ")"
        values.append(literal)
        size += len(literal)
        count += 1
        if len(values) >= ROWS_PER_INSERT or size >= MAX_STATEMENT_CHARS:
            flush()
    flush()

    if has_identity:
        handle.write(f"SET IDENTITY_INSERT {target} OFF;\nGO\n")
    return count


def fk_sql(rows: list[dict[str, Any]]) -> list[str]:
    by_fk: dict[int, list[dict[str, Any]]] = {}
    order: list[int] = []
    for row in rows:
        key = int(row["fk_id"])
        if key not in by_fk:
            order.append(key)
        by_fk.setdefault(key, []).append(row)

    out: list[str] = []
    for key in order:
        group = by_fk[key]
        first = group[0]
        cols = ", ".join(qi(r["parent_col"]) for r in group)
        refs = ", ".join(qi(r["ref_col"]) for r in group)
        clause = (
            f"ALTER TABLE {qi(first['parent_schema'])}.{qi(first['parent_table'])} "
            f"ADD CONSTRAINT {qi(first['name'])} FOREIGN KEY ({cols}) "
            f"REFERENCES {qi(first['ref_schema'])}.{qi(first['ref_table'])} ({refs})"
        )
        if str(first["update_referential_action_desc"]).upper() not in ("NO_ACTION", "NONE"):
            clause += " ON UPDATE " + str(first["update_referential_action_desc"]).replace("_", " ")
        if str(first["delete_referential_action_desc"]).upper() not in ("NO_ACTION", "NONE"):
            clause += " ON DELETE " + str(first["delete_referential_action_desc"]).replace("_", " ")
        out.append(clause + ";\nGO\n")
    return out


# ─────────────────────────────────────────────────────────────────────────────
# dump 子命令
# ─────────────────────────────────────────────────────────────────────────────
def cmd_dump(args: argparse.Namespace) -> int:
    cfg = dict(SOURCE)
    if args.database:
        cfg["database"] = args.database
    if args.host:
        cfg["server"] = args.host
    if args.port:
        cfg["port"] = args.port
    if args.user:
        cfg["user"] = args.user
    if args.password:
        cfg["password"] = args.password

    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = Path(args.out).expanduser() if args.out else Path(
        f"backups/dump_{cfg['database']}_{stamp}.sql"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)

    log_path: Path | None = None
    if not args.no_log:
        log_path = Path(args.log).expanduser() if args.log else Path(
            f"backups/logs/dump_{cfg['database']}_{stamp}.log"
        )
        open_log(log_path)

    gap = max(0.0, float(args.sleep))
    started = time.time()
    try:
        log("=" * 60)
        log(f"dump 开始  源库 {cfg['server']}:{cfg['port']} / {cfg['database']} / {cfg['user']}")
        log(f"          输出 {out_path}")
        if log_path:
            log(f"          日志 {log_path}")
        log(f"          表间隔 {gap:.1f}s  隔离级别 "
            f"{'READ COMMITTED' if args.no_dirty_read else 'READ UNCOMMITTED'}")
        if args.latest:
            log(f"          每表仅取最新 {int(args.latest):,} 行（时间列倒序，无时间列退回主键倒序）")
        log("=" * 60)

        try:
            conn, driver = connect(cfg)
        except Exception as exc:
            log(f"[error] 连接失败：{type(exc).__name__}: {exc}")
            log(f"        确认能访问 {cfg['server']}:{cfg['port']}")
            return 2

        log(f"驱动  {driver}")
        return _dump_body(args, cfg, conn, driver, out_path, started, gap)
    finally:
        close_log()


def _dump_body(args, cfg, conn, driver, out_path, started, gap) -> int:
    stats: list[tuple[str, str, int]] = []
    latest = max(0, int(getattr(args, "latest", 0) or 0))
    truncated: list[tuple[str, int]] = []
    try:
        cursor = conn.cursor()
        if not args.no_dirty_read:
            try:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
            except Exception:
                pass
        cursor.execute("SET NOCOUNT ON")

        objects = list_objects(cursor, args.include_views, args.like)
        if args.tables:
            wanted = {t.strip().lower() for t in args.tables.split(",") if t.strip()}
            objects = [o for o in objects
                       if str(o["object_name"]).lower() in wanted
                       or f"{o['schema_name']}.{o['object_name']}".lower() in wanted]
        tables = [o for o in objects if o["object_type"] == "table"]
        views = [o for o in objects if o["object_type"] == "view"]
        if not tables and not views:
            log("[error] 没有匹配的对象")
            return 3

        log(f"待导出：表 {len(tables)} 张，视图 {len(views)} 个")

        ids = [int(o["object_id"]) for o in objects]
        cols_map = columns_of(cursor, ids)
        keys_map = keys_of(cursor, [int(t["object_id"]) for t in tables])
        fks_map = fks_of(cursor, [int(t["object_id"]) for t in tables]) if args.foreign_keys else {}
        view_defs = view_definitions(cursor, [int(v["object_id"]) for v in views])

        with out_path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(
                f"/*\n"
                f"  MES 数据库备份（由 tools/dump_db.py 生成）\n"
                f"  源库    : {cfg['server']}:{cfg['port']} / {cfg['database']}\n"
                f"  生成时间: {dt.datetime.now():%Y-%m-%d %H:%M:%S}\n"
                f"  表数量  : {len(tables)}\n"
                f"  视图数量: {len(views)}\n"
                f"  含数据  : {'否' if args.no_data else '是'}\n"
                f"  使用     : 本工具 restore 子命令，或 sqlcmd -S host -U user -P pwd -d 新库 -i 此文件\n"
                f"  注意     : 文件内不含 USE / CREATE DATABASE，可导入任意新库名\n"
                f"*/\n"
                "SET NOCOUNT ON;\n"
                "SET XACT_ABORT OFF;\n"
                "GO\n\n"
            )

            # 1) 建表
            handle.write("/* ============ 1. 建表 ============ */\n")
            for obj in tables:
                cols = cols_map.get(int(obj["object_id"]), [])
                keys = keys_map.get(int(obj["object_id"]), [])
                handle.write(f"\n/* {obj['schema_name']}.{obj['object_name']} */\n")
                handle.write(create_table_sql(obj, cols, keys))
                handle.write("GO\n")
            handle.flush()
            log(f"建表语句 {len(tables)} 张已生成（{human_bytes(out_path.stat().st_size)}）")

            # 2) 数据
            if not args.no_data:
                handle.write("\n/* ============ 2. 数据 ============ */\n")
                for idx, obj in enumerate(tables, 1):
                    # 计算列不能插值；timestamp/rowversion 是服务器自动生成的
                    # 版本戳，显式插入会报 273 "Cannot insert an explicit value
                    # into a timestamp column"，只有两者都要排除。
                    cols = [c for c in cols_map.get(int(obj["object_id"]), [])
                            if not c.get("is_computed")
                            and str(c.get("data_type", "")).lower()
                            not in ("timestamp", "rowversion")]
                    label = f"{obj['schema_name']}.{obj['object_name']}"
                    if not cols:
                        stats.append((str(obj["schema_name"]), str(obj["object_name"]), 0))
                        log(f"  [{idx}/{len(tables)}] {label:<45} 无数据列，跳过")
                        continue

                    table_started = time.time()

                    def progress(n: int, *, _label=label, _t0=table_started) -> None:
                        log(f"        {_label} 已导出 {n:,} 行（{time.time() - _t0:.1f}s）")

                    top = latest
                    order_by = ""
                    if top:
                        order_by, why = pick_latest_order(cols, keys_map.get(int(obj["object_id"])))
                        if not order_by:
                            log(f"  [{idx}/{len(tables)}] {label:<45} {why}，整表全导")
                            top = 0

                    try:
                        rows = dump_table_data(handle, cursor, obj, cols,
                                               on_progress=progress,
                                               top=top, order_by=order_by)
                    except Exception as exc:
                        conn.rollback()
                        log(f"[error] 导出 {label} 失败：{type(exc).__name__}: {exc}")
                        return 4
                    stats.append((str(obj["schema_name"]), str(obj["object_name"]), rows))
                    cut = ""
                    if top and rows >= top:
                        cut = f"  （只取最新 {top:,} 行）"
                        truncated.append((label, rows))
                    log(f"  [{idx}/{len(tables)}] {label:<45} {rows:>9,} 行"
                        f"  {time.time() - table_started:>6.1f}s{cut}")

                    # 表间隔：给生产库留出喘息时间（--sleep 0 可关闭）
                    if gap and idx < len(tables):
                        log(f"        间隔 {gap:.1f}s 后继续…")
                        time.sleep(gap)

            # 3) 视图
            if views:
                handle.write("\n/* ============ 3. 视图 ============ */\n")
                for obj in views:
                    definition = view_defs.get(int(obj["object_id"]), "").strip()
                    if not definition:
                        continue
                    handle.write(f"\n/* {obj['schema_name']}.{obj['object_name']} */\n")
                    handle.write("GO\n" + definition + "\nGO\n")
                log(f"视图定义 {len(views)} 个已生成")

            # 4) 外键（放在数据之后，规避插入顺序）
            if args.foreign_keys:
                handle.write("\n/* ============ 4. 外键 ============ */\n")
                total_fk = 0
                for obj in tables:
                    rows = fks_map.get(int(obj["object_id"]), [])
                    for statement in fk_sql(rows):
                        handle.write(statement)
                        total_fk += 1
                log(f"外键约束 {total_fk} 个已生成")

            handle.write("\nPRINT 'dump 导入完成';\nGO\n")
    finally:
        close_quietly(conn)

    elapsed = time.time() - started
    total_rows = sum(s[2] for s in stats)
    size_mb = out_path.stat().st_size / 1024 / 1024
    log()
    log("=" * 60)
    log(f"dump 完成：{len(tables)} 张表 / {total_rows:,} 行 / {size_mb:.1f} MB / {elapsed:.1f}s")
    if truncated:
        log(f"其中 {len(truncated)} 张表被截断为最新 {latest:,} 行："
            + "、".join(name for name, _ in truncated[:10])
            + ("…" if len(truncated) > 10 else ""))
    log(f"文件：{out_path.resolve()}")
    log("=" * 60)

    if args.report:
        report = out_path.with_suffix(".rows.txt")
        with report.open("w", encoding="utf-8") as handle:
            for schema, name, rows in sorted(stats, key=lambda s: -s[2]):
                handle.write(f"{rows:>10,}  {schema}.{name}\n")
            handle.write(f"{total_rows:>10,}  TOTAL\n")
        log(f"行数报表：{report}")
    return 0


# ─────────────────────────────────────────────────────────────────────────────
# restore 子命令
# ─────────────────────────────────────────────────────────────────────────────
_STATEMENT_END = re.compile(r"^\s*GO\s*(?:--.*)?$", re.IGNORECASE)


def iter_batches(handle) -> Iterator[str]:
    buffer: list[str] = []
    for line in handle:
        if _STATEMENT_END.match(line):
            statement = "".join(buffer).strip()
            if statement:
                yield statement
            buffer.clear()
        else:
            buffer.append(line)
    tail = "".join(buffer).strip()
    if tail:
        yield tail


def ensure_database(cfg: dict[str, Any], target_db: str) -> str:
    """在 master 里建库（不存在才建），返回结果描述。"""
    master = dict(cfg)
    master["database"] = "master"
    conn, driver = connect(master)
    try:
        set_autocommit(conn)
        cursor = conn.cursor()
        cursor.execute("SELECT DB_ID(%s)" if driver.startswith("pymssql") else "SELECT DB_ID(?)",
                       (target_db,))
        exists = cursor.fetchone()[0] is not None
        if exists:
            return f"库 {target_db} 已存在，跳过创建"
        cursor.execute(f"CREATE DATABASE {qi(target_db)}")
        return f"已创建库 {target_db}"
    finally:
        close_quietly(conn)


def cmd_restore(args: argparse.Namespace) -> int:
    src = Path(args.input).expanduser()
    if not src.is_file():
        print(f"[error] 找不到备份文件：{src}", file=sys.stderr)
        return 2

    cfg = dict(SOURCE)
    if args.host:
        cfg["server"] = args.host
    if args.port:
        cfg["port"] = args.port
    if args.user:
        cfg["user"] = args.user
    if args.password:
        cfg["password"] = args.password
    target_db = args.target_db.strip()
    if not target_db:
        print("[error] 必须指定 --target-db（新库名）", file=sys.stderr)
        return 2

    log_path: Path | None = None
    if not args.no_log:
        log_path = Path(args.log).expanduser() if args.log else Path(
            f"backups/logs/restore_{target_db}_{dt.datetime.now():%Y%m%d_%H%M%S}.log"
        )
        open_log(log_path)
    try:
        return _restore_body(args, cfg, src, target_db, log_path)
    finally:
        close_log()


def _restore_body(args, cfg: dict[str, Any], src: Path, target_db: str,
                  log_path: Path | None) -> int:
    gap = max(0.0, float(args.sleep))
    log("=" * 60)
    log(f"restore 开始  备份文件 {src}（{human_bytes(src.stat().st_size)}）")
    log(f"              目标 {cfg['server']}:{cfg['port']} / 新库 {target_db} / {cfg['user']}")
    if log_path:
        log(f"              日志 {log_path}")
    log(f"              批间隔 {gap:.1f}s   dry-run {'是' if args.dry_run else '否'}")
    log("=" * 60)

    if args.create_db:
        try:
            log(" " + ensure_database(cfg, target_db))
        except Exception as exc:
            log(f"[error] 建库失败：{type(exc).__name__}: {exc}")
            log("        建库需要 dbcreator/sysadmin 权限；可手工建好库后去掉 --create-db")
            return 3

    cfg["database"] = target_db
    if args.timeout:
        cfg["timeout"] = args.timeout
    try:
        conn, driver = connect(cfg)
    except Exception as exc:
        log(f"[error] 连接失败：{type(exc).__name__}: {exc}")
        return 2

    log(f"驱动 {driver}")
    executed = 0
    failed: list[tuple[int, str, str]] = []
    started = time.time()
    try:
        cursor = conn.cursor()
        try:
            cursor.timeout = max(cfg["timeout"], 600)  # 大批量 INSERT 要放宽
        except Exception:
            pass

        with src.open("r", encoding="utf-8", newline="") as handle:
            for index, batch in enumerate(iter_batches(handle), 1):
                if args.dry_run:
                    executed += 1
                else:
                    try:
                        cursor.execute(batch)
                        conn.commit()
                        executed += 1
                    except Exception as exc:
                        conn.rollback()
                        message = f"{type(exc).__name__}: {exc}"
                        failed.append((index, batch[:200].replace("\n", " "), message))
                        log(f"[error] 第 {index} 批失败：{message}")
                        log(f"        语句：{batch[:200].replace(chr(10), ' ')}")
                        if not args.continue_on_error:
                            log("        已中止（--continue-on-error 可跳过继续）")
                            return 4
                if gap and not args.dry_run:
                    time.sleep(gap)
                if index % 20 == 0:
                    elapsed = time.time() - started
                    log(f"  已执行 {index} 批（{elapsed:.1f}s，"
                        f"{index / elapsed if elapsed else 0:.1f} 批/s，失败 {len(failed)}）")
    finally:
        close_quietly(conn)

    elapsed = time.time() - started
    verb = "（dry-run，未真正执行）" if args.dry_run else ""
    log()
    log("=" * 60)
    log(f"restore 完成{verb}：{executed} 批成功 / {len(failed)} 批失败 / "
        f"{elapsed:.1f}s / 驱动 {driver}")
    if failed:
        log("失败明细：")
        for index, snippet, message in failed[:20]:
            log(f"  #{index}: {message}")
            log(f"     {snippet}")
        log("=" * 60)
        return 5
    log(f"新库 {target_db} 已就绪")
    log("=" * 60)
    return 0


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="SQL Server 数据库备份 / 还原（结构与数据 dump，可导入新库名）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    dump_p = sub.add_parser("dump", help="导出所有表结构与数据")
    dump_p.add_argument("-o", "--out", default="", help="输出 .sql 文件（默认 backups/dump_<db>_<时间>.sql）")
    dump_p.add_argument("--tables", default="", help="只导出这些表，逗号分隔，可写 schema.table")
    dump_p.add_argument("--like", default="", help="表名 LIKE 过滤，例如 '%%MES%%'")
    dump_p.add_argument("--no-data", action="store_true", help="只导结构不导数据")
    dump_p.add_argument("--include-views", action="store_true", help="附带导出视图定义")
    dump_p.add_argument("--foreign-keys", action="store_true",
                        help="附带导出外键（放在所有数据之后，规避插入顺序）")
    dump_p.add_argument("--no-dirty-read", action="store_true",
                        help="不用 READ UNCOMMITTED（默认脏读，避免锁生产表）")
    dump_p.add_argument("--report", action="store_true", help="额外生成 <文件>.rows.txt 行数报表")
    dump_p.add_argument("--latest", type=int, default=0, metavar="行数",
                        help="每张表只导最新的 N 行（按时间列倒序，无时间列退回主键；默认 0=全导）")
    dump_p.add_argument("--sleep", type=float, default=2.0, metavar="秒",
                        help="每张表导完后的间隔秒数，避免压垮生产库（默认 2，0=不间隔）")
    dump_p.add_argument("--log", default="", help="日志文件（默认 backups/logs/dump_<db>_<时间>.log）")
    dump_p.add_argument("--no-log", action="store_true", help="不写日志文件，只打控制台")
    dump_p.add_argument("--database", default="", help="覆盖源库名")
    dump_p.add_argument("--host", default="", help="覆盖源实例地址")
    dump_p.add_argument("--port", type=int, default=0, help="覆盖源实例端口")
    dump_p.add_argument("--user", default="", help="覆盖源账号")
    dump_p.add_argument("--password", default="", help="覆盖源口令")
    dump_p.set_defaults(func=cmd_dump)

    restore_p = sub.add_parser("restore", help="把 .sql 导入新库")
    restore_p.add_argument("-i", "--input", required=True, help="dump 生成的 .sql 文件")
    restore_p.add_argument("--target-db", required=True, help="导入到哪个新库名")
    restore_p.add_argument("--create-db", action="store_true",
                           help="目标库不存在时先 CREATE DATABASE（需要 dbcreator 权限）")
    restore_p.add_argument("--continue-on-error", action="store_true",
                           help="某批失败后继续执行（默认立即中止）")
    restore_p.add_argument("--dry-run", action="store_true", help="只解析不执行，检查文件是否可读")
    restore_p.add_argument("--timeout", type=int, default=0, help="查询超时秒数（默认至少 600）")
    restore_p.add_argument("--sleep", type=float, default=0.0, metavar="秒",
                           help="每批执行后的间隔秒数（默认 0，不间隔）")
    restore_p.add_argument("--log", default="",
                           help="日志文件（默认 backups/logs/restore_<目标库>_<时间>.log）")
    restore_p.add_argument("--no-log", action="store_true", help="不写日志文件，只打控制台")
    restore_p.add_argument("--host", default="", help="覆盖目标实例地址")
    restore_p.add_argument("--port", type=int, default=0, help="覆盖目标实例端口")
    restore_p.add_argument("--user", default="", help="覆盖目标账号（需要写权限）")
    restore_p.add_argument("--password", default="", help="覆盖目标口令")
    restore_p.set_defaults(func=cmd_restore)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
