# -*- coding: utf-8 -*-
"""jac_health_score —— 设备健康度可解释评分模型（health-v1）。

评分口径（0–100，越高越健康）::

    health = 0.60 × 阈值余量分
           + 0.25 × 趋势分
           + 0.15 × 故障窗口分

三个分项都是 0–100 的**可解释分**，最终分再加权汇总。模型只使用
``mes_equipment_health`` 已有的 current / threshold / 最近快照 / failure_window，
不把根因、置信度、维护窗口伪装成扣分项。

模块保持纯标准库，生成器（poc_demo_data）和服务层共用同一口径。
"""
from __future__ import annotations

import math
import re
from datetime import date
from typing import Any, Iterable, Sequence

MODEL_VERSION = "health-v1"

WEIGHTS = {"margin": 0.60, "trend": 0.25, "window": 0.15}

#: 阈值余量：ratio <= 0.4 满分，>= 1.8 零分
MARGIN_FULL_RATIO = 0.4
MARGIN_ZERO_RATIO = 1.8

#: 趋势：最近 14 个快照的 ratio 斜率；0.006/快照日为 0 分上界
TREND_WINDOW = 14
TREND_ZERO_SLOPE = 0.02
TREND_NEUTRAL_SCORE = 85.0

#: 窗口分：未处置窗口才扣分；已处置/暂不预警不扣分
WINDOW_SCORES = {
    "none": 100.0,
    "resolved": 100.0,
    "predictive": 80.0,
    "active": 60.0,
    "unknown": 85.0,
}

#: 统一分档（与 PdM 总览一致）
BANDS = (
    (85.0, "normal"),
    (70.0, "watch"),
    (55.0, "warning"),
    (float("-inf"), "fault"),
)

NO_ALERT = "暂不预警"
RESOLVED_PREFIX = "已处置"
RE_FW = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})\s*[~～\-—至]\s*(?:(\d{4})-)?(\d{2})-(\d{2})"
)
RE_RESOLVED = re.compile(r"已处置[^0-9]*(\d{2})-(\d{2})")


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def _text(value: Any) -> str:
    return str(value or "").strip()


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, float(value)))


def round1(value: float) -> float:
    """四舍五入到 1 位，避免 Python banker's rounding 与 MySQL 不一致。"""
    return math.floor(float(value) * 10 + 0.5 + 1e-9) / 10


def band_of(score: Any) -> str:
    """85/70/55 四档；未知分返回 unknown。"""
    n = _num(score)
    if n is None:
        return "unknown"
    for threshold, name in BANDS:
        if n >= threshold:
            return name
    return "fault"


def threshold_ratio(current: Any, threshold: Any) -> float | None:
    cur = _num(current)
    thr = _num(threshold)
    if cur is None or thr is None or thr <= 0:
        return None
    return cur / thr


def margin_score_from_ratio(ratio: Any) -> tuple[float, str]:
    """阈值余量分：ratio 越低越好。"""
    r = _num(ratio)
    if r is None:
        return TREND_NEUTRAL_SCORE, "unknown"
    if r <= MARGIN_FULL_RATIO:
        return 100.0, "healthy_margin"
    if r >= MARGIN_ZERO_RATIO:
        return 0.0, "over_threshold"
    score = 100.0 * (MARGIN_ZERO_RATIO - r) / (MARGIN_ZERO_RATIO - MARGIN_FULL_RATIO)
    return clamp(score), "degraded"


def linear_slope(values: Sequence[float]) -> float:
    """最小二乘斜率，x 为快照序号 0..n-1。"""
    ys = [float(x) for x in values if _num(x) is not None]
    n = len(ys)
    if n < 2:
        return 0.0
    xs = list(range(n))
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom <= 0:
        return 0.0
    return sum((xs[i] - mean_x) * (ys[i] - mean_y) for i in range(n)) / denom


def trend_score_from_series(ratios: Iterable[Any]) -> tuple[float, float, int, str]:
    """最近趋势分 → (score, slope, points, status)。"""
    vals = [float(x) for x in ratios if _num(x) is not None]
    vals = vals[-TREND_WINDOW:]
    n = len(vals)
    if n < 3:
        return TREND_NEUTRAL_SCORE, 0.0, n, "insufficient"
    slope = linear_slope(vals)
    if slope <= 0:
        return 100.0, slope, n, "flat_or_improving"
    score = clamp(100.0 * (1.0 - slope / TREND_ZERO_SLOPE))
    return score, slope, n, "rising"


