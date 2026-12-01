# -*- coding: utf-8 -*-
"""jac_stats —— 统计与 SPC 工具（纯计算，无 I/O）。

为什么 Cpk 的 σ 要与总体 σ 分开
    ``sigma_within`` 用移动极差估计（I-MR 控制图的常规做法），只反映
    **相邻件之间**的波动；``sigma_overall`` 是普通样本标准差，含组间漂移。
    两者差距大 = 班次/批次之间存在系统性偏移，这时控制图"受控"、
    但实际客户感受到的超差率远高于 Cpk 预测值。

SPC 判异规则（Nelson R1–R8）
    只报"命中"而不报"未命中"，因为未命中是默认状态。
    ``SKIP`` 与"正常"必须区分：样本不足时返回 ``status="insufficient"``，
    **不能**当成受控 —— 那会把没测到的问题说成没问题。
"""
from __future__ import annotations

import math
import random
from typing import Any, Iterable, Sequence

__all__ = [
    "describe", "sigma_within", "cpk_from_limits", "spc_rules", "SPC_RULE_TEXT",
    "pearson", "linear_fit", "bootstrap_ci", "trend_direction", "histogram",
]

_D2_N2 = 1.128  # 移动极差 (n=2) 的 d2 常数


def _as_floats(values: Iterable[Any]) -> list[float]:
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


def sigma_within(values: Sequence[float]) -> float | None:
    """用移动极差估计组内标准差（I-MR 图口径）。"""
    vals = _as_floats(values)
    if len(vals) < 2:
        return None
    diffs = [abs(vals[i] - vals[i - 1]) for i in range(1, len(vals))]
    mr_bar = sum(diffs) / len(diffs)
    return mr_bar / _D2_N2


def describe(values: Sequence[float]) -> dict[str, Any]:
    """描述性统计 + 两种 sigma。

    Returns:
        ``{n, mean, sigma, sigma_overall, min, max, median, p95, cv, ...}``
        ``sigma`` 是组内（移动极差）口径，Cpk 用它；
        ``sigma_overall`` 是整体口径，Ppk 用它。
    """
    vals = sorted(_as_floats(values))
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": None, "sigma": None, "sigma_overall": None,
                "min": None, "max": None, "median": None, "p95": None, "cv": None}
    mean = sum(vals) / n
    var = sum((x - mean) ** 2 for x in vals) / (n - 1) if n > 1 else 0.0
    sigma_overall = math.sqrt(var) if var > 0 else None
    sw = sigma_within(values) or sigma_overall

    def _pct(p: float) -> float:
        if n == 1:
            return vals[0]
        idx = (n - 1) * p
        lo, hi = math.floor(idx), math.ceil(idx)
        if lo == hi:
            return vals[lo]
        return vals[lo] + (vals[hi] - vals[lo]) * (idx - lo)

    return {
        "n": n,
        "mean": round(mean, 4),
        "sigma": round(sw, 4) if sw else None,
        "sigma_overall": round(sigma_overall, 4) if sigma_overall else None,
        "min": round(vals[0], 4),
        "max": round(vals[-1], 4),
        "median": round(_pct(0.5), 4),
        "p95": round(_pct(0.95), 4),
        "p99": round(_pct(0.99), 4),
        "range": round(vals[-1] - vals[0], 4),
        "cv": round(sigma_overall / mean * 100, 2) if (sigma_overall and mean) else None,
    }


def cpk_from_limits(values: Sequence[float], lsl: float, usl: float) -> dict[str, Any]:
    """**仅供 jac_specs 内部使用**的裸计算。

    ⚠ 调用方必须保证 lsl/usl 来自 ``mes_process_route``，
    **不是**从 values 自己推出来的。要算能力指数请用 ``jac_specs.capability()``。
    """
    stats = describe(values)
    if not stats["n"] or not stats["sigma"]:
        return {"cpk": None, "reason": "样本不足或波动为零"}
    mean, s = stats["mean"], stats["sigma"]
    cpl = (mean - lsl) / (3 * s)
    cpu = (usl - mean) / (3 * s)
    return {
        "n": stats["n"], "mean": mean, "sigma": s,
        "cp": round((usl - lsl) / (6 * s), 3),
        "cpl": round(cpl, 3), "cpu": round(cpu, 3),
        "cpk": round(min(cpl, cpu), 3),
    }


