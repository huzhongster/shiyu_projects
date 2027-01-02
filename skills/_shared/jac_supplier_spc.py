# -*- coding: utf-8 -*-
"""skills._shared.jac_supplier_spc —— 供应商过程质量的 SPC 控制图与判异。

为什么单独一个模块
------------------
``jac_stats.spc_rules`` 只回答「这串数是否受控」，它假设 **同分布、常数控制限**。
供应商来料/过程数据不是这样：IQC 是**计数型 + 变样本量**（p 图 / u 图），过程参数
是**计量型**（I-MR / Xbar-R），控制限要先按基线期估出来、再**冻结**用于后续比对。
所以这里负责「算控制限」，判异规则仍复用 ``jac_stats.spc_rules``（R1–R8 只写一遍）。

单位与口径
----------
* 计数型（p / u）控制限随样本量变化，必须先**标准化**成 ``z`` 再套 Nelson 规则，
  否则大样本批次会把小样本批次挤成"永远正常"。
* 计量型（I-MR / Xbar-R）基线用 ``MR̄/1.128`` 与 ``R̄/d2`` 估**组内**波动，
  不用整体标准差（整体标准差把漂移也算进噪声，反而看不出漂移）。
* 样本不足时返回 ``insufficient``，**不要**当成受控——"没判定"和"判定为正常"是
  两件事，接口与前端都要能区分。

纯 stdlib，可被生成器（``poc_demo_data/generate_data.py``）与服务共用，
保证"埋的故事线"和"平台算出的判异"是同一套算法。
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

from skills._shared.jac_stats import spc_rules

__all__ = [
    "CHARTS",
    "CHART_NAMES",
    "apply_limits",
    "build_limits",
    "chart_of",
    "evaluate",
    "rule_alarm_level",
]

#: 控制图类型 → 中文名（接口与前端共用，避免两处硬编码）
CHARTS: dict[str, str] = {
    "p": "不合格品率 p 图",
    "u": "单位缺陷数 u 图",
    "imr": "单值-移动极差 I-MR 图",
    "xbar_r": "均值-极差 X̄-R 图",
}
CHART_NAMES = CHARTS

#: X̄-R 图系数（GB/T 4091 / ISO 7870，n = 2..10）
_D2 = {2: 1.128, 3: 1.693, 4: 2.059, 5: 2.326, 6: 2.534,
       7: 2.704, 8: 2.847, 9: 2.970, 10: 3.078}
_A2 = {2: 1.880, 3: 1.023, 4: 0.729, 5: 0.577, 6: 0.483,
       7: 0.419, 8: 0.373, 9: 0.337, 10: 0.308}
_D3 = {n: max(0.0, 1 - 3 * _D2[n] / math.sqrt(n)) for n in _D2}
_D4 = {n: 1 + 3 * _D2[n] / math.sqrt(n) for n in _D2}
#: I-MR：MR 的 3σ 系数（E2 = 3/d2, d2 = 1.128）
_E2 = 3.0 / 1.128
_D2_IMR = 1.128

#: 规则 → 预警级别。R1（超 3σ）是红灯，其余判异。
_RED_RULES = {"R1"}


def _floats(values: Iterable[Any]) -> list[float]:
    out: list[float] = []
    for v in values:
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            continue
    return out


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _insufficient(reason: str, n: int, chart: str) -> dict[str, Any]:
    return {
        "chartType": chart,
        "chartName": CHARTS.get(chart, chart),
        "status": "insufficient",
        "reason": reason,
        "n": n,
        "cl": None, "ucl": None, "lcl": None, "sigma": None,
        "sigmaMethod": None,
        "points": [],
        "standardized": [],
    }


def _pack(chart: str, *, cl: float, sigma: float, ucl: float, lcl: float,
          points: list[dict[str, Any]], method: str,
          extra: dict[str, Any] | None = None) -> dict[str, Any]:
    z: list[float] = []
    for p in points:
        p_cl = float(p.get("cl", cl))
        p_sigma = float(p.get("sigma", sigma) or 0.0)
        p["z"] = round((float(p["value"]) - p_cl) / p_sigma, 4) if p_sigma else 0.0
        z.append(p["z"])
    out = {
        "chartType": chart,
        "chartName": CHARTS.get(chart, chart),
        "status": "ok",
        "n": len(points),
        "cl": round(cl, 6),
        "ucl": round(ucl, 6),
        "lcl": round(lcl, 6),
        "sigma": round(sigma, 6),
        "sigmaMethod": method,
        "points": points,
        "standardized": z,
    }
    if extra:
        out.update(extra)
    return out


# ── 计数型：p 图（不合格品率）────────────────────────────────
def p_chart(subgroups: Iterable[tuple[float, float]]) -> dict[str, Any]:
    """``subgroups`` = ``[(n_i, d_i)]``（批量, 不合格数）。"""
    rows = [(float(n), float(d)) for n, d in subgroups if float(n) > 0]
    if not rows:
        return _insufficient("没有有效批次（批量必须 > 0）", 0, "p")
    total_n = sum(n for n, _ in rows)
    total_d = sum(d for _, d in rows)
    p_bar = total_d / total_n if total_n else 0.0
    sigma = math.sqrt(p_bar * (1 - p_bar)) if 0 < p_bar < 1 else 0.0
    if total_n < 2 or len(rows) < 2:
        return _insufficient(f"批次数 {len(rows)} 不足，无法估计 p 图控制限",
                             len(rows), "p")
    points: list[dict[str, Any]] = []
    for n, d in rows:
        p_i = d / n
        # 变样本量：控制限逐点算（这是 p 图的标准做法，不要用平均 n 糊过去）
        s_i = math.sqrt(p_bar * (1 - p_bar) / n) if 0 < p_bar < 1 else 0.0
        points.append({
            "value": round(p_i, 8),
            "n": int(n),
            "d": int(d),
            "cl": round(p_bar, 8),
            "sigma": round(s_i, 8),
            "ucl": round(min(1.0, p_bar + 3 * s_i), 8),
            "lcl": round(max(0.0, p_bar - 3 * s_i), 8),
        })
    return _pack(
        "p", cl=p_bar, sigma=sigma,
        ucl=min(1.0, p_bar + 3 * sigma), lcl=max(0.0, p_bar - 3 * sigma),
        points=points, method="binomial",
        extra={"pBar": round(p_bar, 8), "totalN": int(total_n),
               "totalD": int(total_d), "variableLimits": True},
    )


# ── 计数型：u 图（单位缺陷数）───────────────────────────────
def u_chart(subgroups: Iterable[tuple[float, float]]) -> dict[str, Any]:
    """``subgroups`` = ``[(n_i, c_i)]``（检验单位数, 缺陷数）。"""
    rows = [(float(n), float(c)) for n, c in subgroups if float(n) > 0]
    if len(rows) < 2:
        return _insufficient(f"批次数 {len(rows)} 不足，无法估计 u 图控制限",
                             len(rows), "u")
    total_n = sum(n for n, _ in rows)
    total_c = sum(c for _, c in rows)
    u_bar = total_c / total_n if total_n else 0.0
    points: list[dict[str, Any]] = []
    for n, c in rows:
        s_i = math.sqrt(u_bar / n) if u_bar > 0 else 0.0
        points.append({
            "value": round(c / n, 8),
            "n": int(n),
            "d": int(c),
            "cl": round(u_bar, 8),
            "sigma": round(s_i, 8),
            "ucl": round(u_bar + 3 * s_i, 8),
            "lcl": round(max(0.0, u_bar - 3 * s_i), 8),
        })
    s_avg = math.sqrt(u_bar / _mean([n for n, _ in rows])) if u_bar > 0 else 0.0
    return _pack(
        "u", cl=u_bar, sigma=s_avg,
        ucl=u_bar + 3 * s_avg, lcl=max(0.0, u_bar - 3 * s_avg),
        points=points, method="poisson",
        extra={"uBar": round(u_bar, 8), "totalN": int(total_n),
               "totalD": int(total_c), "variableLimits": True},
    )


# ── 计量型：I-MR（单值 + 移动极差）───────────────────────────
def imr_chart(values: Iterable[Any]) -> dict[str, Any]:
    vals = _floats(values)
    if len(vals) < 2:
        return _insufficient(f"样本数 {len(vals)} 不足，无法估计 I-MR 控制限",
                             len(vals), "imr")
    mr = [abs(b - a) for a, b in zip(vals, vals[1:])]
    mr_bar = _mean(mr)
    sigma = mr_bar / _D2_IMR if mr_bar else 0.0
    if not sigma:
        return _insufficient("移动极差恒为 0，数据无波动（疑似常数序列）",
                             len(vals), "imr")
    cl = _mean(vals)
    points = [{
        "value": round(v, 8),
        "cl": round(cl, 8),
        "sigma": round(sigma, 8),
        "ucl": round(cl + 3 * sigma, 8),
        "lcl": round(cl - 3 * sigma, 8),
    } for v in vals]
    return _pack(
        "imr", cl=cl, sigma=sigma,
        ucl=cl + 3 * sigma, lcl=cl - 3 * sigma,
        points=points, method="moving-range",
        extra={
            "mrBar": round(mr_bar, 8),
            "mrUcl": round(_D4[2] * mr_bar, 8),
            "mrLcl": round(_D3[2] * mr_bar, 8),
        },
    )


# ── 计量型：X̄-R（子组均值 + 极差）───────────────────────────
def xbar_r_chart(subgroups: Iterable[Sequence[Any]]) -> dict[str, Any]:
    groups = [_floats(g) for g in subgroups]
    groups = [g for g in groups if len(g) >= 2]
    if len(groups) < 2:
        return _insufficient(f"有效子组数 {len(groups)} 不足（每组至少 2 点）",
                             len(groups), "xbar_r")
    n = min(len(g) for g in groups)
    if n > 10:
        n = 10  # 系数表到 10；更多点按前 10 点成组，保持系数有效
    xbars = [_mean(g[:n]) for g in groups]
    rbars = [max(g[:n]) - min(g[:n]) for g in groups]
    xb_bar = _mean(xbars)
    r_bar = _mean(rbars)
    sigma = r_bar / _D2[n] if r_bar else 0.0
    if not sigma:
        return _insufficient("子组极差恒为 0，无法估计组内波动", len(groups), "xbar_r")
    points = [{
        "value": round(v, 8),
        "r": round(r, 8),
        "n": n,
        "cl": round(xb_bar, 8),
        "sigma": round(sigma / math.sqrt(n), 8),
        "ucl": round(xb_bar + _A2[n] * r_bar, 8),
        "lcl": round(xb_bar - _A2[n] * r_bar, 8),
    } for v, r in zip(xbars, rbars)]
    return _pack(
        "xbar_r", cl=xb_bar, sigma=sigma / math.sqrt(n),
        ucl=xb_bar + _A2[n] * r_bar, lcl=xb_bar - _A2[n] * r_bar,
        points=points, method="range",
        extra={
            "subgroupSize": n,
            "rBar": round(r_bar, 8),
            "rUcl": round(_D4[n] * r_bar, 8),
            "rLcl": round(_D3[n] * r_bar, 8),
        },
    )


_BUILDERS = {"p": p_chart, "u": u_chart, "imr": imr_chart, "xbar_r": xbar_r_chart}


def chart_of(metric_code: str | None, *, categorical: bool = False) -> str:
    """按指标名猜控制图类型（显式配置优先，这里只是兜底）。

    计数型指标（合格率 / 缺陷数 / 不良数）→ ``p`` / ``u``；计量型 → ``imr``。
    子组数据的 X̄-R 由调用方显式指定，不在这里猜。
    """
    key = (metric_code or "").strip().lower()
    if any(t in key for t in ("rate", "pass", "ok_pct", "yield", "rate_pct")):
        return "p"
    if any(t in key for t in ("defect_cnt", "cnt", "count", "qty", "u_")):
        return "u"
    return "p" if categorical else "imr"


def build_limits(chart_type: str, rows: Iterable[Any]) -> dict[str, Any]:
    """统一入口：``rows`` 的形状由 ``chart_type`` 决定。

    * ``p`` / ``u``：``[(n_i, d_i)]``
    * ``imr``：``[value, ...]``
    * ``xbar_r``：``[[v, v, ...], ...]``（每个子组一段）
    """
    fn = _BUILDERS.get((chart_type or "").strip().lower())
    if not fn:
        return _insufficient(
            f"未知控制图类型 {chart_type!r}，可选 {sorted(_BUILDERS)}", 0,
            chart_type or "",
        )
    return fn(rows)


def rule_alarm_level(rule: str) -> str:
    """``R1``（超 3σ）判红灯，其余判异。"""
    return "红灯" if rule in _RED_RULES else "判异"


def apply_limits(limits: dict[str, Any], rows: Iterable[Any]) -> dict[str, Any]:
    """用**冻结好的**控制限去判定新数据，返回可直接喂给 :func:`evaluate` 的结构。

    这一步是控制图的关键：限值来自基线期，新点只做比对。若每期重算限值，
    异常点会把自己的控制限撑大，越报越少（"控制图自动治愈"）。

    ``rows`` 的形状与 :func:`build_limits` 一致，按 ``limits["chartType"]`` 解释。
    """
    if not isinstance(limits, dict) or limits.get("status") != "ok":
        return _insufficient("控制限不可用", 0, (limits or {}).get("chartType") or "")
    chart = limits.get("chartType") or ""
    cl = float(limits.get("cl") or 0.0)
    sigma = float(limits.get("sigma") or 0.0)
    points: list[dict[str, Any]] = []
    if chart == "p":
        p_bar = float(limits.get("pBar") or cl)
        for n, d in rows:                        # type: ignore[misc]
            n = float(n)
            if n <= 0:
                continue
            s_i = math.sqrt(p_bar * (1 - p_bar) / n) if 0 < p_bar < 1 else 0.0
            points.append({"value": d / n, "n": int(n), "d": int(d),
                           "cl": p_bar, "sigma": s_i,
                           "ucl": min(1.0, p_bar + 3 * s_i),
                           "lcl": max(0.0, p_bar - 3 * s_i)})
    elif chart == "u":
        u_bar = float(limits.get("uBar") or cl)
        for n, c in rows:                        # type: ignore[misc]
            n = float(n)
            if n <= 0:
                continue
            s_i = math.sqrt(u_bar / n) if u_bar > 0 else 0.0
            points.append({"value": c / n, "n": int(n), "d": int(c),
                           "cl": u_bar, "sigma": s_i,
                           "ucl": u_bar + 3 * s_i, "lcl": max(0.0, u_bar - 3 * s_i)})
    elif chart == "xbar_r":
        n = int(limits.get("subgroupSize") or 2)
        s_p = sigma / math.sqrt(n)
        a2 = _A2.get(n, _A2[10])
        r_bar = float(limits.get("rBar") or 0.0)
        for g in rows:                           # type: ignore[misc]
            vals = _floats(g)
            if len(vals) < 2:
                continue
            pts = vals[:n]
            points.append({"value": _mean(pts), "n": len(pts),
                           "r": max(pts) - min(pts), "cl": cl, "sigma": s_p,
                           "ucl": cl + a2 * r_bar, "lcl": cl - a2 * r_bar})
    else:  # imr
        for v in _floats(rows):
            points.append({"value": v, "cl": cl, "sigma": sigma,
                           "ucl": cl + 3 * sigma, "lcl": cl - 3 * sigma})
    if not points:
        return _insufficient("判定窗口内没有可用数据点", 0, chart)
    out = dict(limits)
    out["points"] = points
    out["n"] = len(points)
    out["standardized"] = [
        round((float(p["value"]) - float(p["cl"])) / float(p["sigma"]), 4)
        if float(p["sigma"]) else 0.0
        for p in points
    ]
    return out


def _merge_runs(indices: Iterable[int]) -> list[list[int]]:
    """把「滚动窗口」打出的重叠下标并成连续区间。

    ``spc_rules`` 对 R6「连续 5 点中 4 点超 1σ」是逐窗口报的：一段 9 点的偏移会
    报出 5–7 条完全重叠的记录。直接落库会把同一次异常刷成一片预警，所以这里
    先并区间：一个连续区段 = 一次异常事件。
    """
    idx = sorted({int(i) for i in indices})
    if not idx:
        return []
    runs: list[list[int]] = [[idx[0], idx[0]]]
    for i in idx[1:]:
        if i <= runs[-1][1] + 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    return [list(range(a, b + 1)) for a, b in runs]


def evaluate(limits: dict[str, Any], *, min_points: int = 8,
             with_rules: bool = True) -> dict[str, Any]:
    """在已算好的控制限上跑 Nelson R1–R8，返回判异清单。

    计数型控制图**必须**判定标准化后的 ``z``：p 图逐点控制限不同，直接拿原始
    ``p_i`` 套常数 σ 会把样本量大的批次判成异常。
    """
    if not isinstance(limits, dict) or limits.get("status") != "ok":
        return {
            "status": "insufficient",
            "reason": (limits or {}).get("reason", "控制限不可用"),
            "violations": [],
            "n": int((limits or {}).get("n") or 0),
        }
    z = limits.get("standardized") or []
    if not with_rules:
        return {"status": "ok", "violations": [], "n": len(z)}
    res = spc_rules(z, cl=0.0, sigma=1.0, min_points=min_points)
    if res.get("status") != "ok":
        return {
            "status": "insufficient",
            "reason": res.get("reason") or "样本不足",
            "violations": [],
            "n": res.get("n", len(z)),
        }
    merged: dict[str, dict[str, Any]] = {}
    for v in res.get("violations") or []:
        rule = str(v.get("rule") or "")
        slot = merged.setdefault(rule, {
            "rule": rule,
            "ruleCode": f"SUP-SPC-{rule}",
            "ruleName": v.get("text") or rule,
            "details": v.get("detail") or "",
            "alarmLevel": rule_alarm_level(rule),
            "_idx": set(),
        })
        slot["_idx"].update(v.get("indices") or [])
    out: list[dict[str, Any]] = []
    for rule, slot in merged.items():
        for run in _merge_runs(slot["_idx"]):
            item = {k: v for k, v in slot.items() if k != "_idx"}
            item["indices"] = run
            item["count"] = len(run)
            out.append(item)
    # 红灯优先、再按影响点数排序：前端与预警推送都直接用这个顺序
    out.sort(key=lambda x: (x["alarmLevel"] != "红灯", -x["count"], x["rule"]))
    return {
        "status": "ok",
        "n": res.get("n", len(z)),
        "violations": out,
        "violationCount": len(out),
        "hasRed": any(x["alarmLevel"] == "红灯" for x in out),
    }
