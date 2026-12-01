# -*- coding: utf-8 -*-
"""jac_db —— MySQL（jac_poc_mes）只读访问层。

**本模块永不写库。** ``_assert_readonly()`` 会把任何 INSERT/UPDATE/DELETE/
DDL 拦下来 —— 这不是防御性冗余：``poc_demo_data`` 的重灌流程会 DROP 全部表，
agent 一句 "帮我修一下这条数据" 就可能把 23 万行拧紧记录写脏。

连接每次调用新建、用完即关（AI 分析场景 QPS 极低，
连接池带来的复杂度大于收益；长连接还会被 MySQL ``wait_timeout`` 掐断）。
"""
from __future__ import annotations

import re
from typing import Any, Sequence

try:
    from . import jac_env
except ImportError:  # 技能脚本平铺导入
    import jac_env  # type: ignore[no-redef]

__all__ = [
    "connect", "query", "query_one", "scalar", "columns_of", "table_exists",
    "READONLY_KEYWORDS", "DEFAULT_LIMIT",
]

DEFAULT_LIMIT = 500

# 只允许这些语句起始关键字
READONLY_KEYWORDS = ("select", "with", "show", "describe", "desc", "explain")

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|replace|drop|alter|create|truncate|rename|"
    r"grant|revoke|load\s+data|into\s+outfile|into\s+dumpfile)\b",
    re.IGNORECASE,
)


def _assert_readonly(sql: str) -> None:
    """校验 SQL 是只读语句。

    Raises:
        PermissionError: 出现写操作关键字或不是 SELECT/WITH 开头。
    """
    stripped = sql.strip().lstrip("(").strip()
    head = stripped.split(None, 1)[0].lower() if stripped else ""
    if head not in READONLY_KEYWORDS:
        raise PermissionError(
            f"jac_db 只允许只读查询，拒绝执行以 {head!r} 开头的语句。"
            f"允许: {', '.join(READONLY_KEYWORDS)}"
        )
    # 去掉字符串字面量后再查关键字，避免 'delete_flag' 这种列名误判
    scrubbed = re.sub(r"'[^']*'|\"[^\"]*\"|`[^`]*`", "''", stripped)
    hit = _FORBIDDEN.search(scrubbed)
    if hit:
        raise PermissionError(
            f"jac_db 检测到写操作关键字 {hit.group(0)!r}，拒绝执行。"
            "如需改数据请走独立的运维流程，不要通过分析技能修改生产库。"
        )


def connect(*, autocommit: bool = True):
    """建立 MES 库连接（DictCursor，便于直接转 JSON）。"""
    import pymysql

    return pymysql.connect(
        host=jac_env.get("JAC_DB_HOST", "127.0.0.1"),
        port=jac_env.get_int("JAC_DB_PORT", 3306),
        user=jac_env.require("JAC_DB_USER", hint="MySQL 用户名"),
        password=jac_env.get("JAC_DB_PASSWORD", ""),
        database=jac_env.get("JAC_DB_NAME", "jac_poc_mes"),
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=10,
        read_timeout=120,
        autocommit=autocommit,
    )


def query(sql: str, params: Sequence[Any] | None = None, *,
          limit: int | None = None) -> list[dict[str, Any]]:
    """执行只读查询并返回行列表。

    Args:
        sql: 必须是一条 SELECT/WITH/SHOW。
        params: ``%s`` 占位符参数（**永远用参数化，别拼字符串**）。
        limit: 若给出且 SQL 里没有 ``LIMIT``，自动追加 ``LIMIT n``。
    """
    _assert_readonly(sql)
    if limit and limit > 0 and not re.search(r"\blimit\b", sql, re.IGNORECASE):
        sql = f"{sql.rstrip().rstrip(';')} LIMIT {int(limit)}"
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            return list(cur.fetchall())
    finally:
        conn.close()


def query_one(sql: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
    """返回第一行，无结果返回 None。"""
    rows = query(sql, params, limit=1)
    return rows[0] if rows else None


def scalar(sql: str, params: Sequence[Any] | None = None, default: Any = None) -> Any:
    """返回第一行第一列的值。"""
    row = query_one(sql, params)
    if not row:
        return default
    return next(iter(row.values()), default)


def columns_of(table: str) -> list[dict[str, Any]]:
    """取表结构（列名/类型/是否可空/注释），用于自检与给模型解释字段。"""
    if not re.fullmatch(r"[A-Za-z0-9_]+", table):
        raise ValueError(f"非法表名: {table!r}")
    return query(
        "SELECT COLUMN_NAME AS name, COLUMN_TYPE AS type, IS_NULLABLE AS nullable, "
        "COLUMN_COMMENT AS comment FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s ORDER BY ORDINAL_POSITION",
        (table,),
    )


def table_exists(table: str) -> bool:
    """判断当前库是否有该表。"""
    if not re.fullmatch(r"[A-Za-z0-9_]+", table):
        return False
    return bool(scalar(
        "SELECT COUNT(*) FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s", (table,), 0))
