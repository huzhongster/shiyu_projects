# -*- coding: utf-8 -*-
"""jac_specs —— 规格限访问层（Cpk / 超差判定的唯一合法入口）。

**这个模块存在的唯一理由是防住一个特定错误**：
用「样本均值 ± 3σ」反推规格限，再去算 Cpk。那样算出来的 Cpk 永远约等于 1.0，
因为限值本身来自同一批数据的波动 —— 工序能力指数就变成了
"我的波动除以我自己的波动"，完全失去诊断意义。

真正的规格限只来自 ``mes_process_route.lower_torque/upper_torque``，
已固化到 ``conf/jac_spec_limits.json``。本模块：

* 只从 conf 读限值，没有任何"兜底估算"分支
* ``limits_valid=false`` 的点**直接拒绝**计算，而不是算个凑合的数
* 同时提供 Cpk / Cpl / Cpu / Pp / Ppk，让"组内 vs 整体"波动可分
"""
from __future__ import annotations

import math
from typing import Any, Sequence

try:
    from . import jac_dict
except ImportError:  # 技能脚本平铺导入
    import jac_dict  # type: ignore[no-redef]

try:
    from . import jac_stats
except ImportError:
    import jac_stats  # type: ignore[no-redef]

__all__ = [
    "limits", "require_limits", "all_limits", "capability", "capability_table",
    "beyond_limits", "CMK_THRESHOLDS", "grade",
]

# 能力指数分级（行业惯例，与 IATF 16949 一致）
CMK_THRESHOLDS = {
    "excellent": 1.67,   # ≥1.67 优秀
    "adequate": 1.33,    # ≥1.33 充足
    "marginal": 1.00,    # ≥1.00 勉强
    "inadequate": 0.67,  # ≥0.67 不足
    # <0.67 严重不足
}

_GRADE_LABELS = {
    "excellent": "优秀（≥1.67）",
    "adequate": "充足（≥1.33）",
    "marginal": "勉强（≥1.00）",
    "inadequate": "不足（≥0.67）",
    "critical": "严重不足（<0.67）",
}


def limits(point_id: str, *, metric: str = "torque") -> dict[str, Any] | None:
    """取某点的规格限。``metric`` 支持 ``torque`` / ``angle``。

    返回 ``{"target":..,"lsl":..,"usl":..,"tolerance":..}``。

    注意：本 POC 的 56 个点**都**带角度规格（TC 策略点也有，如 LH-07 为
    60±10°）；但 TC 策略的控制特性只有扭矩，角度仅作参考记录，
    不应单独拿来做角度能力判定。
    """
    spec = jac_dict.spec(point_id)
    if not spec:
        return None
    if metric not in ("torque", "angle"):
        raise ValueError(f"metric 只支持 torque/angle，收到 {metric!r}")
    return spec.get(metric)


def require_limits(point_id: str, *, metric: str = "torque") -> dict[str, float]:
    """取限值，**取不到就报错**（绝不返回猜测值）。

    Raises:
        KeyError: 点号不在规格限字典里。
        ValueError: 该点限值本身不合法（lower<target<upper 不成立），
                    或该 metric 在该点没有定义。
    """
    spec = jac_dict.spec(point_id)
    if spec is None:
        known = sorted(jac_dict.spec_points())
        raise KeyError(
            f"点号 {point_id} 不在规格限字典中。有效点号共 {len(known)} 个，"
            f"例如 {known[:5]}"
        )
    if not spec.get("limits_valid", False):
        raise ValueError(
            f"点 {point_id} 的规格限不合法（不满足 lsl<target<usl），"
            "不允许用于能力分析；请先修 mes_process_route。"
        )
    lim = spec.get(metric)
    if not lim or lim.get("lsl") is None or lim.get("usl") is None:
        raise ValueError(
            f"点 {point_id} 的 {metric} 规格限未定义"
            f"（策略={spec.get('strategy')}；本 POC 的 TC+TA 与 TC 点都有角度规格，"
            "取不到说明 conf/jac_spec_limits.json 缺项）。"
        )
    return {
        "target": float(lim["target"]),
        "lsl": float(lim["lsl"]),
        "usl": float(lim["usl"]),
        "tolerance": float(lim["tolerance"]),
    }


def all_limits() -> dict[str, Any]:
    """全部点的规格限（透传 conf，便于技能一次性取用）。"""
    return jac_dict.spec_points()


