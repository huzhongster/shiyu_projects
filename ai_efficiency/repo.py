# -*- coding: utf-8 -*-
"""
AI 人效价值分析 — 数据访问层（唯一接触 DB 的模块）
===================================================
沿用项目约定：
  - 通过 core.config_manager.get_connection() 获取 pymysql 连接；
  - 参数化 %s 查询，防 SQL 注入；
  - 列表接口返回 (items, total) 元组（调用方必须解包）；
  - 写路径全部 try/except 静默降级：人效统计失败绝不阻断聊天主流程。

表：
  ai_efficiency_record  人效价值明细（每次 AI 协作一行）
  ai_efficiency_daily   人效价值日聚合（按 日+用户+维度）

去重口径（config: aggregation.dedupe_tool_under_conversation，默认 true）：
  同一次会话已按 source_type=conversation 计过人效，其内部技能调用
  不再重复计入「总量」（dimension=all/intent/source），仅作为
  dimension=skill 的维度下钻数据。避免同一份工时被计两次。
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Optional

from core.config_manager import get_connection

logger = logging.getLogger("changcheng_agent.ai_efficiency_repo")

# 聚合表 user_id 的匿名哨兵（与 llm_usage_daily 约定一致）
ANONYMOUS_USER_ID = 0

# 计入「总量」的来源类型（去重口径下的主记录）
_PRIMARY_SOURCES = ("conversation", "report")

# 聚合维度白名单（防注入：维度名直接参与 SQL 拼接）
VALID_DIMENSIONS = ("all", "intent", "skill", "source")

# 明细表排序白名单
ORDER_BY_WHITELIST = {
    "created_at": "created_at",
    "saved_hours": "saved_hours",
    "saved_value": "saved_value",
    "ai_elapsed_ms": "ai_elapsed_ms",
    "id": "id",
}


# ============================================================
# 基础查询助手
# ============================================================

def _rows(sql: str, params: tuple | list | None = None) -> list[dict[str, Any]]:
    """执行参数化查询，返回 list-of-dict。"""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(sql, params or ())
        columns = [d[0] for d in cur.description]
        rows = [dict(zip(columns, row)) for row in cur.fetchall()]
        cur.close()
        return rows
    finally:
        conn.close()


def _row(sql: str, params: tuple | list | None = None) -> Optional[dict[str, Any]]:
    """执行查询，返回第一条 dict 或 None。"""
    rows = _rows(sql, params)
    return rows[0] if rows else None


def _dec(value: Any) -> float:
    """MySQL DECIMAL -> float（None 归零）。"""
    try:
        return round(float(value or 0), 4)
    except (TypeError, ValueError):
        return 0.0


def _dec2(value: Any) -> float:
    """MySQL DECIMAL -> float，保留 2 位（毫秒用）。"""
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


# ============================================================
# 写入：明细 INSERT + 日聚合 UPSERT（双写）
# ============================================================

def is_primary_source(source_type: str | None) -> bool:
    """判断某来源是否计入「总量」。

    去重关闭时，所有来源都计入总量；开启时仅 conversation/report 计入。
    """
    st = (source_type or "conversation").strip()
    try:
        from core.ai_efficiency import get_aggregation_dedupe
        if not get_aggregation_dedupe():
            return True
    except Exception:  # noqa: BLE001
        pass  # 取不到配置时按去重口径处理（更保守，避免高估）
    return st in _PRIMARY_SOURCES


def save_efficiency_record(record: dict[str, Any]) -> bool:
    """保存一条人效明细 + 增量更新日聚合。

    record 常用键：
        event_id/source_type/user_id/username/endpoint/intent/skill_name/
        thread_id/request_id/ai_elapsed_ms/multiplier/multiplier_key/
        hourly_rate/saved_hours/saved_value/currency/capped/status/metadata

    幂等：同一 event_id 重复写入不会重复累计日聚合（仅 rowcount==1 时累加）。
    失败仅记日志返回 False，绝不抛异常。
    """
    try:
        event_id = (record.get("event_id") or str(uuid.uuid4()))[:64]
        source_type = (record.get("source_type") or "conversation")[:32]
        saved_hours = _dec(record.get("saved_hours"))
        saved_value = _dec(record.get("saved_value"))
        ai_elapsed_ms = _dec2(record.get("ai_elapsed_ms"))
        stat_date = record.get("stat_date") or date.today()
        metadata = record.get("metadata")

        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO ai_efficiency_record
                        (event_id, source_type, user_id, username, endpoint, intent,
                         skill_name, thread_id, request_id, ai_elapsed_ms, multiplier,
                         multiplier_key, hourly_rate, saved_hours, saved_value,
                         currency, capped, status, metadata_json, created_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW(3))
                    ON DUPLICATE KEY UPDATE
                        source_type    = VALUES(source_type),
                        user_id        = VALUES(user_id),
                        username       = VALUES(username),
                        endpoint       = VALUES(endpoint),
                        intent         = VALUES(intent),
                        skill_name     = VALUES(skill_name),
                        thread_id      = VALUES(thread_id),
                        ai_elapsed_ms  = VALUES(ai_elapsed_ms),
                        multiplier     = VALUES(multiplier),
                        multiplier_key = VALUES(multiplier_key),
                        hourly_rate    = VALUES(hourly_rate),
                        saved_hours    = VALUES(saved_hours),
                        saved_value    = VALUES(saved_value),
                        capped         = VALUES(capped),
                        status         = VALUES(status),
                        metadata_json  = VALUES(metadata_json)
                    """,
                    (
                        event_id,
                        source_type,
                        record.get("user_id"),
                        (record.get("username") or "")[:64] or None,
                        (record.get("endpoint") or "")[:64] or None,
                        (record.get("intent") or "")[:64] or None,
                        (record.get("skill_name") or "")[:128] or None,
                        (record.get("thread_id") or "")[:64] or None,
                        (record.get("request_id") or "")[:64] or None,
                        ai_elapsed_ms,
                        _dec(record.get("multiplier")),
                        (record.get("multiplier_key") or "")[:64] or None,
                        _dec(record.get("hourly_rate")),
                        saved_hours,
                        saved_value,
                        (record.get("currency") or "CNY")[:8],
                        1 if record.get("capped") else 0,
                        (record.get("status") or "ok")[:16],
                        json.dumps(metadata, ensure_ascii=False) if metadata else None,
                    ),
                )
                inserted = cur.rowcount == 1
                if inserted:
                    _upsert_daily(
                        conn, record,
                        stat_date=stat_date,
                        source_type=source_type,
                        ai_elapsed_ms=ai_elapsed_ms,
                        saved_hours=saved_hours,
                        saved_value=saved_value,
                    )
            conn.commit()
            return True
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("人效明细写入失败（不影响主流程）: %s", e)
        return False


