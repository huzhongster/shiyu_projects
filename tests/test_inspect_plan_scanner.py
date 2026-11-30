# -*- coding: utf-8 -*-
"""计划巡检扫描器：分子必须是「已生产数」，不是 Pack 良品数。"""
from __future__ import annotations

from typing import Any

from services import inspect_scanners


def _stub(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        inspect_scanners,
        "_window",
        lambda params, default_hours=168: (
            "2026-11-21 17:58:27",
            "2026-11-28 17:58:27",
            {"at": "2026-11-28 17:58:27"},
            168,
        ),
    )
    rows = [
        {
            "wo": "GD26112000009-9",
            "order_type": 2,
            "customer_part_no": "1P19S-Module",
            "required_qty": 475,
            "produced_qty": 406,
            "order_status": 4,
            "plan_start": "2026-11-27 19:00:00",
            "plan_end": "2026-11-28 07:00:00",
            "pack_qty": 0,
            "good_qty": 0,
            "module_qty": 406,
            "cell_qty": 0,
        }
    ]
    monkeypatch.setattr(
        inspect_scanners, "_query", lambda sql, limit=20000: rows
    )


def test_module_order_uses_produced_qty(monkeypatch: Any) -> None:
    _stub(monkeypatch)
    result = inspect_scanners.scan_plan(
        {"shortfall_warn": 0.02, "shortfall_alarm": 0.08, "max_orders": 10}
    )
    assert result["scanned"] == 1
    assert len(result["findings"]) == 1
    item = result["findings"][0]
    payload = item["payload"]
    assert payload["productionQty"] == 406
    assert payload["mesQty"] == 406
    assert payload["shortfallQty"] == 69
    assert payload["achievementRate"] == 0.8547
    assert payload["goodQty"] is None
    assert payload["qualityKnown"] is False
    assert "欠产 69 台" in item["title"]
    assert "达成率 85.5%" in item["title"]
    assert "良品 —" in item["detail"]


def test_pack_order_keeps_good_quality_separate(monkeypatch: Any) -> None:
    _stub(monkeypatch)
    rows = inspect_scanners._query("", limit=1)
    rows[0].update(
        {
            "wo": "GD26112000008-10",
            "order_type": 4,
            "required_qty": 95,
            "produced_qty": 77,
            "pack_qty": 77,
            "good_qty": 42,
            "module_qty": 0,
        }
    )
    # 直接复用 stub 的闭包不方便替换，重新 patch 一次
    monkeypatch.setattr(
        inspect_scanners, "_query", lambda sql, limit=20000: rows
    )
    result = inspect_scanners.scan_plan(
        {"shortfall_warn": 0.02, "shortfall_alarm": 0.08, "max_orders": 10}
    )
    payload = result["findings"][0]["payload"]
    assert payload["productionQty"] == 77
    assert payload["goodQty"] == 42
    assert payload["qualityKnown"] is True
    assert payload["shortfallQty"] == 18
