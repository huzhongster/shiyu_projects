# -*- coding: utf-8 -*-
"""dao.base —— 归档库（``jac_paint_agent``）连接与 CRUD 基座。

## 两条连接、两种权限，绝不混用

| 库 | 通道 | 权限 | 用途 |
|---|---|---|---|
| ``jac_poc_mes`` | ``skills/_shared/jac_db.py`` | **只读**（``_assert_readonly`` 硬拦） | 19 张 MES 业务表 |
| ``jac_paint_agent`` | **本模块** | 读写 | 会话 / 用量 / 指标 / 工单 / 知识库 |

MES 库是演示数据的地盘，``poc_demo_data/sql/01_mysql_ddl.sql`` 里带
``DROP TABLE``；任何写操作都必须落到 ``jac_paint_agent``。本模块用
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
import os
import re
import time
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
    "insert_returning",
    "upsert",
    "count",
    "exists",
    "paginate",
    "table_columns",
]

#: 归档库名（必须与 config/db_config.json 的 archive_mysql.database 一致）
ARCHIVE_DB = "jac_paint_agent"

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
        "jac_equipment_nonprod_window",
        "jac_production_calendar_override",
        # warning.sql（涂装域预警工单：工单 / 流水 / 责任人规则 / 区域静默）
        "jac_warning_ticket",
        "jac_warning_action",
        "jac_warning_owner_rule",
        "jac_area_silence",
        # warning_domains.sql（拧紧 / 供应商 / 整改超期独立预警工单）
        "jac_tightening_warning_ticket",
        "jac_tightening_warning_action",
        "jac_supplier_warning_ticket",
        "jac_supplier_warning_action",
        "jac_rectify_warning_ticket",
        "jac_rectify_warning_action",
        # tightening.sql（ToolsNet 快照 / 审计 / 异常 / 关联 / 通知 outbox）
        "jac_tightening_identity_snapshot",
        "jac_tightening_sync_state",
        "jac_tightening_result_snapshot",
        "jac_tightening_program_limit_snapshot",
        "jac_tightening_query_audit",
        "jac_toolsnet_budget",
        "jac_tightening_anomaly",
        "jac_tightening_correlation",
        "jac_tightening_rootcause_analysis",
        "jac_notify_outbox",
        # kb.sql
        "jac_kb_document",
        "jac_kb_chunk",
        # ts_snapshot.sql
        "jac_ts_anomaly_snapshot",
        "jac_ts_anomaly_segment",
        "jac_ts_summary_snapshot",
        "jac_health_score_snapshot",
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
        # supplier_profile.sql（全量供应商五维画像快照）
        "jac_supplier_profile_snapshot",
        # fmea.sql（PFMEA 本体知识库：事实表 / 抽取任务与候选 / 审计 / 图谱同步）
        "jac_pfmea_record",
        "jac_fmea_extract_job",
        "jac_fmea_extract_candidate",
        "jac_fmea_audit",
        "jac_fmea_graph_sync",
        # vision.sql（视觉检测：批量任务 / 单图结果 / 训练样本）
        "jac_vision_task",
        "jac_vision_image",
        "jac_vision_sample",
        "jac_vision_blob",
        # auth.sql（账号 / 会话 / 图形验证码）
        "jac_user",
        "jac_user_session",
        "jac_captcha",
        # 文件登记与数据库 BLOB
        "jac_file",
        "jac_file_chunk",
        "jac_audit_anchor",
        "jac_auth_config_state",
        # auth v2（Cookie 会话 / 设备签名 / 自动登录 / 防重放）
        "jac_auth_captcha",
        "jac_auth_device",
        "jac_auth_session",
        "jac_auth_global_lock",
        "jac_auth_remember",
        "jac_auth_nonce",
        "jac_auth_throttle",
        "jac_auth_audit",
        "jac_user_password_history",
        "jac_auth_otp",
        "jac_auth_action_token",
        "jac_resource_quota",
        "jac_resource_usage",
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
#: ``DROP TABLE mes_paint_param_result`` / ``TRUNCATE mes_vehicle`` /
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
            f"表 {name!r} 不在 jac_paint_agent 写入白名单内。"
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
def _sql_preview(sql: str) -> str:
    """单行截断的 SQL 预览（DEBUG 用，不记录参数值）。"""
    try:
        limit = int(os.environ.get("JAC_LOG_SQL_MAX_LEN", "500"))
    except (TypeError, ValueError):
        limit = 500
    text = " ".join(str(sql or "").split())
    return text if len(text) <= limit else text[:limit] + f"…(+{len(text) - limit})"


def connect(*, autocommit: bool = False, database: str | None = None):
    """建立归档库连接（行对象为 ``dict``，便于直接转 JSON）。

    方言（MySQL / GaussDB）由 ``core.db_driver`` 根据配置与
    ``JAC_DB_DIALECT`` 自动选择；本函数不出现任何驱动细节。
    """
    from core import db_driver
    from core.config_manager import get_db_config

    cfg = get_db_config("archive_mysql")
    logger.debug(
        "归档库连接 | dsn=%s autocommit=%s database=%s",
        cfg.dsn(), autocommit, database or cfg.database or ARCHIVE_DB,
    )
    return db_driver.connect(
        cfg,
        autocommit=bool(autocommit),
        database=database or cfg.database or ARCHIVE_DB,
    )


def dialect() -> str:
    """归档库当前方言（``mysql`` / ``gaussdb``）。

    供需要拼方言相关 SQL 片段（时间函数、日期加减）的 DAO 使用：
    先 ``from core import db_driver``，再用 ``db_driver.sql_now(...)`` 等助手，
    别在业务 SQL 里硬编码 ``NOW(3)`` / ``DATE_ADD``。
    """
    from core.config_manager import get_db_config

    return get_db_config("archive_mysql").dialect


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
    started = time.perf_counter()
    try:
        with archive() as cur:
            # 无参数时不要传 `()`：pymysql 会拼 `sql % ()`，含字面量 % 的 SQL
            # （LIKE '%xx'）会抛 TypeError: not enough arguments for format string
            if params:
                cur.execute(sql, params)
            else:
                cur.execute(sql)
            rows = list(cur.fetchall())
    except Exception:
        logger.exception(
            "归档查询失败 | sql=%s params=%d",
            _sql_preview(sql), len(params or []),
        )
        raise
    logger.debug(
        "归档查询完成 | sql=%s rows=%d elapsed_ms=%.1f",
        _sql_preview(sql), len(rows), (time.perf_counter() - started) * 1000,
    )
    return rows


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
    try:
        _guard_write(sql)
    except ArchiveWriteDenied:
        logger.warning("归档写入被白名单拒绝 | op=execute sql=%s", _sql_preview(sql))
        raise
    started = time.perf_counter()
    conn = connect(autocommit=False)
    try:
        with conn.cursor() as cur:
            affected = cur.execute(sql, params)
        if commit:
            conn.commit()
        affected = int(affected or 0)
        logger.info(
            "归档写入完成 | op=execute affected=%d elapsed_ms=%.1f",
            affected, (time.perf_counter() - started) * 1000,
        )
        logger.debug("归档写入 SQL | op=execute sql=%s", _sql_preview(sql))
        return affected
    except Exception:
        logger.exception(
            "归档写入失败 | op=execute elapsed_ms=%.1f sql=%s",
            (time.perf_counter() - started) * 1000, _sql_preview(sql),
        )
        with contextlib.suppress(Exception):
            conn.rollback()
        raise
    finally:
        with contextlib.suppress(Exception):
            conn.close()


def executemany(sql: str, seq_params: Iterable[Sequence[Any]]) -> int:
    """批量写，返回受影响行数。"""
    try:
        _guard_write(sql)
    except ArchiveWriteDenied:
        logger.warning("归档写入被白名单拒绝 | op=executemany sql=%s", _sql_preview(sql))
        raise
    rows = list(seq_params or [])
    if not rows:
        logger.debug("归档批量写入跳过（空参数）| sql=%s", _sql_preview(sql))
        return 0
    started = time.perf_counter()
    conn = connect(autocommit=False)
    try:
        with conn.cursor() as cur:
            affected = cur.executemany(sql, rows)
        conn.commit()
        affected = int(affected or 0)
        logger.info(
            "归档批量写入完成 | op=executemany rows=%d affected=%d elapsed_ms=%.1f",
            len(rows), affected, (time.perf_counter() - started) * 1000,
        )
        logger.debug("归档批量写入 SQL | op=executemany sql=%s", _sql_preview(sql))
        return affected
    except Exception:
        logger.exception(
            "归档批量写入失败 | op=executemany rows=%d elapsed_ms=%.1f sql=%s",
            len(rows), (time.perf_counter() - started) * 1000, _sql_preview(sql),
        )
        with contextlib.suppress(Exception):
            conn.rollback()
        raise
    finally:
        with contextlib.suppress(Exception):
            conn.close()


def insert(sql: str, params: Sequence[Any] | None = None) -> int:
    """执行 INSERT 并返回自增主键（无自增时返回 0）。

    GaussDB 侧由 :func:`core.db_driver.insert_returning` 在 INSERT 后回填会话级
    最近自增值（不依赖 ``RETURNING``，适配生产 GaussDB M 兼容版本），调用方不需要写两套 SQL。
    """
    try:
        _guard_write(sql)
    except ArchiveWriteDenied:
        logger.warning("归档写入被白名单拒绝 | op=insert sql=%s", _sql_preview(sql))
        raise
    from core import db_driver

    started = time.perf_counter()
    conn = connect(autocommit=False)
    try:
        new_id = db_driver.insert_returning(conn, sql, params)
        logger.info(
            "归档写入完成 | op=insert id=%s elapsed_ms=%.1f",
            new_id, (time.perf_counter() - started) * 1000,
        )
        logger.debug("归档写入 SQL | op=insert sql=%s", _sql_preview(sql))
        return new_id
    except Exception:
        logger.exception(
            "归档写入失败 | op=insert elapsed_ms=%.1f sql=%s",
            (time.perf_counter() - started) * 1000, _sql_preview(sql),
        )
        raise
    finally:
        with contextlib.suppress(Exception):
            conn.close()


def insert_returning(
    sql: str,
    params: Sequence[Any] | None = None,
    *,
    id_column: str = "id",
) -> int:
    """同 :func:`insert`，但可指定自增列名（GaussDB 取回最近自增值时使用）。"""
    try:
        _guard_write(sql)
    except ArchiveWriteDenied:
        logger.warning("归档写入被白名单拒绝 | op=insert_returning sql=%s", _sql_preview(sql))
        raise
    from core import db_driver

    started = time.perf_counter()
    conn = connect(autocommit=False)
    try:
        new_id = db_driver.insert_returning(conn, sql, params, id_column=id_column)
        logger.info(
            "归档写入完成 | op=insert_returning id=%s elapsed_ms=%.1f",
            new_id, (time.perf_counter() - started) * 1000,
        )
        logger.debug("归档写入 SQL | op=insert_returning sql=%s", _sql_preview(sql))
        return new_id
    except Exception:
        logger.exception(
            "归档写入失败 | op=insert_returning elapsed_ms=%.1f sql=%s",
            (time.perf_counter() - started) * 1000, _sql_preview(sql),
        )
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
    """取列结构（列名 / 类型 / 可空 / 注释 / 是否主键）。

    MySQL 与 GaussDB 的内省 SQL 差异（``COLUMN_TYPE`` / ``COLUMN_COMMENT`` /
    ``COLUMN_KEY`` 是 MySQL 扩展列）统一在 ``core.db_driver`` 里处理。
    """
    from core import db_driver
    from core.config_manager import get_db_config

    name = assert_table(table)
    cfg = get_db_config("archive_mysql")
    namespace = cfg.schema or ARCHIVE_DB
    return query(db_driver.sql_columns(cfg.dialect), (namespace, name))