def _upsert_daily(
    cur_conn,
    record: dict[str, Any],
    *,
    stat_date,
    source_type: str,
    ai_elapsed_ms: float,
    saved_hours: float,
    saved_value: float,
) -> None:
    """按「日期 + 用户 + 维度」增量 UPSERT（调用方已持连接）。

    维度：
      all            —— 仅主记录（去重口径），供总量/趋势
      intent:<意图>   —— 仅主记录，供按分析类型下钻
      source:<来源>   —— 仅主记录，供按来源下钻
      skill:<技能>    —— 全部技能调用，供按技能下钻（不与总量相加）
    """
    # 失败事件不计入人效（AI 未产出价值），与 rebuild_daily 口径保持一致
    if (record.get("status") or "ok")[:16] != "ok":
        return

    user_id = record.get("user_id")
    daily_user_id = int(user_id) if user_id is not None else ANONYMOUS_USER_ID
    currency = (record.get("currency") or "CNY")[:8]

    dims: list[tuple[str, str]] = []
    if is_primary_source(source_type):
        intent = (record.get("intent") or "").strip()[:128]
        dims.append(("all", ""))
        if intent:
            dims.append(("intent", intent))
        dims.append(("source", source_type))

    skill_name = (record.get("skill_name") or "").strip()[:128]
    if skill_name:
        dims.append(("skill", skill_name))

    if not dims:
        return

    with cur_conn.cursor() as cur:
        for dimension, dimension_value in dims:
            cur.execute(
                """
                INSERT INTO ai_efficiency_daily
                    (stat_date, user_id, dimension, dimension_value, event_count,
                     total_elapsed_ms, total_saved_hours, total_saved_value, currency,
                     updated_at)
                VALUES (%s,%s,%s,%s,1,%s,%s,%s,%s,NOW())
                ON DUPLICATE KEY UPDATE
                    event_count       = event_count       + 1,
                    total_elapsed_ms  = total_elapsed_ms  + VALUES(total_elapsed_ms),
                    total_saved_hours = total_saved_hours + VALUES(total_saved_hours),
                    total_saved_value = total_saved_value + VALUES(total_saved_value),
                    updated_at        = NOW()
                """,
                (stat_date, daily_user_id, dimension, dimension_value,
                 ai_elapsed_ms, saved_hours, saved_value, currency),
            )


