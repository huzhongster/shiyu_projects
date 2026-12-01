# -*- coding: utf-8 -*-
"""dao.base —— 归档库（``jac_agent``）连接与 CRUD 基座。

## 两条连接、两种权限，绝不混用

| 库 | 通道 | 权限 | 用途 |
|---|---|---|---|
| ``jac_poc_mes`` | ``skills/_shared/jac_db.py`` | **只读**（``_assert_readonly`` 硬拦） | 19 张 MES 业务表 |
| ``jac_agent`` | **本模块** | 读写 | 会话 / 用量 / 指标 / 工单 / 知识库 |

MES 库是演示数据的地盘，``poc_demo_data/sql/01_mysql_ddl.sql`` 里带
``DROP TABLE``；任何写操作都必须落到 ``jac_agent``。本模块用
``_WRITE_GUARD`` 在**语句级**再拦一道：只允许写 ``jac_*`` 前缀且在
``ALLOWED_TABLES`` 白名单内的表。

## 为什么不用连接池

分析型服务的 QPS 是个位数，每次调用新建连接 ≈ 2ms（本机 Unix socket 级延迟），
而连接池会引入 ``wait_timeout`` 掐断、事务残留、需要额外回收线程三个问题。
DAO 每个方法自己 ``with archive() as cur``，用完即关。

## 事务粒度

* ``archive()`` —— **只读**（``autocommit=True``，不 commit）。
* ``transaction()`` —— 显式写事务：异常回滚，正常提交，退出即关连接。
* ``execute()`` / ``insert()`` 等单条写操作各自开一个隐式事务并提交。

多步写必须用 ``transaction()`` 包住（例如「建工单 + 写时间线」）。
"""
from __future__ import annotations

import contextlib
import logging
import re
from typing import Any, Iterable, Iterator, Sequence

logger = logging.getLogger("jac_s800.dao")

__all__ = [
    "ARCHIVE_DB",
    "ALLOWED_TABLES",
    "assert_table",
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
    "exists",
    "paginate",
    "table_columns",
]

#: 归档库名（必须与 config/db_config.json 的 archive_mysql.database 一致）
ARCHIVE_DB = "jac_agent"

#: 允许写入的表（白名单）。新增表时**必须**同步这里，否则写入被拒。
ALLOWED_TABLES: frozenset[str] = frozenset(
    {
        # archive.sql
        "jac_conversation",
        "jac_message",
        "jac_report",
        # usage.sql
        "jac_llm_usage",
        "jac_request_log",
        # quality.sql
        "jac_capability_index",
        "jac_spc_limits",
        "jac_spc_violation",
        # ticket.sql
        "jac_rectify_ticket",
        "jac_rectify_event",
        # ops.sql
        "jac_alarm_ack",
        "jac_supplier_alert",
        "jac_evidence",
        # inspect.sql（例行化巡检：计划 / 批次 / 告警实例）
        "jac_inspect_task",
        "jac_inspect_run",
        "jac_alarm_event",
        # kb.sql
        "jac_kb_document",
        "jac_kb_chunk",
        # attachment.sql（问答附件：上传解析结果的元信息与摘要）
        "jac_attachment",
        # supplier.sql（供应商质量画像 2.0：算分 / 六维 / 控制限 / 判异）
        "jac_supplier_scorecard",
        "jac_supplier_dim_score",
        "jac_supplier_spc_limit",
        "jac_supplier_spc_violation",
        # supplier_t1.sql（T1 供应商质量画像：画像快照 / 变更事件 / 索赔事件）
        "jac_supplier_t1_profile",
        "jac_supplier_t1_change_event",
        "jac_supplier_t1_claim_event",
    }
)

#: 写语句 → 目标表名（``INSERT INTO x`` / ``UPDATE x`` / ``DELETE FROM x`` / ``REPLACE INTO x``）
_WRITE_TARGET = re.compile(
    r"^\s*(?:insert\s+(?:ignore\s+)?into|replace\s+into|update|delete\s+from)\s+`?([A-Za-z0-9_]+)`?",
    re.IGNORECASE,
)

#: 同上，但**不锚定开头** —— 用于 ``WITH … DELETE FROM t`` 这类 CTE 写法：
#: 语句主体藏在一堆子查询后面，开头永远是 ``WITH``。
_WRITE_ANYWHERE = re.compile(
    r"(?:insert\s+(?:ignore\s+)?into|replace\s+into|delete\s+from)\s+`?([A-Za-z0-9_]+)`?",
    re.IGNORECASE,
)

