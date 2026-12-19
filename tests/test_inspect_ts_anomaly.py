# -*- coding: utf-8 -*-
"""tests/test_inspect_ts_anomaly.py —— 时序巡检扫描器与告警闭环口径。

``ts_limit`` 与 ``ts_anomaly`` 的分工是本轮设计的关键：

* ``ts_limit`` 是**状态型**：同一系列/方向只有一条活跃告警，恢复后由
  ``inspect._resolve_stale`` 自动闭环；
* ``ts_anomaly`` 是**事件型**：抖动/异常抖动/野值/漂移/卡滞按段/按天去重，
  必须人工确认后闭环，不能自动"自愈"。

因此这里既钉扫描器参数透传（纯函数、假数据），也钉状态机常量；
真实 TDengine 的注入异常检出放在 ``slow`` 用例。
"""
from __future__ import annotations

import pytest

from routes.api_v1.envelope import now
from services import inspect as I
from services import inspect_scanners as S
from services import ts_anomaly as T

RESULT_KEYS = {"findings", "violations", "scanned", "watermark", "note"}


def _finding(kind: str, rule: str = "TS-LIMIT-HIGH", level: str = "红灯",
             bucket: str = "state", occurred: str = "2026-08-13 10:00:00") -> dict:
    return {
        "kind": kind, "level": level, "source": "设备时序",
        "subject": "d_x|vib_mm_s", "title": "t", "detail": "d",
        "metric": "VIB", "value": 12.0, "threshold": None,
        "rule_code": rule, "rule_name": rule, "bucket": bucket,
        "occurred_at": occurred, "payload": {"entity": "d_x"},
    }


class _FakeTs:
    def __init__(self) -> None:
        self.params: dict | None = None

    def scan_window(self, params: dict) -> dict:
        self.params = dict(params)
        return {
            "findings": [_finding("ts_limit" if params.get("mode") == "limit" else "ts_anomaly")],
            "scanned": 7,
            "watermark": 1_786_636_740_000,
            "note": "fake",
        }


# ============================================================
# 1) 参数透传与结果形状
# ============================================================
def test_scan_ts_limit_sets_mode_and_methods(monkeypatch):
    fake = _FakeTs()
    monkeypatch.setattr(S, "_ts_anomaly", lambda: fake)
    res = S.scan_ts_limit({"window_minutes": 10, "max_series": 50})
    assert RESULT_KEYS <= set(res)
    assert res["scanned"] == 7
    assert res["watermark"] == "2026-08-13 23:59:00", "扫描器必须把 stop_ms 格式化成 DATETIME"
    assert fake.params["mode"] == "limit"
    assert fake.params["methods"] == ["limit"]
    assert fake.params["window_minutes"] == 10
    assert res["findings"][0]["kind"] == "ts_limit"


def test_scan_ts_anomaly_defaults_to_event_methods(monkeypatch):
    fake = _FakeTs()
    monkeypatch.setattr(S, "_ts_anomaly", lambda: fake)
    res = S.scan_ts_anomaly({"window_minutes": 60})
    assert fake.params["mode"] == "event"
    assert set(fake.params["methods"]) == {"jitter", "ajit", "outlier", "drift", "stuck"}
    assert res["findings"][0]["kind"] == "ts_anomaly"


def test_scan_ts_limit_failure_does_not_break_round(monkeypatch):
    class Boom:
        def scan_window(self, params):
            raise RuntimeError("tdengine down")

    monkeypatch.setattr(S, "_ts_anomaly", lambda: Boom())
    res = S.scan_ts_limit({})
    assert res["findings"] == []
    assert res["scanned"] == 0
    assert "不可用" in res["note"]


# ============================================================
# 2) 告警状态机：状态型自动闭环、事件型人工闭环
# ============================================================
def test_auto_resolve_kinds_only_contains_stateful_types():
    assert "ts_limit" in I.AUTO_RESOLVE_KINDS
    assert "ts_anomaly" not in I.AUTO_RESOLVE_KINDS, "抖动/野值事件必须人工确认"
    assert {"spc", "supplier_spc"} <= set(S.SCANNERS) | set(I.KINDS)
    assert "ts_limit" in I.KINDS and "ts_anomaly" in I.KINDS


def test_ts_kind_labels_are_paint_domain():
    assert I.KINDS["ts_limit"] == "设备时序越限"
    assert I.KINDS["ts_anomaly"] == "设备时序异常"


# ============================================================
# 3) 去重：同指纹只留最严重/最新一条
# ============================================================
def test_dedupe_findings_keeps_one_per_fingerprint_and_prefers_red():
    a = _finding("ts_limit", level="预警", occurred="2026-08-13 10:00:00")
    b = _finding("ts_limit", level="红灯", occurred="2026-08-13 10:05:00")
    c = _finding("ts_limit", rule="TS-LIMIT-LOW", level="判异")
    out = T._dedupe_findings([a, b, c])
    assert len(out) == 2
    high = next(f for f in out if f["rule_code"] == "TS-LIMIT-HIGH")
    assert high["level"] == "红灯"
    assert high["occurred_at"] == "2026-08-13 10:05:00"


# ============================================================
# 4) 活体：注入异常进入 finding（-m slow）
# ============================================================
@pytest.mark.slow
def test_live_ts_limit_scan_finds_eau102_bearing_high():
    res = S.scan_ts_limit({
        "start": "2026-08-12 00:00:00", "end": "2026-08-13 23:59:00",
        "entities": ["d_spmt02_eau102fan061_ma1"], "metrics": ["BRG"],
        "baseline_hours": 24, "max_series": 10,
    })
    assert res["scanned"] >= 1
    assert res["findings"], "EAU102 轴承温度缓升后应触发 ts_limit"
    assert all(f["kind"] == "ts_limit" for f in res["findings"])
    assert any(f["rule_code"] == "TS-LIMIT-HIGH" for f in res["findings"])
    assert all(f["subject"].startswith("d_spmt02_eau102fan061_ma1|") for f in res["findings"])


@pytest.mark.slow
def test_live_ts_anomaly_scan_finds_eau103_vibration_jitter():
    res = S.scan_ts_anomaly({
        "start": "2026-08-09 09:00:00", "end": "2026-08-09 13:00:00",
        "entities": ["d_spmt02_eau103fan061_ma1"], "metrics": ["VIB"],
        "baseline_hours": 24, "max_series": 10,
    })
    assert res["scanned"] >= 1
    assert res["findings"], "EAU103 振动抖动应触发 ts_anomaly"
    rules = {f["rule_code"] for f in res["findings"]}
    assert "TS-JITTER" in rules or "TS-JITTER-ABN" in rules
    assert all(f["kind"] == "ts_anomaly" for f in res["findings"])
    assert all(f["bucket"] for f in res["findings"])