def rebuild_daily(stat_date: date | str | None = None) -> int:
    """从明细表全量重建某日聚合（对账用，幂等）。

    返回重建后的聚合行数。失败返回 0（静默）。
    """
    try:
        day = stat_date or date.today()
        if isinstance(day, str):
            day = datetime.strptime(day, "%Y-%m-%d").date()

        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM ai_efficiency_daily WHERE stat_date = %s", (day,))
                # ① 总量/来源（仅主记录，与去重口径一致）
                cur.execute(
                    """
                    INSERT INTO ai_efficiency_daily
                        (stat_date, user_id, dimension, dimension_value, event_count,
                         total_elapsed_ms, total_saved_hours, total_saved_value, currency)
                    SELECT DATE(created_at), COALESCE(user_id, %s), 'all', '',
                           COUNT(*), COALESCE(SUM(ai_elapsed_ms),0),
                           COALESCE(SUM(saved_hours),0), COALESCE(SUM(saved_value),0),
                           MAX(currency)
                    FROM ai_efficiency_record
                    WHERE DATE(created_at) = %s
                      AND source_type IN ('conversation','report')
                      AND status = 'ok'
                    GROUP BY DATE(created_at), COALESCE(user_id, %s)
                    """,
                    (ANONYMOUS_USER_ID, day, ANONYMOUS_USER_ID),
                )
                # ② 按意图（仅主记录）
                cur.execute(
                    """
                    INSERT INTO ai_efficiency_daily
                        (stat_date, user_id, dimension, dimension_value, event_count,
                         total_elapsed_ms, total_saved_hours, total_saved_value, currency)
                    SELECT DATE(created_at), COALESCE(user_id, %s), 'intent', intent,
                           COUNT(*), COALESCE(SUM(ai_elapsed_ms),0),
                           COALESCE(SUM(saved_hours),0), COALESCE(SUM(saved_value),0),
                           MAX(currency)
                    FROM ai_efficiency_record
                    WHERE DATE(created_at) = %s
                      AND source_type IN ('conversation','report')
                      AND status = 'ok'
                      AND intent IS NOT NULL AND intent <> ''
                    GROUP BY DATE(created_at), COALESCE(user_id, %s), intent
                    """,
                    (ANONYMOUS_USER_ID, day, ANONYMOUS_USER_ID),
                )
                # ③ 按来源（仅主记录）
                cur.execute(
                    """
                    INSERT INTO ai_efficiency_daily
                        (stat_date, user_id, dimension, dimension_value, event_count,
                         total_elapsed_ms, total_saved_hours, total_saved_value, currency)
                    SELECT DATE(created_at), COALESCE(user_id, %s), 'source', source_type,
                           COUNT(*), COALESCE(SUM(ai_elapsed_ms),0),
                           COALESCE(SUM(saved_hours),0), COALESCE(SUM(saved_value),0),
                           MAX(currency)
                    FROM ai_efficiency_record
                    WHERE DATE(created_at) = %s
                      AND source_type IN ('conversation','report')
                      AND status = 'ok'
                    GROUP BY DATE(created_at), COALESCE(user_id, %s), source_type
                    """,
                    (ANONYMOUS_USER_ID, day, ANONYMOUS_USER_ID),
                )
                # ④ 按技能（全部技能调用，用于维度下钻）
                cur.execute(
                    """
                    INSERT INTO ai_efficiency_daily
                        (stat_date, user_id, dimension, dimension_value, event_count,
                         total_elapsed_ms, total_saved_hours, total_saved_value, currency)
                    SELECT DATE(created_at), COALESCE(user_id, %s), 'skill', skill_name,
                           COUNT(*), COALESCE(SUM(ai_elapsed_ms),0),
                           COALESCE(SUM(saved_hours),0), COALESCE(SUM(saved_value),0),
                           MAX(currency)
                    FROM ai_efficiency_record
                    WHERE DATE(created_at) = %s
                      AND status = 'ok'
                      AND skill_name IS NOT NULL AND skill_name <> ''
                    GROUP BY DATE(created_at), COALESCE(user_id, %s), skill_name
                    """,
                    (ANONYMOUS_USER_ID, day, ANONYMOUS_USER_ID),
                )
                cur.execute(
                    "SELECT COUNT(*) FROM ai_efficiency_daily WHERE stat_date = %s", (day,))
                n = int((cur.fetchone() or [0])[0] or 0)
            conn.commit()
            return n
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("人效日聚合重建失败: %s", e)
        return 0


