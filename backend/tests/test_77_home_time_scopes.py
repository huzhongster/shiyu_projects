"""首页驾驶舱：快捷时间区间推荐 + 趋势区间查询。

对应 `GET /api/v1/reports/home/time-scopes` 与 `GET /api/v1/reports/home/trends`
的 `dateFrom/dateTo` 支持（AI 自动推荐统计口径）。
"""

from __future__ import annotations

import datetime as dt

import pytest

from tests.conftest import api_by_role, make_client, run

pytestmark = pytest.mark.contract


def test_time_scopes_shape_and_recommendation(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", "/api/v1/reports/home/time-scopes")
            assert data["recommended"] in {"today", "delivery3", "batch", "month", "yesterday"}
            assert isinstance(data["reason"], str) and data["reason"]
            items = data["items"]
            assert [row["key"] for row in items] == [
                "today", "yesterday", "delivery3", "batch", "month",
            ]
            for row in items:
                assert row["label"]
                assert row["dateFrom"] <= row["dateTo"]
                assert isinstance(row["recommended"], bool)
            hit = [row for row in items if row["recommended"]]
            assert len(hit) == 1 and hit[0]["key"] == data["recommended"]
            # 近 3 天交付窗口 = 今天 -2 ~ 今天 +2
            window = next(row for row in items if row["key"] == "delivery3")
            today = dt.date.fromisoformat(str(data["asOf"])[:10])
            assert window["dateFrom"] == (today - dt.timedelta(days=2)).isoformat()
            assert window["dateTo"] == (today + dt.timedelta(days=2)).isoformat()

    run(scenario())


def test_trends_accepts_explicit_range(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            today = dt.date.today()
            start = today - dt.timedelta(days=5)
            data = await api.ok(
                "GET",
                "/api/v1/reports/home/trends",
                params={"dateFrom": start.isoformat(), "dateTo": today.isoformat(), "granularity": "DAY"},
            )
            assert data["dateFrom"] == start.isoformat()
            assert data["dateTo"] == today.isoformat()
            assert data["days"] == 6
            assert len(data["categories"]) == 6
            assert "series" in data and "kpis" in data

    run(scenario())


def test_trends_rejects_reversed_range(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            today = dt.date.today()
            await api.fail(
                "GET",
                "/api/v1/reports/home/trends",
                code=40001,
                params={
                    "dateFrom": today.isoformat(),
                    "dateTo": (today - dt.timedelta(days=3)).isoformat(),
                },
            )

    run(scenario())


def test_overview_accepts_new_scopes(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            for scope in ("delivery3", "month", "yesterday"):
                data = await api.ok(
                    "GET", "/api/v1/reports/home/overview", params={"scope": scope}
                )
                assert data["scope"]["key"] == scope
            # batch 依赖在产工单开工时间，必须由前端带上 dateFrom/dateTo
            today = dt.date.today()
            batch = await api.ok(
                "GET",
                "/api/v1/reports/home/overview",
                params={
                    "scope": "batch",
                    "dateFrom": (today - dt.timedelta(days=6)).isoformat(),
                    "dateTo": today.isoformat(),
                },
            )
            assert batch["scope"]["key"] == "batch"
            assert batch["scope"]["dateFrom"] == (today - dt.timedelta(days=6)).isoformat()
            # 未知 scope + 显式区间 → custom
            custom = await api.ok(
                "GET",
                "/api/v1/reports/home/overview",
                params={"scope": "whatever", "dateFrom": today.isoformat(), "dateTo": today.isoformat()},
            )
            assert custom["scope"]["key"] == "custom"

    run(scenario())
