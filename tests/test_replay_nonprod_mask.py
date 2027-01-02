# -*- coding: utf-8 -*-
"""PF-01 离线 replay 对比逻辑测试。"""
from __future__ import annotations

from tools import replay_nonprod_mask as R


def _row(uid: str, *, window: str = "暂不预警", score: float = 90.0):
    return {
        "equipment_id": uid, "failure_window": window, "health_score": score,
        "current_value": 4.0, "threshold_value": 4.5, "mask_meta": {},
    }


def test_compare_day_counts_suppressed_and_true_fault_gate():
    legacy = [
        _row("N1", window="2026-08-13 ~ 2026-08-13", score=70.0),
        _row("F1", window="2026-08-13 ~ 2026-08-13", score=64.0),
        _row("OK", score=92.0),
    ]
    masked = [
        _row("F1", window="2026-08-13 ~ 2026-08-13", score=64.0),
        _row("OK", score=92.0),
    ]
    labels = [
        {"equipment": "N1", "expected": "non_production"},
        {"equipment": "F1", "expected": "true_fault"},
    ]
    diff = R.compare_day(legacy, masked, labels=labels)
    assert diff["legacyAlarmCount"] == 2
    assert diff["maskedAlarmCount"] == 1
    assert diff["suppressed"] == ["N1"]
    assert diff["suppressedNonProduction"] == ["N1"]
    assert diff["suppressedTrueFault"] == []
    assert diff["missingTrueFault"] == []


def test_compare_day_flags_missed_true_fault():
    legacy = [_row("F1", window="active", score=60.0)]
    masked = []
    labels = [{"equipment": "F1", "expected": "true_fault"}]
    diff = R.compare_day(legacy, masked, labels=labels)
    assert diff["missingTrueFault"] == ["F1"]
    assert diff["suppressedTrueFault"] == ["F1"]