def _as_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    text = _text(value)[:10]
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def parse_failure_window(raw: Any, asof: Any) -> dict[str, Any]:
    """解析 failure_window 文本，返回状态/起止日/是否预测型。"""
    text = _text(raw)
    asof_date = _as_date(asof) or date.today()
    out = {
        "raw": text, "state": "unknown", "start": None, "end": None,
        "days": None, "predictive": False,
    }
    if not text:
        return out
    if text == NO_ALERT or NO_ALERT in text:
        out["state"] = "none"
        return out
    if text.startswith(RESOLVED_PREFIX):
        out["state"] = "resolved"
        m = RE_RESOLVED.search(text)
        if m:
            try:
                out["start"] = date(asof_date.year, int(m.group(1)), int(m.group(2))).isoformat()
            except ValueError:
                pass
        return out
    m = RE_FW.search(text)
    if not m:
        return out
    try:
        start = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        end = date(int(m.group(4) or start.year), int(m.group(5)), int(m.group(6)))
        if end < start:
            end = date(end.year + 1, end.month, end.day)
    except ValueError:
        return out
    out.update({
        "state": "window",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "days": (end - start).days + 1,
        "predictive": start > asof_date,
    })
    return out


def window_state(raw: Any, asof: Any) -> tuple[str, dict[str, Any]]:
    """把窗口映射为评分状态：none/resolved/predictive/active/unknown。"""
    parsed = parse_failure_window(raw, asof)
    state = parsed["state"]
    if state == "window":
        start = _as_date(parsed.get("start"))
        end = _as_date(parsed.get("end"))
        current = _as_date(asof) or date.today()
        if start and start > current:
            return "predictive", parsed
        if end and end < current:
            # 文本没有写“已处置”，但预测窗口已过期：仍视为未闭环
            return "active", parsed
        return "active", parsed
    if state in ("none", "resolved"):
        return state, parsed
    return "unknown", parsed


def window_score_from_state(state: str) -> float:
    return float(WINDOW_SCORES.get(state, WINDOW_SCORES["unknown"]))


def score_snapshot(
    *,
    current: Any,
    threshold: Any,
    ratio_history: Sequence[Any] | None,
    failure_window: Any,
    asof: Any,
) -> dict[str, Any]:
    """计算一条健康快照的 health-v1 评分和可解释分项。

    Args:
        current/threshold: 当日退化指标与阈值。
        ratio_history: 该设备截至当日的 ratio 序列（含当前），用于趋势分。
        failure_window: 原始故障窗口文本。
        asof: 快照日期。
    """
    ratio = threshold_ratio(current, threshold)
    margin, margin_status = margin_score_from_ratio(ratio)
    series = list(ratio_history or [])
    if ratio is not None and (not series or _num(series[-1]) != ratio):
        series.append(ratio)
    trend, slope, points, trend_status = trend_score_from_series(series)
    state, parsed = window_state(failure_window, asof)
    window = window_score_from_state(state)

    # 先把分项四舍五入到 1 位，再算加权总分，保证落库后
    # health_score 与 score_margin/trend/window 的加权和可复算一致。
    margin_r = round1(margin)
    trend_r = round1(trend)
    window_r = round1(window)
    weighted = {
        "margin": margin_r * WEIGHTS["margin"],
        "trend": trend_r * WEIGHTS["trend"],
        "window": window_r * WEIGHTS["window"],
    }
    total = round1(clamp(sum(weighted.values())))
    return {
        "version": MODEL_VERSION,
        "weights": dict(WEIGHTS),
        "margin": {
            "score": margin_r,
            "ratio": round(ratio, 4) if ratio is not None else None,
            "weighted": round(weighted["margin"], 2),
            "status": margin_status,
        },
        "trend": {
            "score": trend_r,
            "slopePerDay": round(slope, 6),
            "points": points,
            "weighted": round(weighted["trend"], 2),
            "status": trend_status,
        },
        "window": {
            "score": window_r,
            "state": state,
            "weighted": round(weighted["window"], 2),
            "start": parsed.get("start"),
            "end": parsed.get("end"),
            "predictive": bool(parsed.get("predictive")),
        },
        "total": total,
        "band": band_of(total),
    }
