#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸时序数据技能集 —— 纯标准库统计工具。

**刻意不用 numpy / pandas**：技能会被 deepagent 的 ``LocalShellBackend``
用 ``subprocess`` 拉起，跑在哪个解释器上不确定；numpy 缺失就整条链路崩掉
的代价，远大于用 Python 循环多花的那点时间（本项目单点最多 8640 行/天）。

所有函数接受 ``Sequence[float]``，返回 **普通 dict / list / float**，
直接可 ``json.dumps``，不需要转换。

约定：
* 样本标准差用 ``ddof=1``（工程惯例），n<2 时返回 ``None``；
* 所有除法都过 :func:`safe_div`，除零返回 ``None`` 而不是抛异常；
* ``percentile`` 用线性插值（与 numpy 的 ``linear`` 一致）；
* 输入里的 ``None`` 会被过滤，调用方不必预处理。

典型用法::

    from cc_stats import summary, ols_trend, zscore_outliers, change_point

    s = summary(values)                       # 一次性给出 n/mean/std/cv/p05..p95
    t = ols_trend(ts, values)                 # 漂移检测
    z = zscore_outliers(values, threshold=3)  # 离群点
    cp = change_point(values)                 # 均值突变点
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

Number = Optional[float]


# ---------------------------------------------------------------------------
# 基础
# ---------------------------------------------------------------------------
def clean(values: Sequence[Any]) -> List[float]:
    """过滤 ``None`` / 非数值 / NaN / inf。"""
    out: List[float] = []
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


