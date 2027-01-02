# -*- coding: utf-8 -*-
"""tests/test_ts_anomaly.py —— 设备时序异常算法与服务编排。

分两层：

* **纯算法**（``jac_ts_anomaly.detect_series``）：合成序列钉死越限、野值、
  台阶、抖动、异常抖动、漂移、卡滞、样本不足与多测点联合判级。
* **活体编排**（``services.ts_anomaly.detect_point``，``slow``）：核对数据里
  注入的 EAU103 振动抖动、EAU102 轴承温度缓升能被检出，防止"算法对但取数错"。
"""
from __future__ import annotations

import random

import pytest

import jac_ts_anomaly as A

BASE_MS = 1_786_032_000_000  # 2026-08-07 00:00（本地）
MIN_MS = 60_000


def _series(values: list[float], *, step_ms: int = MIN_MS) -> list[int]:
    return [BASE_MS + i * step_ms for i in range(len(values))]


def _detect(values: list[float], *, metric: str = "TMP", methods=None,
            baseline: list[float] | None = None) -> dict:
    return A.detect_series(
        _series(values),
        values,
        metric=metric,
        baseline_values=baseline,
        options={"methods": methods} if methods is not None else None,
    )


# ============================================================
# 1) 越限 / 野值 / 台阶
# ============================================================
def test_limit_high_produces_segment_points_and_red_verdict():
    res = _detect([60.0] * 60 + [80.0] * 20, methods=["limit"])
    counts = res["summary"]["counts"]
    assert counts["limitPoints"] == 20
    assert counts["limitSegments"] == 1
    assert res["summary"]["verdict"] == "abnormal"
    seg = res["segments"][0]
    assert seg["type"] == "limit_high"
    assert seg["ruleCode"] == "TS-LIMIT-HIGH"
    assert seg["level"] == "红灯"
    assert seg["peak"] == pytest.approx(80.0)
    assert all(p["type"] == "limit_high" for p in res["points"])


def test_limit_low_is_detected_for_relative_current_threshold():
    # CUR 的低限是相对基线 0.3 倍：60A 基线，掉到 10A 必须判低越限
    res = _detect([60.0] * 60 + [10.0] * 15, metric="CUR", methods=["limit"])
    assert res["summary"]["counts"]["limitSegments"] >= 1
    assert any(s["type"] == "limit_low" for s in res["segments"])


def test_single_spike_is_outlier_not_shift():
    rng = random.Random(1)
    vals = [60 + rng.gauss(0, 0.2) for _ in range(60)] + [95.0]
    res = _detect(vals, methods=["outlier"])
    counts = res["summary"]["counts"]
    assert counts["outliers"] == 1
    assert counts["shiftSegments"] == 0
    p = res["points"][0]
    assert p["type"] == "outlier"
    assert p["ruleCode"] == "TS-OUTLIER"
    assert p["value"] == pytest.approx(95.0)
    assert abs(p["robustZ"]) >= 3.5


def test_three_point_step_is_shift_not_outlier():
    rng = random.Random(5)
    vals = [60 + rng.gauss(0, 0.1) for _ in range(60)] + [85.0] * 3 \
        + [60 + rng.gauss(0, 0.1) for _ in range(20)]
    res = _detect(vals, methods=["outlier"])
    counts = res["summary"]["counts"]
    assert counts["shiftSegments"] == 1
    assert counts["outliers"] == 0, "连续 3 点应判真实突变，不能逐点报野值"
    assert res["segments"][0]["ruleCode"] == "TS-SHIFT"


# ============================================================
# 2) 抖动 / 异常抖动 / 漂移 / 卡滞
# ============================================================
def test_jitter_uses_independent_baseline_not_current_window():
    rng = random.Random(3)
    baseline = [60 + rng.gauss(0, 0.05) for _ in range(300)]
    vals = [60 + rng.gauss(0, 0.05) for _ in range(120)] \
        + [60 + (3 if i % 2 else -3) for i in range(80)]
    res = _detect(vals, methods=["jitter"], baseline=baseline)
    counts = res["summary"]["counts"]
    assert counts["jitterSegments"] >= 1
    seg = next(s for s in res["segments"] if s["type"] == "jitter")
    assert seg["ruleCode"] == "TS-JITTER"
    assert seg["minutes"] >= 30
    assert seg["startMs"] >= BASE_MS + 100 * MIN_MS, "抖动段必须落在抖动注入区，而不是基线区"


