# -*- coding: utf-8 -*-
"""质量运营（EOL / 拧紧 / 焊接 / 涂胶）接口契约与数值不变量。"""
from __future__ import annotations

from typing import Any

import pytest


def _ok(client: Any, path: str, **params: Any) -> dict[str, Any]:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["code"] == 0, payload
    return payload["data"]


@pytest.mark.db
def test_quality_ops_overview_shape(client: Any, requires_db: Any) -> None:
    data = _ok(client, "/api/v1/quality/ops/overview")
    assert data["window"]["hours"] > 0
    assert data["eol"]["packs"] and data["eol"]["fpy"] is not None
    assert data["screw"]["points"] and data["screw"]["pointFirstPass"] is not None
    assert data["welding"]["packs"] and data["welding"]["finalNgPackRate"] is not None
    assert isinstance(data["glue"]["specMismatch"], bool)


@pytest.mark.db
def test_eol_quality_shape_and_rates(client: Any, requires_db: Any) -> None:
    data = _ok(client, "/api/v1/quality/ops/eol", window="-30d")
    kpis = data["kpis"]
    assert kpis["packs"] > 0
    assert kpis["firstOk"] + kpis["firstNg"] == kpis["packs"]
    assert kpis["finalOk"] + kpis["finalNg"] == kpis["packs"]
    assert kpis["fpy"] == pytest.approx(kpis["firstOk"] / kpis["packs"], abs=1e-4)
    assert kpis["finalYield"] == pytest.approx(kpis["finalOk"] / kpis["packs"], abs=1e-4)
    assert data["trend"]
    assert data["ngByProgram"]
    assert data["recentNg"][0]["packCode"]


@pytest.mark.db
def test_screw_first_and_final_are_distinct(client: Any, requires_db: Any) -> None:
    data = _ok(client, "/api/v1/quality/ops/screw", window="-30d")
    kpis = data["kpis"]
    assert kpis["points"] > 0
    assert kpis["firstNgPoints"] >= kpis["finalNgPoints"]
    assert kpis["pointFirstPass"] is not None and 0 <= kpis["pointFirstPass"] <= 1
    assert kpis["pointFinalPass"] is not None and 0 <= kpis["pointFinalPass"] <= 1
    assert kpis["packFirstPass"] is not None and 0 <= kpis["packFirstPass"] <= 1
    assert data["byStation"]
    assert data["byPosition"]
    assert data["retryDistribution"]


@pytest.mark.db
def test_welding_param_quality_shape(client: Any, requires_db: Any) -> None:
    data = _ok(client, "/api/v1/quality/ops/welding", window="-30d")
    kpis = data["kpis"]
    assert kpis["tests"] > 0
    assert kpis["ok"] + kpis["ng"] + kpis["unknown"] == kpis["tests"]
    assert 0 <= kpis["pointNgRate"] <= 1
    assert 0 <= kpis["finalNgPackRate"] <= 1
    assert set(data["parameterStats"]) == {"outerPower", "defocus", "speed", "gasFlow"}
    assert data["coverage"]["joinedPacks"] >= 0
    assert data["coverage"]["joinedPacks"] <= data["coverage"]["parameterPacks"]


@pytest.mark.db
def test_glue_window_marks_spec_mismatch(client: Any, requires_db: Any) -> None:
    data = _ok(client, "/api/v1/quality/ops/glue", window="-30d")
    assert data["kpis"]["rows"] > 0
    assert data["kpis"]["packs"] > 0
    assert data["parameters"]
    assert data["byStation"]
    assert data["specChecks"]
    assert isinstance(data["specMismatch"], bool)
    if data["specMismatch"]:
        assert any(item["mismatch"] for item in data["specChecks"])