SPC_RULE_TEXT: dict[str, str] = {
    "R1": "1 点超出 3σ 控制限（大偏移/异常尖峰）",
    "R2": "连续 9 点在中心线同侧（过程均值偏移）",
    "R3": "连续 6 点单调上升或下降（趋势/刀具磨损、参数漂移）",
    "R4": "连续 14 点上下交替（系统性振荡，常为双工位/双模腔差异）",
    "R5": "连续 3 点中有 2 点超出 2σ 同侧（中等偏移前兆）",
    "R6": "连续 5 点中有 4 点超出 1σ 同侧（小幅持续偏移）",
    "R7": "连续 15 点落在 1σ 内（分层/波动被低估，常因数据混算多台设备）",
    "R8": "连续 8 点超出 1σ 且两侧分布（双峰混合，常见于两个批次混投）",
}


def spc_rules(values: Sequence[float], *, cl: float | None = None,
              sigma: float | None = None, min_points: int = 8) -> dict[str, Any]:
    """检测 Nelson R1–R8 判异规则。

    Args:
        values: 按时间顺序排列的观测值。
        cl / sigma: 中心线与标准差；缺省用样本估计（此时结果偏保守）。
        min_points: 样本少于该值时返回 ``status="insufficient"``，
                    **不要**把它当成受控。

    Returns:
        ``{status: ok|insufficient, violations: [...], n, cl, sigma, ucl, lcl}``
    """
    vals = _as_floats(values)
    n = len(vals)
    stats = describe(vals)
    cl = cl if cl is not None else stats["mean"]
    sigma = sigma or stats["sigma"]

    if n < min_points or cl is None or not sigma:
        return {
            "status": "insufficient",
            "reason": f"样本数 {n} < {min_points} 或无法估计波动，"
                      "不能判定过程是否受控（SKIP 不等于正常）",
            "n": n, "cl": cl, "sigma": sigma,
            "violations": [],
        }

    ucl3, lcl3 = cl + 3 * sigma, cl - 3 * sigma
    ucl2, lcl2 = cl + 2 * sigma, cl - 2 * sigma
    ucl1, lcl1 = cl + 1 * sigma, cl - 1 * sigma
    z = [(v - cl) / sigma for v in vals]
    violations: list[dict[str, Any]] = []

    def add(rule: str, idxs: list[int], detail: str) -> None:
        violations.append({
            "rule": rule, "text": SPC_RULE_TEXT[rule],
            "indices": idxs, "detail": detail,
        })

    # R1 超出 3σ
    hits = [i for i, zi in enumerate(z) if abs(zi) > 3]
    if hits:
        add("R1", hits, f"{len(hits)} 点超出 3σ 限")

    # R2 连续 9 点同侧
    run = 1
    for i in range(1, n):
        if (z[i] > 0) == (z[i - 1] > 0) and z[i] != 0 and z[i - 1] != 0:
            run += 1
            if run == 9:
                add("R2", list(range(i - 8, i + 1)), "连续 9 点同侧")
        else:
            run = 1

    # R3 连续 6 点单调
    inc = dec = 1
    for i in range(1, n):
        if vals[i] > vals[i - 1]:
            inc, dec = inc + 1, 1
        elif vals[i] < vals[i - 1]:
            dec, inc = dec + 1, 1
        else:
            inc = dec = 1
        if inc == 6:
            add("R3", list(range(i - 5, i + 1)), "连续 6 点上升")
        if dec == 6:
            add("R3", list(range(i - 5, i + 1)), "连续 6 点下降")

    # R4 连续 14 点交替
    alt = 1
    for i in range(2, n):
        if (vals[i] - vals[i - 1]) * (vals[i - 1] - vals[i - 2]) < 0:
            alt += 1
            if alt == 14:
                add("R4", list(range(i - 13, i + 1)), "连续 14 点交替")
        else:
            alt = 1

    # R5 3 点中 2 点超 2σ 同侧
    for i in range(2, n):
        w = z[i - 2:i + 1]
        for sign, name in ((1, "上方"), (-1, "下方")):
            if sum(1 for zi in w if zi * sign > 2) >= 2:
                add("R5", list(range(i - 2, i + 1)), f"3 点中 2 点超 2σ（{name}）")
                break

    # R6 5 点中 4 点超 1σ 同侧
    for i in range(4, n):
        w = z[i - 4:i + 1]
        for sign, name in ((1, "上方"), (-1, "下方")):
            if sum(1 for zi in w if zi * sign > 1) >= 4:
                add("R6", list(range(i - 4, i + 1)), f"5 点中 4 点超 1σ（{name}）")
                break

    # R7 连续 15 点落在 1σ 内
    inside = 1
    for i in range(1, n):
        if abs(z[i]) < 1:
            inside += 1
            if inside == 15:
                add("R7", list(range(i - 14, i + 1)), "连续 15 点在 1σ 内")
        else:
            inside = 1

    # R8 连续 8 点超 1σ，且两侧都有
    beyond = 1
    for i in range(1, n):
        if abs(z[i]) > 1:
            beyond += 1
            if beyond >= 8:
                win = z[i - beyond + 1:i + 1]
                if any(x > 0 for x in win) and any(x < 0 for x in win):
                    add("R8", list(range(i - beyond + 1, i + 1)), "连续 8 点超 1σ 且两侧分布")
        else:
            beyond = 1

    return {
        "status": "ok",
        "n": n,
        "cl": round(cl, 4),
        "sigma": round(sigma, 4),
        "ucl": round(ucl3, 4),
        "lcl": round(lcl3, 4),
        "ucl_2sigma": round(ucl2, 4),
        "lcl_2sigma": round(lcl2, 4),
        "ucl_1sigma": round(ucl1, 4),
        "lcl_1sigma": round(lcl1, 4),
        "violations": violations,
        "rules_hit": sorted({v["rule"] for v in violations}),
        "in_control": not violations,
    }


