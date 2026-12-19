# -*- coding: utf-8 -*-
"""
SPC 实时判异引擎 (L2)
======================
实现西部电气（Western Electric）8 判异准则，基于已计算的 SPC 控制限
对最新样本做实时评估，命中判异规则时写入 `spc_alarm_events` 表。

规则定义（rule_index 1-8）：
  1. 单点超出 3σ 控制限（beyond_ucl / beyond_lcl）        → severe
  2. 连续 9 点位于中心线同侧（run_9）                      → major
  3. 连续 6 点单调上升或下降（trend_6）                    → major
  4. 连续 14 点交替上下（alternating_14）                  → warning
  5. 连续 3 点中 2 点落在同侧 2σ 以外（zone_a_2of3）       → warning
  6. 连续 5 点中 4 点落在同侧 1σ 以外（zone_b_4of5）       → warning
  7. 连续 15 点落在中心线 1σ 以内（hugging_center_15）     → warning
  8. 连续 8 点落在中心线两侧 1σ 以外（beyond_1sigma_8）    → warning

调用方式：
  - 嵌入现有轮询调度器（tools/metric_threshold_scheduler.py），
    每分钟对启用规格限且已有控制限的参数评估一次。
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("deepagent_plc.spc_rule_engine")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

from device_alarm.metric_reader import get_seat_query  # noqa: E402
from db_schema import default_bucket  # noqa: E402
from quality_control.stat_utils import zscore  # noqa: E402
from quality_control.spc_tier_rules import check_tier_rules  # noqa: E402
from quality_control import quality_repo  # noqa: E402

# 评估回溯窗口（拉取最近 N 个原始点做规则判断）
EVAL_WINDOW = "-60m"
MAX_POINTS = 200

# 判异规则名称映射（alarm_type → 中文描述）
RULE_DESCRIPTIONS: Dict[str, str] = {
    "beyond_ucl": "单点超出上控制限 UCL（>3σ）",
    "beyond_lcl": "单点超出下控制限 LCL（<-3σ）",
    "run_9": "连续9点位于中心线同侧",
    "trend_6": "连续6点单调上升或下降",
    "alternating_14": "连续14点交替上下",
    "zone_a_2of3": "连续3点中2点落在同侧2σ以外",
    "zone_b_4of5": "连续5点中4点落在同侧1σ以外",
    "hugging_center_15": "连续15点落在中心线1σ以内",
    "beyond_1sigma_8": "连续8点落在中心线两侧1σ以外",
}


def _extract_values(records: List[Dict[str, Any]], field: str) -> List[float]:
    """从 InfluxDB 记录中提取指定字段的数值序列（按时间正序）。"""
    values: List[float] = []
    for r in records:
        if r.get("_field") == field:
            v = r.get("_value")
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                values.append(float(v))
    return values


def _check_rules(
    values: List[float], cl: float, ucl: float, lcl: float
) -> List[Dict[str, Any]]:
    """对样本序列执行 8 判异准则，返回命中规则列表（按最新优先）。

    Args:
        values: 时间正序样本序列
        cl / ucl / lcl: 中心线与控制限

    Returns:
        [{"rule_index": int, "alarm_type": str, "severity": str,
          "actual_value": float, "limit_value": float, "detail": str}, ...]
    """
    hits: List[Dict[str, Any]] = []
    n = len(values)
    if n < 2:
        return hits

    sigma = (ucl - cl) / 3.0 if ucl > cl else 0.0
    if sigma <= 0:
        return hits

    latest = values[-1]
    z = (latest - cl) / sigma

    # ── 规则 1: 单点超出 3σ ──
    if latest > ucl:
        hits.append({
            "rule_index": 1, "alarm_type": "beyond_ucl", "severity": "severe",
            "actual_value": latest, "limit_value": ucl,
            "detail": RULE_DESCRIPTIONS["beyond_ucl"],
        })
    elif latest < lcl:
        hits.append({
            "rule_index": 1, "alarm_type": "beyond_lcl", "severity": "severe",
            "actual_value": latest, "limit_value": lcl,
            "detail": RULE_DESCRIPTIONS["beyond_lcl"],
        })

    # ── 规则 2: 连续 9 点同侧 ──
    if n >= 9:
        above_count = 0
        below_count = 0
        for v in reversed(values[-9:]):
            if v > cl:
                above_count += 1
            elif v < cl:
                below_count += 1
            else:
                break
        if above_count >= 9 or below_count >= 9:
            hits.append({
                "rule_index": 2, "alarm_type": "run_9", "severity": "major",
                "actual_value": latest, "limit_value": cl,
                "detail": RULE_DESCRIPTIONS["run_9"],
            })

    # ── 规则 3: 连续 6 点单调上升/下降 ──
    if n >= 6:
        tail = values[-6:]
        if all(tail[i] > tail[i - 1] for i in range(1, 6)):
            hits.append({
                "rule_index": 3, "alarm_type": "trend_6", "severity": "major",
                "actual_value": latest, "limit_value": None,
                "detail": RULE_DESCRIPTIONS["trend_6"] + "（上升）",
            })
        elif all(tail[i] < tail[i - 1] for i in range(1, 6)):
            hits.append({
                "rule_index": 3, "alarm_type": "trend_6", "severity": "major",
                "actual_value": latest, "limit_value": None,
                "detail": RULE_DESCRIPTIONS["trend_6"] + "（下降）",
            })

    # ── 规则 4: 连续 14 点交替上下 ──
    if n >= 14:
        tail = values[-14:]
        signs = [1 if tail[i] > cl else -1 for i in range(14)]
        alternating = all(signs[i] != signs[i - 1] for i in range(1, 14))
        if alternating:
            hits.append({
                "rule_index": 4, "alarm_type": "alternating_14", "severity": "warning",
                "actual_value": latest, "limit_value": None,
                "detail": RULE_DESCRIPTIONS["alternating_14"],
            })

    # ── 规则 5: 连续 3 点中 2 点落在同侧 2σ 以外 ──
    if n >= 3:
        tail = values[-3:]
        above_2s = sum(1 for v in tail if v > cl + 2 * sigma)
        below_2s = sum(1 for v in tail if v < cl - 2 * sigma)
        if above_2s >= 2 or below_2s >= 2:
            hits.append({
                "rule_index": 5, "alarm_type": "zone_a_2of3", "severity": "warning",
                "actual_value": latest, "limit_value": cl + 2 * sigma,
                "detail": RULE_DESCRIPTIONS["zone_a_2of3"],
            })

    # ── 规则 6: 连续 5 点中 4 点落在同侧 1σ 以外 ──
    if n >= 5:
        tail = values[-5:]
        above_1s = sum(1 for v in tail if v > cl + 1 * sigma)
        below_1s = sum(1 for v in tail if v < cl - 1 * sigma)
        if above_1s >= 4 or below_1s >= 4:
            hits.append({
                "rule_index": 6, "alarm_type": "zone_b_4of5", "severity": "warning",
                "actual_value": latest, "limit_value": cl + 1 * sigma,
                "detail": RULE_DESCRIPTIONS["zone_b_4of5"],
            })

    # ── 规则 7: 连续 15 点落在中心线 1σ 以内 ──
    if n >= 15:
        tail = values[-15:]
        hugging = all(cl - sigma < v < cl + sigma for v in tail)
        if hugging:
            hits.append({
                "rule_index": 7, "alarm_type": "hugging_center_15", "severity": "warning",
                "actual_value": latest, "limit_value": cl,
                "detail": RULE_DESCRIPTIONS["hugging_center_15"],
            })

    # ── 规则 8: 连续 8 点落在中心线两侧 1σ 以外 ──
    if n >= 8:
        tail = values[-8:]
        beyond_1s = all(v > cl + sigma or v < cl - sigma for v in tail)
        if beyond_1s:
            hits.append({
                "rule_index": 8, "alarm_type": "beyond_1sigma_8", "severity": "warning",
                "actual_value": latest, "limit_value": cl + sigma,
                "detail": RULE_DESCRIPTIONS["beyond_1sigma_8"],
            })

    return hits


def evaluate_device_parameter(
    device_id: str,
    metric_field: str,
    bucket: str,
    suppress_duplicates: bool = True,
) -> Dict[str, Any]:
    """对单个设备参数执行实时判异。

    Args:
        device_id: 设备/工位 ID
        metric_field: 指标字段名
        bucket: InfluxDB bucket
        suppress_duplicates: 相同 (device, field, alarm_type) 在最近 10 分钟
                             已告警过则跳过（去抖）

    Returns:
        {
            "device_id": ..., "metric_field": ...,
            "evaluated": bool, "has_control_limit": bool,
            "alarms": [alarm_dict, ...], "error": str|None,
        }
    """
    limit = quality_repo.get_latest_spc_control_limit(device_id, metric_field, bucket)
    if not limit:
        return {
            "device_id": device_id, "metric_field": metric_field,
            "evaluated": False, "has_control_limit": False,
            "alarms": [], "error": None,
        }

    query = get_seat_query(bucket)
    records = query.query_device_timerange(
        device_id, start=EVAL_WINDOW, fields=[metric_field], limit=MAX_POINTS
    )
    if records and isinstance(records[0], dict) and records[0].get("error"):
        raise RuntimeError(str(records[0]["error"]))

    values = _extract_values(records, metric_field)
    if len(values) < 2:
        return {
            "device_id": device_id, "metric_field": metric_field,
            "evaluated": False, "has_control_limit": True,
            "alarms": [], "error": f"窗口 {EVAL_WINDOW} 内样本不足",
        }

    hits = _check_rules(
        values,
        cl=float(limit["cl"]),
        ucl=float(limit["ucl"]),
        lcl=float(limit["lcl"]),
    )

    # 追加黄灯/红灯两级预警规则（与 WE8 并存，规则 index 9-12）
    sigma = (float(limit["ucl"]) - float(limit["cl"])) / 3.0
    hits.extend(
        check_tier_rules(values, cl=float(limit["cl"]), sigma=sigma)
    )

    alarms = []
    if suppress_duplicates and hits:
        # 查询最近 10 分钟内该设备参数已存在的同类告警（简单去抖）
        recent, _ = quality_repo.list_spc_alarms(
            device_id=device_id, start=_now_minus_minutes(10), page_size=50
        )
        recent_types = {(a["alarm_type"]) for a in recent}
        hits = [h for h in hits if h["alarm_type"] not in recent_types]

    for h in hits:
        event_id = quality_repo.create_spc_alarm({
            "device_id": device_id,
            "metric_field": metric_field,
            "bucket": bucket,
            "alarm_type": h["alarm_type"],
            "rule_index": h["rule_index"],
            "actual_value": h["actual_value"],
            "limit_value": h["limit_value"],
            "severity": h["severity"],
            "detail": h["detail"],
            "event_time": datetime.now(),
        })
        alarms.append({**h, "event_id": event_id})

    if alarms:
        logger.warning(
            "SPC 判异命中 | device=%s field=%s types=%s",
            device_id, metric_field, [a["alarm_type"] for a in alarms],
        )
    return {
        "device_id": device_id, "metric_field": metric_field,
        "evaluated": True, "has_control_limit": True,
        "alarms": alarms, "error": None,
    }


def batch_evaluate(
    specs: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """批量执行实时判异（调度器每分钟调用）。

    Args:
        specs: device_parameter_specifications 行列表（enabled=1）

    Returns:
        {"total": n, "evaluated": k, "alarm_count": n_alarms, "errors": [...]}
    """
    evaluated, alarm_count, errors = 0, 0, []
    for spec in specs:
        try:
            result = evaluate_device_parameter(
                spec["device_id"],
                spec["metric_field"],
                spec.get("bucket") or default_bucket(),
            )
            if result.get("evaluated"):
                evaluated += 1
                alarm_count += len(result.get("alarms", []))
        except Exception as e:  # noqa: BLE001
            logger.exception(
                "SPC 判异失败 | %s.%s", spec["device_id"], spec["metric_field"]
            )
            errors.append({
                "device_id": spec["device_id"],
                "metric_field": spec["metric_field"],
                "error": str(e),
            })
    return {"total": len(specs), "evaluated": evaluated, "alarm_count": alarm_count, "errors": errors}


def _now_minus_minutes(minutes: int) -> str:
    """返回 N 分钟前的 ISO 时间字符串（供告警去抖查询）。"""
    from datetime import timedelta

    return (datetime.now() - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
