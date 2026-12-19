# -*- coding: utf-8 -*-
"""
SPC 控制限计算引擎 (L2)
========================
从 InfluxDB 读取指定时间窗口的样本数据，计算控制限并写入
`spc_control_limits` 表：

  CL  = μ          （中心线，样本均值）
  UCL = μ + 3σ     （上控制限）
  LCL = μ - 3σ     （下控制限）

调用方式：
  - 定时任务（每日 02:00 批量，见 tools/metric_threshold_scheduler）
  - 手动 API（POST /api/quality/spc/calculate/{device_id}/{metric_field}）

依赖：
  - skills/seat-device-query  SeatDeviceQuery（InfluxDB 取数）
  - device_alarm/metric_reader  get_seat_query（按 bucket 缓存查询实例）
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("deepagent_plc.spc_calculator")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

from device_alarm.metric_reader import get_seat_query  # noqa: E402
from quality_control.stat_utils import mean, std  # noqa: E402
from quality_control import quality_repo  # noqa: E402
from db_schema import default_bucket  # noqa: E402

# SPC 判异所需最小样本量（少于该值控制限无统计意义）
MIN_SAMPLE_SIZE = 20

# 单次查询最大原始点数（超过则按 5 分钟窗口聚合 mean 降采样，避免 OOM）
MAX_RAW_POINTS = 20000

# Xbar-R 子组控制限系数（ASTM / AIAG 标准，n=2..10）
# A2 = 均值图系数, D3/D4 = 极差图系数, d2 = 标准差估计系数（σ̂ = R̄/d2）
XBAR_R_CONSTANTS: Dict[int, Dict[str, float]] = {
    2: {"A2": 1.880, "D3": 0.000, "D4": 3.267, "d2": 1.128},
    3: {"A2": 1.023, "D3": 0.000, "D4": 2.574, "d2": 1.693},
    4: {"A2": 0.729, "D3": 0.000, "D4": 2.282, "d2": 2.059},
    5: {"A2": 0.577, "D3": 0.000, "D4": 2.114, "d2": 2.326},
    6: {"A2": 0.483, "D3": 0.000, "D4": 2.004, "d2": 2.534},
    7: {"A2": 0.419, "D3": 0.076, "D4": 1.924, "d2": 2.704},
    8: {"A2": 0.373, "D3": 0.136, "D4": 1.864, "d2": 2.847},
    9: {"A2": 0.337, "D3": 0.184, "D4": 1.816, "d2": 2.970},
    10: {"A2": 0.308, "D3": 0.223, "D4": 1.777, "d2": 3.078},
}

# Xbar-R 子组默认大小
DEFAULT_SUBGROUP_SIZE = 5

# Xbar-R 最小子组数量（少于该值控制限无统计意义）
MIN_SUBGROUP_COUNT = 10


def _extract_values(records: List[Dict[str, Any]], field: str) -> List[float]:
    """从 InfluxDB 记录中提取指定字段的数值序列（按时间正序去重）。"""
    values: List[float] = []
    for r in records:
        if r.get("_field") == field:
            v = r.get("_value")
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                values.append(float(v))
    return values


def fetch_field_samples(
    device_id: str,
    metric_field: str,
    bucket: str,
    window: str = "-30d",
) -> List[float]:
    """从 InfluxDB 拉取设备字段的样本序列。

    Args:
        device_id: 设备/工位 ID
        metric_field: 指标字段名
        bucket: InfluxDB bucket
        window: 时间窗口（InfluxDB 相对语法，如 -30d / -7d / -24h）

    Returns:
        数值列表（原始数据；若超过 MAX_RAW_POINTS 则降采样为 5m 均值）
    """
    query = get_seat_query(bucket)
    records = query.query_device_timerange(
        device_id, start=window, fields=[metric_field], limit=MAX_RAW_POINTS
    )
    if records and isinstance(records[0], dict) and records[0].get("error"):
        raise RuntimeError(str(records[0]["error"]))

    values = _extract_values(records, metric_field)
    if len(values) < MIN_SAMPLE_SIZE:
        logger.warning(
            "设备 %s 字段 %s 在窗口 %s 内样本不足 %d 个（实际 %d），尝试降采样",
            device_id, metric_field, window, MIN_SAMPLE_SIZE, len(values),
        )
        agg = query.query_device_aggregate(
            device_id, start=window, window="5m", fn="mean", fields=[metric_field]
        )
        values = _extract_values(agg, metric_field)
    return values


def calculate_control_limits(
    device_id: str,
    metric_field: str,
    bucket: str,
    window: str = "-30d",
    source: str = "scheduler",
) -> Dict[str, Any]:
    """计算并持久化 SPC 控制限。

    Args:
        device_id: 设备/工位 ID
        metric_field: 指标字段名
        bucket: InfluxDB bucket
        window: 计算时间窗口（相对语法）
        source: 触发来源（scheduler / manual）

    Returns:
        {
            "success": bool, "device_id": ..., "metric_field": ...,
            "cl": float, "ucl": float, "lcl": float, "sigma": float,
            "sample_size": int, "window": ..., "record_id": int|None,
            "error": str|None,
        }

    Raises:
        RuntimeError: InfluxDB 查询失败
    """
    values = fetch_field_samples(device_id, metric_field, bucket, window)
    if len(values) < MIN_SAMPLE_SIZE:
        return {
            "success": False,
            "device_id": device_id,
            "metric_field": metric_field,
            "error": f"样本不足：窗口 {window} 内仅 {len(values)} 个有效点（最少 {MIN_SAMPLE_SIZE}）",
        }

    mu = mean(values)
    sigma = std(values)
    cl, ucl, lcl = mu, mu + 3 * sigma, mu - 3 * sigma

    now = datetime.now()
    window_start = now - _window_to_timedelta(window)
    record_id = quality_repo.save_spc_control_limit({
        "device_id": device_id,
        "metric_field": metric_field,
        "bucket": bucket,
        "cl": round(cl, 6),
        "ucl": round(ucl, 6),
        "lcl": round(lcl, 6),
        "sigma": round(sigma, 6),
        "sample_size": len(values),
        "sample_window": window,
        "window_start": window_start,
        "window_end": now,
        "calculated_at": now,
        "source": source,
    })

    logger.info(
        "SPC 控制限已写入 | device=%s field=%s n=%d cl=%.3f ucl=%.3f lcl=%.3f",
        device_id, metric_field, len(values), cl, ucl, lcl,
    )
    return {
        "success": True,
        "device_id": device_id,
        "metric_field": metric_field,
        "cl": round(cl, 6),
        "ucl": round(ucl, 6),
        "lcl": round(lcl, 6),
        "sigma": round(sigma, 6),
        "sample_size": len(values),
        "window": window,
        "record_id": record_id,
    }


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
    # 兜底按天解析
    try:
        return timedelta(days=int(s))
    except ValueError:
        return timedelta(days=30)


def batch_calculate_control_limits(
    specs: List[Dict[str, Any]], window: str = "-30d"
) -> Dict[str, Any]:
    """批量计算所有启用规格限参数的 SPC 控制限（调度器调用）。

    Args:
        specs: device_parameter_specifications 行列表
        window: 计算窗口

    Returns:
        {"total": n, "success": k, "failed": [{device_id, metric_field, error}]}
    """
    success, failed = 0, []
    for spec in specs:
        try:
            result = calculate_control_limits(
                spec["device_id"],
                spec["metric_field"],
                spec.get("bucket") or default_bucket(),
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
            logger.exception("SPC 控制限计算失败 | %s.%s", spec["device_id"], spec["metric_field"])
            failed.append({
                "device_id": spec["device_id"],
                "metric_field": spec["metric_field"],
                "error": str(e),
            })
    return {"total": len(specs), "success": success, "failed": failed}


# ══════════════════════════════════════════════════════════════
# Xbar-R 子组控制图
# ══════════════════════════════════════════════════════════════

def split_subgroups(
    values: List[float], subgroup_size: int = DEFAULT_SUBGROUP_SIZE
) -> List[List[float]]:
    """将时间正序样本序列按固定大小切分为子组。

    每组恰好 subgroup_size 个点；末尾不足一组的余数丢弃（标准做法）。

    Args:
        values: 时间正序样本序列
        subgroup_size: 子组大小 n（2-10，超出范围的调用方应预先校验）

    Returns:
        子组列表，每项为长度 subgroup_size 的列表。
    """
    n = max(2, int(subgroup_size or DEFAULT_SUBGROUP_SIZE))
    usable = len(values) - (len(values) % n)
    return [values[i:i + n] for i in range(0, usable, n)]


def _subgroup_xbar(group: List[float]) -> float:
    return mean(group)


def _subgroup_range(group: List[float]) -> float:
    return max(group) - min(group)


def calculate_xbar_r_limits(
    device_id: str,
    metric_field: str,
    bucket: str,
    window: str = "-30d",
    subgroup_size: int = DEFAULT_SUBGROUP_SIZE,
    source: str = "scheduler",
) -> Dict[str, Any]:
    """计算并持久化 Xbar-R 子组控制限。

    子组法：CL_Xbar = x̄̄（子组均值均值），UCL/LCL_Xbar = x̄̄ ± A2·R̄；
            CL_R = R̄（平均极差），UCL/LCL_R = D4·R̄ / D3·R̄；
            σ̂ = R̄ / d2。

    Args:
        device_id: 设备/工位 ID
        metric_field: 指标字段名
        bucket: InfluxDB bucket
        window: 计算时间窗口（相对语法）
        subgroup_size: 子组大小 n（2-10，推荐 5）
        source: 触发来源（scheduler / manual）

    Returns:
        {
            "success": bool, "device_id": ..., "metric_field": ...,
            "subgroup_size": n, "subgroup_count": k,
            "xbar_cl": ..., "xbar_ucl": ..., "xbar_lcl": ...,
            "r_cl": ..., "r_ucl": ..., "r_lcl": ...,
            "sigma_est": ..., "sample_size": int, "window": ...,
            "record_id": int|None, "error": str|None,
        }

    Raises:
        RuntimeError: InfluxDB 查询失败
    """
    if subgroup_size not in XBAR_R_CONSTANTS:
        return {
            "success": False,
            "device_id": device_id,
            "metric_field": metric_field,
            "error": f"不支持的子组大小 n={subgroup_size}（支持 2-10）",
        }
    const = XBAR_R_CONSTANTS[subgroup_size]

    values = fetch_field_samples(device_id, metric_field, bucket, window)
    groups = split_subgroups(values, subgroup_size)
    if len(groups) < MIN_SUBGROUP_COUNT:
        return {
            "success": False,
            "device_id": device_id,
            "metric_field": metric_field,
            "error": (
                f"子组不足：窗口 {window} 内 {len(values)} 个点仅可组成 "
                f"{len(groups)} 个子组（最少 {MIN_SUBGROUP_COUNT} 个，n={subgroup_size}）"
            ),
        }

    xbars = [_subgroup_xbar(g) for g in groups]
    ranges = [_subgroup_range(g) for g in groups]
    xbar_cl = mean(xbars)
    r_cl = mean(ranges)

    xbar_ucl = xbar_cl + const["A2"] * r_cl
    xbar_lcl = xbar_cl - const["A2"] * r_cl
    r_ucl = const["D4"] * r_cl
    r_lcl = const["D3"] * r_cl
    sigma_est = r_cl / const["d2"]

    now = datetime.now()
    window_start = now - _window_to_timedelta(window)
    record_id = quality_repo.save_spc_xbar_r_limit({
        "device_id": device_id,
        "metric_field": metric_field,
        "bucket": bucket,
        "subgroup_size": subgroup_size,
        "subgroup_count": len(groups),
        "xbar_cl": round(xbar_cl, 6),
        "xbar_ucl": round(xbar_ucl, 6),
        "xbar_lcl": round(xbar_lcl, 6),
        "r_cl": round(r_cl, 6),
        "r_ucl": round(r_ucl, 6),
        "r_lcl": round(r_lcl, 6),
        "sigma_est": round(sigma_est, 6),
        "sample_window": window,
        "window_start": window_start,
        "window_end": now,
        "calculated_at": now,
        "source": source,
    })

    logger.info(
        "Xbar-R 控制限已写入 | device=%s field=%s k=%d n=%d "
        "xbar_cl=%.3f xbar_ucl=%.3f r_ucl=%.3f sigma=%.3f",
        device_id, metric_field, len(groups), subgroup_size,
        xbar_cl, xbar_ucl, r_ucl, sigma_est,
    )
    return {
        "success": True,
        "device_id": device_id,
        "metric_field": metric_field,
        "subgroup_size": subgroup_size,
        "subgroup_count": len(groups),
        "xbar_cl": round(xbar_cl, 6),
        "xbar_ucl": round(xbar_ucl, 6),
        "xbar_lcl": round(xbar_lcl, 6),
        "r_cl": round(r_cl, 6),
        "r_ucl": round(r_ucl, 6),
        "r_lcl": round(r_lcl, 6),
        "sigma_est": round(sigma_est, 6),
        "sample_size": len(values),
        "window": window,
        "record_id": record_id,
    }


def batch_calculate_xbar_r_limits(
    specs: List[Dict[str, Any]],
    window: str = "-30d",
    subgroup_size: int = DEFAULT_SUBGROUP_SIZE,
) -> Dict[str, Any]:
    """批量计算所有启用规格限参数的 Xbar-R 子组控制限（调度器调用）。

    Args:
        specs: device_parameter_specifications 行列表
        window: 计算窗口
        subgroup_size: 子组大小 n

    Returns:
        {"total": n, "success": k, "failed": [{device_id, metric_field, error}]}
    """
    success, failed = 0, []
    for spec in specs:
        try:
            result = calculate_xbar_r_limits(
                spec["device_id"],
                spec["metric_field"],
                spec.get("bucket") or default_bucket(),
                window=window,
                subgroup_size=subgroup_size,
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
            logger.exception(
                "Xbar-R 控制限计算失败 | %s.%s", spec["device_id"], spec["metric_field"]
            )
            failed.append({
                "device_id": spec["device_id"],
                "metric_field": spec["metric_field"],
                "error": str(e),
            })
    return {"total": len(specs), "success": success, "failed": failed}


# ══════════════════════════════════════════════════════════════
# Z 值稳定控制图（小批量 / 变样本量）
# ══════════════════════════════════════════════════════════════

# Z 图控制限（标准正态固定限，不随样本变化）
Z_UCL = 3.0
Z_CL = 0.0
Z_LCL = -3.0
Z_UCL_2 = 2.0
Z_LCL_2 = -2.0


def build_stabilized_series(
    device_id: str,
    metric_field: str,
    bucket: str,
    window: str = "-60m",
    subgroup_size: int = DEFAULT_SUBGROUP_SIZE,
) -> Dict[str, Any]:
    """构建 Z 值稳定控制图序列（实时计算，不落库）。

    适用场景：生产批量小、子组样本量变化大。将子组均值标准化为
        z = (x̄ - μ) / (σ/√n)
    其中 μ/σ 取该参数最新单值控制限（spc_control_limits）的中心线与
    (UCL-CL)/3；控制限恒为 ±3（附 ±2 参考线）。

    Args:
        device_id: 设备/工位 ID
        metric_field: 指标字段名
        bucket: InfluxDB bucket
        window: 回溯窗口（相对语法，默认 -60m 与判异评估一致）
        subgroup_size: 子组大小 n（小批量场景可小于 5）

    Returns:
        {
            "success": bool,
            "points": [{"t": str, "z": float, "n": int, "xbar": float}, ...],
            "limits": {"ucl": 3.0, "cl": 0.0, "lcl": -3.0},
            "limits_2sigma": {"ucl": 2.0, "cl": 0.0, "lcl": -2.0},
            "baseline": {"cl": μ, "sigma": σ, "source": "control_limit"},
            "subgroup_size": n, "error": str|None,
        }
    """
    baseline = quality_repo.get_latest_spc_control_limit(
        device_id, metric_field, bucket
    )
    if not baseline or float(baseline.get("sigma") or 0) <= 0:
        return {
            "success": False,
            "points": [],
            "limits": {"ucl": Z_UCL, "cl": Z_CL, "lcl": Z_LCL},
            "limits_2sigma": {"ucl": Z_UCL_2, "cl": Z_CL, "lcl": Z_LCL_2},
            "baseline": None,
            "subgroup_size": subgroup_size,
            "error": "缺少有效基线（请先计算 SPC 控制限）",
        }

    mu = float(baseline["cl"])
    sigma = float(baseline["sigma"])
    n = max(1, int(subgroup_size or DEFAULT_SUBGROUP_SIZE))

    query = get_seat_query(bucket)
    records = query.query_device_timerange(
        device_id, start=window, fields=[metric_field], limit=MAX_RAW_POINTS
    )
    if records and isinstance(records[0], dict) and records[0].get("error"):
        raise RuntimeError(str(records[0]["error"]))

    values = _extract_values(records, metric_field)
    times = [
        str(r.get("_time", "")) for r in records if r.get("_field") == metric_field
        and isinstance(r.get("_value"), (int, float)) and not isinstance(r.get("_value"), bool)
    ]
    # 时间与数值对齐（_extract_values 与时间列表取自同一记录序列）
    times = times[: len(values)]

    points: List[Dict[str, Any]] = []
    for i in range(0, len(values) - (len(values) % n), n):
        group = values[i:i + n]
        group_time = times[i] if i < len(times) else ""
        xbar = mean(group)
        z = (xbar - mu) / (sigma / (n ** 0.5)) if sigma > 0 else 0.0
        points.append({"t": group_time, "z": round(z, 6), "n": n, "xbar": round(xbar, 6)})

    return {
        "success": True,
        "points": points,
        "limits": {"ucl": Z_UCL, "cl": Z_CL, "lcl": Z_LCL},
        "limits_2sigma": {"ucl": Z_UCL_2, "cl": Z_CL, "lcl": Z_LCL_2},
        "baseline": {"cl": mu, "sigma": sigma, "source": "control_limit"},
        "subgroup_size": n,
        "error": None,
    }