def pearson(xs: Sequence[float], ys: Sequence[float]) -> dict[str, Any]:
    """皮尔逊相关系数 + 判读。

    ⚠ ``|r| < 0.5`` 时**不给方向**：弱相关在 200 条样本上也能"显著"，
    但拿它去指认根因就是把噪声当结论。此时 ``direction`` 为 ``"none"``。
    """
    x = _as_floats(xs)
    y = _as_floats(ys)
    n = min(len(x), len(y))
    if n < 3:
        return {"n": n, "r": None, "direction": "none", "reason": "样本不足（<3）"}
    x, y = x[:n], y[:n]
    mx, my = sum(x) / n, sum(y) / n
    num = sum((a - mx) * (b - my) for a, b in zip(x, y))
    dx = math.sqrt(sum((a - mx) ** 2 for a in x))
    dy = math.sqrt(sum((b - my) ** 2 for b in y))
    if dx == 0 or dy == 0:
        return {"n": n, "r": None, "direction": "none", "reason": "某一变量方差为零"}
    r = num / (dx * dy)
    if abs(r) < 0.3:
        strength = "极弱"
    elif abs(r) < 0.5:
        strength = "弱"
    elif abs(r) < 0.7:
        strength = "中等"
    else:
        strength = "强"
    direction = "none" if abs(r) < 0.5 else ("positive" if r > 0 else "negative")
    return {
        "n": n,
        "r": round(r, 4),
        "r2": round(r * r, 4),
        "strength": strength,
        "direction": direction,
        "note": ("|r|<0.5，不据此判断影响方向" if abs(r) < 0.5
                 else f"{strength}相关（r={r:.3f}）"),
    }


