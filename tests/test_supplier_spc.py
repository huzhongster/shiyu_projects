# -*- coding: utf-8 -*-
"""tests/test_supplier_spc.py —— 供应商 SPC 控制图的**数学内核**（零依赖、零 DB）。

这组用例回答一个问题：**"控制限到底冻没冻住？"**

钉住的性质
----------
1. p 图必须逐点算限（样本量不同 → 限值不同）。用平均样本量糊过去是常见错法：
   大批次会被判成异常，小批次永远正常。
2. ``apply_limits`` 只**比对**、不重算：拿远超基线的数据套同一本限值，限值必须
   一个数都不变 —— 否则就是"控制图自动治愈"（异常点把自己的限值撑大，越报越少）。
3. I-MR 的 σ 必须是 ``MR̄ / 1.128``；写错常数会让所有点位系统性偏移。
4. R1（超 3σ）判红灯，其余 Nelson 规则判"判异" —— 预警推送靠这个分级。
5. ``_merge_runs`` 把滚动窗口打出的重叠下标并成连续区段，否则一次偏移会落成
   7 条完全重叠的右移预警。
6. ``services.supplier_spc.series()`` 复算基线时必须以**冻结那一期**为锚点，
   否则画出来的点与 ``book`` 里的冻结限值对不上（前端两张图互相打脸）。

真库/真实 HTTP 由 ``tests/test_supplier_api.py`` 覆盖。
"""
from __future__ import annotations

import math

import pytest

from core.api_errors import ApiError
from skills._shared import jac_supplier_spc as S

# ============================================================
# 1) p 图：逐点控制限
# ============================================================
def test_p_chart_limits_are_per_point():
    """样本量不同 → UCL/LCL 必须逐点不同，且都落在 [0, 1]。"""
    rows = [(100, 2), (200, 4), (50, 1)]
    out = S.p_chart(rows)
    assert out["status"] == "ok"
    assert out["chartType"] == "p"
    assert out["variableLimits"] is True

    p_bar = 7 / 350
    assert out["cl"] == pytest.approx(p_bar, abs=1e-8)
    assert len({p["ucl"] for p in out["points"]}) == 3, "不同样本量必须给出不同限值"

    for p in out["points"]:
        sigma_i = math.sqrt(p_bar * (1 - p_bar) / p["n"])
        assert p["ucl"] == pytest.approx(min(1.0, p_bar + 3 * sigma_i), abs=1e-8)
        assert p["lcl"] == pytest.approx(max(0.0, p_bar - 3 * sigma_i), abs=1e-8)
        assert 0.0 <= p["lcl"] <= p["cl"] <= p["ucl"] <= 1.0

    # 顶层的 ucl 是 n=1 的口径（最宽），不能被前端当成唯一控制线
    assert out["ucl"] > max(p["ucl"] for p in out["points"])


def test_p_chart_insufficient_when_one_batch():
    out = S.p_chart([(100, 1)])
    assert out["status"] == "insufficient"
    assert out["points"] == []


# ============================================================
# 2) apply_limits：只比对，不重算
# ============================================================
def test_apply_limits_does_not_recompute():
    """用冻结限值判定"离基线很远"的新数据，限值必须原样保留。"""
    base = S.build_limits("imr", [10.0, 10.2, 9.8, 10.1, 9.9, 10.0, 10.3, 9.7])
    assert base["status"] == "ok"
    frozen = (base["cl"], base["ucl"], base["lcl"], base["sigma"])

    out = S.apply_limits(base, [20.0, 25.0, 30.0, 35.0])
    assert out["status"] == "ok"
    assert out["n"] == 4
    assert (out["cl"], out["ucl"], out["lcl"], out["sigma"]) == frozen
    assert all(p["ucl"] == pytest.approx(frozen[1]) for p in out["points"])
    # 若限值被"重算"，这些点就永远越不了限
    assert len(out["standardized"]) == 4
    assert all(abs(z) > 3 for z in out["standardized"])


def test_apply_limits_rejects_unusable_book():
    bad = S._insufficient("样本不足", 3, "imr")
    out = S.apply_limits(bad, [1.0, 2.0])
    assert out["status"] == "insufficient"