def test_abnormal_jitter_requires_amplitude_and_persistence():
    rng = random.Random(4)
    baseline = [60 + rng.gauss(0, 0.05) for _ in range(300)]
    vals = [60 + rng.gauss(0, 0.05) for _ in range(120)] \
        + [60 + (3 if i % 2 else -3) for i in range(40)]
    res = _detect(vals, methods=["ajit"], baseline=baseline)
    counts = res["summary"]["counts"]
    assert counts["abnormalJitterSegments"] == 1
    seg = res["segments"][0]
    assert seg["type"] == "abnormal_jitter"
    assert seg["ruleCode"] == "TS-JITTER-ABN"
    assert seg["level"] == "判异"
    assert seg["aji"] >= 3


def test_linear_drift_reports_slope_and_r2():
    vals = [60 + i * 0.05 for i in range(1440)]  # 3 ℃/h
    res = _detect(vals, methods=["drift"])
    counts = res["summary"]["counts"]
    assert counts["driftSegments"] == 1
    seg = res["segments"][0]
    assert seg["type"] == "drift"
    assert seg["ruleCode"] == "TS-DRIFT"
    assert seg["slopePerHour"] == pytest.approx(3.0, abs=0.05)
    assert seg["r2"] > 0.99


def test_flat_line_is_stuck_when_baseline_has_variation():
    res = _detect([60.0] * 120, methods=["stuck"], baseline=[59.9, 60.1] * 60)
    counts = res["summary"]["counts"]
    assert counts["stuckSegments"] == 1
    assert res["segments"][0]["ruleCode"] == "TS-STUCK"
    assert res["segments"][0]["level"] == "预警"


# ============================================================
# 3) 样本不足 / 联合判级 / 时间格式化
# ============================================================
def test_hourly_bucket_uses_one_point_for_ten_minute_dwell():
    # 小时聚合后 1 个点代表 60 min；dwell_min=10 不能要求 10 个小时点
    res = A.detect_series(
        [BASE_MS + i * 3_600_000 for i in range(30)],
        [30.0] * 30,
        metric="CUR",
        baseline_values=[20.0] * 30,
        options={"methods": ["limit"]},
    )
    assert res["summary"]["counts"]["limitPoints"] == 30
    assert res["summary"]["counts"]["limitSegments"] == 1
    assert "≥1" in res["segments"][0]["detail"]


def test_empty_methods_list_disables_all_detectors():
    res = _detect([60.0] * 60 + [80.0] * 10, methods=[])
    assert set(res["summary"]["counts"].values()) == {0}
    assert res["summary"]["verdict"] == "normal"


def test_insufficient_samples_never_claims_normal():
    res = _detect([60.0] * 10)
    assert res["summary"]["verdict"] == "insufficient"
    assert res["summary"]["insufficient"] is True
    assert res["points"] == [] and res["segments"] == []
    assert any("min_samples" in n for n in res["notes"])


def _finding(metric: str, direction: str = "high", level: str = "预警") -> dict:
    return {
        "kind": "ts_anomaly", "level": level, "subject": "d_x|p",
        "rule_code": f"TS-{metric}", "bucket": "2026-08-09T10",
        "payload": {"entity": "d_x", "metric": metric, "direction": direction},
    }


def test_joint_grade_escalates_two_related_metrics():
    findings = [_finding("VIB"), _finding("UNB")]
    out = A.joint_grade(findings)
    assert all(f["level"] == "判异" for f in out)
    assert out[0]["payload"]["joint"]["pairs"] == ["不平衡类（积漆/配重）"]


def test_joint_grade_three_metrics_is_red():
    findings = [_finding("VIB"), _finding("BRG"), _finding("CUR")]
    out = A.joint_grade(findings)
    assert all(f["level"] == "红灯" for f in out)
    assert out[-1]["payload"]["joint"]["level"] == "红灯"


