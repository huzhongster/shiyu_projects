#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""控制图（SPC）公共库：I-MR / Xbar-R / 判异准则 / 能力指数的就绪度。

五个必须接受的现实
------------------
1. **没有规范限**。78 个点位的 ``lsl`` / ``usl`` / ``target`` 全是 ``null``，
   所以 Cp/Cpk/Ppk **一律不可计算**。任何输出都必须带 ``null`` 和一句为什么，
   不许拿实测分布反推出来的「建议限」冒充规范限。
2. **单值序列在漂移**。``PW_T_CYC`` 当天斜率 −1.00 s/h（r² 0.832），
   经典 I-MR 用移动极差估 σ，会把「缓慢漂移」判成「持续失控」——
   实测不加处理时 350 个点里 276 个超出均值±3σ（78.9 %）。
   正确做法是先扣趋势，用**残差控制图**，并在输出里说明这不是经典 Shewhart 图。
3. **循环时间分布双峰**（去重后峰在 89.02 / 100.72，谷底只有较小峰的 8.9 %），
   ``均值 ± 3σ`` 会把谷里的合法样本判成异常。双峰序列改用**稳健限**
   （中位数 ± k × 稳健 σ），并且不输出任何能力指数。
4. **同一个读数会被重复上报**。采样周期短于过程变化周期，``PW_T_CYC`` 961 个
   原始读数里 611 个与前一个完全相同：960 个移动极差里 611 个是 0，
   中位移动极差为 0 ⇒ 稳健 σ 无法估计，平均移动极差从 0.400 s 掉到 0.146 s，
   经典 I-MR 的超限点从 276/350（78.9 %）涨到 873/961（90.8 %）。
   所以建图前必须压掉连续重复读数（``dedupe``）。
5. **子组要靠 1 分钟 rollup 拼**。原始表周期 40~60 s，1 分钟窗口约 1 个样本，
   所以 Xbar-R 的子组是「连续 N 个原始读数」，子组内不自相关这条前提只能近似成立，
   子组数 < ``spc.min_subgroups`` 时直接拒绝建图。

因此本库的核心不是画线，而是**先判断这张图该不该画、该用哪种口径画**：
``chart_choice()`` 给出 ``imr`` / ``robust`` / ``residual`` 三选一及理由，
不允许调用方自己挑。
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parents[1] / "_shared",
           _HERE.parents[1] / "cc-cycle-time" / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cc_db as db              # noqa: E402
import cc_dict as cd            # noqa: E402
import cc_prep                  # noqa: E402
import cc_stats as st           # noqa: E402

TZ = timezone(timedelta(hours=8))

#: 极差图/均值图的传统常数（子组大小 → 系数）。
D2 = {2: 1.128, 3: 1.693, 4: 2.059, 5: 2.326, 6: 2.534, 7: 2.704,
      8: 2.847, 9: 2.970, 10: 3.078}
A2 = {2: 1.880, 3: 1.023, 4: 0.729, 5: 0.577, 6: 0.483, 7: 0.419,
      8: 0.373, 9: 0.337, 10: 0.308}
D3 = {2: 0, 3: 0, 4: 0, 5: 0, 6: 0, 7: 0.076, 8: 0.136, 9: 0.184, 10: 0.223}
D4 = {2: 3.267, 3: 2.574, 4: 2.282, 5: 2.114, 6: 2.004, 7: 1.924,
      8: 1.864, 9: 1.816, 10: 1.777}

#: 正态分布下 |相邻差| 的中位数与 σ 的比值，用于稳健 σ 估计。
MR_MEDIAN_TO_SIGMA = 0.9539

#: 漂移判定：残差图只有在趋势显著时才启用。
RESIDUAL_MIN_R2 = 0.5
RESIDUAL_MIN_SIGMA = 2.0


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def cfg() -> Dict[str, Any]:
    return cd.thresholds().get("spc", {}) or {}


def subgroup_size() -> int:
    return int(cfg().get("subgroup_size") or 5)


def min_subgroups() -> int:
    return int(cfg().get("min_subgroups") or 20)


def chart_kind() -> str:
    return str(cfg().get("chart") or "I-MR")


def rules_cfg() -> List[Dict[str, Any]]:
    out = []
    for r in (cfg().get("rules") or []):
        if isinstance(r, dict) and r.get("id"):
            out.append(r)
    return out


def capability_cfg() -> Dict[str, Any]:
    return cfg().get("capability") or {}


def requires_spec() -> bool:
    return bool(capability_cfg().get("requires_spec", True))


def cpk_good() -> float:
    return float(capability_cfg().get("cpk_good") or 1.33)


def cpk_marginal() -> float:
    return float(capability_cfg().get("cpk_marginal") or 1.0)


def suggested_k() -> float:
    v = (capability_cfg().get("suggested_limits") or {}).get("k")
    return float(v) if isinstance(v, (int, float)) else 3.0


def cycle_param() -> str:
    return str((cd.thresholds().get("cycle_time") or {}).get("cycle_param")
               or "PW_T_CYC")


def idle_cap_ratio() -> float:
    return float((cd.thresholds().get("cycle_time") or {}).get("idle_cap_ratio")
                 or 1.5)


# ---------------------------------------------------------------------------
# 时间与格式
# ---------------------------------------------------------------------------
def local_dt(ms: float) -> datetime:
    return datetime.fromtimestamp(float(ms) / 1000.0, TZ)


def tf(ms: Optional[float]) -> str:
    return local_dt(ms).strftime("%m-%d %H:%M") if ms else "—"


def tf_full(ms: Optional[float]) -> str:
    return local_dt(ms).strftime("%Y-%m-%d %H:%M") if ms else "—"


