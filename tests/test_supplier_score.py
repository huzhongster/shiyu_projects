# -*- coding: utf-8 -*-
"""tests/test_supplier_score.py —— 六维评分卡的**口径内核**（零依赖、零 DB）。

这组用例回答一个问题：**"分数是怎么来的，能不能复现？"**

钉住的性质
----------
1. 配置自洽：六维权重合计 100，每维指标权重合计 100，缺一维都会让综合分
   静默失真（权重和 ≠ 100 时 ``compute`` 仍会算出数，但语义已错）。
2. 窗口一致：``services.supplier_score.WINDOW_DAYS`` 必须等于
   ``conf`` 里的 ``window.snapshot_days``，否则"评分窗口"和"数据窗口"两套。
3. 评级阈值：A≥90 / B≥80 / C≥70 / D≥60 / E，边界必须按 ``>=`` 落档。
4. 风险由评级派生：A/B→低、C→中、D/E→高；一票否决强制高，且评级封顶 D。
5. 穿透：有下级时 ``0.75×自有 + 0.25×下级均值``，无下级时等于自有分。
6. 风险分：``100 − 穿透分 + 2×红灯 + 3×超期 + 5×否决``，夹到 [0, 100]。
7. 无数据不等于 0 分：缺指标的维度按中性 80 计，且不参与"拖低"。
"""
from __future__ import annotations

import pytest

from services import supplier_score as svc
from skills._shared import jac_supplier_score as E


# ============================================================
# 夹具：构造一张"全项最优"的指标表
# ============================================================
def _best_metrics(conf: dict) -> dict[str, float]:
    """每个指标取锚点里得分最高的那个 x（=满分）。"""
    out: dict[str, float] = {}
    for dim in conf["dims"]:
        for ind in dim["indicators"]:
            x, _y = max(ind["anchors"], key=lambda a: (a[1], -a[0]))
            out[ind["key"]] = float(x)
    return out


# ============================================================
# 1) 配置
# ============================================================
def test_dims_and_weights_sum_to_100():
    conf = E.load_config()
    assert len(conf["dims"]) == 6, "必须是六维画像"
    assert sum(float(d["weight"]) for d in conf["dims"]) == pytest.approx(100.0)
    for dim in conf["dims"]:
        total = sum(float(i["weight"]) for i in dim["indicators"])
        assert total == pytest.approx(100.0), f"{dim['code']} 指标权重和 {total}"


def test_conf_keys_match_default_config():
    """conf 文件与兜底配置必须同构，否则丢文件时行为突变。"""
    conf = E.load_config()
    assert [d["code"] for d in conf["dims"]] == [d["code"] for d in E.DEFAULT_CONFIG["dims"]]
    keys_conf = {(d["code"], i["key"]) for d in conf["dims"] for i in d["indicators"]}
    keys_def = {(d["code"], i["key"])
                for d in E.DEFAULT_CONFIG["dims"] for i in d["indicators"]}
    assert keys_conf == keys_def


def test_window_days_single_source_of_truth():
    conf = E.load_config()
    assert svc.WINDOW_DAYS == int(conf["window"]["snapshot_days"])


# ============================================================
# 2) 阈值
# ============================================================
@pytest.mark.parametrize("total, grade", [
    (100, "A"), (90, "A"), (89.99, "B"), (80, "B"),
    (79.99, "C"), (70, "C"), (69.99, "D"), (60, "D"),
    (59.99, "E"), (0, "E"),
])
def test_grade_thresholds_are_lower_bounds(total, grade):
    assert E.grade_of(total)[0] == grade


def test_risk_is_derived_from_grade():
    assert E.risk_of("A") == "低"
    assert E.risk_of("B") == "低"
    assert E.risk_of("C") == "中"
    assert E.risk_of("D") == "高"
    assert E.risk_of("E") == "高"
    # 一票否决直接判高，不看评级
    assert E.risk_of("A", veto=True) == "高"


# ============================================================
# 3) 锚点插值与中性分
# ============================================================
def test_anchor_score_interpolates_and_clamps():
    anchors = [[0, 100], [10, 0]]
    assert E.anchor_score(anchors, 0) == pytest.approx(100)
    assert E.anchor_score(anchors, 5) == pytest.approx(50)
    assert E.anchor_score(anchors, 999) == pytest.approx(0), "超上界按端点夹具值"
    assert E.anchor_score(anchors, -5) == pytest.approx(100)
    assert E.anchor_score(anchors, None) is None, "无数据必须是 None，不能当 0 分"


def test_missing_metrics_score_neutral_80():
    """全空指标表 → 六维各 80 → 总分 80（B），而不是 0 分（E）。"""
    out = E.compute({})
    assert out["total_score"] == pytest.approx(80.0)
    assert out["grade"] == "B"
    assert all(d["score"] == pytest.approx(80.0) for d in out["dims"])


# ============================================================
# 4) 一票否决
# ============================================================
def test_veto_caps_grade_and_forces_high_risk():
    conf = E.load_config()
    best = _best_metrics(conf)

    plain = E.compute(best)
    assert plain["total_score"] == pytest.approx(100.0)
    assert plain["grade"] == "A"
    assert plain["veto_flag"] == 0

    vetoed = E.compute(best, veto_reason="统计窗口内出现致命缺陷")
    assert vetoed["grade"] == "D", "否决后评级必须封顶 D"
    assert vetoed["risk_level"] == "高"
    assert vetoed["veto_flag"] == 1
    assert vetoed["veto_reason"].startswith("统计窗口内")


# ============================================================
# 5) 穿透与风险分
# ============================================================
def test_penetration_blends_children_when_present():
    conf = E.load_config()
    best = _best_metrics(conf)

    plain = E.compute(best)
    assert plain["child_score_avg"] is None
    assert plain["penetration_score"] == pytest.approx(plain["own_score"])

    blended = E.compute(best, children=[60.0, 70.0])
    assert blended["child_score_avg"] == pytest.approx(65.0)
    assert blended["penetration_score"] == pytest.approx(
        0.75 * blended["own_score"] + 0.25 * 65.0, abs=0.01
    )
    assert blended["penetration_score"] < plain["penetration_score"]


def test_risk_score_formula_and_clamp():
    conf = E.load_config()
    metrics = _best_metrics(conf)
    metrics["spc_red"] = 2
    metrics["rw_overdue"] = 1

    out = E.compute(metrics)
    expect = 100 - out["penetration_score"] + 2 * 2 + 3 * 1
    assert out["risk_score"] == pytest.approx(max(0.0, min(100.0, expect)), abs=0.02)

    # 满分供应商无惩罚 → 风险分下端夹到 0
    assert E.compute(_best_metrics(conf))["risk_score"] == 0.0

    # 极差供应商 → 风险分上端夹到 100（风险分越高越危险）
    worst = {k: 0.0 for k in metrics}
    worst["iqc_critical_cnt"] = 5
    worst["spc_red"] = 50
    worst["rw_overdue"] = 50
    bad = E.compute(worst, veto_reason="重大不符合")
    assert bad["risk_score"] == 100.0


def test_grade_rank_orders_a_to_e():
    assert E.grade_rank("A") > E.grade_rank("B") > E.grade_rank("C") \
        > E.grade_rank("D") > E.grade_rank("E")
    assert E.grade_rank(None) == 0
