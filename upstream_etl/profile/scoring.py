"""评分内核：anchors 分段线性插值 + 指标/维度加权。

口径与主项目 ``skills/_shared/jac_supplier_score.py`` 保持一致：
- anchors 升序 [[x,y],...]，两端 clamp；
- 缺失指标（None）从加权分母中剔除，不记 0 分；
- 整维缺失时取中性分 80。
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

NEUTRAL_DIM_SCORE = 80.0


def anchor_score(anchors: Sequence[Sequence[float]], value: float | None) -> float | None:
    if value is None:
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(x) or math.isinf(x):
        return None
    pts = [(float(a[0]), float(a[1])) for a in anchors if a and len(a) >= 2]
    if not pts:
        return None
    pts.sort(key=lambda p: p[0])
    if x <= pts[0][0]:
        return round(pts[0][1], 2)
    if x >= pts[-1][0]:
        return round(pts[-1][1], 2)
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= x <= x1:
            if x1 == x0:
                return round(y1, 2)
            return round(y0 + (x - x0) / (x1 - x0) * (y1 - y0), 2)
    return round(pts[-1][1], 2)


def _weighted(pairs: Iterable[tuple[float | None, float]], neutral: float = NEUTRAL_DIM_SCORE) -> float:
    total = 0.0
    weight_sum = 0.0
    for score, weight in pairs:
        if score is None or weight <= 0:
            continue
        total += float(score) * float(weight)
        weight_sum += float(weight)
    if weight_sum <= 0:
        return neutral
    return round(total / weight_sum, 2)


def grade_of(total: float | None, weights: dict[str, Any]) -> tuple[str, str]:
    if total is None:
        return "E", "淘汰"
    for item in weights.get("grades", []):
        if total >= float(item["min"]):
            return str(item["grade"]), str(item["label"])
    return "E", "淘汰"


def risk_of(grade: str, weights: dict[str, Any]) -> str:
    return str((weights.get("risk_by_grade") or {}).get(grade, "中"))


def compute_scores(metrics: dict[str, Any], weights: dict[str, Any],
                   veto_reason: str | None = None) -> dict[str, Any]:
    """按指标值 dict 计算六维评分卡。"""
    dims: list[dict[str, Any]] = []
    weighted_total = 0.0
    weight_sum = 0.0
    for dim in weights.get("dims", []):
        pairs: list[tuple[float | None, float]] = []
        ind_out: list[dict[str, Any]] = []
        for ind in dim.get("indicators", []):
            raw = metrics.get(ind["key"])
            score = anchor_score(ind.get("anchors") or [], raw)
            w = float(ind.get("weight", 1))
            pairs.append((score, w))
            ind_out.append({
                "key": ind["key"],
                "name": ind.get("name", ind["key"]),
                "unit": ind.get("unit", ""),
                "value": None if raw is None else float(raw),
                "score": score,
                "weight": w,
            })
        dim_score = _weighted(pairs)
        dim_weight = float(dim.get("weight", 0))
        contribution = round(dim_score * dim_weight / 100.0, 2)
        weighted_total += contribution
        weight_sum += dim_weight
        dims.append({
            "code": dim["code"],
            "name": dim.get("name", dim["code"]),
            "weight": dim_weight,
            "score": dim_score,
            "contribution": contribution,
            "missing": all(i["value"] is None for i in ind_out),
            "indicators": ind_out,
        })

    total = round(weighted_total, 2) if weight_sum > 0 else 0.0
    grade, label = grade_of(total, weights)
    veto = bool(veto_reason and str(veto_reason).strip())
    if veto:
        grade = _cap_grade(grade, "D")
        label = next((g["label"] for g in weights.get("grades", []) if g["grade"] == grade), label)
    return {
        "total_score": total,
        "grade": grade,
        "grade_label": label,
        "risk_level": "高" if veto else risk_of(grade, weights),
        "veto_flag": 1 if veto else 0,
        "veto_reason": (veto_reason or "").strip() or None,
        "missing_dims": [d["code"] for d in dims if d["missing"]],
        "dims": dims,
    }


_GRADE_RANK = {"A": 5, "B": 4, "C": 3, "D": 2, "E": 1}


def _cap_grade(grade: str, cap: str) -> str:
    return grade if _GRADE_RANK.get(grade, 0) <= _GRADE_RANK.get(cap, 0) else cap