def tf_sec(ms: Optional[float]) -> str:
    return local_dt(ms).strftime("%H:%M:%S") if ms else "—"


def dur(sec: Optional[float]) -> str:
    if sec is None:
        return "—"
    sec = float(sec)
    if sec < 90:
        return f"{sec:.0f} s"
    if sec < 5400:
        return f"{sec / 60:.1f} min"
    return f"{sec / 3600:.2f} h"


# ---------------------------------------------------------------------------
# 取数
# ---------------------------------------------------------------------------
def measurable_modes() -> Tuple[str, ...]:
    return ("periodic_60s", "periodic_59s", "periodic_3s", "event_driven")


def measurable_points(device: str) -> List[Dict[str, Any]]:
    out = []
    for p in cd.points_of_device(device):
        mode = p.get("valueMode") or p.get("byValueMode")
        n = (p.get("stats") or {}).get("count") or 0
        if mode in measurable_modes() and n >= 30:
            out.append(p)
    out.sort(key=lambda p: (p.get("paramCode") != cycle_param(),
                            p.get("paramCode") or ""))
    return out


def pick_device(token: Optional[str] = None) -> Dict[str, Any]:
    if token:
        dev = cd.resolve_device(token)
        if not dev:
            raise RuntimeError(f"未知设备：{token}")
        return dev
    for dev in cd.all_devices():
        for p in cd.points_of_device(dev["deviceId"]):
            if p.get("paramCode") == cycle_param():
                return dev
    devs = cd.all_devices()
    if not devs:
        raise RuntimeError("字典里没有任何设备")
    return devs[0]


def load(device: str, param: str, start: Optional[str] = None,
         stop: Optional[str] = None, *, trim_freeze: bool = True,
         warmup: Optional[float] = None, cap_long: bool = True,
         dedupe_dups: bool = True
         ) -> Tuple[List[Tuple[int, float]], Dict[str, Any]]:
    """取一条序列，按需裁冻结前缀、剔除长读数（停机累计）、压掉重复上报。

    返回 ``(pairs, info)``；``info`` 里带原始样本数、各步丢弃量与说明。
    """
    s, e = db.resolve_range(start=start, stop=stop)
    pairs = db.fetch_one(device, param, start=s, stop=e)
    info: Dict[str, Any] = {"rawCount": len(pairs), "trimmed": False,
                            "dropped": 0, "longDropped": 0, "dupRemoved": 0,
                            "cap": None, "runs": None,
                            "rawFirstMs": pairs[0][0] if pairs else None,
                            "rawLastMs": pairs[-1][0] if pairs else None}
    if not pairs:
        return [], info
    if trim_freeze:
        series, tinfo = cc_prep.trim({(device, param): pairs}, warmup=warmup)
        pairs = series.get((device, param)) or []
        info.update(tinfo)
        info["rawCount"] = tinfo.get("rawCount", info["rawCount"])
    if cap_long and param == cycle_param() and pairs:
        vals = sorted(v for _, v in pairs if v > 0)
        if vals:
            med = st.percentile(vals, 50)
            cap = med * idle_cap_ratio()
            kept = [(ts, v) for ts, v in pairs if 0 < v <= cap]
            info["longDropped"] = len(pairs) - len(kept)
            info["cap"] = cap
            pairs = kept
    if dedupe_dups and pairs:
        pairs, dinfo = dedupe(pairs)
        info["dupRemoved"] = dinfo["removed"]
        info["runs"] = dinfo["kept"]
    info["n"] = len(pairs)
    return pairs, info


def prep_note(info: Dict[str, Any]) -> str:
    if not info:
        return "未做数据准备。"
    if not info.get("trimmed") and not info.get("longDropped") \
            and not info.get("dupRemoved"):
        return (f"未发现冻结前缀，使用完整窗口（原始 {info.get('rawCount', 0)} 个读数）。")
    bits = []
    if info.get("trimmed"):
        bits.append(cc_prep.note(info))
    else:
        bits.append(f"未做冻结裁剪（原始 {info.get('rawCount', 0)} 个读数）")
    if info.get("longDropped"):
        bits.append(f"另剔除 {info['longDropped']} 个长读数（> "
                    f"{info.get('cap'):.2f} s，停机累计值）")
    if info.get("dupRemoved") and info["dupRemoved"] >= 5:
        bits.append(f"压掉 {info['dupRemoved']} 个连续重复上报（剩 "
                    f"{info.get('runs')} 段不同取值；采样比过程快，同一读数会"
                    "被重复上报多次）")
    elif info.get("dupRemoved"):
        bits.append(f"压掉 {info['dupRemoved']} 个连续重复上报")
    return "；".join(bits) + "。"


def cap_of(pairs: Sequence[Tuple[int, float]]) -> Optional[float]:
    vals = sorted(v for _, v in pairs if v > 0)
    if not vals:
        return None
    return st.percentile(vals, 50) * idle_cap_ratio()


# ---------------------------------------------------------------------------
# σ 估计
# ---------------------------------------------------------------------------
def mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def stdev(xs: Sequence[float]) -> Optional[float]:
    n = len(xs)
    if n < 2:
        return None
    m = mean(xs)
    return (sum((x - m) ** 2 for x in xs) / (n - 1)) ** 0.5


def moving_ranges(values: Sequence[float]) -> List[float]:
    return [abs(b - a) for a, b in zip(values, values[1:])]


