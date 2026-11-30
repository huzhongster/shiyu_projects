# -*- coding: utf-8 -*-
"""SPC 判异规则（WE1–WE8 + 4 条业务预警），纯函数、零依赖。

## 为什么不直接 import 长城那份

长城仓库里有一份 ``skills/cc-spc/scripts/_spc.py``，算法同源，但它 **import 了
``cc_db`` / ``cc_dict`` / ``cc_prep`` / ``cc_stats``** —— 那是长城自己的数据访问层
和统计层，搬进华翔等于把半个长城后端搬进来。这里按同一套规则书自己实现一遍，
接口只依赖「一个数值列表 + 控制限」，两边都能用测试守住。

## 控制限的口径

调用方必须传**已经算好的中心线和 σ**（``center`` / ``sigma``），本模块不自己
估计 σ —— 因为 R 图、X̄-R 图、I-MR 图的 σ 估计方式不同，混在一个函数里迟早
算错。默认调用方给的是 I-MR 口径（``σ = MR̄ / 1.128``）。

## 规则编号

``1``–``8`` 是西电/Nelson 规则（沿用行业叫法），``9``–``12`` 是本项目的业务预警，
阈值放宽、只提示不判定。前端把编号原样展示，所以编号一旦发布就不能改。
"""

from __future__ import annotations

from typing import Any

__all__ = ["RULES", "CATALOG", "evaluate", "catalog"]

#: ``(code, name, note)``。``CATALOG`` 直接喂给 ``/api/quality/spc/rules``。
RULES: tuple[tuple[str, str, str], ...] = (
    ("WE1", "1 点超出 3σ", "过程可能已经失控，优先排查换型、换料、设备异常"),
    ("WE2", "连续 7 点同侧", "均值发生偏移，通常是刀具磨损或工装松动"),
    ("WE3", "连续 6 点单调升降", "趋势性漂移，常见于温升、胶水黏度变化"),
    ("WE4", "连续 14 点交替升降", "系统性抖动，常见于两张数据源交替采样"),
    ("WE5", "连续 3 点中有 2 点超出 2σ（同侧）", "早期偏移信号，比 WE1 早一步"),
    ("WE6", "连续 5 点中有 4 点超出 1σ（同侧）", "过程波动收窄但均值偏离"),
    ("WE7", "连续 15 点落在 1σ 内", "σ 被高估或数据被平滑，控制图失去分辨力"),
    ("WE8", "连续 8 点落在 1σ 外（两侧）", "混合分布，通常是两台设备/两批料混在一起"),
    ("B1", "单点超出规格限", "业务预警：已经产生不良，需立即隔离在制品"),
    ("B2", "连续 5 点同侧偏离目标值", "业务预警：中心偏移，但仍在规格内"),
    ("B3", "连续 10 点极差高于 MR 均值 2 倍", "业务预警：波动突然放大"),
    ("B4", "Cpk 低于 1.0", "业务预警：过程能力不足，规格限过紧或波动过大"),
)

SEVERITY = {
    "WE1": "high",
    "WE2": "medium",
    "WE3": "medium",
    "WE4": "low",
    "WE5": "medium",
    "WE6": "medium",
    "WE7": "low",
    "WE8": "medium",
    "B1": "high",
    "B2": "low",
    "B3": "medium",
    "B4": "high",
}

#: 规则中文名 + 说明的查表。
_BY_CODE = {code: (name, note) for code, name, note in RULES}


def catalog() -> dict[str, Any]:
    """``/api/quality/spc/rules`` 的返回体。"""
    return {
        "success": True,
        "chart_types": ["I-MR", "Xbar-R"],
        "sigma_method": "MR_bar / 1.128（I-MR）；组内 σ 见 subgroup",
        "items": [
            {
                "code": code,
                "name": name,
                "note": note,
                "severity": SEVERITY.get(code, "low"),
                "scope": "statistical" if code.startswith("WE") else "business",
            }
            for code, name, note in RULES
        ],
        "total": len(RULES),
    }


def _hit(code: str, index: int, value: float, extra: str = "") -> dict[str, Any]:
    name, note = _BY_CODE[code]
    return {
        "rule": code,
        "rule_name": name,
        "index": index,
        "value": value,
        "severity": SEVERITY.get(code, "low"),
        "note": (f"{name}：{extra}" if extra else name),
        "advice": note,
    }


def evaluate(
    values: list[float],
    *,
    center: float,
    sigma: float,
    lsl: float | None = None,
    usl: float | None = None,
    target: float | None = None,
    mr_values: list[float] | None = None,
    cpk: float | None = None,
) -> list[dict[str, Any]]:
    """跑一遍全部规则，返回违规点清单（按 index 升序）。

    ``values`` 必须**按时间升序**，下标即规则里的「连续」方向。``sigma <= 0``
    时只跑业务规则 —— 恒定点位跑统计规则只会得到「0 点超出 3σ」这种废话。
    """
    out: list[dict[str, Any]] = []
    n = len(values)
    if n == 0:
        return out

    if sigma > 0:
        out.extend(_we1(values, center, sigma))
        out.extend(_we2(values, center))
        out.extend(_we3(values))
        out.extend(_we4(values))
        out.extend(_we5(values, center, sigma))
        out.extend(_we6(values, center, sigma))
        out.extend(_we7(values, center, sigma))
        out.extend(_we8(values, center, sigma))

    out.extend(_b1(values, lsl, usl))
    out.extend(_b2(values, target if target is not None else center))
    out.extend(_b3(mr_values or []))
    out.extend(_b4(cpk))

    out.sort(key=lambda item: (item["index"], item["rule"]))
    return out


