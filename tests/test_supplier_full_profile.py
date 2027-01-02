# -*- coding: utf-8 -*-
"""全量供应商五维画像查询服务（离线单测，不连库）。"""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

import pytest

from core.api_errors import ApiError, ErrorCode
from services import supplier_profile as svc


def _raw_row(**extra):
    dims = [
        {"code": "change_claim", "name": "变更与索赔", "weight": 20, "score": 82.5,
         "contribution": 16.5, "missing": False, "indicators": []},
        {"code": "incoming", "name": "来料合格率", "weight": 28, "score": 90.0,
         "contribution": 25.2, "missing": False, "indicators": [
             {"key": "iqc_pass_rate", "name": "批次合格率", "unit": "%", "value": 99.5,
              "score": 100.0, "weight": 40},
         ]},
        {"code": "process", "name": "过程能力", "weight": 28, "score": 80.0,
         "contribution": 22.4, "missing": True, "indicators": []},
        {"code": "delivery", "name": "交付履约", "weight": 14, "score": 80.0,
         "contribution": 11.2, "missing": True, "indicators": []},
        {"code": "rectify", "name": "整改及时率", "weight": 10, "score": 80.0,
         "contribution": 8.0, "missing": True, "indicators": []},
    ]
    base = {
        "snapshot_date": date(2026, 12, 28),
        "supplier_code": "HW0005",
        "supplier_name": "上海保隆汽车科技（安徽）有限公司",
        "total_score": Decimal("83.30"),
        "grade": "B",
        "grade_label": "良好",
        "risk_level": "低",
        "missing_dims": "process,delivery,rectify",
        "incoming_score": Decimal("90.00"),
        "process_score": Decimal("80.00"),
        "delivery_score": Decimal("80.00"),
        "rectify_score": Decimal("80.00"),
        "change_claim_score": Decimal("82.50"),
        "computed_at": datetime(2026, 12, 28, 2, 30, 0),
        "dims_json": json.dumps(dims, ensure_ascii=False),
        "metrics_json": json.dumps({"iqc_pass_rate": 99.5}),
        "warnings_json": json.dumps([{"code": "missing_dims", "message": "缺失维度"}], ensure_ascii=False),
        "window_start": date(2026, 12, 1),
        "window_end": date(2026, 12, 28),
        "weights_version": "1.0",
        "source_counts_json": json.dumps({"inspections": 4198}),
    }
    base.update(extra)
    return base


def test_list_profiles_search_and_order(monkeypatch):
    captured = {}

    def fake_scalar(sql, params=None, default=None):
        captured["scalar_sql"] = sql
        return date(2026, 12, 28)

    def fake_paginate(sql, params=None, *, page=1, page_size=50, count_sql=None):
        captured.update(sql=sql, params=params, page=page, page_size=page_size, count_sql=count_sql)
        return [_raw_row()], 1

    monkeypatch.setattr(svc.dao, "scalar", fake_scalar)
    monkeypatch.setattr(svc.dao, "paginate", fake_paginate)

    payload = svc.list_profiles(keyword=" 保隆 ", page=2, page_size=10)

    assert payload["snapshotDate"] == "2026-12-28"
    assert payload["total"] == 1
    assert payload["page"] == 2 and payload["pageSize"] == 10
    assert payload["computedAt"] == "2026-12-28 02:30:00"
    item = payload["rows"][0]
    assert item["code"] == "HW0005"
    assert item["name"] == "上海保隆汽车科技（安徽）有限公司"
    assert item["totalScore"] == 83.3
    assert item["incomingScore"] == 90.0
    assert item["changeClaimScore"] == 82.5
    assert item["missingDims"] == ["process", "delivery", "rectify"]
    assert item["riskLevel"] == "低"

    assert "snapshot_date = %s" in captured["sql"]
    assert "LOWER(supplier_name) LIKE %s ESCAPE '!'" in captured["sql"]
    assert "CASE risk_level" in captured["sql"]
    assert "FIELD(" not in captured["sql"]
    assert captured["params"] == [date(2026, 12, 28), "%保隆%", "%保隆%"]
    assert captured["count_sql"].startswith("SELECT COUNT(*)")
    assert "ORDER BY" not in captured["count_sql"]