def dedupe(pairs: Sequence[Tuple[int, float]]) -> Tuple[List[Tuple[int, float]],
                                                        Dict[str, Any]]:
    """压掉**连续重复读数**，每个连续相同的值只保留第一次出现。

    为什么必须做：采样周期（40~60 s）比循环周期（~94 s）短，同一个读数会被
    重复上报多次。``PW_T_CYC`` 2026-08-01 裁剪后剩 961 个点，其中只有 **350 段**
    连续不同值，611 个是重复上报。移动极差因此被大量 0 主导——960 个移动极差里
    611 个是 0，中位移动极差为 0（稳健 σ 直接无法估计），平均移动极差从
    0.4002 s 掉到 0.1455 s ⇒ σ̂ 从 0.400 s 掉到 0.146 s ⇒ 经典 I-MR 的超限点
    从 276/350（78.9 %）涨到 873/961（90.8 %）。那不是失控，是口径错。
    """
    out: List[Tuple[int, float]] = []
    last = None
    for ts, v in pairs:
        if last is None or v != last:
            out.append((ts, v))
            last = v
    return out, {"kept": len(out), "removed": len(pairs) - len(out),
                 "rawCount": len(pairs)}


def sigma_from_mr(values: Sequence[float]) -> Optional[float]:
    """经典 I-MR 的 σ 估计：平均移动极差 / d2（n=2 时 1.128）。

    移动极差全为 0（序列被重复上报压成一条线）时返回 ``None``——
    不返回 0，否则控制限会塌成中心线。
    """
    mr = moving_ranges(values)
    if len(mr) < 2:
        return None
    m = mean(mr)
    return (m / D2[2]) if m > 0 else None


def sigma_robust(values: Sequence[float]) -> Optional[float]:
    """稳健 σ：相邻差绝对值的中位数 / 0.9539，抗单点跳变与双峰。

    中位数为 0（一半以上是重复读数）时返回 ``None``。
    """
    mr = moving_ranges(values)
    if len(mr) < 3:
        return None
    med = st.percentile(mr, 50)
    return (med / MR_MEDIAN_TO_SIGMA) if med > 0 else None


def sigma_spread(values: Sequence[float]) -> Optional[float]:
    """整体分散的稳健 σ：``1.4826 × MAD``（对双峰、平台、跳变都不敏感）。"""
    if len(values) < 10:
        return None
    med = st.percentile(values, 50)
    mad = st.percentile([abs(v - med) for v in values], 50)
    s = 1.4826 * mad
    return s if s > 0 else None


def sigma_basis(values: Sequence[float]) -> Dict[str, Any]:
    """判定该用「短期σ」还是「整体σ」建限，返回两个估计与结论。

    短期 σ（移动极差）只反映相邻两点的抖动。当序列由**平台 + 跳变**构成时，
    移动极差里只有平台内部的微小抖动，跳变只占一个极差，于是 σ_短期 被严重
    低估，控制限收得过窄，所有不在中位平台上的点都被判超限。实测
    ``AT_P_NACC_A1``：σ_短期 1.1847，整体稳健 σ 15.5149，比值 13.1，
    用短期 σ 建限时 **98.7 %** 的点超限——这不是过程失控，是口径错。

    判据：``rMAD > 2 × σ_短期`` 即认为序列存在水平跳变，改用整体 σ。
    """
    local = sigma_from_mr(values)
    local_rob = sigma_robust(values)
    spread = sigma_spread(values)
    ratio = (spread / local) if (local and spread) else None
    shifted = bool(spread and local and spread > 2.0 * local)
    eff = local_rob or local
    if shifted and spread:
        eff = max(eff or 0.0, spread) or spread
    return {"local": local, "localRobust": local_rob, "spread": spread,
            "ratio": ratio, "levelShift": shifted, "effective": eff}


def sigma_residual(pairs: Sequence[Tuple[int, float]]
                   ) -> Tuple[Optional[float], Dict[str, Any]]:
    """扣掉线性趋势后的残差 σ（OLS 残差标准误），同时返回趋势信息。

    这里**不用**移动极差估 σ。移动极差只反映相邻两点的局部抖动；本项目的过程
    既有缓慢漂移又有双峰（91 s / 100 s 两个工位状态），局部抖动只有 0.4 s，
    而残差真实分散达到 ±8 s。用局部 σ 建限，实测 350 个残差点**全部**判 WE1。
    残差图的意义是「扣除趋势后还有没有可解释的结构」，因此 σ 必须取残差自身
    的标准误 ``sqrt(SSE / (n - 2))``。
    """
    if len(pairs) < 10:
        return None, {}
    xs = [ts for ts, _ in pairs]
    ys = [v for _, v in pairs]
    tr = st.ols_trend(xs, ys)
    if not tr or tr.get("slope") is None:
        return None, {}
    resid = [y - (tr["slope"] * x + tr["intercept"])
             for (x, y) in zip(xs, ys)]
    sse = sum(r * r for r in resid)
    sigma = (sse / (len(resid) - 2)) ** 0.5 if len(resid) > 2 else None
    dr = st.drift(xs, ys)
    out = {"slopePerHour": tr["slope"] * 3600.0 * 1000.0,
           "r2": tr.get("r2"), "driftSigma": (dr or {}).get("drift_sigma"),
           "drifted": bool((dr or {}).get("drifted")),
           "totalChange": tr.get("total_change"),
           "sigmaLocal": sigma_from_mr(resid),
           "sigmaSpread": sigma}
    return sigma, out


