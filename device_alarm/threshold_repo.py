# -*- coding: utf-8 -*-
"""
设备指标阈值告警 — 数据访问层 (L1)
====================================
规则 / 运行态 / 事件 三表的参数化 CRUD 与分页查询。

约定：
  - 统一使用 core.config_manager.get_connection()，禁止字符串拼接 SQL。
  - 所有写操作失败时抛异常，由路由层统一转 500（保留事务语义）。
  - 规则唯一键：uk_rule (tenant_id, device_id, metric_field, bucket)，冲突时
    create_rule 返回 {"success": False, "error": ...}（对应 409）。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

import pymysql
import pymysql.cursors
from pymysql.err import IntegrityError

from core.config_manager import get_connection

logger = logging.getLogger("deepagent_plc.threshold_repo")

# 与引擎 LEVEL_ORDER 对齐
LEVEL_ORDER = {"normal": 0, "warning": 1, "major": 2, "severe": 3, "critical": 3}

# 规则主表可写字段（create/update 白名单，防止注入未知列）
RULE_WRITABLE = (
    "tenant_id", "created_by", "device_id", "measurement", "bucket", "metric_field",
    "metric_label", "mode", "upper_limit", "lower_limit", "target_value",
    "deviation_base", "pct_warning", "pct_major", "pct_severe", "agg_fn",
    "window_sec", "consecutive_required", "throttle_sec", "notify_channels",
    "notify_groups", "enabled", "remark",
)


def _parse_json(value: Any) -> Any:
    """MySQL JSON 列在 pymysql 中返回 str，统一解析为 Python 对象。"""
    if value is None or isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _row_to_dict(row: Dict[str, Any]) -> Dict[str, Any]:
    """将查询行做后处理：解析 JSON 列。"""
    row = dict(row)
    for col in ("notify_channels", "notify_groups", "notify_result"):
        if col in row:
            row[col] = _parse_json(row[col])
    return row


def _json_dumps(value: Any) -> Optional[str]:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False)


# ──────────────────────────────────────────────────────────────
# 规则 CRUD
# ──────────────────────────────────────────────────────────────
def create_rule(data: Dict[str, Any]) -> Dict[str, Any]:
    """创建规则。

    Returns:
        {"success": True, "rule_id": id}
    或（唯一键冲突）:
        {"success": False, "error": "该设备已配置指标 xxx 的告警阈值"}
    """
    cols = [c for c in RULE_WRITABLE if c in data and data[c] is not None]
    placeholders = ", ".join(["%s"] * len(cols))
    col_sql = ", ".join(cols)
    values = []
    for c in cols:
        v = data[c]
        if c in ("notify_channels", "notify_groups"):
            v = _json_dumps(v)
        values.append(v)

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            sql = (
                f"INSERT INTO device_metric_thresholds ({col_sql}) "
                f"VALUES ({placeholders})"
            )
            cur.execute(sql, values)
        conn.commit()
        return {"success": True, "rule_id": cur.lastrowid}
    except IntegrityError as e:
        conn.rollback()
        return {
            "success": False,
            "error": f"该设备已配置指标 {data.get('metric_field', '')} 的告警阈值",
        }
    finally:
        conn.close()


def get_rule(rule_id: int, tenant_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """按 ID 查询单条规则（含解析后的 JSON 列）。"""
    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            if tenant_id:
                cur.execute(
                    "SELECT * FROM device_metric_thresholds "
                    "WHERE id=%s AND tenant_id=%s",
                    (rule_id, tenant_id),
                )
            else:
                cur.execute(
                    "SELECT * FROM device_metric_thresholds WHERE id=%s",
                    (rule_id,),
                )
            row = cur.fetchone()
            return _row_to_dict(row) if row else None
    finally:
        conn.close()


def list_rules(
    device_id: Optional[str] = None,
    metric_field: Optional[str] = None,
    enabled: Optional[bool] = None,
    tenant_id: Optional[str] = None,
    keyword: Optional[str] = None,
    bucket: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> Dict[str, Any]:
    """分页查询规则列表。

    Args:
        bucket: 按 InfluxDB bucket 过滤（如 seat_rail_line_data），None=不过滤。

    Returns:
        {"success": True, "total": n, "page": p, "page_size": ps, "items": [...]}
    """
    page = max(page, 1)
    page_size = min(max(page_size, 1), 200)
    where = ["1=1"]
    args: List[Any] = []

    if tenant_id:
        where.append("tenant_id=%s")
        args.append(tenant_id)
    if device_id:
        where.append("device_id=%s")
        args.append(device_id)
    if bucket:
        where.append("bucket=%s")
        args.append(bucket)
    if metric_field:
        where.append("metric_field=%s")
        args.append(metric_field)
    if enabled is not None:
        where.append("enabled=%s")
        args.append(1 if enabled else 0)
    if keyword:
        where.append("(device_id LIKE %s OR metric_field LIKE %s OR remark LIKE %s)")
        kw = f"%{keyword}%"
        args.extend([kw, kw, kw])

    where_sql = " AND ".join(where)
    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                f"SELECT COUNT(*) AS cnt FROM device_metric_thresholds WHERE {where_sql}",
                args,
            )
            total = cur.fetchone()["cnt"]

            cur.execute(
                f"SELECT * FROM device_metric_thresholds WHERE {where_sql} "
                f"ORDER BY id DESC LIMIT %s OFFSET %s",
                args + [page_size, (page - 1) * page_size],
            )
            items = [_row_to_dict(r) for r in cur.fetchall()]
        return {
            "success": True,
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": items,
        }
    finally:
        conn.close()


def update_rule(rule_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """更新规则字段（只更新显式传入的字段）。

    - 显式传入 None 表示清空该列（如 range→target 时清 upper_limit）；
    - enabled 不允许被置空（NOT NULL），置空时忽略；
    - 阈值相关字段（limits/target/pct_*/mode/agg_fn/window_sec）变更时
      同步重置运行态，避免旧等级的升级去重状态污染新一轮评估。

    Returns:
        {"success": True, "updated": n}
    """
    cols = [c for c in RULE_WRITABLE if c in data]
    cols = [c for c in cols if not (c == "enabled" and data[c] is None)]
    if not cols:
        return {"success": True, "updated": 0}

    sets = []
    values: List[Any] = []
    for c in cols:
        v = data[c]
        if c in ("notify_channels", "notify_groups"):
            v = _json_dumps(v)
        sets.append(f"{c}=%s")
        values.append(v)
    values.append(rule_id)

    reset_fields = {
        "mode", "upper_limit", "lower_limit", "target_value", "deviation_base",
        "pct_warning", "pct_major", "pct_severe", "agg_fn", "window_sec",
        "metric_field", "device_id",
    }
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE device_metric_thresholds SET {', '.join(sets)} "
                f"WHERE id=%s",
                values,
            )
            n = cur.rowcount
            if n > 0 and reset_fields.intersection(cols):
                cur.execute(
                    "UPDATE device_metric_threshold_state SET "
                    "last_level='normal', breach_streak=0, error_count=0, "
                    "last_error=NULL WHERE rule_id=%s",
                    (rule_id,),
                )
        conn.commit()
        return {"success": True, "updated": n}
    finally:
        conn.close()


def delete_rule(rule_id: int) -> Dict[str, Any]:
    """删除规则及其运行态；告警事件历史保留（可追溯）。

    Returns:
        {"success": True, "deleted": n}
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM device_metric_thresholds WHERE id=%s", (rule_id,)
            )
            n = cur.rowcount
            if n > 0:
                cur.execute(
                    "DELETE FROM device_metric_threshold_state WHERE rule_id=%s",
                    (rule_id,),
                )
        conn.commit()
        return {"success": True, "deleted": n}
    finally:
        conn.close()


