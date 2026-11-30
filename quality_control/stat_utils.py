# -*- coding: utf-8 -*-
"""纯函数统计工具（源项目兼容层 + 分布辅助）。

这个文件存在的唯一理由：`deepagent_plc` 的调用方（路由、测试、报告）到处
``from quality_control.stat_utils import capability_indices``。迁移到长城项目后
**统计口径必须唯一**，所以这里不再自己写公式：

* ``capability_indices`` → 委托 :func:`_spc.capability`
* ``mean`` / ``percentile`` → 委托 ``skills/_shared/cc_stats.py``
* 只有"分布展示"（直方图 / 正态拟合 / 正态性检验）和"控制图小工具"留在本文件，
  因为它们不是口径，只是把同一批数字换个形状画出来。

与源项目的差异
--------------
1. **不做四舍五入**。源项目 ``capability_indices`` 把结果 round 到 4 位，
   导致与 ``cc-spc`` 输出的未圆整值对不上。这里返回全精度，展示层再决定怎么截。
2. **能力分级换成长城的口径**（``conf/cc_thresholds.json`` → ``spc.capability``）::

       cpk >= 1.67      excellent    优秀
       cpk >= 1.33      qualified    合格      （= _spc 的「充足」）
       cpk >= 1.00      marginal     临界      （= _spc 的「临界」）
       cpk <  1.00      unqualified  不足      （= _spc 的「不足」）

   源项目用 1.67 / 1.33 两档，没有「临界」档。长城保留 ``excellent`` 以兼容
   旧报告的措辞，``qualified/marginal/unqualified`` 与 ``_spc`` 严格一致。
3. 增加 ``cmk_acceptance``（设备验收门槛 1.67），源项目只在注释里提到。
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from core.paths import ensure_skill_path

ensure_skill_path()  # cc_stats 是 skills/_shared 下的扁平模块，需要该目录在 sys.path

import cc_stats as _st  # noqa: E402

from quality_control import spc as _spc_bridge  # noqa: E402

# ── 能力分级阈值 ──
LEVEL_EXCELLENT = 1.67
LEVEL_QUALIFIED = 1.33
LEVEL_MARGINAL = 1.00

#: 设备验收（CMK）门槛。CPK 是量产能力，CMK 是设备能力验收，阈值不同。
CMK_ACCEPTANCE = 1.67

LEVEL_LABELS: Dict[str, str] = {
    "excellent": "优秀",
    "qualified": "合格",
    "marginal": "临界",
    "unqualified": "不足",
    "unknown": "未计算",
}


# ---------------------------------------------------------------------------
# 基础统计量（口径统一走 cc_stats）
# ---------------------------------------------------------------------------
def mean(values: List[float]) -> float:
    """算术均值 μ。"""
    return _st.mean(values)


def std(values: List[float], ddof: int = 1) -> float:
    """样本标准差 σ（``ddof=1`` 与 Excel STDEV.S / Minitab 默认一致）。"""
    if ddof == 1:
        return _st.stdev(values)
    if not values or len(values) < 2:
        return 0.0
    return float(np.std(values, ddof=ddof))


def variance(values: List[float], ddof: int = 1) -> float:
    """样本方差。"""
    s = std(values, ddof=ddof)
    return s * s


def zscore(value: float, mu: float, sigma: float) -> float:
    """Z 分数 = (x - μ) / σ；σ=0 时返回 0（不做除零）。"""
    if not sigma:
        return 0.0
    return (value - mu) / sigma


def percentile(values: List[float], q: float) -> float:
    """分位数（q ∈ [0, 100]，线性插值）。"""
    return _st.percentile(values, q)


def iqr(values: List[float]) -> float:
    """四分位距 IQR = Q3 - Q1。"""
    if not values:
        return 0.0
    return _st.percentile(values, 75) - _st.percentile(values, 25)


# ---------------------------------------------------------------------------
# 分布辅助（仅用于展示，不参与能力判定）
# ---------------------------------------------------------------------------
def normality_test(values: List[float]) -> Dict[str, Any]:
    """正态性检验。

    n ≥ 3 时用 Shapiro-Wilk（n ≤ 5000）或 D'Agostino-Pearson；
    scipy 缺席时退化为偏度/峰度粗判，并在 ``method`` 里说明。
    """
    if len(values) < 3:
        return {"normal": False, "p_value": None, "statistic": None,
                "method": "insufficient_data"}
    arr = np.asarray(values, dtype=float)
    try:
        from scipy import stats  # type: ignore

        if len(arr) <= 5000:
            statistic, p_value = stats.shapiro(arr)
            method = "shapiro-wilk"
        else:
            statistic, p_value = stats.normaltest(arr)
            method = "dagostino-pearson"
        return {"normal": bool(p_value >= 0.05), "p_value": float(p_value),
                "statistic": float(statistic), "method": method}
    except Exception:  # noqa: BLE001 —— scipy 不可用
        mu = float(np.mean(arr))
        sig = float(np.std(arr, ddof=1)) or 1e-9
        z = (arr - mu) / sig
        skew = float(np.mean(z ** 3))
        kurt = float(np.mean(z ** 4)) - 3.0
        return {
            "normal": abs(skew) < 1.0 and abs(kurt) < 2.0,
            "p_value": None,
            "statistic": {"skew": round(skew, 4), "kurtosis": round(kurt, 4)},
            "method": "skew-kurtosis-fallback",
        }


def histogram_bins(values: List[float], max_bins: int = 30) -> List[Tuple[float, float]]:
    """直方图分箱边界（半开区间 ``[lo, hi)``）。

    用 Freedman-Diaconis 定箱宽（对厚尾稳健），IQR=0 或样本过少时退 Sturges。
    """
    if not values:
        return []
    arr = np.asarray(values, dtype=float)
    n = len(arr)
    lo, hi = float(np.min(arr)), float(np.max(arr))
    if hi == lo:
        return [(lo, lo + 1.0)]

    iqr_val = float(np.percentile(arr, 75) - np.percentile(arr, 25))
    if iqr_val > 0:
        bin_width = 2.0 * iqr_val / (n ** (1.0 / 3.0))
    else:
        bin_width = (hi - lo) / max(int(math.sqrt(n)), 1)
    if not math.isfinite(bin_width) or bin_width <= 0:
        bin_width = (hi - lo) / max(int(math.sqrt(n)), 1)

    n_bins = max(1, min(int(math.ceil((hi - lo) / bin_width)), max_bins))
    edges = np.linspace(lo, hi, n_bins + 1)
    return [(float(edges[i]), float(edges[i + 1])) for i in range(n_bins)]


def histogram_counts(values: List[float],
                     bins: Optional[List[Tuple[float, float]]] = None) -> Dict[str, Any]:
    """直方图统计：``{edges, counts, centers, bin_width}``。"""
    if not values:
        return {"edges": [], "counts": [], "centers": [], "bin_width": 0.0}
    bins = bins or histogram_bins(values)
    if not bins:
        return {"edges": [], "counts": [], "centers": [], "bin_width": 0.0}
    edges = [bins[0][0]] + [b[1] for b in bins]
    counts, _ = np.histogram(values, bins=edges)
    return {
        "edges": [float(e) for e in edges],
        "counts": [int(c) for c in counts],
        "centers": [float((b[0] + b[1]) / 2.0) for b in bins],
        "bin_width": float(bins[0][1] - bins[0][0]),
    }


def fit_normal(values: List[float]) -> Dict[str, Any]:
    """正态分布拟合：``{mu, sigma, pdf: [[x, y], ...]}``（μ±4σ，100 点）。

    ⚠️ ``std`` 在 n<2 或读数全等时返回 ``None``/0，此时**不能**拿 σ 参与
    ``np.linspace`` 计算（会 `TypeError: int * NoneType`）—— 直接返回空 pdf，
    前端只画不拟合。
    """
    if not values:
        return {"mu": 0.0, "sigma": 0.0, "pdf": []}
    mu, sig = mean(values), std(values)
    if not sig:  # None（样本不足）或 0（全部相同）都无正态曲线可画
        return {"mu": float(mu or 0.0), "sigma": 0.0, "pdf": []}
    xs = np.linspace(mu - 4 * sig, mu + 4 * sig, 100)
    pdf = (1.0 / (sig * math.sqrt(2 * math.pi))) * np.exp(-0.5 * ((xs - mu) / sig) ** 2)
    return {"mu": mu, "sigma": sig,
            "pdf": [[float(x), float(y)] for x, y in zip(xs, pdf)]}


# ---------------------------------------------------------------------------
# 过程能力指数（委托 _spc.capability，口径唯一）
# ---------------------------------------------------------------------------
def level_of(cpk: Optional[float]) -> str:
    """Cp/Cpk → 能力等级枚举（长城口径）。"""
    if cpk is None:
        return "unknown"
    if cpk >= LEVEL_EXCELLENT:
        return "excellent"
    if cpk >= LEVEL_QUALIFIED:
        return "qualified"
    if cpk >= LEVEL_MARGINAL:
        return "marginal"
    return "unqualified"


def cmk_verdict(cmk: Optional[float]) -> Dict[str, Any]:
    """CMK 验收判定（源项目没有这个函数，设备验收需要单独一档门槛）。"""
    if cmk is None:
        return {"acceptance": CMK_ACCEPTANCE, "verdict": "unknown",
                "text": "CMK 不可计算，无法验收。"}
    ok = cmk >= CMK_ACCEPTANCE
    return {
        "acceptance": CMK_ACCEPTANCE,
        "verdict": "accept" if ok else "reject",
        "text": (f"CMK={cmk:.3f} {'≥' if ok else '<'} 验收门槛 {CMK_ACCEPTANCE}："
                 f"{'通过' if ok else '不通过'}。"),
    }


def capability_indices(values: List[float],
                       usl: Optional[float] = None,
                       lsl: Optional[float] = None,
                       *,
                       sigma_short: Optional[float] = None,
                       sigma_long: Optional[float] = None,
                       target: Optional[float] = None,
                       method_short: Optional[str] = None,
                       method_long: Optional[str] = None) -> Dict[str, Any]:
    """过程能力指数（Cp / Cpk / Cpm / Pp / Ppk）。

    完全委托 ``_spc.capability``，**不重新实现公式**；本函数只做四件事：
    补 ``cpm``、把 ``grade``（充足/临界/不足）翻译成枚举、给出 ``level``、
    透传两套 σ。

    Args:
        values: 样本（应当已经过 ``profile="spc"`` 清洗）
        usl: 规格上限（可为 None，单侧）
        lsl: 规格下限（可为 None，单侧）
        sigma_short: **组内** σ（Cp/Cpk 用）；不给则退回整体 σ
        sigma_long: **整体** σ（Pp/Ppk 用）；不给则退回整体 σ
        target: 目标值（Cpm 用）。不给时退回规格中心 ``(usl+lsl)/2`` ——
            这只是**兜底**：配置里写了 target 就必须用配置值，否则 Cpm 度量的
            是「偏离规格中心」，而不是「偏离工艺目标」
        method_short / method_long: σ 的估计方法标签，原样回传

    Returns:
        ``{cp, cpk, cpu, cpl, cpk_lower, cpk_upper, cpm, pp, ppk,
        cp_within, cm_within, sigma_short, sigma_long, sigma_method_short,
        sigma_method_long, target, mean, sigma, sample_size, computable,
        reason, grade, capability_level, level_label}`` —— 数值**未圆整**。

    Raises:
        ValueError: 双侧规格时 ``usl <= lsl``，或两侧均为 None。
    """
    if usl is None and lsl is None:
        raise ValueError("usl 与 lsl 至少提供一个；都没有就等于没有规范限")
    if usl is not None and lsl is not None and usl <= lsl:
        raise ValueError(f"usl({usl}) 必须大于 lsl({lsl})")

    vals = [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    c = _spc_bridge().capability(vals, lsl=lsl, usl=usl,
                                 sigma_short=sigma_short, sigma_long=sigma_long,
                                 method_short=method_short,
                                 method_long=method_long)

    mu, sig = c.get("mean"), c.get("std")
    sig_long = c.get("sigma_long") or sig
    cpk = c.get("cpk")
    cpm = None
    tgt = target
    if tgt is None and usl is not None and lsl is not None:
        tgt = (usl + lsl) / 2.0
    if sig_long and usl is not None and lsl is not None and mu is not None and tgt is not None:
        denom = math.sqrt(sig_long ** 2 + (mu - tgt) ** 2)
        cpm = (usl - lsl) / (6.0 * denom) if denom else None

    level = level_of(cpk)
    out = dict(c)
    out.update({
        "cpm": cpm,
        "target": tgt,
        "cpk_lower": c.get("cpl"),
        "cpk_upper": c.get("cpu"),
        # 组内口径的 Cp 与小写 cmk 用的是同一个 σ（Cmk 就是「用短时 σ 的 Cpk」）
        "cp_within": c.get("cp"),
        "sample_size": c.get("n", len(vals)),
        "capability_level": level,
        "level_label": LEVEL_LABELS.get(level, level),
        "thresholds": {
            "excellent": LEVEL_EXCELLENT,
            "qualified": LEVEL_QUALIFIED,
            "marginal": LEVEL_MARGINAL,
            "cmk_acceptance": CMK_ACCEPTANCE,
        },
    })
    return out


def level_to_label(level: str) -> str:
    """能力等级枚举 → 中文标签。"""
    return LEVEL_LABELS.get(level, level)


# ---------------------------------------------------------------------------
# 控制图辅助小工具
# ---------------------------------------------------------------------------
def moving_average(values: List[float], window: int = 5) -> List[Optional[float]]:
    """滑动平均（前 ``window-1`` 个位置为 None）。"""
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


def consecutive_run(values: List[float], above: Optional[float] = None,
                    below: Optional[float] = None) -> int:
    """从末尾往前数连续满足条件的点数。"""
    count = 0
    for v in reversed(values):
        hit = (above is not None and v >= above) or (below is not None and v <= below)
        if not hit:
            break
        count += 1
    return count


__all__ = [
    "LEVEL_EXCELLENT", "LEVEL_QUALIFIED", "LEVEL_MARGINAL", "CMK_ACCEPTANCE",
    "LEVEL_LABELS",
    "mean", "std", "variance", "zscore", "percentile", "iqr",
    "normality_test", "histogram_bins", "histogram_counts", "fit_normal",
    "capability_indices", "level_of", "level_to_label", "cmk_verdict",
    "moving_average", "consecutive_run",
]
