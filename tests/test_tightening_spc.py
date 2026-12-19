# -*- coding: utf-8 -*-
"""tests/test_tightening_spc.py —— 拧紧 SPC 数学内核（纯函数，不碰库）。

## 这里钉的四类"不会报错但会算错"的口径

1. **σ 有两把尺子**：``sdWithin`` 必须是 ``MR_bar / 1.128``（I-MR 口径），
   ``sd`` 是整体样本标准差。Cpk 吃前者、Ppk 吃后者。把 Cpk 用整体 σ 算出来
   仍然是 1.0~2.3 的"合理数字"，页面不会崩，只是**骗人**——
   ``services/quality.py`` 历史上就这么错过一次，所以这里逐个数手算。
2. **规格限有四级回落**，而且 ``source`` 必须如实上报。统计降级（μ±3σ）算出
   来的 Cpk 恒等于 1.0，如果前端没标"统计限"，用户会以为是图纸公差达标。
3. **状态判定只能靠 ``LanguageConstant``**：本库 ``OK`` 有两个 ID（0 和 20），
   写死 ID 必然把一半合格品算成异常。
4. **抽稀必须是时间桶**，不是"每 N 个取一个"：拧紧是高频短过程，等距丢点会让
   尖峰恰好落在被丢掉的位置，图上看不出异常。

全部为离线用例，``pyodbc`` / ODBC 驱动 / SQL Server 都不需要。
"""
from __future__ import annotations

import math

import pytest

from skills._shared import jac_tightening_spc as spc


# ============================================================
# 配置装载
# ============================================================
def test_load_limits_reads_conf_file() -> None:
    """``conf/tightening_limits.json`` 可读且结构完整（不是兜底空壳）。"""
    cfg = spc.load_limits()
    assert cfg.get("_missing") is False, "配置文件没读到，走的是内置兜底"
    for metric in spc.METRICS:
        meta = spc.metrics_of(cfg)[metric]
        assert meta["column"].startswith("rt."), f"{metric} 的列名应带表别名"
        assert meta["paramTypeIds"], f"{metric} 缺 ProgramParameterType 映射"


def test_status_class_uses_language_constant_not_id() -> None:
    """OK / OK_REPAIRED → ok；NOK* → nok；其余（批次增量等）→ other。"""
    cfg = spc.load_limits()
    assert spc.status_class("OK", cfg) == "ok"
    assert spc.status_class("ok_repaired", cfg) == "ok", "大小写不敏感"
    assert spc.status_class("NOK", cfg) == "nok"
    assert spc.status_class("NOK_STOPPED", cfg) == "nok"
    assert spc.status_class("NOK_REJECTED", cfg) == "nok"
    # 非拧紧动作不计入合格率分母
    assert spc.status_class("BATCH_INCREMENT", cfg) == "other"
    assert spc.status_class(None, cfg) == "other"
    assert spc.status_class("", cfg) == "other"


# ============================================================
# 统计量与能力指数
# ============================================================
def test_summarize_matches_hand_calculation() -> None:
    """均值上漂但相邻件跳动很小 → MR_bar 小 ⇒ σ_within 远小于整体 σ。"""
    values = [10.0, 11.0, 12.0, 13.0, 14.0, 15.0]
    s = spc.summarize(values)
    assert s["n"] == 6
    assert s["mean"] == pytest.approx(12.5)
    assert s["mrBar"] == pytest.approx(1.0)          # 每步都是 1
    assert s["sdWithin"] == pytest.approx(1.0 / 1.128, rel=1e-6)
    assert s["sd"] == pytest.approx(1.870828693, rel=1e-6)  # 样本标准差
    assert (s["min"], s["max"]) == (10.0, 15.0)


def test_capability_cpk_vs_ppk_basis() -> None:
    """漂移数据：Cpk > Ppk，``index`` 取更保守的 Ppk，``basis='overall'``。"""
    cfg = spc.load_limits()
    # 30 个点：整体缓慢上漂（+0.2/件），但相邻件跳动只有 ±0.04
    values = [10.0 + 0.2 * i + (0.02 if i % 2 else -0.02) for i in range(30)]
    cap = spc.capability(values, lsl=5.0, usl=30.0, target=12.5, cfg=cfg,
                         source="config")
    assert cap["available"] is True
    # 规格限中心 17.5 ≠ 过程中心 ~12.9，所以 cp > cpk、pp > ppk
    assert cap["cpk"] < cap["cp"]
    assert cap["ppk"] < cap["pp"]
    assert cap["cpk"] > cap["ppk"] > 0, "组内 σ 更小，Cpk 必须更大"
    assert cap["index"] == pytest.approx(cap["ppk"])
    assert cap["basis"] == "overall"
    assert cap["limitsSource"] == "config"


