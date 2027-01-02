"""GaussDB（M 兼容）连接与基础读写工具。

仅使用 psycopg2 + %s 占位符；UPDATE/INSERT 不使用 RETURNING（生产 GaussDB M 兼容不支持）。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Iterable

logger = logging.getLogger("upstream_etl.db")

SCHEMA_SQL = None
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _ident(name: str) -> str:
    if not name or not _IDENT_RE.match(name):
        raise ValueError(f"非法标识符：{name!r}")
    return name


def connect(params: dict[str, Any]):
    """建立 psycopg2 连接并把 search_path 指向目标 schema。"""
    import psycopg2

    kwargs: dict[str, Any] = {
        "host": params["host"],
        "port": params.get("port", 8000),
        "user": params["user"],
        "password": params.get("password", ""),
        "dbname": params["dbname"],
    }
    if params.get("sslmode"):
        kwargs["sslmode"] = params["sslmode"]
    logger.info(
        "[DB连接] host=%s port=%s user=%s dbname=%s sslmode=%s password设置=%s",
        kwargs["host"], kwargs["port"], kwargs["user"], kwargs["dbname"],
        kwargs.get("sslmode") or "(未指定)", "是" if kwargs.get("password") else "否",
    )
    conn = psycopg2.connect(**kwargs)
    schema = _ident(params.get("schema") or "jac_paint_agent")
    cur = conn.cursor()
    try:
        cur.execute(f"SET search_path TO {schema}")
        conn.commit()
    finally:
        cur.close()
    logger.info("[DB连接] 成功 search_path=%s", schema)
    return conn


def table_column_meta(cur, schema: str, table: str) -> list[tuple[str, str]]:
    """按定义顺序返回 (字段名, 数据类型)；表不存在时返回空列表。"""
    _ident(schema)
    _ident(table)
    cur.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
        (schema, table),
    )
    meta = [(row[0], row[1] or "") for row in cur.fetchall()]
    if not meta:
        logger.warning("[DB表结构] 未找到表或表无字段：%s.%s", schema, table)
    else:
        logger.info(
            "[DB表结构] %s.%s 字段数=%d 字段与类型=%s",
            schema, table, len(meta), {name: dtype for name, dtype in meta},
        )
    return meta


def table_columns(cur, schema: str, table: str) -> list[str]:
    """按定义顺序返回表字段名；表不存在时返回空列表。"""
    return [name for name, _ in table_column_meta(cur, schema, table)]


def existing_ids(cur, table: str, ids: Iterable[Any]) -> set[int]:
    """查询表中已存在的 id 集合。"""
    id_list = [int(i) for i in ids if i is not None]
    if not id_list:
        return set()
    placeholders = ", ".join(["%s"] * len(id_list))
    cur.execute(f"SELECT id FROM {_ident(table)} WHERE id IN ({placeholders})", tuple(id_list))
    out: set[int] = set()
    for row in cur.fetchall():
        try:
            out.add(int(row[0]))
        except (TypeError, ValueError):
            continue
    logger.debug("[DB去重] table=%s 查询id数=%d 已存在=%d", table, len(id_list), len(out))
    return out


def insert_rows(
    cur,
    table: str,
    columns: list[str],
    rows: list[list[Any]],
    chunk_size: int = 200,
    *,
    api_key: str = "",
) -> int:
    """批量插入；INSERT IGNORE 兜底丢弃并发/重复主键。返回实际提交的语句覆盖行数（仅统计写入尝试数）。"""
    if not rows:
        logger.info("[DB入库] api=%s table=%s 无待插入行", api_key, table)
        return 0
    cols_sql = ", ".join(_ident(c) for c in columns)
    row_ph = "(" + ", ".join(["%s"] * len(columns)) + ")"
    written = 0
    chunks = 0
    for start in range(0, len(rows), max(1, chunk_size)):
        chunk = rows[start:start + chunk_size]
        values_sql = ", ".join([row_ph] * len(chunk))
        params: list[Any] = []
        for row in chunk:
            params.extend(row)
        sql = f"INSERT IGNORE INTO {_ident(table)} ({cols_sql}) VALUES {values_sql}"
        cur.execute(sql, tuple(params))
        written += len(chunk)
        chunks += 1
        logger.info(
            "[DB入库] api=%s table=%s 批次=%d 本批行数=%d 累计=%d 列=%s",
            api_key, table, chunks, len(chunk), written, columns,
        )
    return written