def set_enabled(rule_id: int, enabled: bool) -> Dict[str, Any]:
    """启用/停用规则；停用同时复位运行态。"""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE device_metric_thresholds SET enabled=%s WHERE id=%s",
                (1 if enabled else 0, rule_id),
            )
            n = cur.rowcount
            if n > 0 and not enabled:
                cur.execute(
                    "UPDATE device_metric_threshold_state SET "
                    "last_level='normal', breach_streak=0, error_count=0, "
                    "last_error=NULL WHERE rule_id=%s",
                    (rule_id,),
                )
        conn.commit()
        return {"success": True, "updated": n}
    finally:
        conn.close()


def list_enabled_rules(tenant_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """供调度器使用：拉取全部启用规则（JSON 列已解析）。"""
    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            if tenant_id:
                cur.execute(
                    "SELECT * FROM device_metric_thresholds "
                    "WHERE enabled=1 AND tenant_id=%s",
                    (tenant_id,),
                )
            else:
                cur.execute(
                    "SELECT * FROM device_metric_thresholds WHERE enabled=1"
                )
            return [_row_to_dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


# ──────────────────────────────────────────────────────────────
# 运行态
# ──────────────────────────────────────────────────────────────
def get_state(rule_id: int) -> Optional[Dict[str, Any]]:
    """读取规则运行态（调度器升级去重依据）。"""
    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT * FROM device_metric_threshold_state WHERE rule_id=%s",
                (rule_id,),
            )
            row = cur.fetchone()
            return dict(row) if row else None
    finally:
        conn.close()


def upsert_state(rule_id: int, **fields: Any) -> None:
    """写入/更新运行态（存在则更新，不存在则插入）。"""
    allowed = {
        "last_level", "breach_streak", "last_eval_value", "last_deviation_pct",
        "last_eval_at", "last_notified_at", "error_count", "last_error",
    }
    values = {k: v for k, v in fields.items() if k in allowed}

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cols = ", ".join(values.keys())
            marks = ", ".join(["%s"] * len(values))
            dup = ", ".join(f"{c}=VALUES({c})" for c in values)
            sql = (
                f"INSERT INTO device_metric_threshold_state (rule_id, {cols}) "
                f"VALUES (%s, {marks}) "
                f"ON DUPLICATE KEY UPDATE {dup}"
            )
            cur.execute(sql, [rule_id] + list(values.values()))
        conn.commit()
    finally:
        conn.close()


def reset_state(rule_id: int) -> None:
    """复位运行态（规则被编辑/停用时调用）。"""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE device_metric_threshold_state SET "
                "last_level='normal', breach_streak=0, error_count=0, "
                "last_error=NULL WHERE rule_id=%s",
                (rule_id,),
            )
        conn.commit()
    finally:
        conn.close()