def safe_div(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b in (None, 0):
        return None
    try:
        r = float(a) / float(b)
    except (TypeError, ZeroDivisionError):
        return None
    return None if (math.isnan(r) or math.isinf(r)) else r


def mean(values: Sequence[Any]) -> Optional[float]:
    xs = clean(values)
    return sum(xs) / len(xs) if xs else None


def stdev(values: Sequence[Any], *, ddof: int = 1) -> Optional[float]:
    xs = clean(values)
    n = len(xs)
    if n - ddof < 1:
        return None
    m = sum(xs) / n
    var = sum((x - m) ** 2 for x in xs) / (n - ddof)
    return math.sqrt(var)


def median(values: Sequence[Any]) -> Optional[float]:
    return percentile(values, 50)


def percentile(values: Sequence[Any], pct: float) -> Optional[float]:
    """线性插值分位数。``pct`` 取 0~100。"""
    xs = sorted(clean(values))
    if not xs:
        return None
    if len(xs) == 1:
        return xs[0]
    p = min(100.0, max(0.0, float(pct))) / 100.0
    pos = p * (len(xs) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return xs[lo]
    frac = pos - lo
    return xs[lo] * (1 - frac) + xs[hi] * frac


def cv(values: Sequence[Any]) -> Optional[float]:
    """变异系数 = std/|mean|。均值接近 0 时返回 ``None``（避免除小数放大）。"""
    xs = clean(values)
    if len(xs) < 2:
        return None
    m = sum(xs) / len(xs)
    if abs(m) < 1e-12:
        return None
    s = stdev(xs)
    return safe_div(s, abs(m))


def mad(values: Sequence[Any]) -> Optional[float]:
    """中位数绝对偏差（对离群点稳健）。"""
    xs = clean(values)
    if not xs:
        return None
    med = percentile(xs, 50)
    assert med is not None
    return percentile([abs(x - med) for x in xs], 50)


def rms(values: Sequence[Any]) -> Optional[float]:
    xs = clean(values)
    return math.sqrt(sum(x * x for x in xs) / len(xs)) if xs else None


def summary(values: Sequence[Any]) -> Dict[str, Any]:
    """一次性统计。返回 ``n/min/max/mean/std/cv/median/iqr/mad/p05..p95/range``。"""
    xs = clean(values)
    n = len(xs)
    if n == 0:
        return {"n": 0, "min": None, "max": None, "mean": None, "std": None,
                "cv": None, "median": None, "iqr": None, "mad": None,
                "p05": None, "p25": None, "p50": None, "p75": None, "p95": None,
                "range": None, "distinct": 0}
    p25 = percentile(xs, 25)
    p75 = percentile(xs, 75)
    iqr = (p75 - p25) if (p25 is not None and p75 is not None) else None
    return {
        "n": n,
        "min": min(xs),
        "max": max(xs),
        "mean": mean(xs),
        "std": stdev(xs),
        "cv": cv(xs),
        "median": percentile(xs, 50),
        "iqr": iqr,
        "mad": mad(xs),
        "p05": percentile(xs, 5),
        "p25": p25,
        "p50": percentile(xs, 50),
        "p75": p75,
        "p95": percentile(xs, 95),
        "range": max(xs) - min(xs),
        "distinct": len(set(xs)),
    }


# ---------------------------------------------------------------------------
# 冻结（寄存器不刷新）
# ---------------------------------------------------------------------------
def runs(values: Sequence[Any]) -> List[Tuple[int, int, Any]]:
    """把取值序列切成「连续相同值」的段。返回 ``[(start_idx, end_idx, value)]``。"""
    out: List[Tuple[int, int, Any]] = []
    n = len(values)
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[j + 1] == values[i]:
            j += 1
        out.append((i, j, values[i]))
        i = j + 1
    return out


def frozen_runs(pairs: Sequence[Tuple[int, float]], *,
                min_run_samples: int = 30,
                min_run_sec: float = 1800.0) -> List[Dict[str, Any]]:
    """找出「长时间一个值都不变」的区间（传感器冻结 / 寄存器不刷新）。

    ``pairs`` 为 ``[(ts_ms, value)]``（时间升序）。只有同时满足
    ``样本数 >= min_run_samples`` 且 ``跨度 >= min_run_sec`` 的段才算冻结，
    避免把正常的二进制量/离散量（本来就会连续取同一个值）误判成故障。

    返回 ``[{startMs, endMs, spanSec, n, value, startIdx, endIdx, ratio}]``，
    ``ratio`` = 该段占整段序列样本数的比例。按起始时间升序。
    """
    n = len(pairs)
    if n < max(2, min_run_samples):
        return []
    vals = [p[1] for p in pairs]
    out: List[Dict[str, Any]] = []
    for i0, i1, v in runs(vals):
        cnt = i1 - i0 + 1
        if cnt < 2:
            continue
        span = (pairs[i1][0] - pairs[i0][0]) / 1000.0
        if cnt < min_run_samples and span < min_run_sec:
            continue
        out.append({"startMs": pairs[i0][0], "endMs": pairs[i1][0],
                    "spanSec": span, "n": cnt, "value": v,
                    "startIdx": i0, "endIdx": i1, "ratio": cnt / n})
    return out


def trim_leading_frozen(pairs: Sequence[Tuple[int, float]], *,
                        min_run_sec: float = 1800.0,
                        min_distinct_after: int = 3,
                        min_keep_ratio: float = 0.0
                        ) -> Tuple[List[Tuple[int, float]], Dict[str, Any]]:
    """去掉开头的冻结段，返回 ``(保留的样本, 说明)``。

    开头一段长时间恒定时，这段数据**没有任何信息量**：既不能代表设备在正常
    生产，也不能代表它停机（本工程就没有运行状态流）。把它计入统计会同时
    污染均值/中位数/相关系数与样本量。

    说明字典形如::

        {"trimmed": True, "n": 582, "value": 97.97,
         "fromMs": ..., "toMs": ..., "spanSec": 34860.0, "cutMs": ...}

    ``trimmed=False`` 时保留原序列，并在 ``reason`` 里给出原因：

    * ``constant_series`` —— 整条序列就是同一个值；
    * ``short_run`` —— 开头恒定段不够长（正常的离散/档位信号）；
    * ``setpoint`` —— 解冻后**依然恒定/只有 2 个取值**，说明这是设定值
      （如 `SPINDLE_OVERRIDE` 恒 100.0），不是寄存器冻结。必须排除，
      否则一条设定值序列会把整批数据的裁剪点拖到很晚；
    * ``keep_ratio`` —— 裁掉后剩余样本不足 ``min_keep_ratio`` 比例。
    """
    info: Dict[str, Any] = {"trimmed": False}
    if len(pairs) < 3:
        info["reason"] = "too_short"
        return list(pairs), info
    v0 = pairs[0][1]
    k = 1
    while k < len(pairs) and pairs[k][1] == v0:
        k += 1
    if k >= len(pairs):                     # 整条都是常数
        info["reason"] = "constant_series"
        return list(pairs), info
    span = (pairs[k - 1][0] - pairs[0][0]) / 1000.0
    if span < min_run_sec:
        info["reason"] = "short_run"
        return list(pairs), info
    after = pairs[k:]
    distinct_after = len({p[1] for p in after})
    if distinct_after < max(2, int(min_distinct_after)):
        info.update({"reason": "setpoint", "n": k, "value": v0,
                     "spanSec": span, "distinctAfter": distinct_after})
        return list(pairs), info
    if min_keep_ratio > 0 and len(after) < min_keep_ratio * len(pairs):
        info.update({"reason": "keep_ratio", "n": k, "value": v0,
                     "spanSec": span, "distinctAfter": distinct_after})
        return list(pairs), info
    info.update({"trimmed": True, "n": k, "value": v0,
                 "fromMs": pairs[0][0], "toMs": pairs[k - 1][0],
                 "spanSec": span, "cutMs": pairs[k][0]})
    return list(pairs[k - 1:]), info


def trim_frozen_series(series: Dict[Any, List[Tuple[int, float]]], *,
                       min_run_sec: float = 1800.0,
                       warmup_sec: float = 0.0,
                       min_distinct_after: int = 3,
                       min_keep_ratio: float = 0.0
                       ) -> Tuple[Dict[Any, List[Tuple[int, float]]],
                                  Dict[str, Any]]:
    """对多条 series 统一裁剪冻结前缀。

    逐条找出开头恒定段，取**最晚**的解冻时刻作为共同起点（再往后推
    ``warmup_sec``）：解冻瞬间寄存器刚从冻结值跳到真实值，那个阶跃是采集
    行为而不是工艺变化，必须排除，否则会被当成异常/相关性的拐点。

    只有"解冻后确实开始变化"的 series 才参与决定裁剪点（见
    ``trim_leading_frozen`` 的 ``setpoint`` 分支）；被排除的设定值序列记在
    返回说明的 ``skipped`` 里，便于解释"为什么这次没裁"。

    返回 ``(裁剪后的 series, 说明)``；没有冻结时原样返回，说明里
    ``trimmed=False``。
    """
    detail: Dict[str, Any] = {"trimmed": False, "warmupSec": float(warmup_sec),
                              "series": [], "skipped": [], "droppedSamples": 0}
    if not series:
        return dict(series), detail
    cuts: List[int] = []
    for key, pairs in series.items():
        _, info = trim_leading_frozen(pairs, min_run_sec=min_run_sec,
                                      min_distinct_after=min_distinct_after,
                                      min_keep_ratio=min_keep_ratio)
        if info.get("trimmed"):
            cuts.append(int(info["cutMs"]))
            detail["series"].append({
                "key": list(key) if isinstance(key, tuple) else key,
                "n": info["n"], "spanSec": info["spanSec"],
                "value": info["value"], "cutMs": info["cutMs"],
            })
        elif info.get("reason") in ("setpoint", "keep_ratio"):
            detail["skipped"].append({
                "key": list(key) if isinstance(key, tuple) else key,
                "reason": info["reason"], "n": info.get("n"),
                "spanSec": info.get("spanSec"), "value": info.get("value"),
                "distinctAfter": info.get("distinctAfter"),
            })
    if not cuts:
        return dict(series), detail
    warm = int(float(warmup_sec) * 1000)

    def _dev(key: Any) -> Any:
        return key[0] if isinstance(key, (list, tuple)) and len(key) > 1 else None

    # 按设备分别裁剪：冻结是单台 PLC/网关切的问题，不能让一台设备的冻结
    # 把另一台健康设备的数据一起砍掉（全设备扫描时曾白丢 10 h 加工中心数据）。
    per_dev: Dict[Any, List[int]] = {}
    for item in detail["series"]:
        per_dev.setdefault(_dev(item["key"]), []).append(int(item["cutMs"]))
    cut_by_dev = {dev: max(v) + warm for dev, v in per_dev.items()}
    out: Dict[Any, List[Tuple[int, float]]] = {}
    dropped = 0
    for key, pairs in series.items():
        cut = cut_by_dev.get(_dev(key))
        if cut is None:                     # 这条序列所属设备没有冻结证据
            out[key] = list(pairs)
            continue
        before = len(pairs)
        out[key] = [p for p in pairs if p[0] >= cut]
        dropped += before - len(out[key])
    detail.update({"trimmed": True, "cutMs": max(cut_by_dev.values()),
                   "cuts": [{"device": dev, "cutMs": c}
                            for dev, c in sorted(cut_by_dev.items(),
                                                 key=lambda kv: str(kv[0]))],
                   "droppedSamples": dropped,
                   "series": sorted(detail["series"],
                                    key=lambda d: -d["spanSec"])})
    return out, detail


# ---------------------------------------------------------------------------
# 趋势
# ---------------------------------------------------------------------------
def ols_trend(xs: Sequence[Any], ys: Sequence[Any]) -> Dict[str, Any]:
    """最小二乘线性趋势。

    ``xs`` 一般是毫秒时间戳（会先做中心化，避免大数精度损失）。
    返回 ``{n, slope, intercept, r2, direction, total_change, pct_change}``。
    ``slope`` 单位 = y 单位 / x 单位。
    """
    px: List[float] = []
    py: List[float] = []
    for x, y in zip(xs, ys):
        if x is None or y is None:
            continue
        try:
            fx, fy = float(x), float(y)
        except (TypeError, ValueError):
            continue
        if math.isnan(fx) or math.isnan(fy) or math.isinf(fx) or math.isinf(fy):
            continue
        px.append(fx)
        py.append(fy)
    n = len(px)
    if n < 3:
        return {"n": n, "slope": None, "intercept": None, "r2": None,
                "direction": "unknown", "total_change": None, "pct_change": None}
    x0 = px[0]
    xc = [x - x0 for x in px]
    mx = sum(xc) / n
    my = sum(py) / n
    sxx = sum((x - mx) ** 2 for x in xc)
    if sxx == 0:
        return {"n": n, "slope": None, "intercept": None, "r2": None,
                "direction": "flat", "total_change": 0.0, "pct_change": None}
    sxy = sum((x - mx) * (y - my) for x, y in zip(xc, py))
    slope = sxy / sxx
    # 中心化后的截距，再还原到原始 x 单位：y ≈ slope*x + intercept_orig
    intercept = (my - slope * mx) - slope * x0
    syy = sum((y - my) ** 2 for y in py)
    r2 = safe_div(sxy * sxy, sxx * syy)
    span = xc[-1] - xc[0]
    total_change = slope * span
    pct_change = safe_div(total_change, abs(my)) if my not in (0.0,) else None
    if slope > 0:
        direction = "up"
    elif slope < 0:
        direction = "down"
    else:
        direction = "flat"
    return {
        "n": n,
        "slope": slope,
        "intercept": intercept,
        "r2": r2,
        "direction": direction,
        "total_change": total_change,
        "pct_change": pct_change,
    }


def drift(xs: Sequence[Any], ys: Sequence[Any], *,
          sigma_threshold: float = 2.0) -> Dict[str, Any]:
    """把 OLS 趋势判定为"是否显著漂移"。"""
    t = ols_trend(xs, ys)
    sd = stdev(ys)
    drifted = False
    magnitude_sigma: Optional[float] = None
    if t["total_change"] is not None and sd:
        magnitude_sigma = abs(t["total_change"]) / sd
        drifted = magnitude_sigma >= sigma_threshold and (t["r2"] or 0) >= 0.5
    return {**t, "std": sd, "drift_sigma": magnitude_sigma,
            "drifted": drifted, "sigma_threshold": sigma_threshold}


# ---------------------------------------------------------------------------
# 离群点
# ---------------------------------------------------------------------------
def zscore_outliers(values: Sequence[Any], *, threshold: float = 3.0) -> Dict[str, Any]:
    """Z 分数离群。返回原始索引：``{indices, scores, mean, std, count, threshold}``。"""
    xs = clean(values)
    out = {"indices": [], "scores": [], "mean": None, "std": None,
           "count": 0, "threshold": threshold, "n": len(xs)}
    if len(xs) < 3:
        return out
    m = mean(xs)
    s = stdev(xs)
    out["mean"], out["std"] = m, s
    if not s:
        return out
    for i, v in enumerate(values):
        if v is None:
            continue
        try:
            z = (float(v) - m) / s
        except (TypeError, ValueError):
            continue
        if abs(z) >= threshold:
            out["indices"].append(i)
            out["scores"].append(round(z, 4))
    out["count"] = len(out["indices"])
    return out


def iqr_outliers(values: Sequence[Any], *, k: float = 1.5) -> Dict[str, Any]:
    """Tukey 栅栏离群。``k=1.5`` 常规，``k=3.0`` 极端。"""
    xs = clean(values)
    out = {"indices": [], "values": [], "low_fence": None, "high_fence": None,
           "count": 0, "k": k, "n": len(xs)}
    if len(xs) < 4:
        return out
    p25, p75 = percentile(xs, 25), percentile(xs, 75)
    if p25 is None or p75 is None:
        return out
    iqr_v = p75 - p25
    lo, hi = p25 - k * iqr_v, p75 + k * iqr_v
    out.update(low_fence=lo, high_fence=hi)
    for i, v in enumerate(values):
        if v is None:
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f < lo or f > hi:
            out["indices"].append(i)
            out["values"].append(f)
    out["count"] = len(out["indices"])
    return out


def mad_outliers(values: Sequence[Any], *, threshold: float = 3.5) -> Dict[str, Any]:
    """稳健 Z 分数（基于中位数/MAD）离群检测。

    为什么需要它：普通 Z 分数有**掩蔽效应** —— 序列里只有 1 个极端值时，
    它自己会把 std 抬高，导致 |z| 反而算不到阈值（例：9 个 10 + 1 个 200，
    z≈2.85）。MAD 不受极端值影响，同样的数据能正确标记。

    返回 ``{indices, scores, median, mad, count, threshold, n}``。
    """
    xs = clean(values)
    out: Dict[str, Any] = {"indices": [], "scores": [], "median": None, "mad": None,
                           "count": 0, "threshold": threshold, "n": len(xs)}
    if len(xs) < 4:
        return out
    med = percentile(xs, 50)
    md = mad(xs)
    out["median"], out["mad"] = med, md
    if not med or not md:
        return out
    scale = 0.6745 / md
    for i, v in enumerate(values):
        if v is None:
            continue
        try:
            z = (float(v) - med) * scale
        except (TypeError, ValueError):
            continue
        if abs(z) >= threshold:
            out["indices"].append(i)
            out["scores"].append(round(z, 4))
    out["count"] = len(out["indices"])
    return out


# ---------------------------------------------------------------------------
# 平滑 / 突变
# ---------------------------------------------------------------------------
def moving_average(values: Sequence[Any], window: int) -> List[Number]:
    """居中滑动平均，窗口内无足够样本的位置为 ``None``（长度与输入一致）。"""
    xs = list(values)
    n = len(xs)
    w = max(1, int(window))
    out: List[Number] = []
    for i in range(n):
        lo = max(0, i - w // 2)
        hi = min(n, lo + w)
        seg = clean(xs[lo:hi])
        out.append(sum(seg) / len(seg) if seg else None)
    return out


def ewma(values: Sequence[Any], *, alpha: float = 0.3) -> List[Number]:
    """指数加权移动平均。``alpha`` 越大越贴近原始值。"""
    out: List[Number] = []
    prev: Optional[float] = None
    for v in values:
        if v is None:
            out.append(prev)
            continue
        f = float(v)
        prev = f if prev is None else alpha * f + (1 - alpha) * prev
        out.append(prev)
    return out


def rolling_residual_outliers(values: Sequence[Any], *, window: int = 20,
                              threshold: float = 3.0) -> Dict[str, Any]:
    """滚动中位数残差离群：适合有趋势/阶跃的信号（EWMA 之后的补充手段）。"""
    xs = clean(values)
    out = {"indices": [], "residuals": [], "count": 0, "window": window,
           "threshold": threshold, "n": len(xs)}
    if len(xs) < window + 2:
        return out
    resid: List[float] = []
    for i in range(len(xs)):
        lo = max(0, i - window)
        seg = xs[lo:i]
        if len(seg) < 3:
            resid.append(0.0)
            continue
        med = percentile(seg, 50) or 0.0
        resid.append(xs[i] - med)
    sd = stdev(resid)
    out["residuals"] = [round(r, 6) for r in resid]
    if not sd:
        return out
    for i, r in enumerate(resid):
        if abs(r / sd) >= threshold:
            out["indices"].append(i)
    out["count"] = len(out["indices"])
    return out


def change_point(values: Sequence[Any], *, min_size: int = 3) -> Dict[str, Any]:
    """均值突变点（二分割 + Welch 式统计量）。

    返回 ``{index, score, before_mean, after_mean, delta, delta_pct,
    direction, detected, threshold}``。``detected`` 由 ``score >= 3.0`` 判定
    （约等于两条子序列均值差异 3 个标准误）。
    """
    xs = clean(values)
    n = len(xs)
    out = {"index": None, "score": None, "before_mean": None, "after_mean": None,
           "delta": None, "delta_pct": None, "direction": "none",
           "detected": False, "threshold": 3.0, "n": n}
    if n < 2 * min_size:
        return out
    best: Tuple[float, int] = (-1.0, -1)
    for i in range(min_size, n - min_size + 1):
        a, b = xs[:i], xs[i:]
        ma, mb = sum(a) / len(a), sum(b) / len(b)
        va, vb = _var(a), _var(b)
        se = math.sqrt(va / len(a) + vb / len(b)) if (va is not None and vb is not None) else 0.0
        if se > 0:
            score = abs(mb - ma) / se
        else:
            score = 0.0 if ma == mb else float("inf")
        if score > best[0]:
            best = (score, i)
    score, idx = best
    a, b = xs[:idx], xs[idx:]
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    delta = mb - ma
    # 两侧方差为 0 且均值不同 ⇒ 完美分割，用 999 表示"无穷大"（便于 JSON 序列化）
    score_out = 999.0 if math.isinf(score) else round(score, 4)
    out.update(
        index=idx,
        score=score_out,
        before_mean=ma,
        after_mean=mb,
        delta=delta,
        delta_pct=safe_div(delta, abs(ma)) if ma else None,
        direction="up" if delta > 0 else ("down" if delta < 0 else "none"),
        detected=(math.isinf(score) or score >= 3.0),
    )
    return out


def _var(xs: Sequence[float]) -> Optional[float]:
    n = len(xs)
    if n < 2:
        return 0.0
    m = sum(xs) / n
    return sum((x - m) ** 2 for x in xs) / (n - 1)


def cusum(values: Sequence[Any], *, target: Optional[float] = None,
          k: float = 0.5, h: float = 5.0) -> Dict[str, Any]:
    """双侧 CUSUM 漂移检测（``k``/``h`` 以标准差为单位）。"""
    xs = clean(values)
    out = {"target": None, "std": None, "alarms": [], "max_pos": 0.0,
           "max_neg": 0.0, "n": len(xs)}
    if len(xs) < 4:
        return out
    mu = target if target is not None else (sum(xs) / len(xs))
    sd = stdev(xs)
    out["target"], out["std"] = mu, sd
    if not sd:
        return out
    kk, hh = k * sd, h * sd
    sp = sn = 0.0
    for i, x in enumerate(xs):
        sp = max(0.0, sp + (x - mu) - kk)
        sn = max(0.0, sn - (x - mu) - kk)
        out["max_pos"] = max(out["max_pos"], sp)
        out["max_neg"] = max(out["max_neg"], sn)
        if sp > hh or sn > hh:
            out["alarms"].append({"index": i, "side": "up" if sp > hh else "down"})
            sp = sn = 0.0
    return out


# ---------------------------------------------------------------------------
# 相关
# ---------------------------------------------------------------------------
def pearson(a: Sequence[Any], b: Sequence[Any]) -> Optional[float]:
    pairs = [(float(x), float(y)) for x, y in zip(a, b)
             if x is not None and y is not None]
    n = len(pairs)
    if n < 3:
        return None
    mx = sum(p[0] for p in pairs) / n
    my = sum(p[1] for p in pairs) / n
    sxy = sum((p[0] - mx) * (p[1] - my) for p in pairs)
    sxx = sum((p[0] - mx) ** 2 for p in pairs)
    syy = sum((p[1] - my) ** 2 for p in pairs)
    if sxx == 0 or syy == 0:
        return None
    return safe_div(sxy, math.sqrt(sxx * syy))


def lagged_correlation(xs: Sequence[Any], ys: Sequence[Any], *,
                       max_lag: int = 10) -> Dict[str, Any]:
    """滞后互相关：找 ``ys`` 相对 ``xs`` 的最佳滞后阶数。

    约定 ``lag > 0`` 表示 **ys 滞后于 xs**（即 xs 变化先发生）——
    这正是根因分析要的方向：``xs`` 是候选原因。
    返回 ``{best_lag, best_r, curve: [{lag, r}], n}``。
    """
    X = [None if v is None else float(v) for v in xs]
    Y = [None if v is None else float(v) for v in ys]
    n = min(len(X), len(Y))
    curve: List[Dict[str, Any]] = []
    best_r: Optional[float] = None
    best_lag = 0
    for lag in range(0, max(0, int(max_lag)) + 1):
        if lag == 0:
            r = pearson(X[:n], Y[:n])
        else:
            r = pearson(X[: n - lag], Y[lag:n])
        curve.append({"lag": lag, "r": None if r is None else round(r, 4)})
        if r is not None and (best_r is None or abs(r) > abs(best_r)):
            best_r, best_lag = r, lag
    return {"best_lag": best_lag if best_r is not None else None,
            "best_r": None if best_r is None else round(best_r, 4),
            "curve": curve, "n": n}


def rank_by(values: Dict[str, Optional[float]]) -> List[Tuple[str, Optional[float]]]:
    """按值降序排列（``None`` 排最后），供"异常度排名"输出。"""
    def key(kv: Tuple[str, Optional[float]]) -> Tuple[int, float]:
        v = kv[1]
        return (0, -abs(v)) if v is not None else (1, 0.0)
    return sorted(values.items(), key=key)


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------
def round_sig(v: Optional[float], digits: int = 4) -> Optional[float]:
    if v is None:
        return None
    if v == 0:
        return 0.0
    return round(v, digits)


def fmt(v: Any, digits: int = 3, *, dash: str = "—") -> str:
    """格式化数值用于 Markdown 表格（``None`` 显示为 ``—``）。"""
    if v is None:
        return dash
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, int):
        return str(v)
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if math.isnan(f) or math.isinf(f):
        return dash
    if f == 0:
        return "0"
    if abs(f) >= 1e6 or abs(f) < 1e-3:
        return f"{f:.{digits}e}"
    s = f"{f:.{digits}f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def pct(v: Optional[float], digits: int = 1) -> str:
    """把 0~1 的比例格式化成百分比字符串。"""
    if v is None:
        return "—"
    return f"{v * 100:.{digits}f}%"


__all__ = [
    "clean", "safe_div", "mean", "stdev", "median", "percentile", "cv", "mad",
    "rms", "summary", "ols_trend", "drift", "zscore_outliers", "iqr_outliers",
    "mad_outliers", "moving_average", "ewma", "rolling_residual_outliers",
    "change_point", "cusum", "pearson", "lagged_correlation", "rank_by",
    "round_sig", "fmt", "pct",
]
