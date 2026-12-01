# -*- coding: utf-8 -*-
"""jac_supplier_score —— 供应商质量画像评分引擎（纯函数，零 IO）。

## 为什么单独抽一个模块

``poc_demo_data/generate_data.py`` 生成 ``mes_supplier_profile`` 时要写一个
``quality_score``，``services/supplier_score.py`` 在线算评分卡时又要算一遍。
两处各写一套公式 → 演示库的分数和接口返回的分数必然漂移，而这种漂移在
数据量小的时候**看起来完全正常**（都是 0~100 的数），直到有人拿两家一对比。

所以公式只写在这里，两侧都 ``import`` 它。生成器只负责"把原始事实聚合成
指标值"，服务层只负责"用 SQL 把同样的指标值聚合出来" —— 聚合方式不同，
但**评分完全同源**。

## 口径

* 六个维度加权 100 分：来料 25 / 过程 25 / 交付 15 / 影响 15 / 整改 10 / 体系 10
* 每个指标是一段**分段线性锚点**（不是 min-max 归一化）：
  锚点由质量工程口径给出，缺值指标从分母里剔除而不是记 0 分
* 评级 A≥90 B≥80 C≥70 D≥60 E<60；风险由评级派生
* 一票否决：致命缺陷 / 证书失效 / 重大不符合未闭环 / 召回
  → 强制高风险 + 评级封顶 D
* 穿透：``effective = 0.75×own + 0.25×avg(直接下级)``

纯标准库，可被数据生成器直接导入。
"""
from __future__ import annotations

import json
import math
import os
from typing import Any, Iterable, Sequence

__all__ = [
    "DEFAULT_CONFIG",
    "load_config",
    "anchor_score",
    "grade_of",
    "risk_of",
    "compute",
    "CONF_NAME",
]

CONF_NAME = "supplier_score_weights.json"

#: 兜底配置（与 ``conf/supplier_score_weights.json`` 同口径）。
#: conf 存在时以 conf 为准 —— 这里是"文件丢了也能跑"的最低保障。
DEFAULT_CONFIG: dict[str, Any] = {
    "version": "1.0",
    "window": {"snapshot_days": 28, "baseline_weeks": 8},
    "dims": [
        {
            "code": "incoming", "name": "来料质量", "weight": 25,
            "indicators": [
                {"key": "iqc_pass_rate", "name": "批次合格率", "weight": 40, "unit": "%",
                 "anchors": [[80, 0], [85, 40], [90, 60], [95, 80], [98, 95], [99.5, 100], [100, 100]]},
                {"key": "iqc_ppm", "name": "不合格 PPM", "weight": 30, "unit": "ppm",
                 "anchors": [[0, 100], [500, 100], [2000, 80], [5000, 50], [10000, 0]]},
                {"key": "iqc_critical_cnt", "name": "致命缺陷数", "weight": 20, "unit": "件",
                 "anchors": [[0, 100], [1, 0]]},
                {"key": "iqc_repeat_rate", "name": "重复不合格率", "weight": 10, "unit": "%",
                 "anchors": [[0, 100], [5, 80], [10, 60], [20, 30], [30, 0]]},
            ],
        },
        {
            "code": "process", "name": "过程能力", "weight": 25,
            "indicators": [
                {"key": "cpk_min", "name": "最小 Cpk", "weight": 40, "unit": "",
                 "anchors": [[0, 0], [0.5, 0], [0.67, 40], [1.0, 70], [1.33, 90], [1.67, 100], [2.0, 100]]},
                {"key": "spc_red", "name": "SPC 红灯数", "weight": 30, "unit": "次",
                 "anchors": [[0, 100], [1, 85], [2, 70], [3, 50], [5, 20], [10, 0]]},
                {"key": "spc_judge", "name": "判异次数", "weight": 20, "unit": "次",
                 "anchors": [[0, 100], [1, 90], [3, 70], [6, 40], [10, 0]]},
                {"key": "cpk_ok_pct", "name": "Cpk 达标特性占比", "weight": 10, "unit": "%",
                 "anchors": [[0, 0], [50, 40], [80, 70], [90, 85], [95, 95], [100, 100]]},
            ],
        },
        {
            "code": "delivery", "name": "交付表现", "weight": 15,
            "indicators": [
                {"key": "otd_rate", "name": "准时交付率", "weight": 60, "unit": "%",
                 "anchors": [[70, 0], [80, 35], [90, 65], [95, 85], [99, 100], [100, 100]]},
                {"key": "avg_delay_days", "name": "平均延迟天数", "weight": 25, "unit": "天",
                 "anchors": [[0, 100], [1, 85], [2, 70], [3, 50], [5, 20], [7, 0]]},
                {"key": "shortage_rate", "name": "缺件率", "weight": 15, "unit": "%",
                 "anchors": [[0, 100], [1, 85], [3, 60], [5, 40], [10, 0]]},
            ],
        },
        {
            "code": "impact", "name": "异常影响", "weight": 15,
            "indicators": [
                {"key": "stop_share_pct", "name": "停机贡献占比", "weight": 35, "unit": "%",
                 "anchors": [[0, 100], [2, 85], [5, 60], [10, 20], [15, 0]]},
                {"key": "abnormal_freq", "name": "异常频次", "weight": 25, "unit": "次",
                 "anchors": [[0, 100], [3, 90], [6, 70], [10, 50], [20, 20], [30, 0]]},
                {"key": "vin_count", "name": "涉及 VIN 数", "weight": 25, "unit": "台",
                 "anchors": [[0, 100], [5, 90], [15, 70], [30, 45], [60, 20], [100, 0]]},
                {"key": "rpn_avg", "name": "RPN 均值", "weight": 15, "unit": "",
                 "anchors": [[1, 100], [2, 100], [3, 80], [4, 55], [5, 25], [6, 0]]},
            ],
        },
        {
            "code": "rectify", "name": "整改闭环", "weight": 10,
            "indicators": [
                {"key": "rw_close_rate", "name": "闭环率", "weight": 35, "unit": "%",
                 "anchors": [[40, 0], [60, 55], [80, 80], [95, 95], [100, 100]]},
                {"key": "rw_overdue", "name": "超期工单数", "weight": 30, "unit": "张",
                 "anchors": [[0, 100], [1, 80], [3, 50], [5, 20], [8, 0]]},
                {"key": "rw_8d_ontime_rate", "name": "8D 及时率", "weight": 20, "unit": "%",
                 "anchors": [[50, 45], [70, 75], [90, 95], [95, 100], [100, 100]]},
                {"key": "rw_recurrence", "name": "复发次数", "weight": 15, "unit": "次",
                 "anchors": [[0, 100], [1, 85], [2, 70], [3, 50], [5, 20]]},
            ],
        },
        {
            "code": "system", "name": "体系准入", "weight": 10,
            "indicators": [
                {"key": "cert_days_left", "name": "证书剩余有效期", "weight": 40, "unit": "天",
                 "anchors": [[0, 0], [30, 20], [60, 45], [90, 60], [180, 85], [365, 100], [999, 100]]},
                {"key": "audit_score", "name": "审核得分", "weight": 40, "unit": "分",
                 "anchors": [[60, 30], [75, 65], [85, 85], [90, 95], [95, 100], [100, 100]]},
                {"key": "access_score", "name": "准入级别", "weight": 20, "unit": "分",
                 "anchors": [[0, 0], [60, 60], [85, 85], [95, 95], [100, 100]]},
            ],
        },
    ],
    "grades": [
        {"grade": "A", "label": "优秀", "min": 90},
        {"grade": "B", "label": "良好", "min": 80},
        {"grade": "C", "label": "合格", "min": 70},
        {"grade": "D", "label": "预警", "min": 60},
        {"grade": "E", "label": "淘汰", "min": 0},
    ],
    "risk_by_grade": {"A": "低", "B": "低", "C": "中", "D": "高", "E": "高"},
    "veto": {"cap_grade": "D", "risk": "高"},
    "penetration": {"own": 0.75, "child": 0.25},
    "risk_score": {"base": 100, "open_red": 2, "rw_overdue": 3, "veto": 5},
    "access_levels": {"战略": 100, "优选": 95, "合格": 85, "观察": 60, "淘汰": 0},
    "penalty_cap": 100,
}