#: 一律拒绝的动词。它们要么没有"目标表"可查（``CALL``），
#: 要么根本不是归档库该干的活（DDL / 权限 / 导文件）。
#:
#: 旧实现只靠 ``_WRITE_TARGET``：正则不匹配就 ``return``，于是
#: ``DROP TABLE mes_tightening_result`` / ``TRUNCATE mes_vehicle`` /
#: ``WITH t AS (SELECT 1) DELETE FROM mes_vehicle`` / ``CALL sp_anything()``
#: 全部直接放行 —— 白名单形同虚设，写错一句 SQL MES 历史就没了。
_DENIED_VERB = re.compile(
    r"^\s*(?:drop|truncate|alter|create|rename|grant|revoke|call|do|lock|unlock)\b"
    r"|\bload\s+data\b"
    r"|\binto\s+(?:outfile|dumpfile)\b",
    re.IGNORECASE,
)

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ArchiveWriteDenied(PermissionError):
    """写操作被白名单拒绝（说明代码 bug 或试图写 MES 表）。"""


def assert_table(table: str) -> str:
    """校验表名合法且在白名单内，返回原文（供 f-string 拼表名）。"""
    name = str(table or "").strip().strip("`")
    if not _IDENT.match(name):
        raise ValueError(f"非法表名: {table!r}")
    if name not in ALLOWED_TABLES:
        raise ArchiveWriteDenied(
            f"表 {name!r} 不在 jac_agent 写入白名单内。"
            "MES 业务表（jac_poc_mes）本服务只读；新增归档表请同时登记 "
            "db_schema/sql/*.sql 与 dao/base.ALLOWED_TABLES。"
        )
    return name


def _guard_write(sql: str) -> None:
    """语句级写守卫：解析目标表并校验白名单。

    三层判定（任何一层命中就拦截）：

    1. **宾语动词一律拒**：``DROP/TRUNCATE/ALTER/CREATE/GRANT/CALL/LOAD DATA``
       —— 归档库不需要这些，且它们没有可查的"目标表"。
    2. **开头就是写语句**：解析目标表并校验白名单（快路径）。
    3. **CTE 写法**：``WITH … DELETE FROM t`` 开头是 ``WITH``，所以把语句里
       出面的所有写目标都扫出来校验；扫不到目标但有写意图，直接拒。
    """
    text = (sql or "").strip()
    if not text:
        return
    if _DENIED_VERB.search(text):
        raise ArchiveWriteDenied(
            "归档库拒绝执行 DDL / 权限 / 过程调用类语句："
            f"{text[:80]!r}。写入只能走 ALLOWED_TABLES 白名单内的 DML。"
        )
    m = _WRITE_TARGET.match(text)
    if m:
        assert_table(m.group(1))
        return
    targets = _WRITE_ANYWHERE.findall(text)
    if targets:
        for name in targets:
            assert_table(name)
        return
    if re.search(r"\b(?:insert|update|delete|replace)\b", text, re.IGNORECASE):
        raise ArchiveWriteDenied(
            f"无法解析出写入目标表，已拒绝：{text[:80]!r}。"
            "请改写成 INSERT INTO / UPDATE / DELETE FROM <表> 的标准形式。"
        )
    return  # 纯读语句


# ============================================================
# 连接
# ============================================================
def connect(*, autocommit: bool = False, database: str | None = None):
    """建立归档库连接（``DictCursor``，便于直接转 JSON）。"""
    import pymysql

    from core.config_manager import get_db_config

    cfg = get_db_config("archive_mysql")
    return pymysql.connect(
        host=cfg.host,
        port=cfg.port,
        user=cfg.user,
        password=cfg.password,
        database=database or cfg.database or ARCHIVE_DB,
        charset=cfg.charset or "utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=cfg.connect_timeout or 10,
        read_timeout=cfg.read_timeout or 60,
        autocommit=bool(autocommit),
    )


@contextlib.contextmanager
def archive() -> Iterator[Any]:
    """只读游标上下文（``autocommit=True``，异常只记日志不抛给调用方的场景请自行 try）。"""
    conn = connect(autocommit=True)
    try:
        with conn.cursor() as cur:
            yield cur
    finally:
        with contextlib.suppress(Exception):
            conn.close()


@contextlib.contextmanager
def transaction() -> Iterator[Any]:
    """写事务上下文：正常提交，异常回滚，退出即关连接。"""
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
    """执行只读查询并返回行列表。"""
    if limit and limit > 0 and not re.search(r"\blimit\b", sql, re.IGNORECASE):
        sql = f"{sql.rstrip().rstrip(';')} LIMIT {int(limit)}"
    with archive() as cur:
        cur.execute(sql, params or ())
        return list(cur.fetchall())


