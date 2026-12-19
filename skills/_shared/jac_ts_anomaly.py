# -*- coding: utf-8 -*-
"""jac_ts_anomaly —— 设备时序异常检测算法库（纯计算，无 I/O）。

对应《江淮涂装车间设备与工序技术标准及指标规范手册》第 14 章：

* 五类异常：OOL 越限 / JIT 抖动 / AJIT 异常抖动 / OUT 野值 / CHR 慢性异常
* 算子：OP01 越限、OP02 变化率、OP03 滚动标准差、OP04 MADF/JI、
  OP05 稳健 Z、OP06 Hampel、OP07 双窗偏移、OP08 斜率、OP09 卡滞、
  OP10 缺失、OP11 CV、OP12 翻转率、OP13 驻留、OP14 相关（本期先不做 OP14）
* 关键约束：
  - 抖动/异常抖动/野值只用**原始读数**，禁止用降采样 AVG 序列；
  - 只统计 ``run_state=1``，启停瞬态由调用方剔除；
  - ``quality`` 不是好坏位（当前 ``quality=2`` 只表示 bearing_index 语义待确认），
    本模块不按 quality 过滤。
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

try:  # 包内相对导入
    from . import jac_paths, jac_stats
except ImportError:  # 技能脚本平铺导入
    import jac_paths  # type: ignore[no-redef]
    import jac_stats  # type: ignore[no-redef]

__all__ = [
    "RULES_FILE",
    "load_rules",
    "metric_of_column",
    "resolve_rules",
    "detect_series",
    "joint_grade",
    "format_payload",
]

RULES_FILE = jac_paths.conf_path("ts_anomaly_rules")


# ============================================================
# 配置
# ============================================================
@lru_cache(maxsize=4)
def _load_cached(path: str, mtime: float) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_rules(path: str | Path | None = None) -> dict[str, Any]:
    """读取阈值配置（按 mtime 缓存；文件缺失时返回空壳而不是抛错）。"""
    target = Path(path) if path else RULES_FILE
    if not target.exists():
        return {"_meta": {"missing": str(target)}, "defaults": {}, "column_metrics": {}}
    return _load_cached(str(target), target.stat().st_mtime)


def metric_of_column(column: str | None, rules: dict[str, Any] | None = None) -> str | None:
    """TDengine 列名 → 业务测点码（TMP/CUR/SPD/VIB/UNB/BRG/BRG_INDEX）。"""
    cfg = rules or load_rules()
    return (cfg.get("column_metrics") or {}).get(str(column or "").strip())


def _deep_merge(base: dict[str, Any], override: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def resolve_rules(
    metric: str,
    *,
    system_kind: str | None = None,
    device_uid: str | None = None,
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """默认值 → system_kind 覆盖 → 设备覆盖，返回最终配置。"""
    cfg = rules or load_rules()
    out = dict(((cfg.get("defaults") or {}).get(metric) or {}))
    sk = (system_kind or "").strip().upper()
    out = _deep_merge(out, ((cfg.get("system_kind_overrides") or {}).get(sk) or {}).get(metric))
    uid = (device_uid or "").strip()
    out = _deep_merge(out, ((cfg.get("device_overrides") or {}).get(uid) or {}).get(metric))
    out["metric"] = metric
    out["unit"] = out.get("unit") or ""
    return out


# ============================================================
# 基础统计
# ============================================================
def _floats(values: Sequence[Any]) -> list[float]:
    out: list[float] = []
    for v in values:
        if v is None:
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if math.isnan(f) or math.isinf(f):
            continue
        out.append(f)
    return out


def _median(values: Sequence[float]) -> float | None:
    vals = sorted(v for v in values if v is not None)
    n = len(vals)
    if not n:
        return None
    mid = n // 2
    return vals[mid] if n % 2 else (vals[mid - 1] + vals[mid]) / 2.0


def _mad(values: Sequence[float], med: float | None = None) -> float | None:
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    center = med if med is not None else _median(vals)
    if center is None:
        return None
    return _median([abs(v - center) for v in vals])


def _quantile(values: Sequence[float], p: float) -> float | None:
    vals = sorted(v for v in values if v is not None)
    n = len(vals)
    if not n:
        return None
    if n == 1:
        return vals[0]
    idx = (n - 1) * p
    lo, hi = math.floor(idx), math.ceil(idx)
    if lo == hi:
        return vals[lo]
    return vals[lo] + (vals[hi] - vals[lo]) * (idx - lo)


def _rolling_std(values: Sequence[float], window: int) -> list[float | None]:
    """前缀和滚动标准差（O(n)），窗口不足时为 None。"""
    n = len(values)
    w = max(1, int(window))
    out: list[float | None] = [None] * n
    if n < w:
        return out
    s = 0.0
    s2 = 0.0
    for i, v in enumerate(values):
        s += v
        s2 += v * v
        if i >= w:
            old = values[i - w]
            s -= old
            s2 -= old * old
        if i >= w - 1:
            mean = s / w
            var = (s2 - w * mean * mean) / (w - 1) if w > 1 else 0.0
            out[i] = math.sqrt(max(var, 0.0))
    return out


def _rolling_madf(values: Sequence[float], window: int) -> list[float | None]:
    """平均绝对一阶差分（OP04）。"""
    n = len(values)
    w = max(2, int(window))
    out: list[float | None] = [None] * n
    diffs = [abs(values[i] - values[i - 1]) for i in range(1, n)]
    for i in range(w - 1, n):
        seg = diffs[i - w + 1:i]
        if seg:
            out[i] = sum(seg) / len(seg)
    return out


def _flip_rate(values: Sequence[float], window: int) -> list[float | None]:
    """一阶差分符号反转率（OP12）。"""
    n = len(values)
    w = max(3, int(window))
    out: list[float | None] = [None] * n
    if n < 3:
        return out
    signs: list[int] = []
    for i in range(1, n):
        d = values[i] - values[i - 1]
        signs.append(1 if d > 0 else (-1 if d < 0 else 0))
    for i in range(w - 1, n):
        seg = signs[max(0, i - w + 1):i]
        nonzero = [s for s in seg if s]
        if len(nonzero) < 2:
            out[i] = 0.0
        else:
            flips = sum(1 for a, b in zip(nonzero, nonzero[1:]) if a != b)
            out[i] = flips / (len(nonzero) - 1)
    return out


def _safe_div(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or b == 0:
        return None
    return a / b


def _minutes_between(a_ms: int | None, b_ms: int | None) -> float | None:
    if a_ms is None or b_ms is None:
        return None
    return round((b_ms - a_ms) / 60000.0, 1)


# ============================================================
# 分段工具
# ============================================================
def _runs(mask: Sequence[bool]) -> list[tuple[int, int]]:
    """连续 True 的 [start, end] 闭区间列表。"""
    out: list[tuple[int, int]] = []
    start = None
    for i, flag in enumerate(mask):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            out.append((start, i - 1))
            start = None
    if start is not None:
        out.append((start, len(mask) - 1))
    return out


def _merge_runs(runs: list[tuple[int, int]], gap: int = 0) -> list[tuple[int, int]]:
    """合并间隔 ≤ gap 的连续区间（抖动窗口常因正弦过零短暂回落）。"""
    if not runs:
        return []
    merged = [list(runs[0])]
    for a, b in runs[1:]:
        if a - merged[-1][1] - 1 <= gap:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def _seg(
    *,
    stype: str,
    times: Sequence[int],
    values: Sequence[float],
    start_i: int,
    end_i: int,
    level: str,
    rule_code: str,
    detail: str,
) -> dict[str, Any]:
    seg_vals = values[start_i:end_i + 1]
    seg_times = times[start_i:end_i + 1]
    stats = jac_stats.describe(seg_vals)
    return {
        "type": stype,
        "startMs": seg_times[0] if seg_times else None,
        "endMs": seg_times[-1] if seg_times else None,
        "minutes": _minutes_between(seg_times[0], seg_times[-1]) if seg_times else None,
        "n": len(seg_vals),
        "mean": stats.get("mean"),
        "sigma": stats.get("sigma_overall"),
        "min": stats.get("min"),
        "max": stats.get("max"),
        "peak": max(seg_vals) if seg_vals else None,
        "level": level,
        "ruleCode": rule_code,
        "detail": detail,
    }


# ============================================================
# 检测器
# ============================================================
def _limit_points(
    times: Sequence[int],
    values: Sequence[float],
    cfg: dict[str, Any],
    baseline_median: float | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    lim = cfg.get("limit") or {}
    if lim.get("enabled") is False:
        return [], []
    mode = (lim.get("mode") or "absolute").lower()
    if mode == "relative":
        base = baseline_median if baseline_median not in (None, 0) else None
        if base is None:
            return [], []
        high = base * float(lim.get("high")) if lim.get("high") is not None else None
        stop = base * float(lim.get("stop")) if lim.get("stop") is not None else None
        low = base * float(lim.get("low")) if lim.get("low") is not None else None
        stop_low = base * float(lim.get("stop_low")) if lim.get("stop_low") is not None else None
    else:
        high = lim.get("high")
        stop = lim.get("stop")
        low = lim.get("low")
        stop_low = lim.get("stop_low")

    points: list[dict[str, Any]] = []
    high_mask: list[bool] = []
    low_mask: list[bool] = []
    high_level = lim.get("high_level") or "红灯"
    low_level = lim.get("low_level") or "判异"
    for t, v in zip(times, values):
        hi_flag = high is not None and v >= float(high)
        lo_flag = low is not None and v <= float(low)
        high_mask.append(hi_flag)
        low_mask.append(lo_flag)
        if hi_flag:
            level = (lim.get("stop_level") or "红灯") if (stop is not None and v >= float(stop)) else high_level
            points.append({
                "tsMs": t, "value": round(v, 4), "type": "limit_high",
                "level": level, "ruleCode": "TS-LIMIT-HIGH", "direction": "high",
                "threshold": round(float(stop if (stop is not None and v >= float(stop)) else high), 4),
            })
        if lo_flag:
            level = (lim.get("stop_low_level") or "红灯") if (stop_low is not None and v <= float(stop_low)) else low_level
            points.append({
                "tsMs": t, "value": round(v, 4), "type": "limit_low",
                "level": level, "ruleCode": "TS-LIMIT-LOW", "direction": "low",
                "threshold": round(float(stop_low if (stop_low is not None and v <= float(stop_low)) else low), 4),
            })

    dwell = max(1, int(lim.get("dwell_min") or 1))
    # 按实际采样间隔换算 dwell 点数：60s → 10 点；小时聚合 → 1 点。
    # 不换算会把「持续 10 分钟」误当成「持续 10 个点」，长窗口/小时数据永不触发。
    _gaps = [times[i] - times[i - 1] for i in range(1, len(times)) if times[i] > times[i - 1]]
    _gap_ms = _median(_gaps) or 60_000
    dwell_points = max(1, int(math.ceil(dwell * 60_000.0 / _gap_ms)))
    segments: list[dict[str, Any]] = []
    for mask, stype, level, rule in (
        (high_mask, "limit_high", high_level, "TS-LIMIT-HIGH"),
        (low_mask, "limit_low", low_level, "TS-LIMIT-LOW"),
    ):
        for a, b in _runs(mask):
            if b - a + 1 < dwell_points:
                continue
            segments.append(_seg(
                stype=stype, times=times, values=values, start_i=a, end_i=b,
                level=level, rule_code=rule,
                detail=f"{'高于上限' if stype == 'limit_high' else '低于下限'}持续 {b - a + 1} 个采样点（≥{dwell_points}）",
            ))
    return points, segments


def _outlier_points(
    times: Sequence[int],
    values: Sequence[float],
    cfg: dict[str, Any],
    baseline_median: float | None,
    baseline_mad: float | None,
    baseline_sigma: float | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    out_cfg = cfg.get("outlier") or {}
    if out_cfg.get("enabled") is False:
        return [], []
    z_limit = float(out_cfg.get("robust_z") or 3.5)
    hampel_k = float(out_cfg.get("hampel_k") or 3.0)
    hampel_w = max(3, int(out_cfg.get("hampel_points") or 7))
    abs_jump = float(out_cfg.get("abs_jump") or 0.0)
    abs_jump_rel = float(out_cfg.get("abs_jump_rel") or 0.0)
    level = out_cfg.get("level") or "预警"

    med = baseline_median if baseline_median is not None else _median(values)
    mad = baseline_mad if baseline_mad is not None else _mad(values, med)
    sigma = baseline_sigma or (mad * 1.4826 if mad else None)
    if not sigma or sigma <= 0:
        return [], []
    jump_threshold = abs_jump or (abs_jump_rel * abs(med) if med else 0.0)

    points: list[dict[str, Any]] = []
    mask: list[bool] = []
    n = len(values)
    for i, (t, v) in enumerate(zip(times, values)):
        rz = (v - med) / (1.4826 * mad) if mad and mad > 0 else 0.0
        # Hampel 邻域
        lo, hi = max(0, i - hampel_w // 2), min(n, i + hampel_w // 2 + 1)
        neigh = values[lo:hi]
        nmed = _median(neigh)
        nmad = _mad(neigh, nmed)
        hflag = bool(nmed is not None and nmad and nmad > 0 and abs(v - nmed) > hampel_k * 1.4826 * nmad)
        zflag = abs(rz) > z_limit
        jflag = bool(jump_threshold and abs(v - med) > jump_threshold)
        # robustZ 必须成立：Hampel 邻域在低方差窗口会因单点抖动误报，
        # 仅靠 hflag+jflag 组合会把正常噪声判成野值。zflag 之外再要一个旁证。
        hit = zflag and (hflag or jflag)
        mask.append(hit)
        if hit:
            points.append({
                "tsMs": t, "value": round(v, 4), "type": "outlier",
                "level": level, "ruleCode": "TS-OUTLIER", "direction": "high" if v >= med else "low",
                "z": round((v - med) / (3 * sigma), 3) if sigma else None,
                "robustZ": round(rz, 2), "threshold": round(float(z_limit), 2),
            })

    # 连续 3 点及以上 → 判真实突变（shift），从野值里剔除
    shift_segments: list[dict[str, Any]] = []
    for a, b in _runs(mask):
        if b - a + 1 >= 3:
            shift_segments.append(_seg(
                stype="shift", times=times, values=values, start_i=a, end_i=b,
                level="判异", rule_code="TS-SHIFT",
                detail=f"连续 {b - a + 1} 点同向偏离，判真实突变而非单点野值",
            ))
    shift_idx = set()
    for a, b in _runs(mask):
        if b - a + 1 >= 3:
            shift_idx.update(range(a, b + 1))
    points = [p for p in points if p["tsMs"] not in {times[i] for i in shift_idx}]
    return points, shift_segments


def _jitter_segments(
    times: Sequence[int],
    values: Sequence[float],
    cfg: dict[str, Any],
    baseline_median: float | None,
    baseline_values: Sequence[float] | None = None,
) -> list[dict[str, Any]]:
    jc = cfg.get("jitter") or {}
    if jc.get("enabled") is False:
        return []
    w = max(3, int(jc.get("window_points") or 5))
    if len(values) < w + 1:
        return []
    rsts = _rolling_std(values, w)
    madf = _rolling_madf(values, w)
    fr = _flip_rate(values, w)
    base_madf = None
    if baseline_values and len(baseline_values) >= w + 1:
        base_madf = _median([x for x in _rolling_madf(baseline_values, w) if x is not None])
    if not base_madf:
        base_madf = _median([x for x in madf if x is not None])
    ji_th = float(jc.get("ji") or 2.0)
    rsts_abs = float(jc.get("rsts_abs") or 0.0)
    rsts_rel = float(jc.get("rsts_rel") or 0.0)
    rsts_th = rsts_abs or (rsts_rel * abs(baseline_median) if baseline_median else 0.0)
    fr_th = float(jc.get("fr") or 0.30)
    persist = max(1, int(jc.get("persist_points") or 3))
    level = jc.get("level") or "预警"

    mask: list[bool] = []
    for i in range(len(values)):
        r = rsts[i]
        m = madf[i]
        f = fr[i]
        if r is None or m is None:
            mask.append(False)
            continue
        ji = (m / base_madf) if base_madf else 1.0
        # JI 是主判据；FR 只作为 JI 已抬升时的辅助证据。
        # 纯白噪声的 FR 约 0.5，若允许 FR 单独成立，会把所有正常测点判成抖动。
        amp_ok = (rsts_th == 0 or r >= rsts_th * 0.5)
        hit = (ji >= ji_th) and (amp_ok or (f is not None and f >= fr_th))
        mask.append(hit)

    segments: list[dict[str, Any]] = []
    for a, b in _merge_runs(_runs(mask), gap=max(1, w)):
        # 窗口索引到点的映射：窗口 i 覆盖 i-w+1..i
        start_i = max(0, a - w + 1)
        end_i = b
        if end_i - start_i + 1 < persist:
            continue
        seg = _seg(
            stype="jitter", times=times, values=values, start_i=start_i, end_i=end_i,
            level=level, rule_code="TS-JITTER",
            detail=f"滚动波动持续 {end_i - start_i + 1} 点，JI/FR 超阈值（窗 {w} 点）",
        )
        _ratios = [(madf[i] or 0) / base_madf for i in range(a, b + 1) if madf[i] is not None]
        seg["jitterIndex"] = round(max(_ratios), 2) if base_madf and _ratios else None
        seg["flipRate"] = round(max((fr[i] or 0) for i in range(a, b + 1)), 3) if b >= a else None
        segments.append(seg)
    return segments


def _ajit_segments(
    times: Sequence[int],
    values: Sequence[float],
    cfg: dict[str, Any],
    baseline_median: float | None,
    baseline_sigma: float | None,
) -> list[dict[str, Any]]:
    ac = cfg.get("ajit") or {}
    if ac.get("enabled") is False:
        return []
    short = max(2, int(ac.get("short_points") or 3))
    if len(values) < short * 2:
        return []
    short_std = _rolling_std(values, short)
    long_sigma = baseline_sigma
    if not long_sigma:
        long_window = min(len(values), max(short * 10, int(ac.get("long_points") or 1440)))
        long_std = _rolling_std(values, long_window)
        long_sigma = _median([x for x in long_std if x is not None])
    k_aji = float(ac.get("k_aji") or 3.0)
    a_min = float(ac.get("a_min") or 0.0)
    a_min_rel = float(ac.get("a_min_rel") or 0.0)
    amp_min = a_min or (a_min_rel * abs(baseline_median) if baseline_median else 0.0)
    min_windows = max(1, int(ac.get("min_windows") or 3))
    level = ac.get("level") or "判异"

    mask: list[bool] = []
    amp_gate = max(amp_min, 0.5 * (baseline_sigma or 0.0))
    need_n = max(2, short // 2 + 1)
    for i, s in enumerate(short_std):
        if s is None or not long_sigma or long_sigma <= 0:
            mask.append(False)
            continue
        aji = s / long_sigma
        win = values[max(0, i - short + 1):i + 1]
        dev_n = sum(1 for x in win if abs(x - (baseline_median or 0.0)) >= amp_gate)
        mask.append(aji >= k_aji and s >= amp_min and dev_n >= need_n)

    segments: list[dict[str, Any]] = []
    for a, b in _merge_runs(_runs(mask), gap=max(1, short)):
        if b - a + 1 < min_windows:
            continue
        start_i = max(0, a - short + 1)
        end_i = b
        seg = _seg(
            stype="abnormal_jitter", times=times, values=values, start_i=start_i, end_i=end_i,
            level=level, rule_code="TS-JITTER-ABN",
            detail=f"短窗波动相对长窗基线放大 ≥{k_aji:g} 倍，持续 {b - a + 1} 个窗口",
        )
        seg["aji"] = round(max((short_std[i] or 0) / long_sigma for i in range(a, b + 1)), 2) if long_sigma else None
        segments.append(seg)
    return segments


def _drift_segments(
    times: Sequence[int],
    values: Sequence[float],
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    dc = cfg.get("drift") or {}
    if dc.get("enabled") is False:
        return []
    w = max(10, int(dc.get("window_points") or 1440))
    if len(values) < w:
        return []
    slope_th = float(dc.get("slope_per_hour") or 0.0)
    min_r2 = float(dc.get("min_r2") or 0.0)
    level = dc.get("level") or "判异"
    segments: list[dict[str, Any]] = []
    step = w
    for start in range(0, len(values) - w + 1, step):
        end = start + w - 1
        seg_vals = values[start:end + 1]
        seg_times = times[start:end + 1]
        hours = max((seg_times[-1] - seg_times[0]) / 3600000.0, 1e-9)
        xs = [ (t - seg_times[0]) / 3600000.0 for t in seg_times ]
        fit = jac_stats.linear_fit(xs, seg_vals)
        slope = fit.get("slope")
        r2 = fit.get("r2") or 0.0
        if slope is None or abs(slope) < slope_th or r2 < min_r2:
            continue
        seg = _seg(
            stype="drift", times=times, values=values, start_i=start, end_i=end,
            level=level, rule_code="TS-DRIFT",
            detail=f"窗口 {hours:.1f} h 拟合斜率 {slope:.4g}/h（阈值 ±{slope_th:g}），R²={r2:.2f}",
        )
        seg["slopePerHour"] = round(slope, 5)
        seg["r2"] = round(r2, 3)
        segments.append(seg)
    return segments


def _stuck_segments(
    times: Sequence[int],
    values: Sequence[float],
    cfg: dict[str, Any],
    baseline_sigma: float | None = None,
) -> list[dict[str, Any]]:
    sc = cfg.get("stuck") or {}
    if sc.get("enabled") is False:
        return []
    # 基线本身就是常量时（合成/单值），无法区分“死值”和“真实恒定”，不判卡滞
    if not baseline_sigma or baseline_sigma <= 1e-9:
        return []
    w = max(3, int(sc.get("points") or 30))
    spread_th = float(sc.get("spread") or 0.0)
    level = sc.get("level") or "预警"
    if len(values) < w:
        return []
    mask = [False] * len(values)
    for i in range(w - 1, len(values)):
        seg = values[i - w + 1:i + 1]
        if max(seg) - min(seg) <= spread_th:
            mask[i] = True
    segments: list[dict[str, Any]] = []
    for a, b in _runs(mask):
        start_i = max(0, a - w + 1)
        end_i = b
        seg = _seg(
            stype="stuck", times=times, values=values, start_i=start_i, end_i=end_i,
            level=level, rule_code="TS-STUCK",
            detail=f"连续 {end_i - start_i + 1} 点极差 ≤ {spread_th:g}，疑似卡滞/死值",
        )
        segments.append(seg)
    return segments


def _missing_segments(
    times: Sequence[int],
    values: Sequence[float],
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    mc = cfg.get("missing") or {}
    if mc.get("enabled") is False:
        return []
    if len(times) < 3:
        return []
    diffs = [(times[i] - times[i - 1]) for i in range(1, len(times))]
    expected = _median(diffs) or 0
    gap_factor = float(mc.get("gap_factor") or 3.0)
    level = mc.get("level") or "预警"
    segments: list[dict[str, Any]] = []
    if expected > 0:
        for i, d in enumerate(diffs, start=1):
            if d > expected * gap_factor:
                segments.append({
                    "type": "missing",
                    "startMs": times[i - 1],
                    "endMs": times[i],
                    "minutes": round(d / 60000.0, 1),
                    "n": max(0, int(round(d / expected)) - 1),
                    "mean": None, "sigma": None, "min": None, "max": None, "peak": None,
                    "level": level, "ruleCode": "TS-MISSING",
                    "detail": f"采样间隔 {d / 60000.0:.1f} min > {gap_factor:g}× 中位间隔 {expected / 60000.0:.1f} min",
                })
    # 整窗缺失率
    max_missing = float(mc.get("max_missing_pct") or 100.0)
    if expected > 0:
        span = times[-1] - times[0]
        expected_n = int(round(span / expected)) + 1 if span > 0 else len(times)
        missing_pct = max(0.0, (expected_n - len(times)) / expected_n * 100.0) if expected_n else 0.0
        if missing_pct > max_missing:
            segments.append({
                "type": "missing", "startMs": times[0], "endMs": times[-1],
                "minutes": round(span / 60000.0, 1), "n": max(0, expected_n - len(times)),
                "mean": None, "sigma": None, "min": None, "max": None, "peak": None,
                "level": level, "ruleCode": "TS-MISSING",
                "detail": f"窗口缺失率 {missing_pct:.1f}% > {max_missing:g}%",
            })
    return segments


# ============================================================
# 主入口
# ============================================================
def detect_series(
    times_ms: Sequence[int],
    values: Sequence[float],
    *,
    metric: str,
    rules: dict[str, Any] | None = None,
    baseline_values: Sequence[float] | None = None,
    system_kind: str | None = None,
    device_uid: str | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """对单条时序做完整检测。

    Args:
        times_ms: 毫秒时间戳，升序。
        values: 与 times_ms 等长的实测值。
        metric: TMP/CUR/SPD/VIB/UNB/BRG/BRG_INDEX。
        baseline_values: 基线窗口的值（未给则用当前窗口自身，并在 notes 中说明）。
        system_kind: OVEN/PRETREAT/TREAT/...，用于阈值覆盖。
        device_uid: 设备 uid，用于设备级覆盖。
        options: 可覆盖 methods/自定义阈值（当前支持 methods）。

    Returns:
        ``{metric, unit, n, baseline, points, segments, summary, detectors, notes}``
    """
    cfg = resolve_rules(metric, system_kind=system_kind, device_uid=device_uid, rules=rules)
    _opts = options or {}
    # 显式传空列表 = 不做任何检测；只有未传（None）才落默认方法集。
    methods = set(_opts["methods"]) if _opts.get("methods") is not None else set(
        ["limit", "jitter", "ajit", "outlier", "drift", "stuck", "missing"])
    base_values = _floats(baseline_values if baseline_values is not None else values)
    vals = _floats(values)
    # times/values 对齐：仅保留有限值
    pairs = [(int(t), float(v)) for t, v in zip(times_ms, values)
             if v is not None and math.isfinite(float(v))]
    pairs.sort(key=lambda x: x[0])
    t = [p[0] for p in pairs]
    v = [p[1] for p in pairs]

    bstats = jac_stats.describe(base_values)
    bmed = _median(base_values)
    bmad = _mad(base_values, bmed)
    bsigma = bstats.get("sigma_overall") or bstats.get("sigma")
    min_samples = int(cfg.get("min_samples") or 30)
    insufficient = len(v) < min_samples
    notes: list[str] = []
    if baseline_values is None:
        notes.append("未提供独立基线窗口，本次以当前窗口自身作为基线（相对结论，不用于长期能力/标定）。")
    if insufficient:
        notes.append(f"有效样本 {len(v)} < min_samples={min_samples}，只返回描述统计，不判定异常。")

    points: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []

    if not insufficient:
        if "limit" in methods:
            p, s = _limit_points(t, v, cfg, bmed)
            points += p
            segments += s
        if "outlier" in methods:
            p, s = _outlier_points(t, v, cfg, bmed, bmad, bsigma)
            points += p
            segments += s
        if "jitter" in methods:
            segments += _jitter_segments(t, v, cfg, bmed, base_values)
        if "ajit" in methods:
            segments += _ajit_segments(t, v, cfg, bmed, bsigma)
        if "drift" in methods:
            segments += _drift_segments(t, v, cfg)
        if "stuck" in methods:
            segments += _stuck_segments(t, v, cfg, bsigma)
        if "missing" in methods:
            segments += _missing_segments(t, v, cfg)

    # 去重 + 排序
    seen = set()
    uniq_segments: list[dict[str, Any]] = []
    for s in sorted(segments, key=lambda x: (x.get("startMs") or 0, x.get("type") or "")):
        key = (s.get("type"), s.get("startMs"), s.get("endMs"), s.get("ruleCode"))
        if key not in seen:
            seen.add(key)
            uniq_segments.append(s)
    segments = uniq_segments
    points.sort(key=lambda x: x.get("tsMs") or 0)

    counts = {
        "limitPoints": sum(1 for p in points if str(p.get("type", "")).startswith("limit")),
        "outliers": sum(1 for p in points if p.get("type") == "outlier"),
        "limitSegments": sum(1 for s in segments if str(s.get("type", "")).startswith("limit")),
        "jitterSegments": sum(1 for s in segments if s.get("type") == "jitter"),
        "abnormalJitterSegments": sum(1 for s in segments if s.get("type") == "abnormal_jitter"),
        "driftSegments": sum(1 for s in segments if s.get("type") == "drift"),
        "stuckSegments": sum(1 for s in segments if s.get("type") == "stuck"),
        "missingSegments": sum(1 for s in segments if s.get("type") == "missing"),
        "shiftSegments": sum(1 for s in segments if s.get("type") == "shift"),
    }
    red = any(p.get("level") == "红灯" for p in points) or \
        any(s.get("level") == "红灯" for s in segments)
    warn = bool(segments or points)
    if insufficient:
        verdict = "insufficient"
    elif red:
        verdict = "abnormal"
    elif warn:
        verdict = "warning"
    else:
        verdict = "normal"

    return {
        "metric": metric,
        "unit": cfg.get("unit") or "",
        "n": len(v),
        "baseline": {
            "n": bstats.get("n"),
            "mean": bstats.get("mean"),
            "sigma": bstats.get("sigma"),
            "sigmaOverall": bstats.get("sigma_overall"),
            "median": bmed,
            "mad": bmad,
            "p95": bstats.get("p95"),
            "min": bstats.get("min"),
            "max": bstats.get("max"),
            "source": "provided" if baseline_values is not None else "self",
        },
        "points": points,
        "segments": segments,
        "summary": {
            "n": len(v),
            "effectiveN": len(v),
            "counts": counts,
            "verdict": verdict,
            "insufficient": insufficient,
            "minSamples": min_samples,
        },
        "detectors": {
            "limit": cfg.get("limit"),
            "jitter": cfg.get("jitter"),
            "ajit": cfg.get("ajit"),
            "outlier": cfg.get("outlier"),
            "drift": cfg.get("drift"),
            "stuck": cfg.get("stuck"),
            "missing": cfg.get("missing"),
        },
        "notes": notes,
    }


# ============================================================
# 多测点联合判级
# ============================================================
_LEVEL_ORDER = {"预警": 1, "判异": 2, "红灯": 3}


def _at_least(level: str, target: str) -> str:
    return level if _LEVEL_ORDER.get(level, 0) >= _LEVEL_ORDER.get(target, 0) else target


def joint_grade(findings: Sequence[dict[str, Any]], rules: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """按设备把多个测点的命中做联合判级。

    每个 finding 需带 ``payload.entity`` 与 ``payload.metric``；返回同长度列表，
    但不复制对象（就地升级 level 并写 ``payload.joint``）。
    """
    cfg = rules or load_rules()
    jg = cfg.get("joint_grading") or {}
    pairs = jg.get("pairs") or []
    levels = jg.get("levels") or {"1": "预警", "2": "判异", "3": "红灯"}
    by_entity: dict[str, list[dict[str, Any]]] = {}
    for f in findings:
        payload = f.get("payload") or {}
        entity = str(payload.get("entity") or "").strip()
        if entity:
            by_entity.setdefault(entity, []).append(f)

    for entity, items in by_entity.items():
        hits = {}
        for f in items:
            payload = f.get("payload") or {}
            metric = str(payload.get("metric") or "").upper()
            direction = str(payload.get("direction") or "").lower()
            if metric:
                hits.setdefault(metric, set()).add(direction or "high")
        matched: list[str] = []
        for pair in pairs:
            metrics = [str(m).upper() for m in pair.get("metrics") or []]
            direction = str(pair.get("direction") or "high").lower()
            if not all(any(direction in hits.get(m, set()) or "jitter" in hits.get(m, set())
                           or "outlier" in hits.get(m, set()) for m in [metric])
                       for metric in metrics):
                continue
            if all(m in hits for m in metrics):
                matched.append(str(pair.get("meaning") or "+".join(metrics)))
        level = None
        if len(hits) >= 3:
            level = levels.get("3", "红灯")
        elif matched and len(hits) >= 2:
            level = levels.get("2", "判异")
        elif len(hits) == 1:
            level = levels.get("1", "预警")
        if level:
            for f in items:
                f["level"] = _at_least(str(f.get("level") or "预警"), level)
                payload = f.setdefault("payload", {})
                payload["joint"] = {"metrics": sorted(hits), "pairs": matched, "level": level}
    return list(findings)


def format_payload(payload: dict[str, Any], *, fmt_time: Any = None) -> dict[str, Any]:
    """把算法返回的 ms 时间戳补上人读字段（服务层用）。"""
    if fmt_time is None:
        return payload

    def _fmt(ms: Any) -> str | None:
        if ms is None:
            return None
        try:
            return fmt_time(ms)
        except Exception:  # noqa: BLE001
            return None

    for p in payload.get("points") or []:
        p["time"] = _fmt(p.get("tsMs"))
    for s in payload.get("segments") or []:
        s["start"] = _fmt(s.get("startMs"))
        s["end"] = _fmt(s.get("endMs"))
    return payload