_CONFIG_CACHE: dict[str, Any] | None = None


def load_config(path: str | None = None) -> dict[str, Any]:
    """读取评分配置。

    Args:
        path: 显式指定配置文件；缺省从 ``conf/`` 找，找不到就用
            ``DEFAULT_CONFIG``（生成器与单测都能在无 conf 的目录下工作）。
    """
    global _CONFIG_CACHE
    if path is None and _CONFIG_CACHE is not None:
        return _CONFIG_CACHE

    target = path
    if target is None:
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        target = os.path.join(root, "conf", CONF_NAME)
    cfg = DEFAULT_CONFIG
    try:
        if os.path.exists(target):
            with open(target, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict) and loaded.get("dims"):
                cfg = loaded
    except (OSError, ValueError):  # pragma: no cover - 配置坏了不该拖垮评分
        cfg = DEFAULT_CONFIG
    if path is None:
        _CONFIG_CACHE = cfg
    return cfg


def anchor_score(anchors: Sequence[Sequence[float]], value: float | None) -> float | None:
    """分段线性插值。``anchors`` 按 x 升序排列的 ``[[x, y], ...]``。

    超出两端按端点取值（clamp）。``value`` 为 None 时返回 None ——
    调用方负责把 None 从加权平均的分母里剔除，**不要**当成 0 分。
    """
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
            ratio = (x - x0) / (x1 - x0)
            return round(y0 + ratio * (y1 - y0), 2)
    return round(pts[-1][1], 2)


def _weighted(pairs: Iterable[tuple[float | None, float]], neutral: float = 80.0) -> float:
    """按权重求平均，跳过 None。

    Args:
        pairs: ``(score, weight)`` 序列。
        neutral: 全部缺值时的中性分（不给 0 分冤枉供应商）。
    """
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


