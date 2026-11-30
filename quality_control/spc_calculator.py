# -*- coding: utf-8 -*-
"""控制图计算（控制限 + 判异 + 点位序列）。

口径全部来自 ``skills/cc-spc/scripts/_spc.py``：

* 样本清洗   → ``core.samples.load(profile="spc")``（冻结裁剪/长读数剔除/重复压并）
* 选图       → ``_spc.chart_choice``（漂移→残差图，水平跳变/双峰→稳健图，否则 I-MR）
* 建限       → ``_spc.chart_for`` / ``_spc.imr`` / ``_spc.robust_chart`` / ``_spc.xbar_r``
* 判异       → ``quality_control.spc_rule_engine.evaluate_all``

**本层不重算 σ。** 谁建限谁给 σ —— ``sigma`` 一律取自建限结果，并把
``sigma_method`` 一起返回，否则「UCL-CL 除以 3 反推 σ」这种二次推算会把
不同口径的 σ 混在一起。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from core import samples as _samples
from quality_control import spc as _spc_bridge
from quality_control.spc_rule_engine import evaluate_all

logger = logging.getLogger("quality_control.spc_calculator")

#: 本地时区（与 cc_dict 全局阈值 ``timezone`` 一致）
TZ8 = timezone(timedelta(hours=8))

#: 支持的图型。``individual`` 对应 I-MR/稳健/残差（都在 ``chart_for`` 里自动选）。
CHART_TYPES = ("individual", "xbar-r")

#: ``_spc.chart_for`` 的 kind → 落库 ``chart_type``
_KIND_TO_CHART_TYPE = {"imr": "individual", "robust": "individual", "residual": "individual"}

#: ``_spc`` kind → ``sigma_method``（写进 cc_spc_limits，便于回看口径）
_SIGMA_METHOD = {
    "imr": "moving_range",
    "robust": "robust_mad",
    "residual": "residual_local",
    "xbar-r": "range_A2_D2",
}

#: 状态码
STATUS_OK = "ok"
STATUS_INSUFFICIENT = "insufficient_samples"


def _ms_text(ms: Any) -> Optional[str]:
    """epoch ms → 本地 ``YYYY-MM-DD HH:MM:SS``。"""
    try:
        return datetime.fromtimestamp(int(ms) / 1000.0, tz=TZ8).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return None


def _norm_chart_type(chart_type: Optional[str]) -> str:
    """把 ``I-MR`` / ``imr`` / ``xbar_r`` 等写法统一成 ``individual`` / ``xbar-r``。"""
    t = str(chart_type or "").strip().lower().replace("_", "-").replace(" ", "")
    if t in ("xbar-r", "xbarr", "xbar", "均值极差", "mean-range"):
        return "xbar-r"
    return "individual"


def _points_payload(points: List[Tuple[int, float]]) -> List[Dict[str, Any]]:
    """``[(ms, v)]`` → ``[{ms, value, time}]``（前端直接画图用）。"""
    return [{"ms": int(ms), "value": float(v), "time": _ms_text(ms)} for ms, v in points]


def calculate_control_limits(
    device_id: str,
    param: str,
    *,
    start: Optional[str] = None,
    stop: Optional[str] = None,
    chart_type: Optional[str] = None,
    k: Optional[float] = None,
    with_violations: bool = True,
) -> Dict[str, Any]:
    """计算某设备点位的控制限与判异结果。

    Args:
        device_id: 设备号
        param: 点位编码
        start / stop: 时间范围（任意 ``cc_db`` 认得的写法；``None`` = 全量）
        chart_type: ``individual``（默认，自动在 I-MR/稳健/残差间选）或 ``xbar-r``
        k: 控制限倍数，默认取 ``conf/cc_thresholds.json`` → ``spc.capability.suggested_limits.k``
        with_violations: 是否跑判异（只要控制限时可关掉，省一半时间）

    Returns:
        ``{status, device_id, param, chart_type, label, cl, ucl, lcl, sigma,
        sigma_method, n, raw_count, removed_count, subgroup_size, points,
        violations, tier, summary, verdict, density, pipeline_info, ...}``

        ``status == "insufficient_samples"`` 时控制限字段为 ``None``，
        ``points`` 仍然返回（前端可以只画散点），**不抛异常** ——
        「样本不足」是正常结论，不是错误。
    """
    spc = _spc_bridge()
    ct = _norm_chart_type(chart_type)
    kk = float(k if k is not None else spc.suggested_k())

    # 先校验设备/点位存在（未知设备→404、未知点位→404，而不是"样本不足"）
    from core import ts_source

    meta = ts_source.point_meta(device_id, param)

    pairs, pipeline = _samples.load(device_id, param, start, stop, profile="spc")
    # ``samples.load`` 的第二个返回值已经是归一后的 pipeline_info（含 note）
    min_sub = spc.min_subgroups()

    base: Dict[str, Any] = {
        "device_id": device_id,
        "param": param,
        "param_name": meta.get("propertyName"),
        "unit": meta.get("unit"),
        "chart_type": ct,
        "k": kk,
        "min_subgroups": min_sub,
        "n": len(pairs),
        "raw_count": pipeline.get("raw_count"),
        "removed_count": max(
            (pipeline.get("raw_count") or 0) - len(pairs), 0
        ),
        "pipeline_info": pipeline,
        "prep_note": pipeline.get("note"),
    }
    if pairs:
        base["start"], base["stop"] = _ms_text(pairs[0][0]), _ms_text(pairs[-1][0])

    if len(pairs) < min_sub:
        return {
            **base,
            "status": STATUS_INSUFFICIENT,
            "label": None,
            "cl": None, "ucl": None, "lcl": None,
            "sigma": None, "sigma_method": None,
            "subgroup_size": None,
            "ucl_2sigma": None, "lcl_2sigma": None,
            "points": _points_payload(pairs),
            "violations": [], "tier": [], "summary": [], "tier_summary": {},
            "density": 0.0,
            "verdict": {"density": 0.0, "verdict": "样本不足",
                        "text": (f"清洗后仅 {len(pairs)} 点，少于 min_subgroups="
                                 f"{min_sub}，控制限不可靠，不出结论。")},
            "note": "样本不足。请扩大时间范围，或换一个非停机频繁的点位。",
        }

    if ct == "xbar-r":
        xr = spc.xbar_r(pairs)
        if not xr.get("ok"):
            return {
                **base,
                "status": STATUS_INSUFFICIENT,
                "label": "Xbar-R 图",
                "cl": None, "ucl": None, "lcl": None,
                "sigma": None, "sigma_method": None,
                "subgroup_size": xr.get("subgroupSize"),
                "ucl_2sigma": None, "lcl_2sigma": None,
                "points": _points_payload(pairs),
                "violations": [], "tier": [], "summary": [], "tier_summary": {},
                "density": 0.0,
                "verdict": {"density": 0.0, "verdict": "样本不足",
                            "text": xr.get("reason") or "Xbar-R 子组不足。"},
                "note": xr.get("reason"),
            }
        subs = xr.get("subgroups") or []
        chart_points = [(s["endMs"], s["mean"]) for s in subs]
        chart = {
            "kind": "xbar-r", "label": "Xbar-R 图（子组均值 ± A2·R̄）",
            "cl": xr.get("cl"), "ucl": xr.get("ucl"), "lcl": xr.get("lcl"),
            "sigma": xr.get("sigma"), "points": chart_points,
        }
    else:
        chart = spc.chart_for(pairs, k=kk) or {}
        chart_points = list(chart.get("points") or [])

    if not chart:
        return {
            **base,
            "status": STATUS_INSUFFICIENT,
            "label": None,
            "cl": None, "ucl": None, "lcl": None,
            "sigma": None, "sigma_method": None, "subgroup_size": None,
            "ucl_2sigma": None, "lcl_2sigma": None,
            "points": _points_payload(pairs),
            "violations": [], "tier": [], "summary": [], "tier_summary": {},
            "density": 0.0,
            "verdict": {"density": 0.0, "verdict": "无法建图",
                        "text": "样本清洗后无法建立控制图（可能全部重复或全部恒定）。"},
            "note": "无法建图。",
        }

    kind = chart.get("kind") or "imr"
    cl = chart.get("cl")
    sigma = chart.get("sigma")
    ucl, lcl = chart.get("ucl"), chart.get("lcl")
    two_sigma = (2.0 * sigma) if sigma else None

    out: Dict[str, Any] = {
        **base,
        "status": STATUS_OK,
        "chart_type_out": _KIND_TO_CHART_TYPE.get(kind, "individual"),
        "kind": kind,
        "label": chart.get("label"),
        "cl": cl,
        "ucl": ucl,
        "lcl": lcl,
        "sigma": sigma,
        "sigma_method": _SIGMA_METHOD.get(kind, kind),
        "subgroup_size": 1 if kind != "xbar-r" else chart.get("subgroupSize"),
        "ucl_2sigma": (cl + two_sigma) if (cl is not None and two_sigma) else None,
        "lcl_2sigma": (cl - two_sigma) if (cl is not None and two_sigma) else None,
        "points": _points_payload(chart_points),
        "chart_reason": (chart.get("choice") or {}).get("reason"),
    }

    # 独立性前提体检：WE 判异准则假设样本相互独立。强自相关时必须说明，
    # 否则现场会把「模型假设不成立导致的报警」当成工艺异常。
    try:
        _vals = [v for _, v in pairs]
        _rho = spc.autocorr1(_vals)
        out["autocorr1"] = _rho
        out["autocorr_warn"] = spc.autocorr_warn()
        if _rho is not None and _rho > spc.autocorr_warn():
            out["autocorr_note"] = spc.autocorr_note(_vals, rho=_rho)
    except Exception as exc:  # noqa: BLE001
        logger.debug("自相关体检失败 | %s/%s | %s", device_id, param, exc)

    if with_violations:
        merged = evaluate_all(chart_points, cl, sigma)
        out.update({
            "violations": merged["we"][-50:],
            "tier": merged["tier"],
            "summary": merged["summary"],
            "tier_summary": merged["tier_summary"],
            "density": merged["density"],
            "verdict": merged["verdict"],
            "overall_severity": merged["overall_severity"],
            "violation_count": merged["counts"]["we_segments"],
            "hit_count": merged["counts"]["we_hits"],
        })

    if sigma is None or sigma <= 0:
        out["note"] = (
            "σ = 0（清洗后样本完全恒定）：控制限退化成一条线，判异无意义。"
            "这类点位通常是常量配置/状态量，不适合做 SPC。"
        )
    return out


def calculate_chart_data(device_id: str, param: str, *,
                         start: Optional[str] = None,
                         stop: Optional[str] = None,
                         chart_type: Optional[str] = None,
                         k: Optional[float] = None) -> Dict[str, Any]:
    """:func:`calculate_control_limits` 的精简版（不含判异明细）。

    图表接口只需要控制线 + 点位 + 汇总，不需要 50 条违规明细。
    """
    out = calculate_control_limits(
        device_id, param, start=start, stop=stop,
        chart_type=chart_type, k=k, with_violations=True,
    )
    out.pop("violations", None)
    return out


def save_control_limits(device_id: str, param: str,
                        calc: Dict[str, Any],
                        *, bucket: Optional[str] = None,
                        profile: Optional[str] = None) -> Dict[str, Any]:
    """把 :func:`calculate_control_limits` 的结果落库到 ``cc_spc_limits``。

    只落「能落」的部分：``status != ok`` 或 ``sigma <= 0`` 时**不落库**，
    并把原因返回给调用方 —— 数据库里不该出现没有意义的控制限。
    """
    from quality_control import quality_repo

    if calc.get("status") != STATUS_OK:
        return {"success": False, "saved": False,
                "reason": f"status={calc.get('status')}，未落库"}
    if not calc.get("sigma") or calc["sigma"] <= 0:
        return {"success": False, "saved": False,
                "reason": f"σ={calc.get('sigma')}，控制限无意义，未落库"}

    row = {
        "device_id": device_id,
        "param": param,
        "bucket": bucket,
        "chart_type": calc.get("chart_type_out") or calc.get("chart_type") or "individual",
        "cl": calc.get("cl"),
        "ucl": calc.get("ucl"),
        "lcl": calc.get("lcl"),
        "ucl_2sigma": calc.get("ucl_2sigma"),
        "lcl_2sigma": calc.get("lcl_2sigma"),
        "sigma_value": calc.get("sigma"),
        "sigma_method": calc.get("sigma_method"),
        "subgroup_size": calc.get("subgroup_size"),
        "sample_size": calc.get("n"),
        "raw_count": calc.get("raw_count"),
        "removed_count": calc.get("removed_count"),
        "profile": profile or "spc",
        "window_start": calc.get("start"),
        "window_end": calc.get("stop"),
    }
    rid = quality_repo.save_spc_control_limit(row)
    return {"success": True, "saved": True, "record_id": rid,
            "chart_type": row["chart_type"]}


def describe_param(device_id: str, param: str) -> Dict[str, Any]:
    """点位是否适合做 SPC（供路由做前置校验与提示）。"""
    d = _samples.describe(device_id, param)
    spc = _spc_bridge()
    return {
        "device_id": device_id,
        "param": param,
        "readiness": d,
        "stats": d.get("stats"),
        "guard": d.get("guard"),
        "min_subgroups": spc.min_subgroups(),
        "analyzable": bool(d.get("analyzable")),
        "note": (d.get("pipeline_info") or {}).get("note"),
        "points_available": d.get("n") or 0,
    }


__all__ = [
    "TZ8", "CHART_TYPES", "STATUS_OK", "STATUS_INSUFFICIENT",
    "calculate_control_limits", "calculate_chart_data", "save_control_limits",
    "describe_param",
]