# ---------------------------------------------------------------------------
# 分布形态
# ---------------------------------------------------------------------------
def modality(values: Sequence[float], *, max_bins: int = 24,
             min_peak_share: float = 0.10,
             min_trough_ratio: float = 0.5) -> Dict[str, Any]:
    """粗略双峰判定：直方图里出现两个相隔 ≥ 2 个桶的峰，且谷底 < 小峰的 50%。

    桶数刻意取得很少（``n ** 0.4``，上限 24）：961 个样本分 15 个桶，每桶约 60 个，
    谷底才有统计意义。桶数取多（≥ 40）时大量空桶会把任意两个尖峰判成「双峰」，
    实测会把单峰的 ``PW_V_CF``（4.4~4.8 单簇 + 少量低值尾巴）误判。

    两个峰各自至少要占 ``min_peak_share`` 的样本，否则只是尾巴不是模态。
    """
    vals = sorted(values)
    n = len(vals)
    if n < 30:
        return {"bimodal": False, "reason": "样本不足 30，不做形态判定",
                "peaks": [], "troughRatio": None, "bins": 0}
    lo, hi = vals[0], vals[-1]
    if hi <= lo:
        return {"bimodal": False, "reason": "全部取值相同", "peaks": [],
                "troughRatio": None, "bins": 0}
    nb = max(6, min(max_bins, int(n ** 0.4)))
    width = (hi - lo) / nb
    counts = [0] * nb
    for v in vals:
        counts[min(nb - 1, int((v - lo) / width))] += 1

    peaks = [i for i in range(nb)
             if counts[i] / n >= min_peak_share
             and (i == 0 or counts[i] > counts[i - 1])
             and (i == nb - 1 or counts[i] >= counts[i + 1])]
    if not peaks:
        peaks = [max(range(nb), key=lambda i: counts[i])]

    best = None
    for i in peaks:
        for j in peaks:
            if j - i < 2:
                continue
            trough = min(counts[i + 1:j])
            smaller = min(counts[i], counts[j])
            ratio = trough / smaller if smaller else 1.0
            if best is None or ratio < best[0]:
                best = (ratio, i, j, trough, smaller)

    def peak(i: int) -> Dict[str, Any]:
        return {"center": lo + (i + 0.5) * width, "count": counts[i],
                "share": counts[i] / n}

    if best is None:
        top = max(peaks, key=lambda i: counts[i])
        return {"bimodal": False, "reason": "直方图只有一个主峰",
                "peaks": [peak(top)], "troughRatio": None, "bins": nb}
    ratio, i, j, trough, smaller = best
    is_bi = ratio < min_trough_ratio
    return {
        "bimodal": is_bi,
        "reason": (f"两峰间谷底只有较小峰的 {ratio:.0%}"
                   if is_bi
                   else f"两峰间谷底占较小峰的 {ratio:.0%}（≥ "
                        f"{min_trough_ratio:.0%}），不判双峰"),
        "peaks": [peak(i), peak(j)],
        "troughRatio": ratio,
        "troughCount": trough,
        "bins": nb,
        "binWidth": width,
    }


def autocorr1(values: Sequence[float]) -> Optional[float]:
    """滞后 1 自相关。判异准则的独立性前提是否成立，就看这个数。"""
    if len(values) < 10:
        return None
    return st.pearson(values[:-1], values[1:])


def autocorr_warn() -> float:
    return float(cfg().get("autocorr_warn") or 0.5)


def autocorr_note(values: Sequence[float], *, rho: Optional[float] = None) -> str:
    """自相关提示；低于阈值返回空串。"""
    r = autocorr1(values) if rho is None else rho
    if r is None:
        return ""
    th = autocorr_warn()
    if abs(r) <= th:
        return ""
    return (f"滞后 1 自相关 {r:.3f} > {th:g}：序列强自相关，Western Electric "
            "准则假设样本独立，WE2/WE5/WE6 在强自相关下几乎恒真，"
            "默认只启用 WE1（超限），其余需显式打开并谨慎解读。")


# ---------------------------------------------------------------------------
# 控制图
# ---------------------------------------------------------------------------
def imr(values: Sequence[float], *, sigma: Optional[float] = None,
        k: float = 3.0) -> Dict[str, Any]:
    """单值图：CL = 均值，UCL/LCL = CL ± kσ（σ 默认取移动极差估计）。"""
    if not values:
        return {}
    cl = mean(values)
    s = sigma if sigma is not None else sigma_from_mr(values)
    s_rob = sigma_robust(values)
    out = {"chart": "I-MR", "n": len(values), "cl": cl, "sigma": s,
           "sigmaRobust": s_rob,
           "ucl": (cl + k * s) if s else None,
           "lcl": (cl - k * s) if s else None}
    mr = moving_ranges(values)
    if mr:
        mr_bar = mean(mr)
        out["mr"] = {"cl": mr_bar, "ucl": D4[2] * mr_bar,
                     "lcl": D3[2] * mr_bar, "max": max(mr), "n": len(mr)}
    return out


def robust_chart(values: Sequence[float], *, k: float = 3.0,
                 sigma: Optional[float] = None) -> Dict[str, Any]:
    """稳健图：CL = 中位数，限 = CL ± k × 稳健 σ。

    σ 默认按 :func:`sigma_basis` 选择：序列存在水平跳变时用整体稳健 σ
    （``1.4826 × MAD``），否则用差分稳健 σ。
    """
    if not values:
        return {}
    cl = st.percentile(values, 50)
    basis = sigma_basis(values)
    s = sigma if sigma is not None else basis["effective"]
    return {"chart": "robust", "n": len(values), "cl": cl, "sigma": s,
            "basis": basis,
            "ucl": (cl + k * s) if s else None,
            "lcl": (cl - k * s) if s else None}


