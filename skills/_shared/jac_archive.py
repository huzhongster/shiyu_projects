# -*- coding: utf-8 -*-
"""jac_archive —— 归档库（``jac_paint_agent``）读写访问层（技能脚本与 Web 层共用）。

## 为什么需要第二个连接模块

``jac_db.py`` 连的是 **MES 业务库 ``jac_paint_mes``**，且 ``_assert_readonly()``
会硬拦一切写语句 —— 这是刻意的（演示数据带 ``DROP TABLE`` 重灌流程）。
归档库需要写（会话/用量/工单/知识库），所以单列一个模块，并配一套
**白名单写守卫**：只允许写 ``ALLOWED_TABLES`` 里的表。

    库             模块            权限
    jac_paint_mes   jac_db          只读（硬拦）
    jac_paint_agent jac_archive     读写（表白名单）

## 配置来源

优先读 ``.env`` 里的归档库专用变量，缺省回落到主库变量：

    JAC_ARCHIVE_DB_HOST / JAC_ARCHIVE_DB_PORT / JAC_ARCHIVE_DB_USER
    JAC_ARCHIVE_DB_PASSWORD / JAC_ARCHIVE_DB_NAME（默认 jac_paint_agent）
    ↓ 回落
    JAC_DB_HOST / JAC_DB_PORT / JAC_DB_USER / JAC_DB_PASSWORD

## 与 ``dao/base.py`` 的关系

两者规则一致（同一份白名单），但用途不同：``dao/base.py`` 是 Web 层（走
``core.config_manager`` 的 ``archive_mysql`` 配置段）；本模块是技能脚本用的
**轻量版本**（只依赖 ``jac_env`` + ``core.db_driver``），避免脚本子进程导入
整个 Web 配置栈。表清单变更时**两边都要改**（``skills/_shared/selftest.py``
会断言两份清单一致）。

## 方言

MySQL / GaussDB 差异全部封装在 ``core.db_driver`` 里（驱动、自增主键、
内省 SQL），本模块只负责配置拼装与写白名单。
"""
from __future__ import annotations

import contextlib
import logging
import re
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

logger = logging.getLogger("jac_s800.skills.archive")


def _preview(sql: str, limit: int = 500) -> str:
    text = " ".join(str(sql or "").split())
    return text if len(text) <= limit else text[:limit] + f"…(+{len(text) - limit})"


def _dsn(cfg: dict[str, Any]) -> str:
    return (
        f"{cfg.get('dialect')}://{cfg.get('user')}@"
        f"{cfg.get('host')}:{cfg.get('port')}/{cfg.get('database')}"
    )

try:
    from . import jac_datasource, jac_env
except ImportError:  # 技能脚本平铺导入
    import jac_datasource  # type: ignore[no-redef]
    import jac_env  # type: ignore[no-redef]


def _load_driver():
    """导入 ``core.db_driver``（必要时把项目根加进 ``sys.path``）。"""
    try:
        from core import db_driver  # type: ignore[import-not-found]

        return db_driver
    except ImportError:
        for parent in Path(__file__).resolve().parents:
            if (parent / "core" / "db_driver.py").is_file():
                if str(parent) not in sys.path:
                    sys.path.insert(0, str(parent))
                from core import db_driver  # type: ignore[import-not-found]

                return db_driver
        raise


__all__ = [
    "ARCHIVE_DB",
    "ALLOWED_TABLES",
    "available",
    "connect",
    "archive_config",
    "archive",
    "transaction",
    "query",
    "query_one",
    "scalar",
    "readonly_query",
    "readonly_query_one",
    "readonly_scalar",
    "execute",
    "executemany",
    "insert",
    "upsert",
    "count",
    "table_counts",
]

