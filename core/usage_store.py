# -*- coding: utf-8 -*-
"""
LLM 用量存储
============
- llm_usage_log   表：请求级用量明细（每次 HTTP 请求一行）
- llm_usage_daily 表：按「日 + 用户」聚合（实时 UPSERT 增量 + 夜间对账重建）

设计要点：
  - 匿名请求：明细表 user_id=NULL；聚合表用 0 哨兵（MySQL UNIQUE 键含 NULL
    可重复，0 哨兵保证匿名组唯一聚合）
  - 写入路径全部 try/except 静默降级：统计失败绝不阻断聊天主流程
  - 周/月不物化：查询时从 daily 表实时 GROUP BY；自定义窗口走明细表

使用方式（与 db_archive 同模式）：
    from core.usage_store import save_usage_record, init_usage_tables
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

import pymysql

from core.config_manager import get_connection as _get_connection

logger = logging.getLogger("deepagent_plc.usage_store")

# 明细表 user_id 为 NULL 表示匿名；聚合表用 0 哨兵
ANONYMOUS_USER_ID = 0


def _get_conn() -> pymysql.Connection:
    return _get_connection()


# ─────────────────────────────────────────────
# 建表语句
# ─────────────────────────────────────────────

# DDL 真相源已迁移至 skills/mysql-skill/schema/*.json（改表结构 → 改本文件后
# 运行 extract_mysql_ddl.py 重新提取；运行时通过 db_schema.get_table_ddl 取用）
import sys as _sys  # noqa: E402
from pathlib import Path as _Path  # noqa: E402
for _d in _Path(__file__).resolve().parents:
    if (_d / "db_schema").is_dir():
        if str(_d) not in _sys.path:
            _sys.path.insert(0, str(_d))
        break
from db_schema import get_table_ddl as _gtd  # noqa: E402


CREATE_LLM_USAGE_LOG_TABLE = _gtd("llm_usage_log")
CREATE_LLM_USAGE_DAILY_TABLE = _gtd("llm_usage_daily")
def init_usage_tables() -> bool:
    """幂等建表。数据库未就绪时返回 False（静默，下次启动重试）。"""
    try:
        conn = _get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(CREATE_LLM_USAGE_LOG_TABLE)
                cur.execute(CREATE_LLM_USAGE_DAILY_TABLE)
            conn.commit()
            return True
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("LLM 用量表初始化失败（数据库可能未就绪）: %s", e)
        return False


# ─────────────────────────────────────────────
# 写入：明细 + 日聚合（双写）
# ─────────────────────────────────────────────

def save_usage_record(record: dict[str, Any]) -> bool:
    """保存一条请求级用量记录：明细 INSERT + 日聚合 UPSERT 增量。

    record 必填键：endpoint；常用键：request_id/user_id/username/model/
    thread_id/intent/llm_call_count/prompt_tokens/completion_tokens/
    total_tokens/cache_hit_tokens/cache_miss_tokens/status/error_msg/elapsed_ms
    """
    try:
        conn = _get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO llm_usage_log
                        (request_id, user_id, username, endpoint, model, thread_id, intent,
                         llm_call_count, prompt_tokens, completion_tokens, total_tokens,
                         cache_hit_tokens, cache_miss_tokens, status, error_msg, elapsed_ms)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON DUPLICATE KEY UPDATE
                        llm_call_count   = llm_call_count   + VALUES(llm_call_count),
                        prompt_tokens    = prompt_tokens    + VALUES(prompt_tokens),
                        completion_tokens= completion_tokens+ VALUES(completion_tokens),
                        total_tokens     = total_tokens     + VALUES(total_tokens),
                        cache_hit_tokens = cache_hit_tokens + VALUES(cache_hit_tokens),
                        cache_miss_tokens= cache_miss_tokens+ VALUES(cache_miss_tokens),
                        status           = VALUES(status),
                        error_msg        = VALUES(error_msg),
                        elapsed_ms       = VALUES(elapsed_ms)
                    """,
                    (
                        record.get("request_id") or "",
                        record.get("user_id"),
                        (record.get("username") or "")[:64] or None,
                        (record.get("endpoint") or "unknown")[:64],
                        record.get("model"),
                        record.get("thread_id"),
                        record.get("intent"),
                        int(record.get("llm_call_count") or 0),
                        int(record.get("prompt_tokens") or 0),
                        int(record.get("completion_tokens") or 0),
                        int(record.get("total_tokens") or 0),
                        int(record.get("cache_hit_tokens") or 0),
                        int(record.get("cache_miss_tokens") or 0),
                        (record.get("status") or "ok")[:16],
                        (str(record.get("error_msg") or "")[:512]) or None,
                        int(record.get("elapsed_ms") or 0),
                    ),
                )
            conn.commit()
            _upsert_daily(cur_conn=conn, record=record)
            return True
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("LLM 用量明细写入失败（不影响主流程）: %s", e)
        return False


