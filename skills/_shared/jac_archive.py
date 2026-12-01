# -*- coding: utf-8 -*-
"""jac_archive —— 归档库（``jac_agent``）读写访问层（技能脚本与 Web 层共用）。

## 为什么需要第二个连接模块

``jac_db.py`` 连的是 **MES 业务库 ``jac_poc_mes``**，且 ``_assert_readonly()``
会硬拦一切写语句 —— 这是刻意的（演示数据带 ``DROP TABLE`` 重灌流程）。
归档库需要写（会话/用量/工单/知识库），所以单列一个模块，并配一套
**白名单写守卫**：只允许写 ``ALLOWED_TABLES`` 里的表。

    库             模块            权限
    jac_poc_mes    jac_db          只读（硬拦）
    jac_agent      jac_archive     读写（表白名单）

## 配置来源

优先读 ``.env`` 里的归档库专用变量，缺省回落到主库变量：

    JAC_ARCHIVE_DB_HOST / JAC_ARCHIVE_DB_PORT / JAC_ARCHIVE_DB_USER
    JAC_ARCHIVE_DB_PASSWORD / JAC_ARCHIVE_DB_NAME（默认 jac_agent）
    ↓ 回落
    JAC_DB_HOST / JAC_DB_PORT / JAC_DB_USER / JAC_DB_PASSWORD

## 与 ``dao/base.py`` 的关系

两者规则一致（同一份白名单），但用途不同：``dao/base.py`` 是 Web 层（走
``core.config_manager`` 的 ``archive_mysql`` 配置段）；本模块是技能脚本用的
**零依赖版本**（只依赖 ``jac_env`` + ``pymysql``），避免脚本子进程导入
整个 Web 配置栈。表清单变更时**两边都要改**（``skills/_shared/selftest.py``
会断言两份清单一致）。
"""
from __future__ import annotations

import contextlib
import re
from typing import Any, Iterable, Iterator, Sequence

try:
    from . import jac_env
except ImportError:  # 技能脚本平铺导入
    import jac_env  # type: ignore[no-redef]

__all__ = [
    "ARCHIVE_DB",
    "ALLOWED_TABLES",
    "available",
    "connect",
    "archive",
    "transaction",
    "query",
    "query_one",
    "scalar",
    "execute",
    "executemany",
    "insert",
    "upsert",
    "count",
    "table_counts",
]

#: 默认归档库名
ARCHIVE_DB = "jac_agent"

#: 允许写入的表（必须与 ``dao/base.ALLOWED_TABLES`` 完全一致）
ALLOWED_TABLES: frozenset[str] = frozenset(
    {
        "jac_conversation",
        "jac_message",
        "jac_report",
        "jac_llm_usage",
        "jac_request_log",
        "jac_capability_index",
        "jac_spc_limits",
        "jac_spc_violation",
        "jac_rectify_ticket",
        "jac_rectify_event",
        "jac_alarm_ack",
        "jac_supplier_alert",
        "jac_evidence",
        "jac_kb_document",
        "jac_kb_chunk",
    }
)

_WRITE_TARGET = re.compile(
    r"^\s*(?:insert\s+(?:ignore\s+)?into|replace\s+into|update|delete\s+from)\s+`?([A-Za-z0-9_]+)`?",
    re.IGNORECASE,
)
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ArchiveWriteDenied(PermissionError):
    """写操作被白名单拒绝。"""


def _env(key: str, fallback: str, default: str = "") -> str:
    return jac_env.get(key, "") or jac_env.get(fallback, default)


def _env_int(key: str, fallback: str, default: int) -> int:
    raw = _env(key, fallback, "")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def assert_table(table: str) -> str:
    """校验表名合法且在白名单内。"""
    name = str(table or "").strip().strip("`")
    if not _IDENT.match(name):
        raise ValueError(f"非法表名: {table!r}")
    if name not in ALLOWED_TABLES:
        raise ArchiveWriteDenied(
            f"表 {name!r} 不在 jac_agent 写入白名单内（MES 业务表只读）。"
        )
    return name


def _guard_write(sql: str) -> None:
    m = _WRITE_TARGET.match(sql or "")
    if m:
        assert_table(m.group(1))


# ============================================================
# 连接
# ============================================================
def connect(*, autocommit: bool = False):
    """建立归档库连接（``DictCursor``）。"""
    import pymysql

    return pymysql.connect(
        host=_env("JAC_ARCHIVE_DB_HOST", "JAC_DB_HOST", "127.0.0.1"),
        port=_env_int("JAC_ARCHIVE_DB_PORT", "JAC_DB_PORT", 3306),
        user=_env("JAC_ARCHIVE_DB_USER", "JAC_DB_USER", "root"),
        password=_env("JAC_ARCHIVE_DB_PASSWORD", "JAC_DB_PASSWORD", ""),
        database=jac_env.get("JAC_ARCHIVE_DB_NAME", ARCHIVE_DB),
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=10,
        read_timeout=60,
        autocommit=bool(autocommit),
    )


