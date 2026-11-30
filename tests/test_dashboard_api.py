# -*- coding: utf-8 -*-
"""``/api/v1/dashboard/overview`` 的活库测试（``pytest -m db``）。

形状类断言放这里，因为它需要一个真的能跑 SQL 的库；纯静态检查在
``tests/test_dashboard_sql.py`` / ``tests/test_dashboard_math.py`` 里，裸跑即可。
"""
from __future__ import annotations

import json
import math
from typing import Any

import pytest

pytestmark = [pytest.mark.db]

KPI_KEYS = ["output", "uph", "yield", "rework"]
SECTION_KEYS = ["trend", "stations_ng", "stations_cycle", "stations_gap", "wip"]


def _get(client: Any, **params: Any) -> dict[str, Any]:
    response = client.get("/api/v1/dashboard/overview", params=params)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["code"] == 0, payload
    return payload


def test_overview_shape(client: Any, requires_db: None) -> None:
    payload = _get(client, days=7, bust=1)
    data = payload["data"]

    assert set(data) >= {
        "generated_at",
        "window",
        "data_span",
        "kpis",
        "oee",
        "sections",
        "platform",
        "degraded",
    }
    assert [k["key"] for k in data["kpis"]] == KPI_KEYS
    assert set(data["sections"]) == set(SECTION_KEYS)
    assert set(data["oee"]) == {"quality", "time", "performance", "composite"}

    window = data["window"]
    assert window["days"] == 7
    assert window["start"] and window["end"] and window["previous"]
    assert payload["meta"]["window"] == window


def test_no_nan_or_infinity_anywhere(client: Any, requires_db: None) -> None:
    """NaN/Infinity 会让 ``JSON.parse`` 在前端直接抛错，必须一条都没有。"""
    text = client.get("/api/v1/dashboard/overview", params={"days": 7}).text

    def reject(token: str) -> None:
        raise AssertionError(f"响应里出现了 {token}：{text[max(0, text.find(token) - 80):][:160]}")

    json.loads(text, parse_constant=reject)


def test_all_numeric_values_are_finite(client: Any, requires_db: None) -> None:
    data = _get(client, days=7)["data"]

    def walk(node: Any) -> None:
        if isinstance(node, float):
            assert math.isfinite(node), f"非有限数：{node}"
        elif isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)


def test_every_kpi_carries_provenance(client: Any, requires_db: None) -> None:
    """每张 KPI 卡都必须能解释自己：单位、口径说明、是否可比。"""
    for kpi in _get(client, days=7)["data"]["kpis"]:
        assert kpi["unit"], kpi
        assert kpi["note"], kpi
        assert isinstance(kpi["comparable"], bool), kpi
        if not kpi["comparable"]:
            assert kpi["prev"] is None or kpi["prev"] == 0, kpi


def test_oee_never_fakes_a_composite(client: Any, requires_db: None) -> None:
    """性能段没有数据源，必须老实说 ``not_available``，不许给一个合成总分。"""
    oee = _get(client, days=7)["data"]["oee"]
    assert oee["performance"]["status"] == "not_available"
    assert oee["performance"]["reason"]
    assert oee["composite"]["status"] == "not_available"
    assert oee["composite"]["reason"]
    # 时间段是代理指标，必须带 proxy 标记。
    assert oee["time"]["status"] in {"ok", "not_available"}
    if oee["time"]["status"] == "ok":
        assert oee["time"]["proxy"] is True
        assert oee["time"]["note"]


def test_cache_is_reused_and_bust_breaks_it(client: Any, requires_db: None) -> None:
    first = _get(client, days=7)
    second = _get(client, days=7)
    assert first["data"]["generated_at"] == second["data"]["generated_at"]
    assert second["meta"]["cache_seconds"] == 60

    fresh = _get(client, days=7, bust=1)
    assert fresh["meta"]["cache_seconds"] == 0
    assert "generated_at" in fresh["data"]


def test_unknown_window_falls_back_to_default(client: Any, requires_db: None) -> None:
    data = _get(client, days=5)["data"]
    assert data["window"]["days"] == 7


def test_sections_report_their_own_status(client: Any, requires_db: None) -> None:
    """空段要能说明「是没数据」还是「出错了」，前端才画得出空态。"""
    for name, section in _get(client, days=7)["data"]["sections"].items():
        assert section["status"] in {"ok", "empty", "error"}, (name, section)
        assert isinstance(section.get("rows", []), list), (name, section)
        if section["status"] == "error":
            assert section.get("message"), (name, section)
