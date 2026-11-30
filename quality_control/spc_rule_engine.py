# -*- coding: utf-8 -*-
"""SPC 判异引擎 —— Western Electric 1–8 准则 + 黄灯/红灯合并视图。

实现**全部委托** ``skills/cc-spc/scripts/_spc.py``：

* :func:`evaluate`   → ``_spc.we_rules``
* :func:`summarize`  → ``_spc.violation_summary``
* :func:`density`    → ``_spc.violation_density``
* :func:`verdict`    → ``_spc.stability_verdict``

本文件只做两件技能层不做的事：
1. 给 ``WE1..WE8`` 补中文标签（技能层只有配置里的 ``name``）；
2. 把「WE 判异」和「黄灯/红灯两级预警」（:mod:`quality_control.spc_tier_rules`）
   合并成一个可下发到前端的统一违规列表。

⚠ 关于启用哪些准则
------------------
``conf/cc_thresholds.json`` → ``spc.rules`` 里 **只有 WE1 是 enabled**，其余
（WE2–WE8）按实测自相关系数标注为禁用，理由写在该配置项的 ``_doc`` 里。
本模块**不覆盖**这个决定：``rules=None`` 时完全沿用配置；只有显式传入
``rules=`` 才临时覆盖（用于分析型接口，例如"如果开满 8 条会报多少段"）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from quality_control import spc as _spc_bridge
from quality_control.spc_tier_rules import (
    TIER_LABELS,
    TIER_RULES,
    TIER_SEVERITY,
    check_tier_rules,
    enabled_rules,
    tier_of_alarm_type,
)

#: Western Electric 8 准则中文标签
RULE_LABELS: Dict[str, str] = {
    "WE1": "1 点超出 3σ（失控点）",
    "WE2": "连续 9 点位于中心线同侧",
    "WE3": "连续 6 点单调上升或下降",
    "WE4": "连续 14 点上下交替",
    "WE5": "连续 3 点中 2 点超出同侧 2σ",
    "WE6": "连续 5 点中 4 点超出同侧 1σ",
    "WE7": "连续 15 点落在 ±1σ 内（过于整齐）",
    "WE8": "连续 8 点落在 ±1σ 外",
}

#: 8 条准则的规则号（供接口枚举）
RULE_IDS: tuple = tuple(RULE_LABELS)


def rule_label(rule_id: str) -> str:
    """规则号 → 中文标签；未知规则号原样返回。"""
    return RULE_LABELS.get(str(rule_id or ""), str(rule_id or ""))


def rules_config() -> List[Dict[str, Any]]:
    """当前生效的准则配置（含 ``enabled`` 标志），来自 ``conf/cc_thresholds.json``。"""
    return _spc_bridge().rules_cfg()


def evaluate(points: Sequence[Tuple[int, float]], cl: float, sigma: Optional[float],
             *, rules: Optional[Sequence[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """跑 Western Electric 判异，返回违规段列表（按时间正序）。

    Args:
        points: ``[(ts_ms, value)]`` —— 残差图请传残差序列并把 ``cl`` 传 0
        cl: 中心线
        sigma: 过程标准差 σ（``<=0`` 时无法判定，返回空列表）
        rules: 临时覆盖准则配置；``None`` 表示用 ``conf/cc_thresholds.json``

    Returns:
        ``[{rule, rule_label, name, startMs, endMs, hitCount, detail, idx}]``
    """
    vios = _spc_bridge().we_rules(list(points), cl=cl, sigma=sigma, rules=rules)
    for v in vios:
        v["rule_label"] = rule_label(v.get("rule"))
    return vios


def summarize(vios: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按准则聚合成 ``[{rule, rule_label, name, count, hits, firstMs, lastMs}]``。"""
    rows = _spc_bridge().violation_summary(list(vios))
    for r in rows:
        r["rule_label"] = rule_label(r.get("rule"))
    return rows


def density(vios: Sequence[Dict[str, Any]], n: int) -> float:
    """被判据点占总点数的比例（同一段按时间戳去重）。"""
    return _spc_bridge().violation_density(list(vios), n)


def verdict(vios: Sequence[Dict[str, Any]], n: int) -> Dict[str, Any]:
    """违规密度 → 一句话结论（受控 / 口径存疑 / 有异常段）。"""
    return _spc_bridge().stability_verdict(list(vios), n)