def residual_chart(pairs: Sequence[Tuple[int, float]],
                   *, k: float = 3.0) -> Dict[str, Any]:
    """残差图：扣掉线性趋势后，对残差建 I-MR（CL = 0，σ 取残差标准误）。"""
    if len(pairs) < 10:
        return {}
    xs = [ts for ts, _ in pairs]
    ys = [v for _, v in pairs]
    tr = st.ols_trend(xs, ys)
    if not tr or tr.get("slope") is None:
        return {}
    t0 = xs[0]
    resid = [(x, y - (tr["slope"] * x + tr["intercept"]))
             for (x, y) in zip(xs, ys)]
    vals = [v for _, v in resid]
    sse = sum(r * r for r in vals)
    s = (sse / (len(vals) - 2)) ** 0.5 if len(vals) > 2 else None
    dr = st.drift(xs, ys) or {}
    return {"chart": "residual", "n": len(resid), "cl": 0.0, "sigma": s,
            "sigmaLocal": sigma_from_mr(vals),
            "ucl": (k * s) if s else None, "lcl": (-k * s) if s else None,
            "trend": {"slopePerHour": tr["slope"] * 3600.0 * 1000.0,
                      "r2": tr.get("r2"),
                      "driftSigma": dr.get("drift_sigma"),
                      "drifted": bool(dr.get("drifted")),
                      "totalChange": tr.get("total_change")},
            "points": resid}


def subgroups(pairs: Sequence[Tuple[int, float]], size: int
              ) -> List[Dict[str, Any]]:
    """把连续 ``size`` 个读数拼成一个子组（1 分钟 rollup 下 1 桶≈1 点）。"""
    out = []
    for i in range(0, len(pairs) - size + 1, size):
        grp = pairs[i:i + size]
        vals = [v for _, v in grp]
        out.append({"index": len(out) + 1, "startMs": grp[0][0],
                    "endMs": grp[-1][0], "mean": mean(vals),
                    "range": max(vals) - min(vals), "n": len(vals)})
    return out


def xbar_r(pairs: Sequence[Tuple[int, float]], *, size: Optional[int] = None
           ) -> Dict[str, Any]:
    """Xbar-R 图；子组数不足 ``min_subgroups`` 时返回 ``{"ok": False}``。"""
    n_sub = size or subgroup_size()
    if n_sub not in A2:
        return {"ok": False, "reason": f"子组大小 {n_sub} 不在 2~10 的支持范围"}
    subs = subgroups(pairs, n_sub)
    if len(subs) < min_subgroups():
        return {"ok": False,
                "reason": (f"子组数 {len(subs)} < min_subgroups={min_subgroups()}"
                           "，控制限不可靠"),
                "nSubgroups": len(subs), "subgroupSize": n_sub}
    r_bar = mean([s["range"] for s in subs])
    x_bar = mean([s["mean"] for s in subs])
    return {"ok": True, "subgroupSize": n_sub, "nSubgroups": len(subs),
            "cl": x_bar, "ucl": x_bar + A2[n_sub] * r_bar,
            "lcl": x_bar - A2[n_sub] * r_bar,
            "range": {"cl": r_bar, "ucl": D4[n_sub] * r_bar,
                      "lcl": D3[n_sub] * r_bar},
            "sigma": r_bar / D2[n_sub], "subgroups": subs}


def chart_choice(pairs: Sequence[Tuple[int, float]],
                 *, modality_info: Optional[Dict[str, Any]] = None
                 ) -> Dict[str, Any]:
    """决定这张图该用哪种口径，并给出理由。顺序：漂移 > 双峰 > 经典 I-MR。"""
    vals = [v for _, v in pairs]
    s_res, trend = sigma_residual(pairs)
    mod = modality_info if modality_info is not None else modality(vals)
    basis = sigma_basis(vals)
    r2 = (trend or {}).get("r2") or 0.0
    dsig = (trend or {}).get("driftSigma") or 0.0
    if trend and r2 >= RESIDUAL_MIN_R2 and dsig >= RESIDUAL_MIN_SIGMA:
        return {"kind": "residual",
                "reason": (f"序列存在显著线性趋势（斜率 "
                           f"{trend['slopePerHour']:+.4g}/h，r² {r2:.3f}，"
                           f"漂移量 {dsig:.2f}σ）：经典 I-MR 会把漂移判成失控，"
                           "改用扣趋势后的残差图"),
                "trend": trend, "modality": mod, "sigmaResidual": s_res,
                "basis": basis}
    if basis.get("levelShift"):
        return {"kind": "robust",
                "reason": (f"序列由平台+跳变构成（整体稳健 σ "
                           f"{basis['spread']:.4g} 是短期 σ "
                           f"{basis['local']:.4g} 的 {basis['ratio']:.1f} 倍）："
                           "用移动极差建限会把不在中位平台上的点全判超限，"
                           "改用中位数 ± 整体稳健 σ"),
                "trend": trend, "modality": mod, "sigmaResidual": s_res,
                "basis": basis}
    if mod.get("bimodal"):
        pk = mod.get("peaks") or []
        return {"kind": "robust",
                "reason": ("分布双峰（峰在 "
                           + " / ".join(f"{p['center']:.4g}" for p in pk)
                           + f"，谷底占比 {mod.get('troughRatio'):.0%}）："
                           "均值±3σ 会把谷里的合法样本判成异常，改用稳健限"),
                "trend": trend, "modality": mod, "sigmaResidual": s_res,
                "basis": basis}
    return {"kind": "imr",
            "reason": (f"未见显著趋势（r² {r2:.3f}）且分布单峰、无水平跳变，"
                       "使用经典 I-MR（σ 由移动极差估计）"),
            "trend": trend, "modality": mod, "sigmaResidual": s_res,
            "basis": basis}


