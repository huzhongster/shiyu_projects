# -*- coding: utf-8 -*-
"""
SPC / CPK / CMK 质量指标 — 统计分析工具类 (L2)
================================================
纯函数统计工具，无外部数据库依赖（仅 numpy），便于单元测试与复用：

  - mean / std / variance         基础统计量（样本标准差 ddof=1）
  - zscore                        标准化
  - normality_test                正态性检验（Shapiro-Wilk 或 D'Agostino）
  - histogram_bins                直方图分箱（Freedman-Diaconis / Sturges）
  - fit_normal                    正态分布拟合（μ, σ）
  - capability_indices            Cp / Cpk / Cpm 计算与能力分级
  - moving_average / run_stats    控制图辅助

计算约定：
  - σ 采用样本标准差（ddof=1，与 Excel STDEV.S / Minitab 默认一致）
  - Cpk = min((USL-μ)/(3σ), (μ-LSL)/(3σ))；单侧规格时只算有界一侧
  - 能力分级：>=1.67 excellent（优秀） | 1.33~1.67 qualified（合格） | <1.33 unqualified（不合格）
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

# ── 能力分级阈值 ──
LEVEL_EXCELLENT = 1.67
LEVEL_QUALIFIED = 1.33

LEVEL_LABELS: Dict[str, str] = {
    "excellent": "优秀",
    "qualified": "合格",
    "unqualified": "不合格",
    "unknown": "未计算",
}


def mean(values: List[float]) -> float:
    """算术均值 μ。"""
    if not values:
        return 0.0
    return float(np.mean(values))


def std(values: List[float], ddof: int = 1) -> float:
    """样本标准差 σ（ddof=1，与 Excel STDEV.S 一致）。"""
    if not values:
        return 0.0
    if len(values) < 2:
        return 0.0
    return float(np.std(values, ddof=ddof))


def variance(values: List[float], ddof: int = 1) -> float:
    """样本方差。"""
    if not values:
        return 0.0
    if len(values) < 2:
        return 0.0
    return float(np.var(values, ddof=ddof))


def zscore(value: float, mu: float, sigma: float) -> float:
    """Z 分数 = (x - μ) / σ。"""
    if sigma is None or sigma == 0:
        return 0.0
    return (value - mu) / sigma


def percentile(values: List[float], q: float) -> float:
    """分位数（0-100）。"""
    if not values:
        return 0.0
    return float(np.percentile(values, q))


def iqr(values: List[float]) -> float:
    """四分位距 IQR = Q3 - Q1。"""
    if not values:
        return 0.0
    q1, q3 = np.percentile(values, [25, 75])
    return float(q3 - q1)


def normality_test(values: List[float]) -> Dict[str, Any]:
    """正态性检验。

    样本量 >= 3 时用 Shapiro-Wilk（n<=5000），否则用 D'Agostino-Pearson。
    返回：{"normal": bool, "p_value": float, "statistic": float, "method": str}

    Notes:
        若 numpy 版本过低缺少相应函数则降级为偏度/峰度粗略判断。
    """
    if len(values) < 3:
        return {
            "normal": False,
            "p_value": None,
            "statistic": None,
            "method": "insufficient_data",
        }
    arr = np.asarray(values, dtype=float)
    try:
        from scipy import stats  # type: ignore

        if len(arr) <= 5000:
            statistic, p_value = stats.shapiro(arr)
            method = "shapiro-wilk"
        else:
            statistic, p_value = stats.normaltest(arr)
            method = "dagostino-pearson"
        return {
            "normal": bool(p_value >= 0.05),
            "p_value": float(p_value),
            "statistic": float(statistic),
            "method": method,
        }
    except Exception:  # scipy 不可用，退化为偏度/峰度粗略判断
        mu = float(np.mean(arr))
        sig = float(np.std(arr, ddof=1)) or 1e-9
        z = (arr - mu) / sig
        skew = float(np.mean(z ** 3))
        kurt = float(np.mean(z ** 4)) - 3.0
        # 粗略判定：|偏度| < 1 且 |峰度| < 2 视为近似正态
        normal = abs(skew) < 1.0 and abs(kurt) < 2.0
        return {
            "normal": normal,
            "p_value": None,
            "statistic": {"skew": round(skew, 4), "kurtosis": round(kurt, 4)},
            "method": "skew-kurtosis-fallback",
        }


def histogram_bins(values: List[float], max_bins: int = 30) -> List[Tuple[float, float]]:
    """直方图分箱边界（半开区间 [lo, hi)）。

    使用 Freedman-Diaconis 规则确定箱宽（对厚尾分布稳健），
    样本过少或 IQR 为 0 时回退 Sturges 规则。
    """
    if not values:
        return []
    arr = np.asarray(values, dtype=float)
    n = len(arr)
    lo, hi = float(np.min(arr)), float(np.max(arr))
    if hi == lo:
        return [(lo, lo + 1.0)]

    q1, q3 = np.percentile(arr, [25, 75])
    iqr_val = q3 - q1
    if iqr_val > 0:
        bin_width = 2.0 * iqr_val / (n ** (1.0 / 3.0))
    else:
        bin_width = (hi - lo) / max(int(math.sqrt(n)), 1)
    if not math.isfinite(bin_width) or bin_width <= 0:
        bin_width = (hi - lo) / max(int(math.sqrt(n)), 1)

    n_bins = max(1, min(int(math.ceil((hi - lo) / bin_width)), max_bins))
    edges = np.linspace(lo, hi, n_bins + 1)
    return [(float(edges[i]), float(edges[i + 1])) for i in range(n_bins)]


def histogram_counts(values: List[float], bins: Optional[List[Tuple[float, float]]] = None) -> Dict[str, Any]:
    """直方图统计：返回箱边界、频数、中心点。

    Returns:
        {"edges": [...], "counts": [...], "centers": [...], "bin_width": float}
    """
    if not values:
        return {"edges": [], "counts": [], "centers": [], "bin_width": 0.0}
    bins = bins or histogram_bins(values)
    if not bins:
        return {"edges": [], "counts": [], "centers": [], "bin_width": 0.0}
    edges = [bins[0][0]] + [b[1] for b in bins]
    counts, _ = np.histogram(values, bins=edges)
    centers = [(b[0] + b[1]) / 2.0 for b in bins]
    return {
        "edges": [float(e) for e in edges],
        "counts": [int(c) for c in counts],
        "centers": [float(c) for c in centers],
        "bin_width": float(bins[0][1] - bins[0][0]),
    }


def fit_normal(values: List[float]) -> Dict[str, Any]:
    """正态分布拟合：返回 μ、σ 及指定点位的概率密度值。

    Returns:
        {"mu": float, "sigma": float, "pdf": [(x, y), ...] (μ±4σ 范围 100 点)}
    """
    if not values:
        return {"mu": 0.0, "sigma": 0.0, "pdf": []}
    mu = mean(values)
    sig = std(values)
    if sig == 0:
        return {"mu": mu, "sigma": 0.0, "pdf": []}

    xs = np.linspace(mu - 4 * sig, mu + 4 * sig, 100)
    pdf = (1.0 / (sig * math.sqrt(2 * math.pi))) * np.exp(-0.5 * ((xs - mu) / sig) ** 2)
    return {
        "mu": mu,
        "sigma": sig,
        "pdf": [[float(x), float(y)] for x, y in zip(xs, pdf)],
    }


def capability_indices(
    values: List[float],
    usl: Optional[float] = None,
    lsl: Optional[float] = None,
) -> Dict[str, Any]:
    """计算过程能力指数。

    Args:
        values: 样本数据
        usl: 规格上限（可 None，单侧）
        lsl: 规格下限（可 None，单侧）

    Returns:
        {
            "cp": float|None, "cpk": float|None, "cpm": float|None,
            "mean": float, "sigma": float, "sample_size": int,
            "capability_level": "excellent|qualified|unqualified|unknown",
        }

    Raises:
        ValueError: 双侧规格时 usl <= lsl；或两侧均为 None。
    """
    n = len(values)
    if n < 2:
        return {
            "cp": None, "cpk": None, "cpm": None,
            "mean": None, "sigma": None, "sample_size": n,
            "capability_level": "unknown",
        }
    if usl is None and lsl is None:
        raise ValueError("usl 与 lsl 至少提供一个")
    if usl is not None and lsl is not None and usl <= lsl:
        raise ValueError(f"usl({usl}) 必须大于 lsl({lsl})")

    mu = mean(values)
    sig = std(values)
    cp: Optional[float] = None
    cpk: Optional[float] = None
    cpm: Optional[float] = None

    if sig == 0:
        # 零波动：不产生有限能力指数，标记 unknown
        return {
            "cp": None, "cpk": None, "cpm": None,
            "mean": mu, "sigma": 0.0, "sample_size": n,
            "capability_level": "unknown",
        }

    if usl is not None and lsl is not None:
        cp = (usl - lsl) / (6.0 * sig)
        cpu = (usl - mu) / (3.0 * sig)
        cpl = (mu - lsl) / (3.0 * sig)
        cpk = min(cpu, cpl)
        # Cpm：目标值取规格中心
        target = (usl + lsl) / 2.0
        cpm = (usl - lsl) / (6.0 * math.sqrt(sig ** 2 + (mu - target) ** 2))
    elif usl is not None:
        cpk = (usl - mu) / (3.0 * sig)
    elif lsl is not None:
        cpk = (mu - lsl) / (3.0 * sig)

    cpk = round(cpk, 4) if cpk is not None else None
    cp = round(cp, 4) if cp is not None else None
    cpm = round(cpm, 4) if cpm is not None else None

    level = "unknown"
    if cpk is not None:
        if cpk >= LEVEL_EXCELLENT:
            level = "excellent"
        elif cpk >= LEVEL_QUALIFIED:
            level = "qualified"
        else:
            level = "unqualified"

    return {
        "cp": cp, "cpk": cpk, "cpm": cpm,
        "mean": round(mu, 4), "sigma": round(sig, 4),
        "sample_size": n, "capability_level": level,
    }


def level_to_label(level: str) -> str:
    """能力等级枚举 → 中文标签。"""
    return LEVEL_LABELS.get(level, level)


def moving_average(values: List[float], window: int = 5) -> List[Optional[float]]:
    """滑动平均（前 window-1 个位置为 None）。"""
    if not values:
        return []
    arr = np.asarray(values, dtype=float)
    out: List[Optional[float]] = [None] * len(arr)
    if len(arr) < window:
        return out
    cum = np.cumsum(np.insert(arr, 0, 0.0))
    ma = (cum[window:] - cum[:-window]) / window
    for i, v in enumerate(ma):
        out[i + window - 1] = float(v)
    return out


def consecutive_run(values: List[float], above: Optional[float] = None, below: Optional[float] = None) -> int:
    """从末尾向前统计连续满足条件的点数。

    Args:
        values: 时间序列（按时间正序）
        above: 若指定，统计末尾连续 >= above 的点数
        below: 若指定，统计末尾连续 <= below 的点数

    Returns:
        连续点数（不含中断位）
    """
    count = 0
    for v in reversed(values):
        hit = False
        if above is not None and v >= above:
            hit = True
        if below is not None and v <= below:
            hit = True
        if not hit:
            break
        count += 1
    return count
