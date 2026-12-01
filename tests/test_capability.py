# -*- coding: utf-8 -*-
"""tests/test_capability.py —— 能力指数数学口径（纯函数，不碰库）。

## 为什么非写不可

``services/quality._capability()`` 长期只有 ``STDDEV_SAMP``，却把结果叫
``cpk``/``cp`` —— 数学上那是 **Ppk/Pp**。这个错误**不会报错、不会崩页、
不会让任何旧用例变红**：数字看着都合理（1.0~2.3），只是换了口径。

所以这里不做"跑通就行"的冒烟测试，而是**手算**：

* 组内 σ 必须等于 ``MR_bar / 1.128``（I-MR 图口径）；
* ``Cpk`` 用组内 σ，``Ppk`` 用整体 σ；
* 同一组数据在"均值漂移"时必然 ``Cpk > Ppk``（漂移被 Ppk 算进去、不被 Cpk 算进去）；
* ``index`` 取两者较保守的一个，``basis`` 说明取自谁。

最后一条是页面口径的保险丝：首页红灯列表、``Spc.vue`` 的"Cpk = x"、
巡检扫描器 ``scan_cpk`` 三处必须同一个数，否则同一点位会一处绿一处红。
"""
from __future__ import annotations

import pytest

from services import points as points_service
from services import quality
from skills._shared import jac_stats

# 手算用的一组数：均值明显上漂（0→10），但相邻件跳动很小。
# MR 序列 = 1,1,1,1,1 → MR_bar = 1.0 → σ_within = 1.0/1.128
DRIFT = [10.0, 11.0, 12.0, 13.0, 14.0, 15.0]


def _row(**kw):
    base = {"n": 0, "mu": None, "sd": None, "mr_bar": None, "vmin": None, "vmax": None, "n_nok": 0}
    base.update(kw)
    return base


def _point_with_limits() -> dict:
    """取一个 ``limits_valid=true`` 的点位，规格限**从服务里读**，不硬编码。"""
    for pid in points_service.POINT_IDS:
        pt = points_service.get_point(pid) or {}
        if pt.get("limits_valid") and pt.get("lsl") is not None and pt.get("usl") is not None:
            return pt
    pytest.skip("conf/jac_spec_limits.json 里没有 limits_valid 的点位")


def test_d2_constant_agrees_with_shared_stats() -> None:
    """两份 d2 常数（SQL 侧 / Python 侧）必须相等。

    它们分处两个模块是历史原因，任何一处单独改动都会让"首页 Cpk"与
    "问答里的 Cpk"永久错开一个固定倍数 —— 这种 bug 靠人眼看数字发现不了。
    """
    assert quality._D2_N2 == pytest.approx(jac_stats._D2_N2)


def test_sigma_within_is_mr_bar_over_d2() -> None:
    """组内 σ = 移动极差均值 / d2（手算 1.0 / 1.128）。"""
    sw = jac_stats.sigma_within(DRIFT)
    assert sw == pytest.approx(1.0 / 1.128, rel=1e-9)


def test_drift_makes_cpk_above_ppk() -> None:
    """均值漂移的数据：Cpk（组内）必须严格大于 Ppk（整体）。

    这不是"一般规律"，而是口径的分界线：若两者相等，说明代码又只用了一个 σ。
    """
    stats = jac_stats.describe(DRIFT)
    assert stats["sigma"] < stats["sigma_overall"], stats
    cpk = jac_stats.cpk_from_limits(DRIFT, 0.0, 100.0)["cpk"]
    # 同一个 σ 换成整体口径手算 Ppk
    ppk = min((stats["mean"] - 0.0), (100.0 - stats["mean"])) / (3 * stats["sigma_overall"])
    assert cpk > ppk, (cpk, ppk)


