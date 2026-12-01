"""只读数据库助手：用于断言接口之外的"库内事实"（守恒、审计、余额）。

只允许 SELECT；任何写操作请走 API，保证测试验证的是真实业务入口。
"""

from __future__ import annotations

import sqlite3
from typing import Any

_DB_PATH: str | None = None


def bind(db_path: str) -> None:
    """由 conftest 在会话初始化后绑定测试库路径。"""
    global _DB_PATH
    _DB_PATH = db_path


def _path() -> str:
    if _DB_PATH is None:  # pragma: no cover - 说明 conftest 未生效
        raise RuntimeError("测试库未绑定，请确认 conftest 的 seeded fixture 已执行")
    return _DB_PATH


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def fetch_all(sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        assert sql.lstrip().lower().startswith("select"), "只允许 SELECT"
        rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def fetch_one(sql: str, params: tuple | dict = ()) -> dict[str, Any] | None:
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


def scalar(sql: str, params: tuple | dict = (), default: Any = None) -> Any:
    row = fetch_one(sql, params)
    if row is None:
        return default
    value = next(iter(row.values()))
    return default if value is None else value


def table_columns(table: str) -> set[str]:
    conn = _connect()
    try:
        return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    finally:
        conn.close()


def count(table: str, where: str = "", params: tuple = ()) -> int:
    clause = f" WHERE {where}" if where else ""
    return int(scalar(f"SELECT COUNT(*) FROM {table}{clause}", params, 0))


def first_id(table: str, where: str = "", params: tuple = ()) -> int | None:
    clause = f" WHERE {where}" if where else ""
    value = scalar(f"SELECT id FROM {table}{clause} ORDER BY id LIMIT 1", params)
    return int(value) if value is not None else None


def fixture_write(sql: str, params: tuple | dict = ()) -> int:
    """**仅供测试夹具**摆弄外部状态的直接写库（例如重置大模型配置）。

    业务事实的断言一律走接口，不要用这个函数绕过校验逻辑；
    它存在的理由是「让某个用例从确定的前置状态出发」，不是「省事地改数据」。
    """
    conn = _connect()
    try:
        cursor = conn.execute(sql, params)
        conn.commit()
        return int(cursor.rowcount or 0)
    finally:
        conn.close()


__all__ = [
    "bind",
    "count",
    "fetch_all",
    "fetch_one",
    "fixture_write",
    "first_id",
    "scalar",
    "table_columns",
]