#: 默认归档库名
ARCHIVE_DB = "jac_paint_agent"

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
        # ts_snapshot.sql
        "jac_ts_anomaly_snapshot",
        "jac_ts_anomaly_segment",
        "jac_ts_summary_snapshot",
        "jac_health_score_snapshot",
        # 附件 / 巡检 / 供应商 / PFMEA 等运行期归档表（与 dao/base.ALLOWED_TABLES 保持一致）
        "jac_attachment",
        "jac_inspect_task",
        "jac_inspect_run",
        "jac_alarm_event",
        "jac_supplier_scorecard",
        "jac_supplier_dim_score",
        "jac_supplier_spc_limit",
        "jac_supplier_spc_violation",
        "jac_supplier_t1_profile",
        "jac_supplier_t1_change_event",
        "jac_supplier_t1_claim_event",
        "jac_supplier_profile_snapshot",
        # fmea.sql
        "jac_pfmea_record",
        "jac_fmea_extract_job",
        "jac_fmea_extract_candidate",
        "jac_fmea_audit",
        "jac_fmea_graph_sync",
        # vision.sql
        "jac_vision_task",
        "jac_vision_image",
        "jac_vision_sample",
        "jac_vision_blob",
        # 与 dao/base.ALLOWED_TABLES 对齐：认证/资源/文件/预警/非生产/拧紧等
        "jac_area_silence",
        "jac_audit_anchor",
        "jac_auth_action_token",
        "jac_auth_audit",
        "jac_auth_captcha",
        "jac_auth_config_state",
        "jac_auth_device",
        "jac_auth_global_lock",
        "jac_auth_nonce",
        "jac_auth_otp",
        "jac_auth_remember",
        "jac_auth_session",
        "jac_auth_throttle",
        "jac_captcha",
        "jac_equipment_nonprod_window",
        "jac_file",
        "jac_file_chunk",
        "jac_notify_outbox",
        "jac_production_calendar_override",
        "jac_rectify_warning_action",
        "jac_rectify_warning_ticket",
        "jac_resource_quota",
        "jac_resource_usage",
        "jac_supplier_warning_action",
        "jac_supplier_warning_ticket",
        "jac_tightening_anomaly",
        "jac_tightening_correlation",
        "jac_tightening_identity_snapshot",
        "jac_tightening_program_limit_snapshot",
        "jac_tightening_query_audit",
        "jac_tightening_result_snapshot",
        "jac_tightening_rootcause_analysis",
        "jac_tightening_sync_state",
        "jac_tightening_warning_action",
        "jac_tightening_warning_ticket",
        "jac_toolsnet_budget",
        "jac_user",
        "jac_user_password_history",
        "jac_user_session",
        "jac_warning_action",
        "jac_warning_owner_rule",
        "jac_warning_ticket",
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
    """仅用于少量非连接类配置；连接参数统一走 :mod:`jac_datasource`。"""
    return jac_env.get(key, "") or jac_env.get(fallback, default)


def assert_table(table: str) -> str:
    """校验表名合法且在白名单内。"""
    name = str(table or "").strip().strip("`")
    if not _IDENT.match(name):
        raise ValueError(f"非法表名: {table!r}")
    if name not in ALLOWED_TABLES:
        raise ArchiveWriteDenied(
            f"表 {name!r} 不在 jac_paint_agent 写入白名单内（MES 业务表只读）。"
        )
    return name


def _guard_write(sql: str) -> None:
    m = _WRITE_TARGET.match(sql or "")
    if m:
        assert_table(m.group(1))


# ============================================================
# 连接
# ============================================================
def archive_config() -> dict[str, Any]:
    """归档库连接配置（MySQL / GaussDB 通用）。

    参数来自 :func:`jac_datasource.resolve`：
    ``JAC_ARCHIVE_DB_*`` > ``JAC_DB_*`` > ``config/env/{JAC_ENV}/db_config.json[archive_mysql]``
    > ``config/db_config.json[archive_mysql]`` > 内置默认。
    GaussDB 下两个“库”是同一个 M 兼容库的两个 schema。

    Raises:
        jac_datasource.ConfigError: ``JAC_ENV=prod`` 却解析到回环地址。
    """
    db_driver = _load_driver()
    res = jac_datasource.assert_target("archive_mysql")
    dialect = db_driver.resolve_dialect(str(res.values.get("dialect") or "mysql"))

    database = str(res.values.get("database") or ARCHIVE_DB)
    if dialect == db_driver.GAUSS:
        database = jac_env.get("JAC_GAUSS_DB_NAME") or database

    default_schema = ARCHIVE_DB if dialect == db_driver.GAUSS else ""
    try:
        port = int(res.values.get("port") or (3306 if dialect == db_driver.MYSQL else 5432))
    except (TypeError, ValueError):
        port = 3306 if dialect == db_driver.MYSQL else 5432

    return {
        "dialect": dialect,
        "host": str(res.values.get("host") or "127.0.0.1"),
        "port": port,
        "user": str(res.values.get("user") or "root"),
        "password": str(res.values.get("password") or ""),
        "database": database,
        "schema": str(res.values.get("schema") or default_schema),
        "charset": "utf8mb4",
        "connect_timeout": 10,
        "read_timeout": 60,
    }