def test_capability_uses_within_sigma_for_cpk_and_overall_for_ppk() -> None:
    """``_capability`` 的 Cpk / Ppk 分别对应两种 σ —— 逐个手算核对。"""
    pt = _point_with_limits()
    lsl, usl = float(pt["lsl"]), float(pt["usl"])
    mu = (lsl + usl) / 2.0          # 居中，两个口径的 min() 都取同一侧
    sd_overall = (usl - lsl) / 12.0  # 任取，只要 Ppk 落在合理区间
    mr_bar = (usl - lsl) / 40.0      # → σ_within = mr_bar/1.128，小于 σ_overall

    out = quality._capability(
        pt["point_id"],
        _row(n=50, mu=mu, sd=sd_overall, mr_bar=mr_bar, vmin=mu, vmax=mu),
    )

    sw = mr_bar / 1.128
    assert out["sdWithin"] == pytest.approx(round(sw, 4), rel=1e-3)
    assert out["sd"] == pytest.approx(round(sd_overall, 4), rel=1e-3)
    # 居中 → cpl == cpu == cpk；cp = (usl-lsl)/(6σ)
    assert out["cpk"] == pytest.approx(round((usl - lsl) / (6 * sw), 3), rel=1e-3)
    assert out["ppk"] == pytest.approx(round((usl - lsl) / (6 * sd_overall), 3), rel=1e-3)
    assert out["cp"] == pytest.approx(round((usl - lsl) / (6 * sw), 3), rel=1e-3)
    assert out["pp"] == pytest.approx(round((usl - lsl) / (6 * sd_overall), 3), rel=1e-3)
    assert out["cpk"] > out["ppk"], "组内 σ 更小时 Cpk 必须更大"


def test_index_takes_the_conservative_side() -> None:
    """``index``/``basis`` 必须是两个口径里更保守的那个（本数据集恒为 overall）。"""
    pt = _point_with_limits()
    lsl, usl = float(pt["lsl"]), float(pt["usl"])
    mu = (lsl + usl) / 2.0
    out = quality._capability(
        pt["point_id"],
        _row(n=50, mu=mu, sd=(usl - lsl) / 12.0, mr_bar=(usl - lsl) / 40.0),
    )
    assert out["index"] == out["ppk"]
    assert out["basis"] == "overall"
    assert out["acceptable"] is False or out["acceptable"] is True
    assert out["acceptable"] == (out["index"] >= quality.CPK_ADEQUATE)


def test_within_worse_than_overall_flips_basis() -> None:
    """反向构造：组内 σ 比整体大（如整体被大量稳定数据拉低），``basis`` 要变 within。

    这条防的是"把 index 写死成 ppk"的实现 —— 那样两个口径互换时也不会红。
    """
    pt = _point_with_limits()
    lsl, usl = float(pt["lsl"]), float(pt["usl"])
    mu = (lsl + usl) / 2.0
    out = quality._capability(
        pt["point_id"],
        _row(n=50, mu=mu, sd=(usl - lsl) / 60.0, mr_bar=(usl - lsl) / 10.0),
    )
    assert out["cpk"] < out["ppk"], out
    assert out["index"] == out["cpk"]
    assert out["basis"] == "within"


def test_no_sample_or_no_limits_yields_none() -> None:
    """样本不足 / 规格限无效 → 全 None，不给凑合值（0 当分母是灾难）。"""
    pt = _point_with_limits()
    empty = quality._capability(pt["point_id"], _row())
    for k in ("cpk", "cp", "ppk", "pp", "index", "basis"):
        assert empty[k] is None, (k, empty[k])
    # grade 的约定是"算不出就是 unknown"（前端按标签渲染，不能是 None 否则会显示 'null'）
    assert empty["grade"] == "unknown"
    assert empty["acceptable"] is False

    # n=1：有值但算不出 σ
    one = quality._capability(pt["point_id"], _row(n=1, mu=10.0, sd=None, mr_bar=None, vmin=10, vmax=10))
    assert one["cpk"] is None and one["ppk"] is None and one["index"] is None


def test_zero_sigma_is_not_divided_by() -> None:
    """σ=0（全等值）不得产生 inf/NaN —— 应是 None。"""
    pt = _point_with_limits()
    out = quality._capability(pt["point_id"], _row(n=30, mu=10.0, sd=0.0, mr_bar=0.0, vmin=10, vmax=10))
    assert out["cpk"] is None and out["ppk"] is None and out["index"] is None