def grade(cpk: float | None) -> str:
    """把 Cpk 映射成等级键。"""
    if cpk is None or (isinstance(cpk, float) and math.isnan(cpk)):
        return "unknown"
    for key in ("excellent", "adequate", "marginal", "inadequate"):
        if cpk >= CMK_THRESHOLDS[key]:
            return key
    return "critical"


def capability(point_id: str, values: Sequence[float], *,
               metric: str = "torque") -> dict[str, Any]:
    """计算单点的完整能力报告。

    同时给出组内（Cpk）与整体（Ppk）指标：两者差距大说明
    「组间偏移」是主要波动来源，光看 Cpk 会漏掉班次/批次漂移。

    Raises:
        同 ``require_limits`` —— 没有合法限值就不给结果。
    """
    lim = require_limits(point_id, metric=metric)
    stats = jac_stats.describe(values)
    n = stats["n"]
    sigma_within = stats["sigma"]
    sigma_overall = stats.get("sigma_overall", sigma_within)

    result: dict[str, Any] = {
        "point_id": point_id,
        "metric": metric,
        "limits": lim,
        "spec_source": "conf/jac_spec_limits.json (origin: mes_process_route)",
        "n": n,
    }
    if n < 2 or not sigma_within:
        result.update({
            "cpk": None, "cpl": None, "cpu": None, "ppk": None,
            "grade": "unknown",
            "note": f"有效样本不足（n={n}）或波动为 0，无法计算能力指数。",
        })
        return result

    mean = stats["mean"]
    cpl = (mean - lim["lsl"]) / (3 * sigma_within)
    cpu = (lim["usl"] - mean) / (3 * sigma_within)
    cpk = min(cpl, cpu)
    ppk = None
    if sigma_overall:
        ppl = (mean - lim["lsl"]) / (3 * sigma_overall)
        ppu = (lim["usl"] - mean) / (3 * sigma_overall)
        ppk = min(ppl, ppu)

    result.update({
        "mean": round(mean, 4),
        "sigma_within": round(sigma_within, 4),
        "sigma_overall": round(sigma_overall, 4) if sigma_overall else None,
        "cp": round((lim["usl"] - lim["lsl"]) / (6 * sigma_within), 3),
        "cpl": round(cpl, 3),
        "cpu": round(cpu, 3),
        "cpk": round(cpk, 3),
        "ppk": round(ppk, 3) if ppk is not None else None,
        "grade": grade(cpk),
        "grade_label": _GRADE_LABELS[grade(cpk)],
        "centered": abs(cpl - cpu) < 0.15,
    })
    # 判定用的百分数（相对规格带宽）
    if lim["tolerance"]:
        result["mean_shift_pct"] = round(
            (mean - lim["target"]) / lim["tolerance"] * 100, 2)
    return result


def capability_table(values_by_point: dict[str, Sequence[float]]) -> list[dict[str, Any]]:
    """批量算能力，**跳过取不到合法限值的点**并在结果里说明原因。

    跳过而不中断：一个点数据坏掉不该让整张表算不出来，
    但必须让调用方看得见"少了哪个点、为什么"。
    """
    rows: list[dict[str, Any]] = []
    for pid in sorted(values_by_point):
        try:
            rows.append(capability(pid, values_by_point[pid]))
        except (KeyError, ValueError) as exc:
            rows.append({
                "point_id": pid,
                "cpk": None,
                "grade": "skipped",
                "skip_reason": str(exc),
            })
    return rows


def beyond_limits(values: Sequence[float], lsl: float, usl: float) -> dict[str, Any]:
    """统计超出规格限的样本。

    返回**分别计数**（低于下限/高于上限）而不只给总数：
    "偏低 40 条"（扭矩不足，安全风险）和"偏高 40 条"（可能滑牙）
    是完全不同的两个问题，合并后就没法定位了。
    """
    n = len(values)
    below = [v for v in values if v < lsl]
    above = [v for v in values if v > usl]
    return {
        "n": n,
        "n_below_lsl": len(below),
        "n_above_usl": len(above),
        "n_beyond": len(below) + len(above),
        "pct_beyond": round((len(below) + len(above)) / n * 100, 2) if n else 0.0,
        "min": round(min(values), 4) if values else None,
        "max": round(max(values), 4) if values else None,
        "lsl": lsl,
        "usl": usl,
        "below_samples": [round(v, 4) for v in below[:10]],
        "above_samples": [round(v, 4) for v in above[:10]],
    }