def connect(*, autocommit: bool = False):
    """建立归档库连接（行对象为 ``dict``）。"""
    cfg = archive_config()
    logger.debug("归档库连接 | dsn=%s autocommit=%s", _dsn(cfg), autocommit)
    try:
        return _load_driver().connect(cfg, autocommit=bool(autocommit))
    except Exception:
        logger.exception("归档库连接失败 | dsn=%s", _dsn(cfg))
        raise


def available() -> bool:
    """归档库是否可用（``SELECT 1`` 探活，永不抛异常）。"""
    try:
        with archive() as cur:
            cur.execute("SELECT 1 AS ok")
            cur.fetchone()
        return True
    except Exception:  # noqa: BLE001
        logger.exception("归档库探活失败")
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
    started = time.perf_counter()
    try:
        with archive() as cur:
            # 无参数时不能传 `()`：pymysql 会拼 `sql % ()`，含字面量 % 的
            # SQL（LIKE '%xx'）会抛 TypeError: not enough arguments for format string
            if params:
                cur.execute(sql, params)
            else:
                cur.execute(sql)
            rows = list(cur.fetchall())
    except Exception:
        logger.exception(
            "归档库查询失败 | sql=%s params=%d",
            _preview(sql), len(params or []),
        )
        raise
    logger.debug(
        "归档库查询完成 | sql=%s rows=%d elapsed_ms=%.1f",
        _preview(sql), len(rows), (time.perf_counter() - started) * 1000,
    )
    return rows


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


_READONLY_SQL = re.compile(r"^\s*(?:SELECT|WITH|SHOW|DESCRIBE|DESC|EXPLAIN)\b", re.IGNORECASE)


def _assert_readonly(sql: str) -> None:
    """技能只读查询守卫：拒绝非查询语句。"""
    if not _READONLY_SQL.match(str(sql or "")):
        raise ArchiveWriteDenied("技能归档库查询只允许 SELECT/WITH/SHOW/EXPLAIN 只读语句")


def readonly_query(
    sql: str, params: Sequence[Any] | None = None, *, limit: int | None = None,
) -> list[dict[str, Any]]:
    """技能层只读查询入口（与 query 相同，但强制只允许查询语句）。"""
    _assert_readonly(sql)
    return query(sql, params, limit=limit)


def readonly_query_one(
    sql: str, params: Sequence[Any] | None = None,
) -> dict[str, Any] | None:
    _assert_readonly(sql)
    return query_one(sql, params)


def readonly_scalar(
    sql: str, params: Sequence[Any] | None = None, default: Any = None,
) -> Any:
    _assert_readonly(sql)
    return scalar(sql, params, default)


# ============================================================
# 写
# ============================================================
def execute(sql: str, params: Sequence[Any] | None = None) -> int:
    """执行单条写语句并提交，返回受影响行数。"""
    try:
        _guard_write(sql)
    except Exception:
        logger.warning("归档库写入被白名单拒绝 | sql=%s", _preview(sql))
        raise
    started = time.perf_counter()
    conn = connect(autocommit=False)
    try:
        with conn.cursor() as cur:
            # 同 jac_db.query：无参数时不要传空元组
            affected = cur.execute(sql, params) if params else cur.execute(sql)
        conn.commit()
        affected = int(affected or 0)
        logger.info(
            "归档库写入完成 | affected=%d elapsed_ms=%.1f",
            affected, (time.perf_counter() - started) * 1000,
        )
        logger.debug("归档库写入 SQL | sql=%s", _preview(sql))
        return affected
    except Exception:
        logger.exception(
            "归档库写入失败 | elapsed_ms=%.1f sql=%s",
            (time.perf_counter() - started) * 1000, _preview(sql),
        )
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
    """执行 INSERT 并返回自增主键。

    GaussDB 侧由 ``core.db_driver.insert_returning`` 自动补 ``RETURNING id``
    （PG 协议没有 ``lastrowid``）。
    """
    _guard_write(sql)
    conn = connect(autocommit=False)
    try:
        return _load_driver().insert_returning(conn, sql, params)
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