def available() -> bool:
    """归档库是否可用（``SELECT 1`` 探活，永不抛异常）。"""
    try:
        with archive() as cur:
            cur.execute("SELECT 1 AS ok")
            cur.fetchone()
        return True
    except Exception:  # noqa: BLE001
        return False


@contextlib.contextmanager
def archive() -> Iterator[Any]:
    """只读游标上下文（``autocommit=True``）。"""
    conn = connect(autocommit=True)
    try:
        with conn.cursor() as cur:
            yield cur
    finally:
        with contextlib.suppress(Exception):
            conn.close()


@contextlib.contextmanager
def transaction() -> Iterator[Any]:
    """写事务上下文：正常提交，异常回滚。"""
    conn = connect(autocommit=False)
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except Exception:
        with contextlib.suppress(Exception):
            conn.rollback()
        raise
    finally:
        with contextlib.suppress(Exception):
            conn.close()


# ============================================================
# 读
# ============================================================
def query(sql: str, params: Sequence[Any] | None = None, *, limit: int | None = None) -> list[dict[str, Any]]:
    if limit and limit > 0 and not re.search(r"\blimit\b", sql, re.IGNORECASE):
        sql = f"{sql.rstrip().rstrip(';')} LIMIT {int(limit)}"
    with archive() as cur:
        cur.execute(sql, params or ())
        return list(cur.fetchall())


def query_one(sql: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
    rows = query(sql, params, limit=1)
    return rows[0] if rows else None


def scalar(sql: str, params: Sequence[Any] | None = None, default: Any = None) -> Any:
    row = query_one(sql, params)
    if not row:
        return default
    return next(iter(row.values()), default)


def count(table: str, where: str = "", params: Sequence[Any] | None = None) -> int:
    name = assert_table(table)
    clause = f" WHERE {where}" if where else ""
    return int(scalar(f"SELECT COUNT(*) AS n FROM `{name}`{clause}", params, 0) or 0)


# ============================================================
# 写
# ============================================================
def execute(sql: str, params: Sequence[Any] | None = None) -> int:
    """执行单条写语句并提交，返回受影响行数。"""
    _guard_write(sql)
    conn = connect(autocommit=False)
    try:
        with conn.cursor() as cur:
            affected = cur.execute(sql, params or ())
        conn.commit()
        return int(affected or 0)
    except Exception:
        with contextlib.suppress(Exception):
            conn.rollback()
        raise
    finally:
        with contextlib.suppress(Exception):
            conn.close()


def executemany(sql: str, seq_params: Iterable[Sequence[Any]]) -> int:
    _guard_write(sql)
    rows = list(seq_params or [])
    if not rows:
        return 0
    conn = connect(autocommit=False)
    try:
        with conn.cursor() as cur:
            affected = cur.executemany(sql, rows)
        conn.commit()
        return int(affected or 0)
    except Exception:
        with contextlib.suppress(Exception):
            conn.rollback()
        raise
    finally:
        with contextlib.suppress(Exception):
            conn.close()


def insert(sql: str, params: Sequence[Any] | None = None) -> int:
    """执行 INSERT 并返回自增主键。"""
    _guard_write(sql)
    conn = connect(autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            new_id = int(cur.lastrowid or 0)
        conn.commit()
        return new_id
    except Exception:
        with contextlib.suppress(Exception):
            conn.rollback()
        raise
    finally:
        with contextlib.suppress(Exception):
            conn.close()


def upsert(table: str, data: dict[str, Any], *, update_columns: Sequence[str] | None = None) -> int:
    """幂等 upsert（依赖目标表唯一键）。"""
    name = assert_table(table)
    cols = list(data)
    if not cols:
        raise ValueError("upsert 需要至少一列")
    col_sql = ", ".join(f"`{c}`" for c in cols)
    placeholders = ", ".join(["%s"] * len(cols))
    upd = list(update_columns or [c for c in cols if c != "id"])
    tail = f" ON DUPLICATE KEY UPDATE " + ", ".join(f"`{c}`=VALUES(`{c}`)" for c in upd) if upd else ""
    return execute(
        f"INSERT INTO `{name}` ({col_sql}) VALUES ({placeholders}){tail}",
        [data[c] for c in cols],
    )


# ============================================================
# 概览
# ============================================================
def table_counts() -> dict[str, Any]:
    """各归档表的行数（表不存在记 ``-1``），供 ``/health`` 与自检用。"""
    out: dict[str, Any] = {}
    for name in sorted(ALLOWED_TABLES):
        try:
            out[name] = count(name)
        except Exception as exc:  # noqa: BLE001
            out[name] = {"error": f"{type(exc).__name__}: {exc}"}
    return out
