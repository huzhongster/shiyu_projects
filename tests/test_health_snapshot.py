# -*- coding: utf-8 -*-
"""tests/test_health_snapshot.py —— 健康评分日快照归档。"""
from __future__ import annotations

from services import health_snapshot


def test_health_snapshot_archive_has_current_day():
    assert health_snapshot.count() >= 100
    assert health_snapshot.count("2026-11-12") == 100


def test_health_snapshot_write_latest_is_idempotent():
    out = health_snapshot.write_latest(run_id="TEST-HEALTH-SNAPSHOT")
    assert out["skipped"] is True or out["written"] in (0, 100)
    assert health_snapshot.count("2026-11-12") == 100


def test_health_snapshot_skips_report_source_freshness():
    """归档日来自 MES 最新快照日，不是今天 —— 必须把\"源数据有多旧\"带出来。

    MES 停更时 ``write_latest`` 会一直跳过同一个旧日期；没有 ``stale``/``ageDays``
    的话调度器只报 ok，没人知道上游断了一个月。
    """
    out = health_snapshot.write_latest(run_id="TEST-HEALTH-SNAPSHOT")
    assert out["date"] == "2026-11-12"
    assert isinstance(out["stale"], bool)
    assert out["ageDays"] is None or isinstance(out["ageDays"], int)
