# -*- coding: utf-8 -*-
"""``/api/quality/*`` 的契约测试（长城 ``diecast.ts`` 同形）。

这些接口是**原样照抄长城前端**的底座，字段名一旦改，页面就会静默空白 ——
前端拿到 ``undefined`` 不会报错，只是不显示。所以这里把字段名、``null ≠ 0``、
分页信封这三类最容易被「顺手优化」掉的东西全部钉死。

读库的用例标 ``@pytest.mark.db``；只读账本/纯计算的用例裸跑。
"""
from __future__ import annotations

from typing import Any

import pytest

OVERVIEW_KEYS = {
    "success",
    "line",
    "device_count",
    "point_count",
    "analyzable_point_count",
    "spec_configured",
    "spec_coverage",
    "devices",
    "capability_snapshot_count",
}
SPEC_RECORD_KEYS = {"device_id", "metric_field", "lsl", "usl", "target", "enabled"}
CAPABILITY_KEYS = {
    "cp_value",
    "cpk_value",
    "cpu_value",
    "cpl_value",
    "pp_value",
    "ppk_value",
    "cpm_value",
    "cm_value",
    "cmk_value",
    "mean_value",
    "sigma_value",
    "sigma_short",
    "sigma_long",
    "sigma_method",
    "lsl",
    "usl",
    "target",
    "limit_class",
    "limit_class_label",
    "acceptance_allowed",
    "capability_level",
    "sample_size",
    "caveats",
}
PROFILE_KEYS = {"device_id", "param", "metric_field", "status", "point"}
BLOCK_KEYS = {
    "cp",
    "cpk",
    "cpu",
    "cpl",
    "pp",
    "ppk",
    "cpm",
    "mean",
    "sigma_short",
    "sigma_long",
    "n",
    "level",
    "grade",
    "caveats",
}


def _ok(client: Any, path: str, **params: Any) -> dict[str, Any]:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# 纯计算 / 只读账本（不需要数据库）                                            #
# --------------------------------------------------------------------------- #
def test_spc_rule_catalog(client: Any) -> None:
    payload = _ok(client, "/api/quality/spc/rules")
    assert payload["success"] is True
    assert payload["chart_types"] == ["I-MR", "Xbar-R"]
    assert payload["total"] == len(payload["items"]) == 12
    codes = [item["code"] for item in payload["items"]]
    assert codes[:3] == ["WE1", "WE2", "WE3"]
    for item in payload["items"]:
        assert item["name"] and item["note"]
        assert item["scope"] in ("statistical", "business")
        assert item["severity"] in ("high", "medium", "low")


def test_specification_page_envelope(client: Any) -> None:
    """长城 ``unwrapPage`` 读 ``items/total/page/page_size``，少一个就是空表格。"""
    payload = _ok(client, "/api/quality/specifications", page=1, page_size=2)
    for key in ("items", "total", "page", "page_size", "total_pages"):
        assert key in payload, f"分页信封缺 {key}"
    assert payload["page"] == 1
    assert payload["page_size"] == 2
    assert len(payload["items"]) <= 2
    for record in payload["items"]:
        assert SPEC_RECORD_KEYS <= set(record)
        # 长城表格直接渲染这三列，空字符串会显示成空白行
        assert record["limit_class"] in ("engineering", "provisional", "none")
        assert record["limit_class_label"]
        assert isinstance(record["enabled"], bool)


def test_specification_filter_by_keyword(client: Any) -> None:
    payload = _ok(client, "/api/quality/specifications", keyword="WeldSpeed", page_size=50)
    assert payload["total"] >= 1
    assert all("weldspeed" in str(item["metric_field"]).lower() for item in payload["items"])


def test_specification_unknown_returns_404_envelope(client: Any) -> None:
    response = client.get("/api/quality/specifications/NOPE/NOPE")
    assert response.status_code == 404
    payload = response.json()
    assert payload["code"] != 0
    assert payload["data"] is None
    assert payload["error"]["code"] == payload["code"]
    assert payload["error"]["hint"]


def test_unknown_device_in_capability_returns_404(client: Any) -> None:
    """长城前端会捕获 apiError 并弹提示，所以必须走统一错误信封。"""
    response = client.get("/api/quality/capability/index/NOPE/CycleSeconds")
    assert response.status_code == 404
    payload = response.json()
    assert payload["code"] != 0
    assert payload["error"]["message"]


def test_storage_reports_ledger_state(client: Any) -> None:
    payload = _ok(client, "/api/quality/storage")
    assert payload["success"] is True
    assert payload["spec_ledger"]["items"] >= 14
    assert payload["spec_ledger"]["revision"] >= 1
    assert isinstance(payload["snapshots"]["capability"], int)
    assert payload["device_map"]["devices"] >= 1