def query_one(sql: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
    """返回第一行，无结果返回 ``None``。"""
    rows = query(sql, params, limit=1)
    return rows[0] if rows else None


def scalar(sql: str, params: Sequence[Any] | None = None, default: Any = None) -> Any:
    """返回第一行第一列的值。"""
    row = query_one(sql, params)
    if not row:
        return default
    return next(iter(row.values()), default)


def count(table: str, where: str = "", params: Sequence[Any] | None = None) -> int:
    """``SELECT COUNT(*)``（表名经白名单校验）。"""
    name = assert_table(table)
    clause = f" WHERE {where}" if where else ""
    return int(scalar(f"SELECT COUNT(*) AS n FROM `{name}`{clause}", params, 0) or 0)


def exists(table: str, where: str, params: Sequence[Any] | None = None) -> bool:
    """是否存在满足条件的行。"""
    return count(table, where, params) > 0


def payload_of(value: Any, default: Any = None) -> Any:
    """把 MySQL JSON 列（pymysql 返回 str）解回对象；已是对象则原样返回。"""
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        import json

        return json.loads(value)
    except (TypeError, ValueError):
        return default


def paginate(
    sql: str,
    params: Sequence[Any] | None = None,
    *,
    page: int = 1,
    page_size: int = 50,
    count_sql: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """分页查询。

    Args:
        sql: **不带** ``LIMIT`` 的查询语句。
        count_sql: 统计总数语句；缺省时用 ``SELECT COUNT(*) FROM (<sql>) t`` 包裹
            （对含 ``GROUP BY`` 的语句也成立，代价是子查询）。
    """
    page = max(1, int(page or 1))
    page_size = max(1, min(500, int(page_size or 50)))
    offset = (page - 1) * page_size
    body = sql.rstrip().rstrip(";")
    total = int(scalar(count_sql or f"SELECT COUNT(*) AS n FROM ({body}) t", params, 0) or 0)
    rows = query(f"{body} LIMIT {page_size} OFFSET {offset}", params)
    return rows, total


# ============================================================
# 写
# ============================================================
def execute(sql: str, params: Sequence[Any] | None = None, *, commit: bool = True) -> int:
    """执行单条写语句，返回受影响行数。"""
    _guard_write(sql)
    conn = connect(autocommit=False)
    try:
        with conn.cursor() as cur:
            affected = cur.execute(sql, params or ())
        if commit:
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
    """批量写，返回受影响行数。"""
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
    """执行 INSERT 并返回自增主键（无自增时返回受影响行数）。"""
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
    """幂等 upsert（``INSERT ... ON DUPLICATE KEY UPDATE``）。

    依赖目标表上的唯一键；冲突时只更新 ``update_columns``（缺省为除主键与
    幂等键外的全部列）。返回值是 ``affected`` 行数（MySQL 语义：插入=1，更新=2）。
    """
    name = assert_table(table)
    cols = [c for c in data if data[c] is not None or True]
    if not cols:
        raise ValueError("upsert 需要至少一列")
    placeholders = ", ".join(["%s"] * len(cols))
    col_sql = ", ".join(f"`{c}`" for c in cols)
    upd = list(update_columns or [c for c in cols if c not in ("id",)])
    if upd:
        upd_sql = ", ".join(f"`{c}`=VALUES(`{c}`)" for c in upd)
        tail = f" ON DUPLICATE KEY UPDATE {upd_sql}"
    else:  # pragma: no cover - 单列幂等表的退化分支
        tail = ""
    sql = f"INSERT INTO `{name}` ({col_sql}) VALUES ({placeholders}){tail}"
    return execute(sql, [data[c] for c in cols])


# ============================================================
# 元信息
# ============================================================
def table_columns(table: str) -> list[dict[str, Any]]:
    """取列结构（列名 / 类型 / 可空 / 注释 / 是否主键）。"""
    name = assert_table(table)
    return query(
        "SELECT COLUMN_NAME AS name, COLUMN_TYPE AS type, IS_NULLABLE AS nullable, "
        "COLUMN_KEY AS col_key, COLUMN_DEFAULT AS default_value, COLUMN_COMMENT AS comment "
        "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s "
        "ORDER BY ORDINAL_POSITION",
        (ARCHIVE_DB, name),
    )