# ============================================================
# 查询
# ============================================================

def _date_range(start: date, end: date, user_id: int | None) -> tuple[str, list[Any]]:
    """构造日期区间 + 用户过滤的 WHERE 片段。"""
    sql = " WHERE stat_date BETWEEN %s AND %s"
    params: list[Any] = [start, end]
    if user_id is not None:
        sql += " AND user_id = %s"
        params.append(user_id)
    return sql, params


def query_summary(start: date, end: date, user_id: int | None = None) -> dict[str, Any]:
    """区间人效总量（读日聚合 dimension='all'，已含去重口径）。

    返回 {total_events, total_ai_elapsed_ms, total_ai_hours, total_saved_hours,
          total_saved_value, avg_multiplier, currency, start_date, end_date}。
    """
    where, params = _date_range(start, end, user_id)
    row = _row(
        f"""
        SELECT COALESCE(SUM(event_count), 0)       AS total_events,
               COALESCE(SUM(total_elapsed_ms), 0)  AS total_ai_elapsed_ms,
               COALESCE(SUM(total_saved_hours), 0) AS total_saved_hours,
               COALESCE(SUM(total_saved_value), 0) AS total_saved_value,
               MAX(currency)                       AS currency
        FROM ai_efficiency_daily{where} AND dimension = 'all'
        """,
        params,
    ) or {}
    saved_hours = _dec(row.get("total_saved_hours"))
    elapsed_ms = _dec2(row.get("total_ai_elapsed_ms"))
    # 有效平均折算系数 = 节省工时 / AI 实际耗时
    avg_multiplier = round(saved_hours * 3_600_000 / elapsed_ms, 4) if elapsed_ms > 0 else 0.0
    return {
        "total_events": int(row.get("total_events") or 0),
        "total_ai_elapsed_ms": elapsed_ms,
        "total_ai_hours": round(elapsed_ms / 3_600_000, 4),
        "total_saved_hours": saved_hours,
        "total_saved_value": _dec(row.get("total_saved_value")),
        "avg_multiplier": avg_multiplier,
        "currency": row.get("currency") or "CNY",
        "start_date": str(start),
        "end_date": str(end),
    }


def query_timeline(
    start: date,
    end: date,
    user_id: int | None = None,
    granularity: str = "day",
) -> list[dict[str, Any]]:
    """人效趋势（按日/周/月从聚合表实时 GROUP BY）。"""
    where, params = _date_range(start, end, user_id)
    gran = (granularity or "day").lower()

    if gran == "week":
        period = "DATE_FORMAT(stat_date, '%%x-W%%v')"
    elif gran == "month":
        period = "DATE_FORMAT(stat_date, '%%Y-%%m')"
    else:
        period = "DATE_FORMAT(stat_date, '%%Y-%%m-%%d')"
        gran = "day"

    rows = _rows(
        f"""
        SELECT {period} AS period,
               COALESCE(SUM(event_count), 0)       AS event_count,
               COALESCE(SUM(total_elapsed_ms), 0)  AS ai_elapsed_ms,
               COALESCE(SUM(total_saved_hours), 0) AS saved_hours,
               COALESCE(SUM(total_saved_value), 0) AS saved_value
        FROM ai_efficiency_daily{where} AND dimension = 'all'
        GROUP BY period ORDER BY period
        """,
        params,
    )
    for r in rows:
        r["event_count"] = int(r.get("event_count") or 0)
        r["ai_elapsed_ms"] = _dec2(r.get("ai_elapsed_ms"))
        r["saved_hours"] = _dec(r.get("saved_hours"))
        r["saved_value"] = _dec(r.get("saved_value"))
    return rows