# --------------------------------------------------------------------------- #
# 需要活库                                                                     #
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_overview_shape(client: Any, requires_db: None) -> None:
    payload = _ok(client, "/api/quality/overview")
    assert OVERVIEW_KEYS <= set(payload)
    assert payload["success"] is True
    assert payload["device_count"] == len(payload["devices"]) >= 1
    assert payload["point_count"] >= 40
    assert 0.0 <= payload["spec_coverage"] <= 1.0
    for device in payload["devices"]:
        assert device["device_id"]
        assert 0.0 <= device["spec_coverage"] <= 1.0
        assert device["spec_configured"] <= device["analyzable_point_count"] <= device["point_count"]


@pytest.mark.db
def test_spec_coverage_totals(client: Any, requires_db: None) -> None:
    payload = _ok(client, "/api/quality/specifications/coverage")
    assert payload["success"] is True
    totals = payload["totals"]
    for key in (
        "point_count",
        "analyzable_count",
        "engineering_count",
        "provisional_count",
        "missing_count",
        "has_spec_count",
        "coverage",
    ):
        assert key in totals
    assert totals["engineering_count"] + totals["provisional_count"] == totals["has_spec_count"]
    assert totals["has_spec_count"] + totals["missing_count"] == totals["analyzable_count"]


@pytest.mark.db
def test_capability_index_shape(client: Any, requires_db: None) -> None:
    payload = _ok(client, "/api/quality/capability/index/P0260A/Torque", window="-30d")
    assert CAPABILITY_KEYS <= set(payload)
    assert payload["device_id"] == "P0260A"
    assert payload["param"] == "Torque"
    assert payload["sample_size"] > 30
    # 长城表格按 _value 后缀取值；null 表示「算不出」，不能是 0
    if payload["cpk_value"] is not None:
        assert payload["sigma_value"] > 0
        assert payload["cp_value"] >= payload["cpk_value"] - 1e-9
    assert payload["limit_class_label"]


@pytest.mark.db
def test_point_profile_shape(client: Any, requires_db: None) -> None:
    payload = _ok(
        client,
        "/api/quality/capability/point-profile/P0260A/Torque",
        window="-30d",
        with_series="true",
    )
    assert PROFILE_KEYS <= set(payload)
    assert payload["status"] in (
        "ok", "insufficient", "no_spec", "spec_missing", "constant",
    )
    block = payload["capability"]
    if block is not None:
        assert BLOCK_KEYS <= set(block)
        assert block["n"] > 0
    window = payload["window"]
    for key in ("start", "end", "n"):
        assert key in window
    if payload.get("series"):
        row = payload["series"][0]
        assert isinstance(row["t"], int) and isinstance(row["v"], (int, float))


@pytest.mark.db
def test_spc_chart_data_uses_rational_subgroups(client: Any, requires_db: None) -> None:
    """原先按每分钟原始值算 MR 条，自相关 0.88 → 违例 17973 条。分组后必须收敛。"""
    payload = _ok(
        client,
        "/api/quality/spc/chart-data/P0260A/Torque",
        start="2026-11-01",
        end="2026-11-10",
    )
    assert payload["center"] > 0
    assert payload["lcl"] < payload["center"] < payload["ucl"]
    assert payload["sigma"] > 0
    assert payload["n"] == len(payload["points"])
    assert payload["violation_count"] == len(payload["violations"])
    assert payload["violation_count"] <= payload["n"], "违例数不可能多于点数"


@pytest.mark.db
def test_spc_describe_echoes_window(client: Any, requires_db: None) -> None:
    payload = _ok(
        client,
        "/api/quality/spc/describe/P0260A/Torque",
        start="2026-11-09",
        end="2026-11-10",
    )
    assert payload["n"] > 0
    assert payload["window"]["start"].startswith("2026-11-09")
    stats = payload["stats"]
    assert stats["min"] <= stats["mean"] <= stats["max"]
    assert stats["stdev"] > 0
    # 读数强自相关时，提示必须跟着出来，否则用户会照 MR̄/1.128 读 Cp
    assert stats["sigma_note"]


@pytest.mark.db
def test_capability_dashboard(client: Any, requires_db: None) -> None:
    payload = _ok(client, "/api/quality/capability/dashboard")
    assert payload["success"] is True
    assert isinstance(payload["items"], list)
    assert payload["total"] == len(payload["items"])
    for item in payload["items"]:
        assert item["device_id"] and item["param"]