def test_list_profiles_escapes_like_wildcards(monkeypatch):
    captured = {}
    monkeypatch.setattr(svc.dao, "scalar", lambda *a, **k: date(2026, 12, 28))

    def fake_paginate(sql, params=None, **kwargs):
        captured["params"] = params
        return [], 0

    monkeypatch.setattr(svc.dao, "paginate", fake_paginate)
    payload = svc.list_profiles(keyword="A_B%C!")
    assert payload["rows"] == [] and payload["total"] == 0
    assert captured["params"] == [date(2026, 12, 28), "%a!_b!%c!!%", "%a!_b!%c!!%"]


def test_list_profiles_missing_table_degrades_to_empty(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("Table doesn't exist")

    monkeypatch.setattr(svc.dao, "scalar", boom)
    payload = svc.list_profiles(keyword="保隆")
    assert payload["snapshotDate"] is None
    assert payload["rows"] == []
    assert payload["total"] == 0
    assert payload["tableReady"] is False


def test_list_profiles_invalid_snapshot_date_raises_bad_param(monkeypatch):
    monkeypatch.setattr(svc.dao, "scalar", lambda *a, **k: date(2026, 12, 28))
    with pytest.raises(ApiError) as ei:
        svc.list_profiles(snapshot_date="2026/12/28")
    assert ei.value.code == ErrorCode.BAD_PARAM


def test_get_profile_parses_five_dims_and_metadata(monkeypatch):
    captured = {}
    monkeypatch.setattr(svc.dao, "scalar", lambda *a, **k: date(2026, 12, 28))

    def fake_query_one(sql, params=None):
        captured["sql"] = sql
        captured["params"] = params
        return _raw_row()

    monkeypatch.setattr(svc.dao, "query_one", fake_query_one)
    data = svc.get_profile("hw0005")

    assert captured["params"] == (date(2026, 12, 28), "HW0005")
    assert "supplier_code = %s" in captured["sql"]
    assert data["code"] == "HW0005"
    assert [d["code"] for d in data["dims"]] == [
        "incoming", "process", "delivery", "rectify", "change_claim",
    ]
    assert len(data["dims"]) == 5
    assert data["dims"][0]["indicators"][0]["key"] == "iqc_pass_rate"
    assert data["metrics"] == {"iqc_pass_rate": 99.5}
    assert data["warnings"][0]["code"] == "missing_dims"
    assert data["window"] == {"start": "2026-12-01", "end": "2026-12-28"}
    assert data["weightsVersion"] == "1.0"
    assert data["sourceCounts"] == {"inspections": 4198}
    assert data["snapshotDate"] == "2026-12-28"


def test_get_profile_not_found_and_empty_code(monkeypatch):
    monkeypatch.setattr(svc.dao, "scalar", lambda *a, **k: date(2026, 12, 28))
    monkeypatch.setattr(svc.dao, "query_one", lambda *a, **k: None)

    with pytest.raises(ApiError) as ei:
        svc.get_profile("HW9999")
    assert ei.value.code == ErrorCode.NOT_FOUND

    with pytest.raises(ApiError) as ei2:
        svc.get_profile("  ")
    assert ei2.value.code == ErrorCode.BAD_PARAM


def test_get_profile_no_snapshot_returns_not_found(monkeypatch):
    monkeypatch.setattr(svc.dao, "scalar", lambda *a, **k: None)
    with pytest.raises(ApiError) as ei:
        svc.get_profile("HW0005")
    assert ei.value.code == ErrorCode.NOT_FOUND
    assert "画像快照" in ei.value.message


def test_routes_return_envelope_with_meta(monkeypatch):
    from routes.api_v1 import supplier_routes

    monkeypatch.setattr(
        supplier_routes.supplier_profile_service, "list_profiles",
        lambda **kwargs: {
            "snapshotDate": "2026-12-28", "computedAt": "2026-12-28 02:30:00",
            "rows": [{"code": "HW0005", "name": "上海保隆"}], "total": 1,
            "page": 1, "pageSize": 20, "tableReady": True,
        },
    )
    res = supplier_routes.supplier_full_profiles(
        keyword="保隆", snapshot_date=None, page=1, page_size=20,
    )
    assert res["code"] == 0
    assert res["data"] == [{"code": "HW0005", "name": "上海保隆"}]
    assert res["meta"]["snapshotDate"] == "2026-12-28"
    assert res["meta"]["total"] == 1
    assert res["meta"]["tableReady"] is True
