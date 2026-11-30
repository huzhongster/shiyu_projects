# -*- coding: utf-8 -*-
"""Agent 用量 —— ``/api/usage/*`` 的返回形状、分桶口径与费用估算。

三条硬要求（都是长城的坑）：

1. 响应体是 ``{success, data}``，**不是**华翔信封 ``{code, data}``；
2. 周/月分桶必须先按日聚合再重贴标签 —— sqlite 没有 ``YEARWEEK()``，
   手工算周号跨年必错；
3. 费用没配价格表时**一分钱都不许编**（返回 0，前端按「未配置」展示）。
"""
from __future__ import annotations

import json
from typing import Any, Iterator

import pytest

from core import sqlite_store
from services import usage_pricing, usage_store

PRICING: dict[str, Any] = {
    "currency": "CNY",
    "unit": "per_1m_tokens",
    "models": {"m-test": {"input": 2.0, "output": 8.0, "cache_hit": 0.2}},
    "default": {"input": 2.0, "output": 8.0, "cache_hit": 0.2},
}


@pytest.fixture()
def ledger(tmp_path: Any, monkeypatch: Any) -> Iterator[Any]:
    pricing_file = tmp_path / "usage_pricing.json"
    pricing_file.write_text(json.dumps(PRICING), encoding="utf-8")
    monkeypatch.setattr(sqlite_store, "STORE_DIR", tmp_path)
    monkeypatch.setattr(sqlite_store, "DB_PATH", tmp_path / "service.sqlite3")
    monkeypatch.setattr(usage_pricing, "PRICING_PATH", pricing_file)
    usage_pricing.reset_cache()
    yield tmp_path
    usage_pricing.reset_cache()


@pytest.fixture()
def client(ledger: Any):
    from fastapi.testclient import TestClient

    import server

    return TestClient(server.app)


def _seed(count: int = 3) -> None:
    for index in range(count):
        usage_store.record(
            thread_id=f"t-{index}",
            kind="chat",
            model="m-test",
            prompt_tokens=1000,
            completion_tokens=100,
            cache_hit_tokens=200,
            elapsed_ms=1000 * (index + 1),
            ok=index != count - 1,
            endpoint="/chat/stream",
            intent="data_query",
            request_id=f"req-{index}",
        )


# --------------------------------------------------------------------------- #
# 信封
# --------------------------------------------------------------------------- #
def test_summary_envelope_and_by_model(client: Any) -> None:
    _seed()
    body = client.get("/api/usage/summary").json()
    assert body["success"] is True
    data = body["data"]
    assert data["requests"] == 3
    assert data["ok_count"] == 2
    assert data["failed_count"] == 1
    assert data["total_tokens"] == 3 * 1100
    assert data["currency"] == "CNY"
    assert [row["model"] for row in data["by_model"]] == ["m-test"]


def test_summary_cost_matches_formula(client: Any) -> None:
    _seed(1)
    data = client.get("/api/usage/summary").json()["data"]
    # 缓存命中 200 → miss 800 按 input 2/1M、hit 200 按 0.2/1M、输出 100 按 8/1M
    expected = (800 * 2.0 + 200 * 0.2 + 100 * 8.0) / 1_000_000
    assert data["cost"] == pytest.approx(expected, abs=1e-6)


# --------------------------------------------------------------------------- #
# 分桶
# --------------------------------------------------------------------------- #
def test_daily_buckets_have_period_and_counters(client: Any) -> None:
    _seed(2)
    rows = client.get("/api/usage/daily", params={"days": 7}).json()["data"]
    assert len(rows) == 1
    assert len(rows[0]["period"]) == 10  # YYYY-MM-DD
    assert rows[0]["requests"] == 2
    assert "success_rate" in rows[0]


def test_week_and_month_labels(client: Any) -> None:
    _seed(1)
    week = client.get("/api/usage/weekly").json()["data"]
    month = client.get("/api/usage/monthly").json()["data"]
    assert "-W" in week[0]["period"]
    assert len(month[0]["period"]) == 7  # YYYY-MM


def test_custom_granularity(client: Any) -> None:
    _seed(1)
    body = client.get("/api/usage/custom", params={"granularity": "month"}).json()
    assert body["granularity"] == "month"
    assert len(body["data"][0]["period"]) == 7


def test_custom_unknown_granularity_falls_back_to_day(client: Any) -> None:
    _seed(1)
    body = client.get("/api/usage/custom", params={"granularity": "hour"}).json()
    assert body["granularity"] == "day"


# --------------------------------------------------------------------------- #
# 审计
# --------------------------------------------------------------------------- #
def test_requests_pagination_and_envelope_extras(client: Any) -> None:
    _seed(3)
    body = client.get("/api/usage/requests", params={"page_size": 2}).json()
    assert body["success"] is True
    assert body["total"] == 3
    assert body["pages"] == 2
    assert len(body["data"]) == 2
    assert "chat" in body["entrypoints"]
    assert body["data"][0]["cost"] >= 0
    assert body["currency"] == "CNY"


def test_requests_status_filter(client: Any) -> None:
    _seed(3)
    failed = client.get("/api/usage/requests", params={"status": "failed"}).json()
    assert failed["total"] == 1
    assert failed["data"][0]["ok"] is False


def test_requests_keyword_filter(client: Any) -> None:
    _seed(2)
    body = client.get("/api/usage/requests", params={"keyword": "req-1"}).json()
    assert body["total"] == 1
    assert body["data"][0]["request_id"] == "req-1"


def test_requests_page_size_is_validated(client: Any) -> None:
    _seed(1)
    # 越界的 page_size 直接 422，不静默改成 200
    assert client.get("/api/usage/requests", params={"page_size": 9999}).status_code == 422
    body = client.get("/api/usage/requests", params={"page_size": 200}).json()
    assert body["page_size"] == 200


# --------------------------------------------------------------------------- #
# 计费规则
# --------------------------------------------------------------------------- #
def test_pricing_exposes_default_row(client: Any) -> None:
    body = client.get("/api/usage/pricing").json()
    assert body["success"] is True
    models = body["data"]["models"]
    assert any(row["model"] == "m-test" and not row["is_default"] for row in models)
    assert any(row["is_default"] for row in models)


def test_pricing_without_config_reports_zero_rates(client: Any, monkeypatch: Any) -> None:
    broken = usage_pricing.PRICING_PATH.with_name("missing.json")
    monkeypatch.setattr(usage_pricing, "PRICING_PATH", broken)
    usage_pricing.reset_cache()
    body = client.get("/api/usage/pricing").json()
    # 没配价格表时只剩一行全 0 的 default，绝不编造单价
    assert [row["model"] for row in body["data"]["models"]] == ["default"]
    assert body["data"]["default"]["input"] == 0.0


# --------------------------------------------------------------------------- #
# 参数校验
# --------------------------------------------------------------------------- #
def test_invalid_date_range_returns_400(client: Any) -> None:
    response = client.get(
        "/api/usage/summary",
        params={"start_date": "2026-03-01", "end_date": "2026-02-01"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"]


def test_span_limit_returns_400(client: Any) -> None:
    response = client.get(
        "/api/usage/daily",
        params={"start_date": "2015-01-01", "end_date": "2026-01-01"},
    )
    assert response.status_code == 400