def query_by_dimension(
    dimension: str,
    start: date,
    end: date,
    user_id: int | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """按维度下钻（dimension: all/intent/skill/source）。

    注意：dimension='skill' 为全部技能调用明细，独立于总量口径（不与总量相加）。
    """
    dim = (dimension or "intent").strip().lower()
    if dim not in VALID_DIMENSIONS:
        raise ValueError(f"未知聚合维度: {dimension!r}，可选 {VALID_DIMENSIONS}")
    where, params = _date_range(start, end, user_id)
    params.append(max(min(int(limit or 50), 500), 1))
    rows = _rows(
        f"""
        SELECT dimension_value,
               COALESCE(SUM(event_count), 0)       AS event_count,
               COALESCE(SUM(total_elapsed_ms), 0)  AS ai_elapsed_ms,
               COALESCE(SUM(total_saved_hours), 0) AS saved_hours,
               COALESCE(SUM(total_saved_value), 0) AS saved_value
        FROM ai_efficiency_daily
        {where} AND dimension = %s
        GROUP BY dimension_value
        ORDER BY saved_hours DESC, event_count DESC
        LIMIT %s
        """,
        [*params[:-1], dim, params[-1]],
    )
    for r in rows:
        r["event_count"] = int(r.get("event_count") or 0)
        r["ai_elapsed_ms"] = _dec2(r.get("ai_elapsed_ms"))
        r["saved_hours"] = _dec(r.get("saved_hours"))
        r["saved_value"] = _dec(r.get("saved_value"))
    return rows


def query_by_user(
    start: date,
    end: date,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """按用户下钻（跨用户视角，需管理员权限，路由层校验）。"""
    rows = _rows(
        """
        SELECT d.user_id,
               COALESCE(MAX(r.username), '匿名用户') AS username,
               COALESCE(SUM(d.event_count), 0)       AS event_count,
               COALESCE(SUM(d.total_elapsed_ms), 0)  AS ai_elapsed_ms,
               COALESCE(SUM(d.total_saved_hours), 0) AS saved_hours,
               COALESCE(SUM(d.total_saved_value), 0) AS saved_value
        FROM ai_efficiency_daily d
        LEFT JOIN (
            SELECT user_id, MAX(username) AS username
            FROM ai_efficiency_record GROUP BY user_id
        ) r ON r.user_id = d.user_id
        WHERE d.stat_date BETWEEN %s AND %s AND d.dimension = 'all'
        GROUP BY d.user_id ORDER BY saved_hours DESC
        LIMIT %s
        """,
        (start, end, max(min(int(limit or 50), 500), 1)),
    )
    for r in rows:
        r["event_count"] = int(r.get("event_count") or 0)
        r["ai_elapsed_ms"] = _dec2(r.get("ai_elapsed_ms"))
        r["saved_hours"] = _dec(r.get("saved_hours"))
        r["saved_value"] = _dec(r.get("saved_value"))
    return rows


def query_records(
    start: date | None = None,
    end: date | None = None,
    user_id: int | None = None,
    source_type: str | None = None,
    skill_name: str | None = None,
    intent: str | None = None,
    thread_id: str | None = None,
    page: int = 1,
    page_size: int = 20,
    order_by: str = "created_at",
    order_desc: bool = True,
) -> tuple[list[dict[str, Any]], int]:
    """明细分页查询，返回 (items, total)。"""
    conditions: list[str] = []
    params: list[Any] = []

    if start:
        conditions.append("created_at >= %s")
        params.append(datetime.combine(start, datetime.min.time()))
    if end:
        conditions.append("created_at < %s")
        params.append(datetime.combine(end, datetime.min.time()) + timedelta(days=1))
    if user_id is not None:
        conditions.append("user_id = %s")
        params.append(user_id)
    if source_type:
        conditions.append("source_type = %s")
        params.append(source_type)
    if skill_name:
        conditions.append("skill_name = %s")
        params.append(skill_name)
    if intent:
        conditions.append("intent = %s")
        params.append(intent)
    if thread_id:
        conditions.append("thread_id = %s")
        params.append(thread_id)

    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""

    total_row = _row(f"SELECT COUNT(*) AS n FROM ai_efficiency_record{where}", params) or {}
    total = int(total_row.get("n") or 0)

    col = ORDER_BY_WHITELIST.get(order_by or "created_at", "created_at")
    direction = "DESC" if order_desc else "ASC"
    page = max(int(page or 1), 1)
    page_size = max(min(int(page_size or 20), 200), 1)
    offset = (page - 1) * page_size

    items = _rows(
        f"""
        SELECT id, event_id, source_type, user_id, username, endpoint, intent,
               skill_name, thread_id, request_id, ai_elapsed_ms, multiplier,
               multiplier_key, hourly_rate, saved_hours, saved_value, currency,
               capped, status, metadata_json, created_at
        FROM ai_efficiency_record{where}
        ORDER BY {col} {direction}, id {direction}
        LIMIT %s OFFSET %s
        """,
        [*params, page_size, offset],
    )
    for r in items:
        r["ai_elapsed_ms"] = _dec2(r.get("ai_elapsed_ms"))
        r["multiplier"] = _dec(r.get("multiplier"))
        r["hourly_rate"] = _dec(r.get("hourly_rate"))
        r["saved_hours"] = _dec(r.get("saved_hours"))
        r["saved_value"] = _dec(r.get("saved_value"))
        r["capped"] = bool(r.get("capped"))
        r["created_at"] = str(r.get("created_at") or "")
        if isinstance(r.get("metadata_json"), (str, bytes)):
            try:
                r["metadata_json"] = json.loads(r["metadata_json"])
            except Exception:  # noqa: BLE001
                r["metadata_json"] = None
    return items, total


def query_conversation_efficiency(
    thread_id: str,
    user_id: int | None = None,
) -> dict[str, Any]:
    """按会话线程汇总人效（供历史分析记录关联人效数据）。"""
    conditions = ["thread_id = %s"]
    params: list[Any] = [thread_id]
    if user_id is not None:
        conditions.append("user_id = %s")
        params.append(user_id)
    where = " WHERE " + " AND ".join(conditions)

    row = _row(
        f"""
        SELECT COUNT(*)                             AS total_events,
               COALESCE(SUM(ai_elapsed_ms), 0)      AS total_ai_elapsed_ms,
               COALESCE(SUM(saved_hours), 0)        AS total_saved_hours,
               COALESCE(SUM(saved_value), 0)        AS total_saved_value,
               MAX(currency)                        AS currency
        FROM ai_efficiency_record{where} AND status = 'ok'
        """,
        params,
    ) or {}

    saved_hours = _dec(row.get("total_saved_hours"))
    elapsed_ms = _dec2(row.get("total_ai_elapsed_ms"))
    skills = _rows(
        f"""
        SELECT skill_name, COUNT(*) AS event_count,
               COALESCE(SUM(saved_hours), 0) AS saved_hours
        FROM ai_efficiency_record{where}
          AND status = 'ok' AND skill_name IS NOT NULL AND skill_name <> ''
        GROUP BY skill_name ORDER BY saved_hours DESC LIMIT 20
        """,
        params,
    )
    for s in skills:
        s["event_count"] = int(s.get("event_count") or 0)
        s["saved_hours"] = _dec(s.get("saved_hours"))

    return {
        "thread_id": thread_id,
        "total_events": int(row.get("total_events") or 0),
        "total_ai_elapsed_ms": elapsed_ms,
        "total_ai_hours": round(elapsed_ms / 3_600_000, 4),
        "total_saved_hours": saved_hours,
        "total_saved_value": _dec(row.get("total_saved_value")),
        "avg_multiplier": round(saved_hours * 3_600_000 / elapsed_ms, 4) if elapsed_ms > 0 else 0.0,
        "currency": row.get("currency") or "CNY",
        "by_skill": skills,
    }


def cleanup_old_records(keep_days: int = 730) -> int:
    """清理超期明细（默认保留 2 年，与用量表窗口一致）。返回删除行数。"""
    try:
        keep_days = max(int(keep_days or 730), 1)
        cutoff = datetime.now() - timedelta(days=keep_days)
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM ai_efficiency_record WHERE created_at < %s", (cutoff,))
                n = int(cur.rowcount or 0)
            conn.commit()
            return n
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("人效明细清理失败: %s", e)
        return 0