def linear_fit(xs: Sequence[float], ys: Sequence[float]) -> dict[str, Any]:
    """最小二乘直线拟合，用于趋势外推（预测维护）。"""
    x = _as_floats(xs)
    y = _as_floats(ys)
    n = min(len(x), len(y))
    if n < 3:
        return {"n": n, "slope": None, "reason": "样本不足（<3）"}
    x, y = x[:n], y[:n]
    mx, my = sum(x) / n, sum(y) / n
    sxx = sum((a - mx) ** 2 for a in x)
    if sxx == 0:
        return {"n": n, "slope": None, "reason": "x 无变化"}
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_tot = sum((b - my) ** 2 for b in y)
    ss_res = sum((b - (slope * a + intercept)) ** 2 for a, b in zip(x, y))
    r2 = 1 - ss_res / ss_tot if ss_tot else 0.0
    return {
        "n": n,
        "slope": round(slope, 6),
        "intercept": round(intercept, 6),
        "r2": round(r2, 4),
        "predict": lambda v: slope * v + intercept,  # 调用方自行 round
    }


def bootstrap_ci(values: Sequence[float], *, statistic: str = "mean",
                 n_boot: int = 2000, ci: float = 0.95,
                 seed: int = 42) -> dict[str, Any]:
    """自助法置信区间（样本量小时比正态近似可靠）。"""
    vals = _as_floats(values)
    if len(vals) < 5:
        return {"n": len(vals), "low": None, "high": None, "reason": "样本不足（<5）"}
    rng = random.Random(seed)
    func = {"mean": lambda s: sum(s) / len(s),
            "max": max, "min": min}.get(statistic)
    if func is None:
        raise ValueError(f"statistic 只支持 mean/max/min，收到 {statistic!r}")
    n = len(vals)
    boots = sorted(func([vals[rng.randrange(n)] for _ in range(n)]) for _ in range(n_boot))
    lo = boots[int((1 - ci) / 2 * n_boot)]
    hi = boots[int((1 + ci) / 2 * n_boot) - 1]
    point = func(vals)
    return {
        "n": n, "statistic": statistic,
        "point": round(point, 4),
        "low": round(lo, 4), "high": round(hi, 4),
        "ci": ci, "n_boot": n_boot,
        "note": "样本量小，区间较宽意味着结论不稳健",
    }


def trend_direction(values: Sequence[float], *, threshold: float = 0.05) -> str:
    """按拟合斜率判断趋势方向（相对均值归一化后与阈值比较）。"""
    vals = _as_floats(values)
    if len(vals) < 3:
        return "unknown"
    fit = linear_fit(list(range(len(vals))), vals)
    if fit["slope"] is None:
        return "flat"
    mean = sum(vals) / len(vals)
    if not mean:
        return "flat"
    rel = fit["slope"] / abs(mean) * len(vals)  # 整个区间的相对变化
    if rel > threshold:
        return "rising"
    if rel < -threshold:
        return "falling"
    return "flat"


def histogram(values: Sequence[float], *, bins: int = 10) -> dict[str, Any]:
    """等宽直方图（用于给模型描述分布形态，不引第三方依赖）。"""
    vals = _as_floats(values)
    if not vals:
        return {"bins": [], "n": 0}
    lo, hi = min(vals), max(vals)
    if hi == lo:
        return {"bins": [{"lo": lo, "hi": hi, "count": len(vals)}], "n": len(vals)}
    width = (hi - lo) / bins
    counts = [0] * bins
    for v in vals:
        idx = min(int((v - lo) / width), bins - 1)
        counts[idx] += 1
    return {
        "n": len(vals),
        "width": round(width, 4),
        "bins": [
            {"lo": round(lo + i * width, 4),
             "hi": round(lo + (i + 1) * width, 4),
             "count": c}
            for i, c in enumerate(counts)
        ],
    }