def test_capability_from_summary_equals_capability() -> None:
    """``/stats`` 用一条 SQL 聚合出的 summary 必须与逐点计算**完全同值**。"""
    cfg = spc.load_limits()
    values = [49.8, 50.2, 50.1, 49.9, 50.3, 50.0, 49.7, 50.4]
    direct = spc.capability(values, lsl=40.0, usl=60.0, target=50.0, cfg=cfg)
    via = spc.capability_from_summary(
        spc.summarize(values), lsl=40.0, usl=60.0, target=50.0, cfg=cfg
    )
    assert direct == via


def test_capability_refuses_insufficient_samples() -> None:
    """样本不足时 **不给凑合值**：cpk 为 None + reason 说明原因。"""
    cfg = spc.load_limits()
    min_samples = cfg["cpk"]["minSamples"]
    cap = spc.capability([50.0, 50.1, 50.2], lsl=40.0, usl=60.0, cfg=cfg)
    assert cap["available"] is False
    assert cap["cpk"] is None and cap["index"] is None
    assert cap["grade"] == "N/A"
    assert str(min_samples) in cap["reason"]


def test_capability_requires_limits() -> None:
    """没有规格限时不能算能力指数（只有统计限算出来的 Cpk 恒为 1.0）。"""
    cfg = spc.load_limits()
    values = [50.0 + 0.1 * i for i in range(40)]
    cap = spc.capability(values, lsl=None, usl=None, cfg=cfg)
    assert cap["available"] is False
    assert cap["cpk"] is None
    assert "规格限" in cap["reason"]


def test_grade_of_thresholds() -> None:
    cfg = spc.load_limits()
    assert spc.grade_of(None, cfg=cfg) == ("N/A", "样本不足")
    assert spc.grade_of(1.67, cfg=cfg)[0] == "A+"      # 边界含等号
    assert spc.grade_of(1.66, cfg=cfg)[0] == "A"
    assert spc.grade_of(1.33, cfg=cfg)[0] == "A"
    assert spc.grade_of(1.0, cfg=cfg)[0] == "B"
    assert spc.grade_of(0.67, cfg=cfg)[0] == "C"
    assert spc.grade_of(0.0, cfg=cfg)[0] == "D"
    assert spc.grade_of(-1.2, cfg=cfg)[0] == "D"


def test_count_beyond_and_nok_rate() -> None:
    values = [38.0, 41.0, 50.0, 59.0, 61.0, None]
    out = spc.count_beyond(values, 40.0, 60.0)
    assert out == {"overUsl": 1, "underLsl": 1, "outOfSpec": 2}

    assert spc.nok_rate(9, 1) == pytest.approx(0.1)
    assert spc.nok_rate(0, 0) is None          # 分母为 0 时不下结论
    # ""other"" 已经在上游剔除，所以这里分母只有 ok+nok
    assert spc.nok_rate(3, 0) == pytest.approx(0.0)


# ============================================================
# 规格限四级回落
# ============================================================
def test_resolve_limits_four_levels() -> None:
    """serial → program → config → statistical，``source`` 必须如实上报。"""
    base = spc.load_limits()
    cfg = dict(base)
    cfg["by_serial"] = {"GUN-77": {"torque": {"lsl": 42.0, "target": 50.0, "usl": 58.0}}}

    # ① 枪序列号覆盖
    got = spc.resolve_limits(
        "torque", cfg=cfg, serial="GUN-77",
        program_limits={"lsl": 40.0, "usl": 60.0},
        mean=50.0, sd_within=1.0,
    )
    assert (got["source"], got["lsl"], got["usl"]) == ("serial", 42.0, 58.0)

    # ② Program 主数据
    got = spc.resolve_limits(
        "torque", cfg=cfg, serial="GUN-OTHER",
        program_limits={"lsl": 45.0, "usl": 55.0}, mean=50.0, sd_within=1.0,
    )
    assert (got["source"], got["lsl"], got["usl"]) == ("program", 45.0, 55.0)

    # ③ 指标级配置（torque 40/60）
    got = spc.resolve_limits("torque", cfg=cfg, serial="GUN-OTHER", mean=50.0, sd_within=1.0)
    assert (got["source"], got["lsl"], got["usl"]) == ("config", 40.0, 60.0)

    # ④ 统计降级：把配置里的限值清掉
    bare = dict(base)
    bare["metrics"] = {
        **spc.metrics_of(base),
        "torque": {**spc.metrics_of(base)["torque"], "limits": {}},
    }
    got = spc.resolve_limits("torque", cfg=bare, mean=50.0, sd_within=2.0)
    assert got["source"] == "statistical"
    assert got["lsl"] == pytest.approx(44.0)
    assert got["usl"] == pytest.approx(56.0)
    assert "能力" in got["note"], "统计限必须提示不可用于能力评估"

    # ⑤ 一级都没有 → none
    got = spc.resolve_limits("torque", cfg=bare)
    assert got["source"] == "none"
    assert (got["lsl"], got["usl"]) == (None, None)