# ──────────────────────────────────────────────────────────────
# 告警事件
# ──────────────────────────────────────────────────────────────
def insert_event(event: Dict[str, Any]) -> int:
    """插入一条告警事件，返回事件 ID。"""
    cols = [
        "rule_id", "device_id", "metric_field", "level", "prev_level",
        "actual_value", "limit_value", "breach_side", "deviation_pct",
        "title", "message", "notified", "notify_result", "event_time",
    ]
    cols = [c for c in cols if c in event and event[c] is not None]
    placeholders = ", ".join(["%s"] * len(cols))
    values = []
    for c in cols:
        v = event[c]
        if c == "notify_result":
            v = _json_dumps(v)
        values.append(v)

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO device_metric_alarm_events ({', '.join(cols)}) "
                f"VALUES ({placeholders})",
                values,
            )
            event_id = cur.lastrowid
        conn.commit()
        return event_id
    finally:
        conn.close()


def list_events(
    rule_id: Optional[int] = None,
    device_id: Optional[str] = None,
    level: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
) -> Dict[str, Any]:
    """分页查询告警事件历史。"""
    page = max(page, 1)
    page_size = min(max(page_size, 1), 200)
    where = ["1=1"]
    args: List[Any] = []

    if rule_id is not None:
        where.append("rule_id=%s")
        args.append(rule_id)
    if device_id:
        where.append("device_id=%s")
        args.append(device_id)
    if level:
        where.append("level=%s")
        args.append(level)
    if start:
        where.append("event_time>=%s")
        args.append(start)
    if end:
        where.append("event_time<=%s")
        args.append(end)

    where_sql = " AND ".join(where)
    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                f"SELECT COUNT(*) AS cnt FROM device_metric_alarm_events "
                f"WHERE {where_sql}",
                args,
            )
            total = cur.fetchone()["cnt"]

            cur.execute(
                f"SELECT * FROM device_metric_alarm_events WHERE {where_sql} "
                f"ORDER BY id DESC LIMIT %s OFFSET %s",
                args + [page_size, (page - 1) * page_size],
            )
            items = [_row_to_dict(r) for r in cur.fetchall()]
        return {
            "success": True,
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": items,
        }
    finally:
        conn.close()