# --------------------------------------------------------------------------- #
# 西电规则                                                                     #
# --------------------------------------------------------------------------- #


def _we1(values: list[float], center: float, sigma: float) -> list[dict[str, Any]]:
    upper = center + 3 * sigma
    lower = center - 3 * sigma
    hits = []
    for index, value in enumerate(values):
        if value > upper or value < lower:
            side = "上" if value > upper else "下"
            hits.append(_hit("WE1", index, value, f"第 {index + 1} 点越过{side}控制限 {upper if side == '上' else lower:.4g}"))
    return hits


def _we2(values: list[float], center: float) -> list[dict[str, Any]]:
    hits = []
    run = 1
    for index in range(1, len(values)):
        side = _side(values[index], center)
        same = side != 0 and side == _side(values[index - 1], center)
        run = run + 1 if same else 1
        if run == 7:
            hits.append(_hit("WE2", index, values[index], f"第 {index - 5}~{index + 1} 点连续 7 点在同一侧"))
    return hits


def _we3(values: list[float]) -> list[dict[str, Any]]:
    hits = []
    up = down = 1
    for index in range(1, len(values)):
        delta = values[index] - values[index - 1]
        up = up + 1 if delta > 0 else 1
        down = down + 1 if delta < 0 else 1
        if up == 6:
            hits.append(_hit("WE3", index, values[index], "连续 6 点上升"))
        elif down == 6:
            hits.append(_hit("WE3", index, values[index], "连续 6 点下降"))
    return hits


def _we4(values: list[float]) -> list[dict[str, Any]]:
    hits = []
    if len(values) < 14:
        return hits
    signs = [values[i] - values[i - 1] for i in range(1, len(values))]
    alternating = 1
    for index in range(1, len(signs)):
        if signs[index] * signs[index - 1] < 0:
            alternating += 1
        else:
            alternating = 1
        if alternating == 14:
            hits.append(_hit("WE4", index, values[index + 1], "连续 14 点上下交替"))
    return hits


def _we5(values: list[float], center: float, sigma: float) -> list[dict[str, Any]]:
    hits = []
    for index in range(2, len(values)):
        window = values[index - 2: index + 1]
        above = sum(1 for value in window if value > center + 2 * sigma)
        below = sum(1 for value in window if value < center - 2 * sigma)
        if above >= 2 or below >= 2:
            hits.append(_hit("WE5", index, values[index], "连续 3 点中有 2 点超出 2σ"))
    return hits


def _we6(values: list[float], center: float, sigma: float) -> list[dict[str, Any]]:
    hits = []
    for index in range(4, len(values)):
        window = values[index - 4: index + 1]
        above = sum(1 for value in window if value > center + sigma)
        below = sum(1 for value in window if value < center - sigma)
        if above >= 4 or below >= 4:
            hits.append(_hit("WE6", index, values[index], "连续 5 点中有 4 点超出 1σ"))
    return hits


def _we7(values: list[float], center: float, sigma: float) -> list[dict[str, Any]]:
    hits = []
    for index in range(14, len(values)):
        window = values[index - 14: index + 1]
        if all(abs(value - center) < sigma for value in window):
            hits.append(_hit("WE7", index, values[index], "连续 15 点落在 1σ 内"))
    return hits


def _we8(values: list[float], center: float, sigma: float) -> list[dict[str, Any]]:
    hits = []
    for index in range(7, len(values)):
        window = values[index - 7: index + 1]
        if all(abs(value - center) > sigma for value in window):
            hits.append(_hit("WE8", index, values[index], "连续 8 点落在 1σ 之外"))
    return hits


# --------------------------------------------------------------------------- #
# 业务预警                                                                     #
# --------------------------------------------------------------------------- #


def _side(value: float, reference: float) -> int:
    """``+1`` / ``-1`` / ``0``。

    **等于参考值的点不算任何一侧** —— 用 ``value > ref`` 当分类会把「恰好等于
    中心线」当成「低于中心线」，一个恒定点位就能刷出「连续 7 点同侧」的假警报。
    """
    if value > reference:
        return 1
    if value < reference:
        return -1
    return 0


def _b1(
    values: list[float],
    lsl: float | None,
    usl: float | None,
) -> list[dict[str, Any]]:
    if lsl is None and usl is None:
        return []
    hits = []
    for index, value in enumerate(values):
        if usl is not None and value > usl:
            hits.append(_hit("B1", index, value, f"超出上限 {usl:.4g}"))
        elif lsl is not None and value < lsl:
            hits.append(_hit("B1", index, value, f"低于下限 {lsl:.4g}"))
    return hits


def _b2(values: list[float], reference: float) -> list[dict[str, Any]]:
    hits = []
    run = 1
    for index in range(1, len(values)):
        side = _side(values[index], reference)
        same = side != 0 and side == _side(values[index - 1], reference)
        run = run + 1 if same else 1
        if run == 5:
            hits.append(_hit("B2", index, values[index], f"连续 5 点偏离目标 {reference:.4g} 同一侧"))
    return hits


def _b3(mr_values: list[float]) -> list[dict[str, Any]]:
    if len(mr_values) < 10:
        return []
    baseline = sum(mr_values) / len(mr_values)
    if baseline <= 0:
        return []
    hits = []
    for index in range(9, len(mr_values)):
        window = mr_values[index - 9: index + 1]
        if all(value > baseline * 2 for value in window):
            hits.append(_hit("B3", index, mr_values[index], "连续 10 个相邻极差超过基线 2 倍"))
    return hits


def _b4(cpk: float | None) -> list[dict[str, Any]]:
    if cpk is None or cpk >= 1.0:
        return []
    return [_hit("B4", 0, cpk, f"Cpk = {cpk:.3f} < 1.00")]