def test_rule_catalog_exposes_codes_and_effective_drift():
    from services import ts_anomaly as S  # noqa: PLC0415

    cat = S.rule_catalog()
    assert cat["source"].endswith("ts_anomaly_rules.json")
    codes = {r["code"] for r in cat["rules"]}
    assert {"TS-LIMIT-HIGH", "TS-LIMIT-LOW", "TS-JITTER", "TS-JITTER-ABN",
            "TS-OUTLIER", "TS-DRIFT", "TS-STUCK", "TS-MISSING", "TS-SHIFT"} <= codes
    drift = next(r for r in cat["rules"] if r["code"] == "TS-DRIFT")
    assert drift["detector"] == "drift"
    assert drift["metrics"]["TMP"]["slope_per_hour"] > 0
    assert drift["metrics"]["TMP"]["window_points"] >= 10


def test_format_payload_adds_human_time():
    res = _detect([60.0] * 60 + [80.0] * 10, methods=["limit"])
    A.format_payload(res, fmt_time=lambda ms: f"ms:{ms}")
    assert res["points"][0]["time"] == f"ms:{res['points'][0]['tsMs']}"
    assert res["segments"][0]["start"].startswith("ms:")


def test_run_state_filter_keeps_null_state_rows_for_live_ingest(monkeypatch):
    """实时 MQTT 入库的温度/振动行 run_state 为 NULL，不能按 run_state=1 整窗过滤掉。"""
    from services import ts_tdengine as T  # noqa: PLC0415

    assert T._state_clause(1) == " AND (run_state = 1 OR run_state IS NULL)"
    assert T._state_clause(0) == " AND run_state = 0"
    assert T._state_clause(None) == ""

    captured = {}

    def fake_query(sql):
        captured["sql"] = sql
        return [{"ts": 1000, "v": 30.5}]

    monkeypatch.setattr(T.jac_ts, "td_query", fake_query)
    rows = T.raw_window("equip", (0, 2000), "d_ed01_pe201pp101", "temp_c", run_state=1)
    assert rows == [{"tsMs": 1000, "value": 30.5}]
    assert "(run_state = 1 OR run_state IS NULL)" in captured["sql"]


# ============================================================
# 4) 活体：注入异常能被检出（-m slow）
# ============================================================
@pytest.mark.slow
def test_live_eau103_vibration_jitter_is_detected():
    from services import ts_anomaly as S  # noqa: PLC0415

    data = S.detect_point(
        "d_spmt02_eau103fan061_ma1", "vib_mm_s",
        start="2026-08-09 09:00:00", end="2026-08-09 13:00:00",
        methods=["jitter", "ajit"],
    )
    counts = data["summary"]["counts"]
    assert counts["jitterSegments"] + counts["abnormalJitterSegments"] >= 1
    assert data["summary"]["verdict"] in ("warning", "abnormal")
    assert data["points"] or data["segments"]


@pytest.mark.slow
def test_live_wide_range_is_clipped_to_data_and_still_detects_limit():
    from services import ts_anomaly as S  # noqa: PLC0415

    data = S.detect_point(
        "d_ed01_pe201pp101", "current_a",
        start="2026-08-01 09:24:00", end="2026-12-04 09:24:00",
        methods=["limit", "jitter", "ajit", "outlier", "drift", "stuck"],
    )
    assert data["coarse"] is False, "实际只有 7 天数据，不应因为请求 4 个月就降为小时聚合"
    assert data["window"]["start"].startswith("2026-08-07")
    assert data["window"]["stop"].startswith("2026-08-13")
    assert data["summary"]["counts"]["limitPoints"] >= 300
    assert data["summary"]["counts"]["limitSegments"] >= 2
    assert any("已裁剪" in n for n in data["notes"])


@pytest.mark.slow
def test_live_eau102_bearing_slow_rise_is_drift():
    from services import ts_anomaly as S  # noqa: PLC0415

    data = S.detect_point(
        "d_spmt02_eau102fan061_ma1", "bearing_temp_c",
        days=7, methods=["limit", "drift"],
    )
    counts = data["summary"]["counts"]
    assert counts["driftSegments"] >= 1, "EAU102 轴承温度 7 天缓升应命中漂移"
    drift = next(s for s in data["segments"] if s["type"] == "drift")
    assert drift["slopePerHour"] > 0
    assert counts["limitSegments"] >= 1, "缓升穿透 70℃ 上限后应同时有越限"
