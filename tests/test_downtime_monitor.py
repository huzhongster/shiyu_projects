#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""停线风险监控 — 引擎分档边界与通知路由单测。"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta

import pytest

_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_MONITOR_SCRIPTS = os.path.join(_PROJECT_ROOT, "skills", "downtime-monitor", "scripts")
for _p in (_PROJECT_ROOT, _MONITOR_SCRIPTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from engine_downtime_risk import (  # noqa: E402
    assess,
    classify_shift_cumulative,
    classify_single_event,
)


# ── 单次停机分档边界 (节拍 60s) ──

@pytest.mark.parametrize("duration_sec,expected_level", [
    (15, "normal"),      # 25%
    (17.9, "normal"),    # 29.8%
    (18, "warning"),     # 30% 边界
    (25, "warning"),     # 41.7%
    (59.9, "warning"),   # 99.8%
    (60, "major"),       # 100% 边界
    (119.9, "major"),    # 199.8%
    (120, "severe"),     # 200% 边界
    (300, "severe"),     # 500%
])
def test_single_event_thresholds(duration_sec, expected_level):
    result = classify_single_event(duration_sec, takt_sec=60.0)
    assert result["level"] == expected_level


def test_single_event_ratio_and_lost_units():
    result = classify_single_event(120, takt_sec=60.0)
    assert result["ratio_pct"] == 200.0
    assert result["lost_units"] == 2.0


def test_single_event_invalid_takt():
    result = classify_single_event(60, takt_sec=0)
    assert result["level"] == "normal"
    assert "note" in result


# ── 班次累计分档边界 (理论生产 480min) ──

@pytest.mark.parametrize("downtime_min,expected_level", [
    (23.9, "normal"),    # 4.98%
    (24, "warning"),     # 5% 边界
    (47.9, "warning"),   # 9.98%
    (48, "critical"),    # 10% 边界
    (100, "critical"),
])
def test_shift_cumulative_thresholds(downtime_min, expected_level):
    result = classify_shift_cumulative(downtime_min, planned_runtime_min=480.0)
    assert result["level"] == expected_level


# ── assess 综合评估 ──

def _mk_event(machine, start, end=None, duration_min=None):
    return {
        "machine_id": machine, "line_id": machine,
        "start_time": start, "end_time": end, "duration_min": duration_min,
        "reason_detail": "test", "downtime_category": "breakdown",
    }


def test_assess_ongoing_event_realtime():
    """进行中停机 (end_time=None) 按 now-start_time 折算。"""
    now = datetime(2026, 7, 22, 10, 0, 0)
    start = now - timedelta(seconds=90)  # 进行中 90s = 150% 节拍
    result = assess([_mk_event("L1", start)], {"L1": 60.0}, now=now)
    assert len(result["alerts"]) == 1
    alert = result["alerts"][0]
    assert alert["level"] == "major"
    assert alert["ongoing"] is True
    assert alert["duration_sec"] == 90.0


def test_assess_completed_event_uses_duration_min():
    now = datetime(2026, 7, 22, 10, 0, 0)
    start = now - timedelta(minutes=30)
    end = start + timedelta(seconds=25)
    result = assess(
        [_mk_event("L1", start, end, duration_min=25 / 60)],
        {"L1": 60.0}, now=now,
    )
    assert result["alerts"][0]["level"] == "warning"
    assert result["alerts"][0]["ongoing"] is False


def test_assess_repeated_warning_escalates():
    """同工位窗口内 ≥2 次 warning → escalated 标记。"""
    now = datetime(2026, 7, 22, 10, 0, 0)
    events = [
        _mk_event("ST03", now - timedelta(minutes=4),
                  now - timedelta(minutes=4) + timedelta(seconds=25), 25 / 60),
        _mk_event("ST03", now - timedelta(minutes=2),
                  now - timedelta(minutes=2) + timedelta(seconds=30), 30 / 60),
    ]
    result = assess(events, {"ST03": 60.0}, now=now)
    assert len(result["alerts"]) == 2
    assert all(a.get("escalated") for a in result["alerts"])


def test_assess_no_takt_skipped():
    now = datetime(2026, 7, 22, 10, 0, 0)
    result = assess([_mk_event("UNKNOWN", now - timedelta(seconds=90))], {"L1": 60.0}, now=now)
    assert not result["alerts"]
    assert result["skipped"][0]["machine_id"] == "UNKNOWN"


def test_assess_shift_stats():
    result = assess(
        [], {"L1": 60.0},
        shift_stats=[{"machine_id": "L1", "shift_name": "白班",
                      "total_downtime_min": 50, "planned_runtime_min": 480}],
    )
    assert result["shift_alerts"][0]["level"] == "critical"
    assert result["summary"]["worst_level"] == "critical"


def test_assess_worst_level_normal_when_empty():
    result = assess([], {"L1": 60.0})
    assert result["summary"]["worst_level"] == "normal"


# ── 通知服务：级别路由与 Mock 降级 ──

def test_notify_send_alert_mock(monkeypatch):
    from tools import notify_service

    # 强制使用测试配置：email 启用但无 SMTP 密码 → Mock；节流放行
    monkeypatch.setattr(notify_service, "_check_throttle", lambda k, w: True)
    monkeypatch.setattr(notify_service, "_notify_config", {
        "channels": {"email": {"enabled": True, "smtp_host": "", "sender": ""}},
        "recipients": {"oncall": {"emails": ["a@b.c"], "phones": []}},
        "routing": {"major": {"channels": ["email"], "groups": ["oncall"]}},
        "throttle_seconds": 1800,
    })
    result = notify_service.send_alert(
        {"level": "major", "title": "t", "message": "m"})
    assert result["sent"] is True
    assert result["channels"]["email"]["mock"] is True


def test_notify_throttled(monkeypatch):
    from tools import notify_service

    monkeypatch.setattr(notify_service, "_check_throttle", lambda k, w: False)
    monkeypatch.setattr(notify_service, "_notify_config", {"throttle_seconds": 60})
    result = notify_service.send_alert({"level": "major", "title": "t", "message": "m"})
    assert result["throttled"] is True
    assert result["sent"] is False


def test_notify_disabled_channel_skipped(monkeypatch):
    from tools import notify_service

    monkeypatch.setattr(notify_service, "_check_throttle", lambda k, w: True)
    monkeypatch.setattr(notify_service, "_notify_config", {
        "channels": {"email": {"enabled": False}},
        "recipients": {},
        "routing": {"warning": {"channels": ["email"], "groups": []}},
    })
    result = notify_service.send_alert({"level": "warning", "title": "t", "message": "m"})
    assert result["sent"] is False
    assert result["channels"]["email"]["skipped"] is True


# ── 契约：downtime_risk 阶段已注册 ──

def test_contract_stage_registered():
    sys.path.insert(0, os.path.join(_PROJECT_ROOT, "skills", "_shared"))
    import aps_contract as contract

    assert contract.STAGE_MONITOR == "downtime_risk"
    assert contract.STAGE_MONITOR in contract.VALID_STAGES
    assert contract.STAGE_UPSTREAM[contract.STAGE_MONITOR] == []
    assert "downtime_risk_lixiang_l9_20260722.json" in contract.physical_path(
        contract.STAGE_MONITOR, "lixiang_l9", "20260722")