def grade_of(total: float | None, cfg: dict[str, Any] | None = None) -> tuple[str, str]:
    """总分 → ``(grade, label)``。"""
    conf = cfg or load_config()
    if total is None:
        return "E", "淘汰"
    for item in conf["grades"]:
        if total >= float(item["min"]):
            return str(item["grade"]), str(item["label"])
    return "E", "淘汰"


_GRADE_RANK = {"A": 5, "B": 4, "C": 3, "D": 2, "E": 1}


def risk_of(grade: str, *, veto: bool = False, cfg: dict[str, Any] | None = None) -> str:
    """评级 → 风险等级（一票否决强制高）。"""
    conf = cfg or load_config()
    if veto:
        return str(conf["veto"]["risk"])
    return str(conf.get("risk_by_grade", {}).get(grade, "中"))


def _cap_grade(grade: str, cap: str) -> str:
    """把评级压到 ``cap`` 或更差（A/B/C 遇到 D 封顶 → D）。"""
    return grade if _GRADE_RANK.get(grade, 0) <= _GRADE_RANK.get(cap, 0) else cap


def compute(
    metrics: dict[str, Any],
    *,
    veto_reason: str | None = None,
    children: Sequence[float] = (),
    level: str | None = None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """算一张评分卡。

    Args:
        metrics: 指标键 → 值，键名见 ``cfg["dims"][*]["indicators"][*]["key"]``。
            缺键/None 表示该项无数据（从加权里剔除）。
        veto_reason: 非空即触发一票否决（致命缺陷 / 证书失效 / 重大不符合 / 召回）。
        children: 直接下级供应商的 own 分数（T2/T3 穿透用，T1 才传）。
        level: ``T1/T2/T3``，仅回填到结果，不影响权重。
        cfg: 配置（缺省 ``load_config()``）。

    Returns:
        ``{total_score, grade, grade_label, risk_level, risk_score,
        dims:[{code,name,weight,score,contribution,indicators:[...]}],
        own_score, child_score_avg, penetration_score, veto_flag, veto_reason,
        open_red_cnt, level}``
    """
    conf = cfg or load_config()
    dims: list[dict[str, Any]] = []
    weighted_total = 0.0
    weight_sum = 0.0

    for dim in conf["dims"]:
        pairs: list[tuple[float | None, float]] = []
        ind_out: list[dict[str, Any]] = []
        for ind in dim["indicators"]:
            raw = metrics.get(ind["key"])
            score = anchor_score(ind["anchors"], raw)
            pairs.append((score, float(ind.get("weight", 1))))
            ind_out.append({
                "key": ind["key"],
                "name": ind["name"],
                "unit": ind.get("unit", ""),
                "value": None if raw is None else float(raw),
                "score": score,
                "weight": float(ind.get("weight", 1)),
            })
        dim_score = _weighted(pairs)
        weight = float(dim.get("weight", 0))
        contribution = round(dim_score * weight / 100.0, 2)
        weighted_total += contribution
        weight_sum += weight
        dims.append({
            "code": dim["code"],
            "name": dim["name"],
            "weight": weight,
            "score": dim_score,
            "contribution": contribution,
            "indicators": ind_out,
        })

    total = round(weighted_total, 2) if weight_sum > 0 else 0.0
    veto = bool(veto_reason and str(veto_reason).strip())
    grade, label = grade_of(total, conf)
    if veto:
        grade = _cap_grade(grade, str(conf["veto"]["cap_grade"]))
        label = next((g["label"] for g in conf["grades"] if g["grade"] == grade), label)
    risk = risk_of(grade, veto=veto, cfg=conf)

    own = total
    child_list = [float(c) for c in children if c is not None]
    child_avg = round(sum(child_list) / len(child_list), 2) if child_list else None
    pen = conf.get("penetration", {"own": 0.75, "child": 0.25})
    if child_avg is None:
        effective = own
    else:
        effective = round(
            float(pen["own"]) * own + float(pen["child"]) * child_avg, 2
        )

    rs_cfg = conf.get("risk_score", {})
    penalty = (
        float(rs_cfg.get("open_red", 2)) * float(metrics.get("spc_red") or 0)
        + float(rs_cfg.get("rw_overdue", 3)) * float(metrics.get("rw_overdue") or 0)
        + (float(rs_cfg.get("veto", 5)) if veto else 0.0)
    )
    cap = float(conf.get("penalty_cap", 100))
    risk_score = round(
        max(0.0, min(cap, float(rs_cfg.get("base", 100)) - effective + penalty)), 2
    )

    return {
        "level": level,
        "total_score": total,
        "own_score": own,
        "child_score_avg": child_avg,
        "penetration_score": effective,
        "grade": grade,
        "grade_label": label,
        "risk_level": risk,
        "risk_score": risk_score,
        "veto_flag": 1 if veto else 0,
        "veto_reason": (veto_reason or "").strip(),
        "open_red_cnt": int(metrics.get("spc_red") or 0),
        "dims": dims,
    }


def grade_rank(grade: str | None) -> int:
    """评级排序权重（A 最高）。"""
    return _GRADE_RANK.get(str(grade or ""), 0)