# ============================================================
# 3) 计量型图的常数
# ============================================================
def test_imr_sigma_is_mrbar_over_1128():
    vals = [10.0, 10.4, 9.8, 10.2]
    out = S.imr_chart(vals)
    assert out["status"] == "ok"
    mr_bar = (0.4 + 0.6 + 0.4) / 3
    assert out["sigma"] == pytest.approx(mr_bar / 1.128, abs=1e-6)
    assert out["cl"] == pytest.approx(10.1, abs=1e-6)


def test_xbar_r_uses_range_coefficients():
    groups = [[10.0, 11.0], [9.0, 10.0], [11.0, 12.0]]
    out = S.xbar_r_chart(groups)
    assert out["status"] == "ok"
    assert out["subgroupSize"] == 2
    r_bar = 1.0
    xb_bar = (10.5 + 9.5 + 11.5) / 3
    assert out["rBar"] == pytest.approx(r_bar, abs=1e-6)
    # n=2 → A2=1.880
    assert out["ucl"] == pytest.approx(xb_bar + 1.880 * r_bar, abs=1e-6)


# ============================================================
# 4) 规则分级
# ============================================================
def test_r1_is_red_others_are_judge():
    assert S.rule_alarm_level("R1") == "红灯"
    for rule in ("R2", "R3", "R4", "R5", "R6", "R7", "R8"):
        assert S.rule_alarm_level(rule) == "判异"


def test_evaluate_flags_out_of_limit_point_as_red():
    base = S.build_limits("imr", [10.0, 10.2, 9.8, 10.1, 9.9, 10.0, 10.3, 9.7, 10.0, 9.9])
    pts = S.apply_limits(base, [10.0, 10.1, 9.9, 10.2, 9.8, 10.0, 10.1, 9.9, 10.0, 13.5])
    ev = S.evaluate(pts, min_points=8)

    assert ev["status"] == "ok"
    assert ev["hasRed"] is True
    assert ev["violationCount"] == len(ev["violations"])
    red = [v for v in ev["violations"] if v["alarmLevel"] == "红灯"]
    assert red, "越 3σ 的点必须判红灯"
    assert any(9 in v["indices"] for v in red), "越限的是最后一个点"
    assert all(v["ruleCode"].startswith("SUP-SPC-R") for v in ev["violations"])


def test_evaluate_on_insufficient_book_is_not_ok():
    ev = S.evaluate(S._insufficient("样本不足", 3, "imr"))
    assert ev["status"] == "insufficient"
    assert ev["violations"] == []


# ============================================================
# 5) 滚动窗口合并
# ============================================================
def test_merge_runs_collapses_rolling_windows():
    assert S._merge_runs([3, 4, 5, 6, 7, 8, 9]) == [[3, 4, 5, 6, 7, 8, 9]]
    assert S._merge_runs([1, 1, 2, 5]) == [[1, 2], [5]]
    assert S._merge_runs([]) == []
    # 相邻但不相接的两个区段不能被并成一段
    assert S._merge_runs([1, 3]) == [[1], [3]]


# ============================================================
# 6) 服务层：复算必须锚定冻结期
# ============================================================
def test_series_requires_material_and_metric():
    from services import supplier_spc as svc

    with pytest.raises(ApiError):
        svc.series("")
    with pytest.raises(ApiError):
        svc.series("SUP-T2-002", material_no="BOM-MQ1-101")  # 缺 metric_code


@pytest.mark.slow
def test_series_points_match_frozen_limits():
    """基线点复算出的限值必须与冻结的 ``book`` 一致（±1e-4，库内 4 位小数）。"""
    from services import supplier_spc as svc

    d = svc.series("SUP-T2-002", material_no="BOM-MQ1-101", metric_code="VISCOSITY")
    book, points, stats = d["book"], d["points"], d["stats"]

    assert book["locked"] is True, "控制限必须已冻结（is_locked=1）"
    assert book["chartType"] == "imr"

    base = [p for p in points if p["phase"] == "baseline"]
    assert len(base) == book["sampleN"]
    assert all(abs(p["ucl"] - book["ucl"]) < 1e-4 for p in base)
    assert all(abs(p["lcl"] - book["lcl"]) < 1e-4 for p in base)
    assert stats["baseline"] == len(base)
    assert stats["baseline"] + stats["judge"] == stats["points"] == len(points)

    # 判异点只能出现在判异期
    assert all(p["phase"] == "judge" for p in points if p.get("ruleCodes"))
    assert [p["x"] for p in points] == sorted(p["x"] for p in points)
