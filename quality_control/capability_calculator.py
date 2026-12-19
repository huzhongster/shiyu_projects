# -*- coding: utf-8 -*-
"""
CPK / CMK 过程能力指数计算引擎 (L2)
====================================
从规格限配置表读取 USL/LSL，从 InfluxDB 拉取样本数据，计算
Cp / Cpk 并写入 `process_capability_index` 表：

  - CPK（过程能力指数）：量产期跨班次/批次长期数据，phase=production
  - CMK（设备能力指数）：验收/大修后短期连续样本（默认最近 50 点），
    phase=commissioning，记录物料批次与操作员

计算约定：
  - Cp  = (USL - LSL) / (6σ)
  - Cpk = min((USL-μ)/(3σ), (μ-LSL)/(3σ))
  - 能力分级：>=1.67 excellent | 1.33~1.67 qualified | <1.33 unqualified

依赖：
  - quality_control.stat_utils        capability_indices
  - quality_control.quality_repo      规格限读取 + 结果写入
  - device_alarm.metric_reader        get_seat_query（InfluxDB 取数）
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("deepagent_plc.capability_calculator")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

from device_alarm.metric_reader import get_seat_query  # noqa: E402
from quality_control.stat_utils import capability_indices  # noqa: E402
from quality_control import quality_repo  # noqa: E402
from db_schema import default_bucket  # noqa: E402

# CMK 验收短期样本量（行业惯例：连续 50 个样本）
CMK_DEFAULT_SAMPLE = 50
# CPK 最小样本量（少于该值不具统计意义）
CPK_MIN_SAMPLE = 20


def _extract_values(records: List[Dict[str, Any]], field: str) -> List[float]:
    """从 InfluxDB 记录中提取指定字段的数值序列（按时间正序）。"""
    values: List[float] = []
    for r in records:
        if r.get("_field") == field:
            v = r.get("_value")
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                values.append(float(v))
    return values


def _fetch_samples(
    device_id: str,
    metric_field: str,
    bucket: str,
    window: str,
    limit: Optional[int] = None,
) -> List[float]:
    """拉取样本数据；limit 指定时仅取时间上最近 limit 个点（CMK 用）。"""
    query = get_seat_query(bucket)
    records = query.query_device_timerange(
        device_id, start=window, fields=[metric_field], limit=limit or 10000
    )
    if records and isinstance(records[0], dict) and records[0].get("error"):
        raise RuntimeError(str(records[0]["error"]))
    values = _extract_values(records, metric_field)
    if limit and len(values) > limit:
        values = values[-limit:]
    return values


def calculate_capability_index(
    device_id: str,
    metric_field: str,
    bucket: str,
    index_type: str = "CPK",
    phase: str = "production",
    window: str = "-30d",
    sample_size: Optional[int] = None,
    material_batch: Optional[str] = None,
    operator_id: Optional[str] = None,
    source: str = "scheduler",
) -> Dict[str, Any]:
    """计算并持久化过程能力指数。

    Args:
        device_id: 设备/工位 ID
        metric_field: 指标字段名
        bucket: InfluxDB bucket
        index_type: 'CPK'（量产过程能力）或 'CMK'（设备能力验收）
        phase: 'production'（量产期）或 'commissioning'（验收期）
        window: 样本时间窗口（CMK 默认 -24h 内取最近 50 点）
        sample_size: 目标样本量（仅 CMK 有效，默认 50）
        material_batch: 物料批次号（CMK 验收记录用）
        operator_id: 操作员 ID（CMK 验收记录用）
        source: 触发来源（scheduler / manual）

    Returns:
        {
            "success": bool, "device_id": ..., "metric_field": ...,
            "index_type": ..., "phase": ..., "cpk_value": float|None,
            "cp_value": float|None, "mean": float, "sigma": float,
            "capability_level": str, "sample_size": int, "record_id": int|None,
            "error": str|None,
        }

    Raises:
        ValueError: 规格限未配置 / index_type 非法
        RuntimeError: InfluxDB 查询失败
    """
    index_type = (index_type or "CPK").upper()
    if index_type not in ("CPK", "CMK"):
        raise ValueError(f"index_type 仅支持 CPK/CMK，收到 {index_type}")

    phase = (phase or "production").lower()
    if phase not in ("production", "commissioning"):
        raise ValueError(f"phase 仅支持 production/commissioning，收到 {phase}")

    spec = quality_repo.get_specification_for_calc(device_id, metric_field, bucket)
    if not spec:
        raise ValueError(
            f"设备 {device_id} 字段 {metric_field} 未配置启用状态的规格限（USL/LSL）"
        )

    usl = spec.get("usl")
    lsl = spec.get("lsl")
    if usl is None and lsl is None:
        raise ValueError(f"规格限 {spec.get('id')} 缺少 USL/LSL")

    # 拉取样本：CMK 取最近连续 sample_size 点；CPK 取整窗口
    if index_type == "CMK":
        n_target = sample_size or CMK_DEFAULT_SAMPLE
        values = _fetch_samples(device_id, metric_field, bucket, window, limit=n_target)
        sample_window = window
    else:
        values = _fetch_samples(device_id, metric_field, bucket, window)
        sample_window = window
        n_target = None

    if len(values) < (CPK_MIN_SAMPLE if index_type == "CPK" else 2):
        return {
            "success": False,
            "device_id": device_id,
            "metric_field": metric_field,
            "index_type": index_type,
            "phase": phase,
            "error": f"样本不足：窗口 {window} 内仅 {len(values)} 个有效点",
        }

    result = capability_indices(values, usl=usl, lsl=lsl)
    now = datetime.now()
    window_start = now - _window_to_timedelta(window)

    record_id = quality_repo.save_capability_index({
        "device_id": device_id,
        "metric_field": metric_field,
        "bucket": bucket,
        "index_type": index_type,
        "phase": phase,
        "cpk_value": result["cpk"],
        "cp_value": result["cp"],
        "mean": result["mean"],
        "sigma": result["sigma"],
        "usl": usl,
        "lsl": lsl,
        "sample_size": len(values),
        "capability_level": result["capability_level"],
        "material_batch": material_batch,
        "operator_id": operator_id,
        "window_start": window_start,
        "window_end": now,
        "calculated_at": now,
        "source": source,
    })

    logger.info(
        "能力指数已写入 | device=%s field=%s type=%s phase=%s n=%d cpk=%s level=%s",
        device_id, metric_field, index_type, phase, len(values),
        result["cpk"], result["capability_level"],
    )
    return {
        "success": True,
        "device_id": device_id,
        "metric_field": metric_field,
        "index_type": index_type,
        "phase": phase,
        "cpk_value": result["cpk"],
        "cp_value": result["cp"],
        "mean": result["mean"],
        "sigma": result["sigma"],
        "capability_level": result["capability_level"],
        "sample_size": len(values),
        "record_id": record_id,
    }


def batch_calculate_cpk(specs: List[Dict[str, Any]], window: str = "-30d") -> Dict[str, Any]:
    """批量计算所有启用规格限参数的 CPK（量产期，调度器每日调用）。"""
    success, failed = 0, []
    for spec in specs:
        try:
            result = calculate_capability_index(
                spec["device_id"],
                spec["metric_field"],
                spec.get("bucket") or default_bucket(),
                index_type="CPK",
                phase="production",
                window=window,
                source="scheduler",
            )
            if result.get("success"):
                success += 1
            else:
                failed.append({
                    "device_id": spec["device_id"],
                    "metric_field": spec["metric_field"],
                    "error": result.get("error", "未知错误"),
                })
        except Exception as e:  # noqa: BLE001
            logger.exception("CPK 计算失败 | %s.%s", spec["device_id"], spec["metric_field"])
            failed.append({
                "device_id": spec["device_id"],
                "metric_field": spec["metric_field"],
                "error": str(e),
            })
    return {"total": len(specs), "success": success, "failed": failed}


def batch_calculate_cmk(specs: List[Dict[str, Any]], window: str = "-24h") -> Dict[str, Any]:
    """批量计算所有启用规格限参数的 CMK（验收期，调度器每周调用）。

    CMK 用于设备验收/大修后确认设备能力，取短期连续样本。
    """
    success, failed = 0, []
    for spec in specs:
        try:
            result = calculate_capability_index(
                spec["device_id"],
                spec["metric_field"],
                spec.get("bucket") or default_bucket(),
                index_type="CMK",
                phase="commissioning",
                window=window,
                source="scheduler",
            )
            if result.get("success"):
                success += 1
            else:
                failed.append({
                    "device_id": spec["device_id"],
                    "metric_field": spec["metric_field"],
                    "error": result.get("error", "未知错误"),
                })
        except Exception as e:  # noqa: BLE001
            logger.exception("CMK 计算失败 | %s.%s", spec["device_id"], spec["metric_field"])
            failed.append({
                "device_id": spec["device_id"],
                "metric_field": spec["metric_field"],
                "error": str(e),
            })
    return {"total": len(specs), "success": success, "failed": failed}


def _window_to_timedelta(window: str) -> timedelta:
    """将相对窗口字符串（-30d / -7d / -24h / -60m）转换为 timedelta。"""
    s = window.strip().lstrip("-")
    if s.endswith("d"):
        return timedelta(days=int(s[:-1]))
    if s.endswith("h"):
        return timedelta(hours=int(s[:-1]))
    if s.endswith("m"):
        return timedelta(minutes=int(s[:-1]))
    if s.endswith("w"):
        return timedelta(weeks=int(s[:-1]))
    try:
        return timedelta(days=int(s))
    except ValueError:
        return timedelta(days=30)