def _upsert_daily(cur_conn: pymysql.Connection, record: dict[str, Any]) -> None:
    """日聚合增量 UPSERT（调用方已持连接）。匿名 user_id 用 0 哨兵。"""
    stat_date = record.get("stat_date") or date.today()
    user_id = record.get("user_id")
    daily_user_id = int(user_id) if user_id is not None else ANONYMOUS_USER_ID
    status = (record.get("status") or "ok")[:16]
    with cur_conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO llm_usage_daily
                (stat_date, user_id, username, request_count, success_count, error_count,
                 llm_call_count, prompt_tokens, completion_tokens, total_tokens,
                 cache_hit_tokens, cache_miss_tokens)
            VALUES (%s,%s,%s,1,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
                request_count    = request_count    + 1,
                success_count    = success_count    + VALUES(success_count),
                error_count      = error_count      + VALUES(error_count),
                llm_call_count   = llm_call_count   + VALUES(llm_call_count),
                prompt_tokens    = prompt_tokens    + VALUES(prompt_tokens),
                completion_tokens= completion_tokens+ VALUES(completion_tokens),
                total_tokens     = total_tokens     + VALUES(total_tokens),
                cache_hit_tokens = cache_hit_tokens + VALUES(cache_hit_tokens),
                cache_miss_tokens= cache_miss_tokens+ VALUES(cache_miss_tokens),
                username         = VALUES(username)
            """,
            (
                stat_date,
                daily_user_id,
                (record.get("username") or ("匿名用户" if daily_user_id == ANONYMOUS_USER_ID else None) or None),
                1 if status == "ok" else 0,
                0 if status == "ok" else 1,
                int(record.get("llm_call_count") or 0),
                int(record.get("prompt_tokens") or 0),
                int(record.get("completion_tokens") or 0),
                int(record.get("total_tokens") or 0),
                int(record.get("cache_hit_tokens") or 0),
                int(record.get("cache_miss_tokens") or 0),
            ),
        )
    cur_conn.commit()


# ─────────────────────────────────────────────
# 对账：从明细重建某日聚合（夜间调度 / CLI 手工触发）
# ─────────────────────────────────────────────

def rebuild_daily(stat_date: date | str) -> dict[str, Any]:
    """删除并重建指定日期的日聚合行（对账，修复实时 UPSERT 竞态漂移）。

    返回 {"success": bool, "date": ..., "rows": n}
    """
    if isinstance(stat_date, str):
        stat_date = date.fromisoformat(stat_date)
    try:
        conn = _get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM llm_usage_daily WHERE stat_date = %s", (stat_date,))
                cur.execute(
                    """
                    INSERT INTO llm_usage_daily
                        (stat_date, user_id, username, request_count, success_count, error_count,
                         llm_call_count, prompt_tokens, completion_tokens, total_tokens,
                         cache_hit_tokens, cache_miss_tokens)
                    SELECT
                        DATE(created_at)                       AS stat_date,
                        COALESCE(user_id, %s)                  AS user_id,
                        MAX(COALESCE(username, %s))            AS username,
                        COUNT(*)                               AS request_count,
                        SUM(status = 'ok')                     AS success_count,
                        SUM(status <> 'ok')                    AS error_count,
                        COALESCE(SUM(llm_call_count), 0),
                        COALESCE(SUM(prompt_tokens), 0),
                        COALESCE(SUM(completion_tokens), 0),
                        COALESCE(SUM(total_tokens), 0),
                        COALESCE(SUM(cache_hit_tokens), 0),
                        COALESCE(SUM(cache_miss_tokens), 0)
                    FROM llm_usage_log
                    WHERE created_at >= %s AND created_at < %s
                    GROUP BY DATE(created_at), COALESCE(user_id, %s)
                    """,
                    (
                        ANONYMOUS_USER_ID,
                        "匿名用户",
                        datetime.combine(stat_date, datetime.min.time()),
                        datetime.combine(stat_date + timedelta(days=1), datetime.min.time()),
                        ANONYMOUS_USER_ID,
                    ),
                )
                rows = cur.rowcount
            conn.commit()
            logger.info("日聚合重建完成 | date=%s rows=%d", stat_date, rows)
            return {"success": True, "date": str(stat_date), "rows": rows}
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        logger.error("日聚合重建失败 | date=%s error=%s", stat_date, e)
        return {"success": False, "date": str(stat_date), "error": str(e)}


def cleanup_old_logs(retention_days: int) -> dict[str, Any]:
    """清理超过保留期的明细记录（聚合表保留，不受影响）。"""
    try:
        cutoff = datetime.combine(date.today() - timedelta(days=int(retention_days)),
                                  datetime.min.time())
        conn = _get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM llm_usage_log WHERE created_at < %s", (cutoff,))
                deleted = cur.rowcount
            conn.commit()
            logger.info("用量明细清理完成 | cutoff=%s deleted=%d", cutoff, deleted)
            return {"success": True, "cutoff": str(cutoff), "deleted": deleted}
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        logger.error("用量明细清理失败: %s", e)
        return {"success": False, "error": str(e)}


# ─────────────────────────────────────────────
# 查询：日 / 周 / 月 / 自定义窗口 / 汇总 / 明细
# ─────────────────────────────────────────────

_SUM_COLS = (
    "COALESCE(SUM(request_count),0)    AS request_count, "
    "COALESCE(SUM(success_count),0)    AS success_count, "
    "COALESCE(SUM(error_count),0)      AS error_count, "
    "COALESCE(SUM(llm_call_count),0)   AS llm_call_count, "
    "COALESCE(SUM(prompt_tokens),0)    AS prompt_tokens, "
    "COALESCE(SUM(completion_tokens),0)AS completion_tokens, "
    "COALESCE(SUM(total_tokens),0)     AS total_tokens, "
    "COALESCE(SUM(cache_hit_tokens),0) AS cache_hit_tokens, "
    "COALESCE(SUM(cache_miss_tokens),0)AS cache_miss_tokens"
)

_WEEK_VALUE_COLS = (
    "weekly_usage.request_count, "
    "weekly_usage.success_count, "
    "weekly_usage.error_count, "
    "weekly_usage.llm_call_count, "
    "weekly_usage.prompt_tokens, "
    "weekly_usage.completion_tokens, "
    "weekly_usage.total_tokens, "
    "weekly_usage.cache_hit_tokens, "
    "weekly_usage.cache_miss_tokens"
)


def _fmt_date(v: Any) -> str | None:
    return v.strftime("%Y-%m-%d") if isinstance(v, (date, datetime)) else (str(v) if v is not None else None)


def _fmt_dt(v: Any) -> str | None:
    return v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, (date, datetime)) else (str(v) if v is not None else None)


def query_daily(
    start_date: date | str,
    end_date: date | str,
    user_id: int | None = None,
) -> list[dict[str, Any]]:
    """按日查询聚合表（user_id=None 汇总全部用户；否则单用户）。"""
    sql = f"""
        SELECT stat_date, {_SUM_COLS}
        FROM llm_usage_daily
        WHERE stat_date BETWEEN %s AND %s
    """
    params: list[Any] = [start_date, end_date]
    if user_id is not None:
        sql += " AND user_id = %s"
        params.append(int(user_id))
    sql += " GROUP BY stat_date ORDER BY stat_date"
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
    finally:
        conn.close()
    for r in rows:
        r["stat_date"] = _fmt_date(r.get("stat_date"))
    return list(rows)


# ISO 周（周一起始）：YEARWEEK(d,1) → '202635'，标签 '2026-W35'
# 周键先在子查询中聚合，外层只读取已聚合的 week_key，兼容
# MySQL ONLY_FULL_GROUP_BY 模式。
_WEEK_LABEL = (
    "CONCAT(SUBSTRING(CAST(week_key AS CHAR),1,4), '-W', "
    "LPAD(SUBSTRING(CAST(week_key AS CHAR),5), 2, '0'))"
)


def query_weekly(
    start_date: date | str,
    end_date: date | str,
    user_id: int | None = None,
) -> list[dict[str, Any]]:
    """按 ISO 周（周一起始）聚合 daily 表。"""
    sql = f"""
        SELECT {_WEEK_LABEL} AS period, {_WEEK_VALUE_COLS}
        FROM (
            SELECT YEARWEEK(stat_date, 1) AS week_key, {_SUM_COLS}
            FROM llm_usage_daily
            WHERE stat_date BETWEEN %s AND %s
    """
    params: list[Any] = [start_date, end_date]
    if user_id is not None:
        sql += " AND user_id = %s"
        params.append(int(user_id))
    sql += " GROUP BY YEARWEEK(stat_date,1)"
    sql += " ) AS weekly_usage ORDER BY week_key"
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
    finally:
        conn.close()
    return list(rows)


def query_monthly(
    start_date: date | str,
    end_date: date | str,
    user_id: int | None = None,
) -> list[dict[str, Any]]:
    """按月（%Y-%m）聚合 daily 表。"""
    sql = f"""
        SELECT DATE_FORMAT(stat_date, '%%Y-%%m') AS period, {_SUM_COLS}
        FROM llm_usage_daily
        WHERE stat_date BETWEEN %s AND %s
    """
    params: list[Any] = [start_date, end_date]
    if user_id is not None:
        sql += " AND user_id = %s"
        params.append(int(user_id))
    sql += " GROUP BY DATE_FORMAT(stat_date, '%%Y-%%m') ORDER BY DATE_FORMAT(stat_date, '%%Y-%%m')"
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
    finally:
        conn.close()
    return list(rows)


def query_custom(
    start_dt: datetime | str,
    end_dt: datetime | str,
    granularity: str = "hour",
    user_id: int | None = None,
) -> list[dict[str, Any]]:
    """自定义时间窗口统计（走明细表，支持日内任意窗口）。

    granularity: hour | day | week | month
    """
    bucket = {
        "hour":  "DATE_FORMAT(created_at, '%%Y-%%m-%%d %%H:00')",
        "day":   "DATE_FORMAT(created_at, '%%Y-%%m-%%d')",
        "week":  "CONCAT(SUBSTRING(YEARWEEK(created_at,1),1,4), '-W', LPAD(SUBSTRING(YEARWEEK(created_at,1),5),2,'0'))",
        "month": "DATE_FORMAT(created_at, '%%Y-%%m')",
    }.get(granularity)
    if bucket is None:
        raise ValueError(f"不支持的 granularity: {granularity}（可选 hour/day/week/month）")

    sql = f"""
        SELECT {bucket} AS period,
               COUNT(*)                                AS request_count,
               SUM(status = 'ok')                      AS success_count,
               SUM(status <> 'ok')                     AS error_count,
               COALESCE(SUM(llm_call_count),0)         AS llm_call_count,
               COALESCE(SUM(prompt_tokens),0)          AS prompt_tokens,
               COALESCE(SUM(completion_tokens),0)      AS completion_tokens,
               COALESCE(SUM(total_tokens),0)           AS total_tokens,
               COALESCE(SUM(cache_hit_tokens),0)       AS cache_hit_tokens,
               COALESCE(SUM(cache_miss_tokens),0)      AS cache_miss_tokens
        FROM llm_usage_log
        WHERE created_at >= %s AND created_at < %s
    """
    params: list[Any] = [start_dt, end_dt]
    if user_id is not None:
        sql += " AND user_id = %s"
        params.append(int(user_id))
    group_expr = {
        "hour":  "DATE_FORMAT(created_at, '%%Y-%%m-%%d %%H')",
        "day":   "DATE(created_at)",
        "week":  "YEARWEEK(created_at,1)",
        "month": "DATE_FORMAT(created_at, '%%Y-%%m')",
    }[granularity]
    sql += f" GROUP BY {group_expr} ORDER BY {group_expr}"
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
    finally:
        conn.close()
    return list(rows)


def query_summary(
    start_date: date | str,
    end_date: date | str,
    top: int = 10,
    user_id: int | None = None,
) -> dict[str, Any]:
    """窗口内总量 + 按用户 TOP 榜（含匿名 0 哨兵组）。

    user_id=None 汇总全部用户（admin/运营视角）；
    传入具体 user_id 时仅统计该用户（非 admin 自查视角，TOP 榜退化为本人单行）。
    """
    user_filter = ""
    user_params: list[Any] = []
    if user_id is not None:
        user_filter = " AND user_id = %s"
        user_params = [int(user_id)]
    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                f"""
                SELECT {_SUM_COLS}
                FROM llm_usage_daily
                WHERE stat_date BETWEEN %s AND %s{user_filter}
                """,
                (start_date, end_date, *user_params),
            )
            totals = cur.fetchone() or {}
            cur.execute(
                f"""
                SELECT user_id,
                       CASE WHEN user_id = %s THEN '匿名用户' ELSE MAX(COALESCE(username,'')) END AS username,
                       {_SUM_COLS}
                FROM llm_usage_daily
                WHERE stat_date BETWEEN %s AND %s{user_filter}
                GROUP BY user_id
                ORDER BY total_tokens DESC
                LIMIT %s
                """,
                (ANONYMOUS_USER_ID, start_date, end_date, *user_params, int(top)),
            )
            top_users = cur.fetchall()
    finally:
        conn.close()
    for u in top_users:
        if u.get("user_id") == ANONYMOUS_USER_ID:
            u["username"] = "匿名用户"
        u["user_id"] = None if u.get("user_id") == ANONYMOUS_USER_ID else u.get("user_id")
    return {"totals": totals, "top_users": top_users}


def query_requests(
    user_id: int | None = None,
    endpoint: str | None = None,
    status: str | None = None,
    start_dt: datetime | str | None = None,
    end_dt: datetime | str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """请求明细日志查询（分页，审计用）。

    返回 {"success", "data", "total", "page", "page_size", "total_pages"}
    """
    where: list[str] = []
    params: list[Any] = []
    if user_id is not None:
        where.append("user_id = %s")
        params.append(int(user_id))
    if endpoint:
        where.append("endpoint = %s")
        params.append(endpoint)
    if status:
        where.append("status = %s")
        params.append(status)
    if start_dt is not None:
        where.append("created_at >= %s")
        params.append(start_dt)
    if end_dt is not None:
        where.append("created_at < %s")
        params.append(end_dt)
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    page = max(int(page), 1)
    page_size = min(max(int(page_size), 1), 200)
    offset = (page - 1) * page_size

    conn = _get_conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(f"SELECT COUNT(*) AS cnt FROM llm_usage_log {where_sql}", tuple(params))
            total = int(cur.fetchone()["cnt"])
            cur.execute(
                f"""
                SELECT id, request_id, user_id, username, endpoint, model, thread_id, intent,
                       llm_call_count, prompt_tokens, completion_tokens, total_tokens,
                       cache_hit_tokens, cache_miss_tokens, status, error_msg, elapsed_ms, created_at
                FROM llm_usage_log {where_sql}
                ORDER BY created_at DESC
                LIMIT %s OFFSET %s
                """,
                tuple(params) + (page_size, offset),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    for r in rows:
        r["created_at"] = _fmt_dt(r.get("created_at"))
    return {
        "success": True,
        "data": rows,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size,
    }