# ============================================================
# 抽稀与控制图
# ============================================================
def test_bucket_seconds() -> None:
    cfg = spc.load_limits()
    assert spc.bucket_seconds("raw", cfg) == 0
    assert spc.bucket_seconds("1m", cfg) == 60
    assert spc.bucket_seconds("5M", cfg) == 300        # 大小写不敏感
    assert spc.bucket_seconds("15m", cfg) == 900
    assert spc.bucket_seconds("1h", cfg) == 3600
    assert spc.bucket_seconds("bogus", cfg) == spc.bucket_seconds(
        cfg["series"]["defaultBucket"], cfg
    )


def test_decimate_keeps_extremes() -> None:
    """桶均值旁边的 ``min``/``max`` 必须保住尖峰（等距抽样做不到这件事）。"""
    points = [
        {"ts": "2026-01-01 00:00:00", "value": 50.0},
        {"ts": "2026-01-01 00:00:10", "value": 50.0},
        {"ts": "2026-01-01 00:00:20", "value": 90.0},   # 尖峰
        {"ts": "2026-01-01 00:01:05", "value": 50.0},
        {"ts": None, "value": None},                    # 必须被丢弃
    ]
    out = spc.decimate(points, 60)
    assert len(out) == 2, "应落在两个 1 分钟桶里"
    first = out[0]
    assert first["n"] == 3
    assert first["value"] == pytest.approx(190.0 / 3, rel=1e-6)
    assert first["max"] == 90.0
    assert first["min"] == 50.0
    assert first["ts"] == "2026-01-01 00:00:00"     # 桶左边界
    assert out[1]["ts"] == "2026-01-01 00:01:00"


def test_decimate_raw_passthrough_and_truncation() -> None:
    points = [{"ts": "2026-01-01 00:00:00", "value": float(i)} for i in range(10)]
    assert spc.decimate(points, 0) == points
    cut = spc.decimate(points, 0, max_points=3)
    assert len(cut) <= 3
    assert cut[0]["value"] == 0.0
    assert cut[-1]["value"] == 8.0, "按步长 4 抽样：0 / 4 / 8"


def test_decimate_empty() -> None:
    assert spc.decimate([], 60) == []
    assert spc.decimate([{"ts": "x", "value": None}], 60) == []


def test_control_chart_limits_and_rules() -> None:
    """稳定过程：``ucl - cl`` 必须等于 ``3σ``，且无 8 条判异命中。"""
    # 注意：不能用 ±0.5 交替序列 —— 那恰好命中 Nelson R8（连续 14 点上下交替）
    values = [
        49.789, 49.581, 50.181, 49.487, 50.043, 49.839, 49.470, 50.009, 49.445,
        49.920, 49.484, 49.509, 49.909, 50.392, 49.549, 49.668, 50.153, 50.537,
        50.093, 49.876, 50.572, 49.456, 50.430, 49.748, 49.573, 49.541, 49.770,
        50.379, 49.617, 50.098,
    ]
    chart = spc.control_chart(values)
    sigma = chart["sigma"]
    assert sigma > 0
    assert chart["ucl"] == pytest.approx(chart["cl"] + 3 * sigma, rel=1e-6)
    assert chart["lcl"] == pytest.approx(chart["cl"] - 3 * sigma, rel=1e-6)
    assert chart["n"] == 30
    assert len(chart["points"]) == 30
    assert chart["violationCount"] == 0, "随机稳定过程不该判异"
    assert chart["hasRed"] is False


def test_control_chart_flags_out_of_control() -> None:
    """人为塞一个巨幅偏移，控制图必须命中判异规则。"""
    values = [50.0 + (0.2 if i % 2 else -0.2) for i in range(20)] + [80.0] * 6
    chart = spc.control_chart(values)
    assert chart["violationCount"] > 0
    assert chart["hasRed"] is True
    hit_index = {h["index"] for h in chart["hits"]}
    assert any(i >= 20 for i in hit_index), "偏移段必须被标记"


def test_control_chart_needs_enough_points() -> None:
    """点数少于 ``min_points`` 时不下判异结论（仍返回点与控制限）。"""
    chart = spc.control_chart([50.0, 50.1])
    assert chart["n"] == 2
    assert chart["violationCount"] == 0
    assert len(chart["points"]) == 2


# ============================================================
# 模块导出
# ============================================================
def test_public_api_is_declared() -> None:
    """``__all__`` 里的名字必须真实存在（内核对服务层是公开契约）。"""
    for name in spc.__all__:
        assert hasattr(spc, name), f"__all__ 声明了不存在的名字：{name}"


def test_no_nan_or_inf_leaks() -> None:
    """常量数组的 σ 为 0 → 不能返回 nan/inf（前端 JSON.parse 会直接炸）。"""
    cfg = spc.load_limits()
    cap = spc.capability([50.0] * 40, lsl=40.0, usl=60.0, cfg=cfg)
    for key in ("mean", "sd", "sdWithin", "cp", "cpk", "pp", "ppk", "index"):
        value = cap.get(key)
        if isinstance(value, float):
            assert math.isfinite(value), f"{key} 泄漏了非有限值：{value}"
