# -*- coding: utf-8 -*-
"""
SPC / CPK / CMK 质量指标 — 数据访问层 (L1)
============================================
六表的参数化 CRUD 与分页查询。

约定：
  - 统一使用 core.config_manager.get_connection()，禁止字符串拼接 SQL。
  - 所有写操作失败时抛异常，由路由层统一转 500（保留事务语义）。
  - 规格限唯一键：uk_spec (tenant_id, device_id, metric_field, bucket)，
    冲突时 create_specification 返回 {"success": False, "error": ...}（对应 409）。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import pymysql
import pymysql.cursors
from pymysql.err import IntegrityError

from core.config_manager import get_connection

logger = logging.getLogger("deepagent_plc.quality_repo")

# 能力等级判定阈值（与 capability_calculator 保持一致）
LEVEL_EXCELLENT = 1.67
LEVEL_QUALIFIED = 1.33

# 规格限可写字段（create/update 白名单，防止注入未知列）
SPEC_WRITABLE = (
    "tenant_id", "device_id", "metric_field", "metric_label", "bucket",
    "usl", "lsl", "target_value", "unit", "source_type", "requires_review",
    "derived_from_window", "enabled", "remark", "created_by",
)


# ──────────────────────────────────────────────────────────────
# 规格限配置 CRUD
# ──────────────────────────────────────────────────────────────
def create_specification(data: Dict[str, Any]) -> Dict[str, Any]:
    """创建规格限配置。

    Returns:
        {"success": True, "spec_id": id}
    或（唯一键冲突）:
        {"success": False, "error": "该设备已配置指标 xxx 的规格限"}
    """
    cols = [c for c in SPEC_WRITABLE if c in data and data[c] is not None]
    placeholders = ", ".join(["%s"] * len(cols))
    col_sql = ", ".join(cols)
    values = [data[c] for c in cols]

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            sql = (
                f"INSERT INTO device_parameter_specifications ({col_sql}) "
                f"VALUES ({placeholders})"
            )
            cur.execute(sql, values)
        conn.commit()
        return {"success": True, "spec_id": cur.lastrowid}
    except IntegrityError:
        conn.rollback()
        return {
            "success": False,
            "error": f"该设备已配置指标 {data.get('metric_field', '')} 的规格限",
        }
    finally:
        conn.close()


def get_specification(spec_id: int) -> Optional[Dict[str, Any]]:
    """按 ID 查询单条规格限配置。"""
    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT * FROM device_parameter_specifications WHERE id=%s",
                (spec_id,),
            )
            return cur.fetchone()
    finally:
        conn.close()


def list_specifications(
    device_id: Optional[str] = None,
    metric_field: Optional[str] = None,
    bucket: Optional[str] = None,
    enabled_only: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> Tuple[List[Dict[str, Any]], int]:
    """分页查询规格限配置。

    Returns:
        (rows, total)
    """
    where = []
    args: List[Any] = []
    if device_id:
        where.append("device_id=%s")
        args.append(device_id)
    if metric_field:
        where.append("metric_field=%s")
        args.append(metric_field)
    if bucket:
        where.append("bucket=%s")
        args.append(bucket)
    if enabled_only:
        where.append("enabled=1")
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                f"SELECT COUNT(*) AS c FROM device_parameter_specifications{where_sql}",
                args,
            )
            total = int(cur.fetchone()["c"])

            offset = max((page - 1) * page_size, 0)
            cur.execute(
                f"SELECT * FROM device_parameter_specifications{where_sql} "
                f"ORDER BY id DESC LIMIT %s OFFSET %s",
                args + [page_size, offset],
            )
            return list(cur.fetchall()), total
    finally:
        conn.close()


def update_specification(spec_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """更新规格限配置（仅更新传入字段）。"""
    cols = [c for c in SPEC_WRITABLE if c in data and data[c] is not None]
    if not cols:
        return {"success": True, "spec_id": spec_id, "changed": 0}
    set_sql = ", ".join(f"{c}=%s" for c in cols)
    values = [data[c] for c in cols] + [spec_id]

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE device_parameter_specifications SET {set_sql} WHERE id=%s",
                values,
            )
        conn.commit()
        return {"success": True, "spec_id": spec_id, "changed": cur.rowcount}
    except IntegrityError:
        conn.rollback()
        return {"success": False, "error": "更新失败：与已有规格限配置冲突"}
    finally:
        conn.close()


def delete_specification(spec_id: int) -> Dict[str, Any]:
    """删除规格限配置。"""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM device_parameter_specifications WHERE id=%s",
                (spec_id,),
            )
        conn.commit()
        return {"success": True, "spec_id": spec_id, "deleted": cur.rowcount}
    finally:
        conn.close()


def get_specification_for_calc(
    device_id: str, metric_field: str, bucket: str
) -> Optional[Dict[str, Any]]:
    """获取参与计算的规格限（enabled=1），供能力指数计算引擎使用。"""
    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT * FROM device_parameter_specifications "
                "WHERE device_id=%s AND metric_field=%s AND bucket=%s AND enabled=1 "
                "LIMIT 1",
                (device_id, metric_field, bucket),
            )
            return cur.fetchone()
    finally:
        conn.close()


def list_enabled_specs(bucket: Optional[str] = None) -> List[Dict[str, Any]]:
    """列出所有启用状态的规格限（供调度器批量计算）。"""
    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            if bucket:
                cur.execute(
                    "SELECT * FROM device_parameter_specifications "
                    "WHERE enabled=1 AND bucket=%s",
                    (bucket,),
                )
            else:
                cur.execute(
                    "SELECT * FROM device_parameter_specifications WHERE enabled=1"
                )
            return list(cur.fetchall())
    finally:
        conn.close()


# ──────────────────────────────────────────────────────────────
# SPC 控制限 CRUD
# ──────────────────────────────────────────────────────────────
def save_spc_control_limit(data: Dict[str, Any]) -> int:
    """写入一条 SPC 控制限计算结果，返回记录 ID。"""
    if data.get("calculated_at") is None:
        data["calculated_at"] = datetime.now()
    if data.get("source") is None:
        data["source"] = "scheduler"
    cols = (
        "device_id", "metric_field", "bucket", "cl", "ucl", "lcl", "sigma",
        "sample_size", "sample_window", "window_start", "window_end",
        "calculated_at", "source",
    )
    col_sql = ", ".join(cols)
    placeholders = ", ".join(["%s"] * len(cols))
    values = [data.get(c) for c in cols]

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO spc_control_limits ({col_sql}) VALUES ({placeholders})",
                values,
            )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def get_latest_spc_control_limit(
    device_id: str, metric_field: str, bucket: str
) -> Optional[Dict[str, Any]]:
    """获取设备参数最近一条控制限。"""
    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT * FROM spc_control_limits "
                "WHERE device_id=%s AND metric_field=%s AND bucket=%s "
                "ORDER BY calculated_at DESC, id DESC LIMIT 1",
                (device_id, metric_field, bucket),
            )
            return cur.fetchone()
    finally:
        conn.close()


def list_spc_control_limits(
    device_id: Optional[str] = None,
    metric_field: Optional[str] = None,
    bucket: Optional[str] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """查询控制限历史（按计算时间倒序）。"""
    where, args = [], []
    if device_id:
        where.append("device_id=%s")
        args.append(device_id)
    if metric_field:
        where.append("metric_field=%s")
        args.append(metric_field)
    if bucket:
        where.append("bucket=%s")
        args.append(bucket)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                f"SELECT * FROM spc_control_limits{where_sql} "
                f"ORDER BY calculated_at DESC, id DESC LIMIT %s",
                args + [limit],
            )
            return list(cur.fetchall())
    finally:
        conn.close()


# ──────────────────────────────────────────────────────────────
# Xbar-R 子组控制限 CRUD
# ──────────────────────────────────────────────────────────────
def save_spc_xbar_r_limit(data: Dict[str, Any]) -> int:
    """写入一条 Xbar-R 子组控制限计算结果，返回记录 ID。"""
    if data.get("calculated_at") is None:
        data["calculated_at"] = datetime.now()
    if data.get("source") is None:
        data["source"] = "scheduler"
    cols = (
        "device_id", "metric_field", "bucket", "subgroup_size", "subgroup_count",
        "xbar_cl", "xbar_ucl", "xbar_lcl", "r_cl", "r_ucl", "r_lcl", "sigma_est",
        "sample_window", "window_start", "window_end", "calculated_at", "source",
    )
    col_sql = ", ".join(cols)
    placeholders = ", ".join(["%s"] * len(cols))
    values = [data.get(c) for c in cols]

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO spc_xbar_r_limits ({col_sql}) VALUES ({placeholders})",
                values,
            )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def get_latest_spc_xbar_r_limit(
    device_id: str, metric_field: str, bucket: str
) -> Optional[Dict[str, Any]]:
    """获取设备参数最近一条 Xbar-R 控制限。"""
    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                "SELECT * FROM spc_xbar_r_limits "
                "WHERE device_id=%s AND metric_field=%s AND bucket=%s "
                "ORDER BY calculated_at DESC, id DESC LIMIT 1",
                (device_id, metric_field, bucket),
            )
            return cur.fetchone()
    finally:
        conn.close()


def list_spc_xbar_r_limits(
    device_id: Optional[str] = None,
    metric_field: Optional[str] = None,
    bucket: Optional[str] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """查询 Xbar-R 控制限历史（按计算时间倒序）。"""
    where, args = [], []
    if device_id:
        where.append("device_id=%s")
        args.append(device_id)
    if metric_field:
        where.append("metric_field=%s")
        args.append(metric_field)
    if bucket:
        where.append("bucket=%s")
        args.append(bucket)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                f"SELECT * FROM spc_xbar_r_limits{where_sql} "
                f"ORDER BY calculated_at DESC, id DESC LIMIT %s",
                args + [limit],
            )
            return list(cur.fetchall())
    finally:
        conn.close()


# ──────────────────────────────────────────────────────────────
# 过程能力指数 CRUD
# ──────────────────────────────────────────────────────────────
def save_capability_index(data: Dict[str, Any]) -> int:
    """写入一条 CPK/CMK 计算结果，返回记录 ID。"""
    if data.get("calculated_at") is None:
        data["calculated_at"] = datetime.now()
    if data.get("source") is None:
        data["source"] = "scheduler"
    cols = (
        "device_id", "metric_field", "bucket", "index_type", "phase",
        "cpk_value", "cp_value", "mean", "sigma", "usl", "lsl",
        "sample_size", "capability_level", "material_batch", "operator_id",
        "window_start", "window_end", "calculated_at", "source",
    )
    col_sql = ", ".join(cols)
    placeholders = ", ".join(["%s"] * len(cols))
    values = [data.get(c) for c in cols]

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO process_capability_index ({col_sql}) VALUES ({placeholders})",
                values,
            )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def get_latest_capability_index(
    device_id: str,
    metric_field: str,
    index_type: str = "CPK",
    phase: Optional[str] = None,
    bucket: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """获取设备参数最新的能力指数。"""
    where = ["device_id=%s", "metric_field=%s", "index_type=%s"]
    args: List[Any] = [device_id, metric_field, index_type]
    if phase:
        where.append("phase=%s")
        args.append(phase)
    if bucket:
        where.append("bucket=%s")
        args.append(bucket)

    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                f"SELECT * FROM process_capability_index WHERE {' AND '.join(where)} "
                f"ORDER BY calculated_at DESC, id DESC LIMIT 1",
                args,
            )
            return cur.fetchone()
    finally:
        conn.close()


def list_capability_trend(
    device_id: str,
    metric_field: str,
    index_type: str = "CPK",
    phase: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    limit: int = 90,
    bucket: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """查询能力指数历史趋势（按计算时间倒序）。

    可选 bucket 过滤：seat_line / seat_rail 共用 process_capability_index 表，
    不传 bucket 会混入另一条产线的趋势数据。
    """
    where = ["device_id=%s", "metric_field=%s", "index_type=%s"]
    args: List[Any] = [device_id, metric_field, index_type]
    if bucket:
        where.append("bucket=%s")
        args.append(bucket)
    if phase:
        where.append("phase=%s")
        args.append(phase)
    if start:
        where.append("calculated_at>=%s")
        args.append(start)
    if end:
        where.append("calculated_at<=%s")
        args.append(end)

    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                f"SELECT * FROM process_capability_index WHERE {' AND '.join(where)} "
                f"ORDER BY calculated_at DESC, id DESC LIMIT %s",
                args + [limit],
            )
            rows = list(cur.fetchall())
        # 升序返回（时间从旧到新），便于前端直接绘制折线图
        rows.reverse()
        return rows
    finally:
        conn.close()


def list_capability_dashboard(
    bucket: Optional[str] = None,
    index_type: str = "CPK",
    phase: str = "production",
) -> List[Dict[str, Any]]:
    """获取整线各设备关键参数的最新能力指数（看板用）。

    用子查询取每个 (device_id, metric_field) 的最新一条，保证看板数据为最新快照。
    """
    where = ["t2.index_type=%s", "t2.phase=%s"]
    args: List[Any] = [index_type, phase]
    if bucket:
        where.append("t2.bucket=%s")
        args.append(bucket)

    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                f"""
                SELECT t2.* FROM process_capability_index t2
                JOIN (
                    SELECT device_id, metric_field, MAX(id) AS max_id
                    FROM process_capability_index
                    WHERE index_type=%s AND phase=%s
                    {'AND bucket=%s' if bucket else ''}
                    GROUP BY device_id, metric_field
                ) t1 ON t2.id = t1.max_id
                WHERE {' AND '.join(where)}
                ORDER BY t2.device_id, t2.metric_field
                """,
                ([index_type, phase] + ([bucket] if bucket else [])) + args,
            )
            return list(cur.fetchall())
    finally:
        conn.close()


# ──────────────────────────────────────────────────────────────
# SPC 判异告警事件 CRUD
# ──────────────────────────────────────────────────────────────
def create_spc_alarm(data: Dict[str, Any]) -> int:
    """写入一条 SPC 判异告警事件，返回事件 ID。"""
    if data.get("event_time") is None:
        data["event_time"] = datetime.now()
    cols = (
        "device_id", "metric_field", "bucket", "alarm_type", "rule_index",
        "actual_value", "limit_value", "severity", "detail", "event_time",
    )
    col_sql = ", ".join(cols)
    placeholders = ", ".join(["%s"] * len(cols))
    values = [data.get(c) for c in cols]

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO spc_alarm_events ({col_sql}) VALUES ({placeholders})",
                values,
            )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def list_spc_alarms(
    device_id: Optional[str] = None,
    metric_field: Optional[str] = None,
    alarm_type: Optional[str] = None,
    severity: Optional[str] = None,
    bucket: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    acknowledged: Optional[int] = None,
    page: int = 1,
    page_size: int = 50,
    alarm_types: Optional[List[str]] = None,
    exclude_alarm_types: Optional[List[str]] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """分页查询 SPC 告警事件。

    metric_field: 按指标过滤（report 接口按设备+指标查询）。
    alarm_types / exclude_alarm_types: 按 alarm_type 集合过滤（用于黄灯/红灯层级筛选）。
    """
    where, args = [], []
    if device_id:
        where.append("device_id=%s")
        args.append(device_id)
    if metric_field:
        where.append("metric_field=%s")
        args.append(metric_field)
    if alarm_type:
        where.append("alarm_type=%s")
        args.append(alarm_type)
    if alarm_types:
        where.append(f"alarm_type IN ({', '.join(['%s'] * len(alarm_types))})")
        args.extend(alarm_types)
    if exclude_alarm_types:
        where.append(f"alarm_type NOT IN ({', '.join(['%s'] * len(exclude_alarm_types))})")
        args.extend(exclude_alarm_types)
    if severity:
        where.append("severity=%s")
        args.append(severity)
    if bucket:
        where.append("bucket=%s")
        args.append(bucket)
    if start:
        where.append("event_time>=%s")
        args.append(start)
    if end:
        where.append("event_time<=%s")
        args.append(end)
    if acknowledged is not None:
        where.append("acknowledged=%s")
        args.append(acknowledged)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                f"SELECT COUNT(*) AS c FROM spc_alarm_events{where_sql}", args
            )
            total = int(cur.fetchone()["c"])
            offset = max((page - 1) * page_size, 0)
            cur.execute(
                f"SELECT * FROM spc_alarm_events{where_sql} "
                f"ORDER BY event_time DESC, id DESC LIMIT %s OFFSET %s",
                args + [page_size, offset],
            )
            return list(cur.fetchall()), total
    finally:
        conn.close()


def acknowledge_spc_alarm(event_id: int, ack_by: str = "system") -> Dict[str, Any]:
    """确认 SPC 告警事件。"""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE spc_alarm_events SET acknowledged=1, ack_by=%s, "
                "ack_at=NOW() WHERE id=%s",
                (ack_by, event_id),
            )
        conn.commit()
        return {"success": True, "event_id": event_id, "changed": cur.rowcount}
    finally:
        conn.close()


# ──────────────────────────────────────────────────────────────
# 设备状态变更日志 CRUD
# ──────────────────────────────────────────────────────────────
def create_status_log(data: Dict[str, Any]) -> int:
    """写入设备状态变更日志，返回记录 ID。"""
    cols = (
        "device_id", "bucket", "status_from", "status_to",
        "change_reason", "operator_id", "changed_at",
    )
    col_sql = ", ".join(cols)
    placeholders = ", ".join(["%s"] * len(cols))
    values = [data.get(c) for c in cols]

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO device_status_log ({col_sql}) VALUES ({placeholders})",
                values,
            )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def list_recent_status_logs(
    device_id: Optional[str] = None, limit: int = 50
) -> List[Dict[str, Any]]:
    """查询最近设备状态变更记录。"""
    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            if device_id:
                cur.execute(
                    "SELECT * FROM device_status_log WHERE device_id=%s "
                    "ORDER BY changed_at DESC, id DESC LIMIT %s",
                    (device_id, limit),
                )
            else:
                cur.execute(
                    "SELECT * FROM device_status_log "
                    "ORDER BY changed_at DESC, id DESC LIMIT %s",
                    (limit,),
                )
            return list(cur.fetchall())
    finally:
        conn.close()


# ──────────────────────────────────────────────────────────────
# 计算任务执行日志 CRUD
# ──────────────────────────────────────────────────────────────
def create_calculation_log(data: Dict[str, Any]) -> int:
    """写入计算任务日志，返回日志 ID。"""
    if data.get("executed_at") is None:
        data["executed_at"] = datetime.now()
    cols = (
        "task_type", "device_id", "metric_field", "status",
        "duration_ms", "item_count", "error_msg", "executed_at",
    )
    col_sql = ", ".join(cols)
    placeholders = ", ".join(["%s"] * len(cols))
    values = [data.get(c) for c in cols]

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO quality_calculation_log ({col_sql}) VALUES ({placeholders})",
                values,
            )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def list_calculation_logs(
    task_type: Optional[str] = None,
    status: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
) -> Tuple[List[Dict[str, Any]], int]:
    """分页查询计算任务日志。"""
    where, args = [], []
    if task_type:
        where.append("task_type=%s")
        args.append(task_type)
    if status:
        where.append("status=%s")
        args.append(status)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    conn = get_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                f"SELECT COUNT(*) AS c FROM quality_calculation_log{where_sql}", args
            )
            total = int(cur.fetchone()["c"])
            offset = max((page - 1) * page_size, 0)
            cur.execute(
                f"SELECT * FROM quality_calculation_log{where_sql} "
                f"ORDER BY executed_at DESC, id DESC LIMIT %s OFFSET %s",
                args + [page_size, offset],
            )
            return list(cur.fetchall()), total
    finally:
        conn.close()