# ---------------------------------------------------------------------------
# 判异准则
# ---------------------------------------------------------------------------
def chart_for(pairs: Sequence[Tuple[int, float]], *, k: float = 3.0,
              choice: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """按 :func:`chart_choice` 的结论直接建图，返回统一结构。

    ``{kind, label, cl, sigma, ucl, lcl, points, n, extra}``；``points`` 是真正
    参与判异判据的序列（残差图里是残差，其它图是原始读数）。
    """
    if not pairs:
        return {}
    ch = choice or chart_choice(pairs)
    kind = ch.get("kind") or "imr"
    if kind == "residual":
        rc = residual_chart(pairs, k=k)
        if not rc:
            return {}
        return {"kind": "residual", "label": "残差图（扣线性趋势）",
                "cl": 0.0, "sigma": rc.get("sigma"),
                "ucl": rc.get("ucl"), "lcl": rc.get("lcl"),
                "points": rc.get("points") or [], "n": rc.get("n"),
                "sigmaLocal": rc.get("sigmaLocal"), "trend": rc.get("trend"),
                "choice": ch}
    vals = [v for _, v in pairs]
    if kind == "robust":
        rc = robust_chart(vals, k=k)
        return {"kind": "robust", "label": "稳健图（中位数 ± k×稳健σ）",
                "cl": rc.get("cl"), "sigma": rc.get("sigma"),
                "ucl": rc.get("ucl"), "lcl": rc.get("lcl"),
                "points": list(pairs), "n": len(pairs),
                "basis": rc.get("basis"), "choice": ch}
    rc = imr(vals, k=k)
    return {"kind": "imr", "label": "经典 I-MR（均值 ± k×移动极差σ）",
            "cl": rc.get("cl"), "sigma": rc.get("sigma"),
            "ucl": rc.get("ucl"), "lcl": rc.get("lcl"),
            "points": list(pairs), "n": len(pairs), "mr": rc.get("mr"),
            "choice": ch}


def _side(v: float, cl: float) -> int:
    if v > cl:
        return 1
    if v < cl:
        return -1
    return 0


def we_rules(points: Sequence[Tuple[int, float]], *, cl: float,
             sigma: Optional[float], rules: Optional[Sequence[Dict[str, Any]]] = None
             ) -> List[Dict[str, Any]]:
    """按配置逐条跑 Western Electric 判异，返回违规段列表。

    ``points`` 是 ``[(ts_ms, value)]``（残差图就传残差序列，cl 传 0）。
    """
    if not points or sigma is None or sigma <= 0:
        return []
    defs = list(rules if rules is not None else rules_cfg())
    vals = [v for _, v in points]
    ts = [t for t, _ in points]
    out: List[Dict[str, Any]] = []

    def emit(d: Dict[str, Any], idxs: Sequence[int], detail: str) -> None:
        out.append({"rule": d.get("id"), "name": d.get("name"),
                    "startMs": ts[idxs[0]], "endMs": ts[idxs[-1]],
                    "hitCount": len(idxs), "detail": detail,
                    "idx": list(idxs)})

    for d in defs:
        if not d.get("enabled", True):
            continue
        rid = d.get("id")
        k = float(d.get("k") or 0)
        n = int(d.get("n") or 0)
        if rid == "WE1":                     # 1 点（或连续多点）超出 kσ
            group: List[int] = []
            for i, v in enumerate(vals):
                if abs(v - cl) > k * sigma:
                    group.append(i)
                    continue
                if group:
                    dev = max(abs(vals[j] - cl) / sigma for j in group)
                    emit(d, group,
                         f"{len(group)} 点超出 {k:g}σ（最大偏离 {dev:.2f}σ）")
                    group = []
            if group:
                dev = max(abs(vals[j] - cl) / sigma for j in group)
                emit(d, group,
                     f"{len(group)} 点超出 {k:g}σ（最大偏离 {dev:.2f}σ）")
        elif rid == "WE2":                   # 连续 n 点同侧
            run = 1
            for i in range(1, len(vals)):
                if _side(vals[i], cl) == _side(vals[i - 1], cl) != 0:
                    run += 1
                else:
                    run = 1
                if run >= n:
                    emit(d, list(range(i - n + 1, i + 1)),
                         f"连续 {n} 点在中心线"
                         f"{'上' if _side(vals[i], cl) > 0 else '下'}方")
                    run = 0
        elif rid == "WE3":                   # 连续 n 点单调
            up = down = 1
            for i in range(1, len(vals)):
                up = up + 1 if vals[i] > vals[i - 1] else 1
                down = down + 1 if vals[i] < vals[i - 1] else 1
                if up >= n or down >= n:
                    emit(d, list(range(i - n + 1, i + 1)),
                         f"连续 {n} 点单调{'上升' if up >= n else '下降'}")
                    up = down = 1
        elif rid == "WE4":                   # 上下交替
            run = 1
            for i in range(2, len(vals)):
                a, b, c = vals[i - 2], vals[i - 1], vals[i]
                if (b > a and b > c) or (b < a and b < c):
                    run += 1
                else:
                    run = 1
                if run >= n:
                    emit(d, list(range(i - n + 1, i + 1)),
                         f"连续 {n} 点上下交替")
                    run = 0
        elif rid in ("WE5", "WE6", "WE7", "WE8"):
            need, hit = n, int(d.get("hit") or n)
            if rid == "WE7":                 # 连续 n 点在 1σ 内
                streak = 0
                for i, v in enumerate(vals):
                    streak = streak + 1 if abs(v - cl) < k * sigma else 0
                    if streak >= need:
                        emit(d, list(range(i - need + 1, i + 1)),
                             f"连续 {need} 点落在 ±{k:g}σ 内（过于整齐）")
                        streak = 0
                continue
            if rid == "WE8":                 # 连续 n 点在 1σ 外
                streak = 0
                for i, v in enumerate(vals):
                    streak = streak + 1 if abs(v - cl) > k * sigma else 0
                    if streak >= need:
                        emit(d, list(range(i - need + 1, i + 1)),
                             f"连续 {need} 点落在 ±{k:g}σ 外")
                        streak = 0
                continue
            last_end = -1
            for i in range(need - 1, len(vals)):
                start = i - need + 1
                if start <= last_end:        # 同一段只报一次，不滑窗重复计数
                    continue
                win = vals[start:i + 1]
                above = sum(1 for v in win if (v - cl) > k * sigma)
                below = sum(1 for v in win if (cl - v) > k * sigma)
                if above >= hit or below >= hit:
                    emit(d, list(range(start, i + 1)),
                         f"连续 {need} 点中 {max(above, below)} 点超出 "
                         f"{'上' if above >= hit else '下'}侧 {k:g}σ")
                    last_end = i
    out.sort(key=lambda r: (r["startMs"], r["rule"]))
    return out


def violation_summary(vios: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按准则聚合成 ``[{rule, name, count, hits, firstMs, lastMs}]``。"""
    agg: Dict[str, Dict[str, Any]] = {}
    for v in vios:
        a = agg.setdefault(v["rule"], {"rule": v["rule"], "name": v["name"],
                                      "count": 0, "hits": 0,
                                      "firstMs": v["startMs"],
                                      "lastMs": v["endMs"]})
        a["count"] += 1
        a["hits"] += v.get("hitCount") or 0
        a["firstMs"] = min(a["firstMs"], v["startMs"])
        a["lastMs"] = max(a["lastMs"], v["endMs"])
    return sorted(agg.values(), key=lambda x: (-x["count"], x["rule"]))


def violation_density(vios: Sequence[Dict[str, Any]], n: int) -> float:
    """被判据点占总点数的比例（同一段只算一次，按时间戳去重）。"""
    if not n:
        return 0.0
    seen = set()
    for v in vios:
        seen.update(v.get("idx") or [])
    return len(seen) / n


def stability_verdict(vios: Sequence[Dict[str, Any]], n: int,
                      *, density_warn: float = 0.10) -> Dict[str, Any]:
    """把违规密度翻译成一句人话，避免把「口径错」当成「过程失控」。"""
    dens = violation_density(vios, n)
    if not vios:
        return {"density": 0.0, "verdict": "受控",
                "text": f"{n} 个点未触发任何启用中的判异准则。"}
    if dens > density_warn:
        return {"density": dens, "verdict": "口径存疑",
                "text": (f"{dens:.1%} 的点被判据命中——占比过高，通常意味着"
                         "序列不平稳（漂移/水平跳变/双峰），控制限只能当对照线，"
                         "不能当单点报警阈值。先用 spc_report 看该用哪种图。")}
    return {"density": dens, "verdict": "有异常段",
            "text": (f"{dens:.1%} 的点被判据命中，共 {len(vios)} 段；"
                     "按规则逐段核对工艺侧事件。")}


# ---------------------------------------------------------------------------
# 能力指数与建议限
# ---------------------------------------------------------------------------
def sigma_within(pairs: Sequence[Tuple[int, float]],
                 *, size: Optional[int] = None) -> Dict[str, Any]:
    """**组内 σ**（Cp/Cpk 口径）：优先 Xbar-R 的 ``r̄ / d2``。

    为什么不能直接用整体 σ：过程里混了换型/换工位造成的水平差异时，整体 σ 把
    那部分变异也算进分母，Cp 被系统性拉低；而 Cp 的定义本来就是「只算普通原因」。

    降级链（``degraded=True`` 会如实标出来，不静默）：
    Xbar-R 子组不够 → 移动极差 ``MR̄/d2`` → 整体 σ。

    Returns:
        ``{value, method, subgroup_size, n_subgroups, degraded, reason}``
    """
    vals = [v for _, v in pairs]
    n_sub = size or subgroup_size()
    res: Dict[str, Any] = {"value": None, "method": None, "subgroup_size": n_sub,
                           "n_subgroups": None, "degraded": False, "reason": None}
    xb: Dict[str, Any] = {}
    try:
        xb = xbar_r(pairs, size=n_sub)
    except Exception as exc:  # noqa: BLE001 —— 建限失败不该让能力计算崩掉
        res["reason"] = f"Xbar-R 失败：{exc}"
    if xb.get("ok") and xb.get("sigma"):
        res.update({"value": xb["sigma"], "method": "within_subgroup_range",
                    "n_subgroups": xb.get("nSubgroups"), "degraded": False})
        return res

    if not res["reason"]:
        res["reason"] = xb.get("reason")
    res["n_subgroups"] = xb.get("nSubgroups")
    s = sigma_from_mr(vals)
    if s:
        res.update({"value": s, "method": "moving_range",
                    "subgroup_size": 2, "degraded": True})
        return res
    res.update({"value": stdev(vals), "method": "overall",
                "subgroup_size": None, "degraded": True})
    return res


def sigma_short_term(pairs: Sequence[Tuple[int, float]],
                     *, size: Optional[int] = None,
                     max_subgroups: int = 20) -> Dict[str, Any]:
    """**短时 σ**（Cmk 口径）：只取数据开头 ``max_subgroups`` 个子组。

    Cmk（设备能力）的定义是「设备在**很短一段时间内**、不受换型/人员/批次影响
    的固有能力」，所以样本必须是开头一段连续生产，而不是全天数据。
    默认 20 子组 × 5 = 100 个样本，与 Cmk 常规取样（≥50 件）一致。

    这与 Cp/Cpk 用的是**不同口径**：项目里有段时间 ``Cmk`` 直接用 Cpk 的 σ，
    两个数恒等（缺陷 D4），Cmk 因此失去了「短时」的含义。
    """
    n_sub = size or subgroup_size()
    need = int(n_sub) * max(1, int(max_subgroups))
    head = list(pairs)[:need]
    res = sigma_within(head, size=n_sub)
    res["short_term"] = True
    res["short_term_n"] = len(head)
    res["short_term_subgroups"] = max(1, len(head) // int(n_sub))
    res["short_term_plan"] = {"subgroup_size": n_sub,
                              "max_subgroups": int(max_subgroups)}
    return res


def capability(values: Sequence[float], *, lsl: Optional[float] = None,
               usl: Optional[float] = None,
               sigma_short: Optional[float] = None,
               sigma_long: Optional[float] = None,
               method_short: Optional[str] = None,
               method_long: Optional[str] = None) -> Dict[str, Any]:
    """Cp/Cpk/Pp/Ppk。没有规范限就全部返回 ``None``，不猜。

    两套 σ 的区别（这是本项目 ``Pp≡Cp`` / ``CMK≡CPK`` 缺陷的修法）：

    * ``Cp / Cpu / Cpl / Cpk`` 用 ``sigma_short``（**组内** σ，只含普通原因）；
    * ``Pp / Ppu / Ppl / Ppk`` 用 ``sigma_long``（**整体** σ，含全部变异）。

    ``sigma_short`` / ``sigma_long`` 都不给时两者都取 ``stdev(values)`` ——
    与改造前完全一致，所以 ``suggested_limits`` 之类老调用方行为不变。
    """
    s_long = sigma_long if sigma_long else stdev(values)
    s_short = sigma_short if sigma_short else s_long
    out: Dict[str, Any] = {"n": len(values), "lsl": lsl, "usl": usl,
                           "mean": mean(values) if values else None,
                           "std": stdev(values),
                           "sigma_short": s_short, "sigma_long": s_long,
                           "sigma_method_short": method_short or (
                               "custom" if sigma_short else "overall"),
                           "sigma_method_long": method_long or (
                               "custom" if sigma_long else "overall"),
                           "cp": None, "cpk": None, "cpu": None, "cpl": None,
                           "pp": None, "ppk": None, "ppu": None, "ppl": None,
                           "computable": False, "reason": None}
    if lsl is None and usl is None:
        out["reason"] = "没有规范限（lsl/usl 均为 null），能力指数不可计算"
        return out
    s = s_short
    if not s:
        out["reason"] = "样本不足或标准差为 0，能力指数不可计算"
        return out
    m = out["mean"]
    if usl is not None:
        out["cpu"] = (usl - m) / (3 * s)
    if lsl is not None:
        out["cpl"] = (m - lsl) / (3 * s)
    if usl is not None and lsl is not None:
        out["cp"] = (usl - lsl) / (6 * s)
    cands = [v for v in (out["cpu"], out["cpl"]) if v is not None]
    if cands:
        out["cpk"] = min(cands)
        out["computable"] = True
        out["grade"] = ("充足" if out["cpk"] >= cpk_good()
                        else "临界" if out["cpk"] >= cpk_marginal()
                        else "不足")

    # 长期指数：分母换成整体 σ。整体 σ 为 0 时保持 None，不回到组内 σ 冒充
    sl = s_long
    if sl:
        if usl is not None:
            out["ppu"] = (usl - m) / (3 * sl)
        if lsl is not None:
            out["ppl"] = (m - lsl) / (3 * sl)
        if usl is not None and lsl is not None:
            out["pp"] = (usl - lsl) / (6 * sl)
        cands_l = [v for v in (out["ppu"], out["ppl"]) if v is not None]
        if cands_l:
            out["ppk"] = min(cands_l)
    return out


def suggested_limits(values: Sequence[float], *, k: Optional[float] = None
                     ) -> Dict[str, Any]:
    """由实测分布反推的**参考线**，永远不是规范限。"""
    if not values:
        return {}
    kk = suggested_k() if k is None else float(k)
    m = mean(values)
    s = stdev(values)
    med = st.percentile(values, 50)
    rob = sigma_robust(values)
    spread = sigma_spread(values)
    return {
        "k": kk,
        "classic": {"center": m, "sigma": s,
                    "lower": (m - kk * s) if s else None,
                    "upper": (m + kk * s) if s else None},
        "robust": {"center": med, "sigma": rob,
                   "lower": (med - kk * rob) if rob else None,
                   "upper": (med + kk * rob) if rob else None},
        "spread": {"center": med, "sigma": spread,
                   "lower": (med - kk * spread) if spread else None,
                   "upper": (med + kk * spread) if spread else None},
        "empirical": {"p0_135": st.percentile(values, 0.135),
                      "p50": med,
                      "p99_865": st.percentile(values, 99.865)},
        "disclaimer": ("建议限由实测数据反推，仅用于过程监控参考；"
                       "不得写入字典的 lsl/usl 字段，也不得据此计算 Cpk。"),
    }


def grade_line(cap: Dict[str, Any]) -> str:
    if not cap.get("computable"):
        return f"能力指数不可计算：{cap.get('reason')}"
    return (f"Cpk {cap['cpk']:.2f}（{cap.get('grade')}）")


def chart_label(kind: str) -> str:
    return {"imr": "经典 I-MR", "robust": "稳健限（中位数 ± kσ̂）",
            "residual": "残差图（扣线性趋势后的 I-MR）"}.get(kind, kind)