def evaluate_tiers(points: Sequence[Tuple[int, float]], cl: float,
                   sigma: Optional[float]) -> List[Dict[str, Any]]:
    """跑黄灯/红灯两级预警（规则 9–12），并补上时间戳。

    ``spc_tier_rules.check_tier_rules`` 只吃数值序列、只判最后一段（"当前状态"），
    所以这里把命中项的时间戳统一指向**序列末点**——语义就是"截至最后一个
    样本，是否处于黄灯/红灯状态"。
    """
    if not points:
        return []
    last_ms = points[-1][0]
    hits = check_tier_rules([v for _, v in points], cl, sigma or 0.0)
    for h in hits:
        h["startMs"] = last_ms
        h["endMs"] = last_ms
        h["name"] = h.get("detail")
    return hits


def evaluate_all(points: Sequence[Tuple[int, float]], cl: float,
                 sigma: Optional[float],
                 *, rules: Optional[Sequence[Dict[str, Any]]] = None
                 ) -> Dict[str, Any]:
    """WE 判异 + 黄灯/红灯一次性跑完，返回合并视图。

    Returns:
        ``{we: [...], tier: [...], summary: [...], tier_summary: {yellow, red},
        merged: [...], density, verdict, counts}``

        ``merged`` 是给前端画图用的统一列表：每条都带 ``source``
        (``"we"`` / ``"tier"``)、``severity``、``rule_label``、``startMs``。
    """
    spc = _spc_bridge()
    we = evaluate(points, cl, sigma, rules=rules)
    tier = evaluate_tiers(points, cl, sigma)

    merged: List[Dict[str, Any]] = []
    for v in we:
        merged.append({
            "source": "we",
            "rule": v.get("rule"),
            "rule_label": v.get("rule_label"),
            "severity": "severe" if v.get("rule") == "WE1" else "warning",
            "startMs": v.get("startMs"),
            "endMs": v.get("endMs"),
            "hitCount": v.get("hitCount"),
            "detail": v.get("detail"),
        })
    for h in tier:
        merged.append({
            "source": "tier",
            "rule": h.get("alarm_type"),
            "rule_label": h.get("detail"),
            "severity": h.get("severity"),
            "startMs": h.get("startMs"),
            "endMs": h.get("endMs"),
            "hitCount": h.get("hit_count"),
            "detail": h.get("detail"),
        })
    merged.sort(key=lambda r: (r.get("startMs") or 0, str(r.get("rule"))))

    sev_rank = {"severe": 0, "warning": 1}
    overall = "severe" if any(m["severity"] == "severe" for m in merged) else (
        "warning" if merged else "none")

    return {
        "we": we,
        "tier": tier,
        "summary": summarize(we),
        "tier_summary": {
            "yellow": sum(1 for h in tier if h.get("tier") == "yellow"),
            "red": sum(1 for h in tier if h.get("tier") == "red"),
            "enabled_rules": enabled_rules(),
        },
        "merged": sorted(merged, key=lambda r: (sev_rank.get(r["severity"], 9),
                                                r.get("startMs") or 0)),
        "density": density(we, len(points)),
        "verdict": verdict(we, len(points)),
        "counts": {
            "we_segments": len(we),
            "we_hits": sum(v.get("hitCount") or 0 for v in we),
            "tier_hits": len(tier),
            "points": len(points),
        },
        "overall_severity": overall,
        "note": (
            "判异口径 = skills/cc-spc/scripts/_spc.py；启用的准则见 "
            "conf/cc_thresholds.json → spc.rules。强自相关点位（lag-1 最高 0.98）"
            "上 WE2/WE3/WE5/WE6/WE8 会大量误报，默认关闭，"
            "如需开启请在配置文件里显式 enable 并接受误报率。"
        ),
    }


def describe_engine() -> Dict[str, Any]:
    """判异引擎自述（接口 /spc/rules 用）。"""
    cfg = rules_config()
    return {
        "we_rules": [
            {
                "id": rid,
                "label": label,
                "enabled": next(
                    (bool(r.get("enabled", True)) for r in cfg if r.get("id") == rid), False
                ),
                "config": next((r for r in cfg if r.get("id") == rid), None),
            }
            for rid, label in RULE_LABELS.items()
        ],
        "tier_rules": [
            {
                "alarm_type": name,
                "rule_index": meta["rule_index"],
                "tier": meta["tier"],
                "tier_label": TIER_LABELS[meta["tier"]],
                "severity": TIER_SEVERITY[meta["tier"]],
                "enabled": name in set(enabled_rules()),
            }
            for name, meta in TIER_RULES.items()
        ],
        "note": (
            "WE1–WE8 由 conf/cc_thresholds.json → spc.rules 控制；"
            "黄灯/红灯由 spc.tier_rules.enabled 控制。两者都可在配置文件里改。"
        ),
    }


__all__ = [
    "RULE_LABELS", "RULE_IDS", "rule_label", "rules_config",
    "evaluate", "evaluate_tiers", "evaluate_all", "summarize", "density",
    "verdict", "describe_engine", "tier_of_alarm_type",
]
