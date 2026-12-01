"""首页驾驶舱聚合接口契约。

不变量：

1. ``/reports/home/overview`` 的产量口径与 ``OUTPUT_STATS`` 完全一致
   （同走「计入报工」规则，不读 ``work_order.good_qty_total``）；
2. ``/reports/home/todos`` 只返回 ``count > 0`` 的项，且每项都有可点击深链；
3. 三个接口都是只读：不写 ``audit_log``，不提交事务；
4. ``refresh=1`` 绕过首页缓存，普通重复访问命中缓存。
"""

from __future__ import annotations

import pytest

from tests import factories
from tests.conftest import api_by_role, make_client, run
from tests.support import db as tdb

pytestmark = pytest.mark.contract

BASE = "/api/v1/reports"
HOME = f"{BASE}/home"

OVERVIEW_KEYS = {"asOf", "scope", "production", "inventory", "purchase",
                 "sales", "quality", "wage"}
PRODUCTION_KEYS = {"woOpen", "woRunning", "woDelayed", "woDueSoon", "avgProgress",
                   "planQty", "goodQty", "defectQty", "defectRate", "reportCount",
                   "todayGoodQty", "todayDefectQty", "todayDefectRate",
                   "todayReportCount", "yesterdayGoodQty",
                   "last7GoodQty", "last7DefectQty", "last7DefectRate",
                   "last7ReportCount", "spark"}


def test_overview_shape_and_scope(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", f"{HOME}/overview", params={"scope": "today"})
            assert OVERVIEW_KEYS <= set(data)
            assert data["scope"]["key"] == "today"
            assert data["scope"]["dateFrom"] == data["scope"]["dateTo"]
            assert PRODUCTION_KEYS <= set(data["production"])
            spark = data["production"]["spark"]
            assert len(spark) == 7
            assert [row["date"] for row in spark] == sorted(row["date"] for row in spark)
            production = data["production"]
            assert production["last7GoodQty"] == round(sum(r["goodQty"] for r in spark), 4)
            assert production["last7ReportCount"] == sum(r["reportCount"] for r in spark)
            assert production["todayReportCount"] >= 0
            assert 0 <= production["defectRate"] <= 100
            assert 0 <= production["last7DefectRate"] <= 100
            assert data["inventory"]["skuCount"] >= 0
            assert isinstance(data["inventory"]["totalAmount"], float)
            assert data["wage"]["periodMonth"]
            assert isinstance(data["wage"]["isCurrentPeriod"], bool)
            assert set(data["quality"]) >= {"defectQty", "defectRate", "openDefects", "reworkOpen"}
            assert set(data["purchase"]) >= {"openOrders", "pendingQty", "amount", "overdueLines"}
            assert set(data["sales"]) >= {"openOrders", "pendingQty", "amount", "overdue"}

    run(scenario())


def test_today_quantity_follows_counted_reports(seeded):
    """当日良品/报工笔数只统计**计入报工**（已审批），且与 7 日走势末位一致。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            before = (await api.ok("GET", f"{HOME}/overview",
                                   params={"scope": "today", "refresh": 1}))["production"]

            _order, task = await factories.make_running_task(api)
            report = await factories.make_report(api, task["id"], goodQty=3, defectQty=0)
            await api.ok("POST", f"/api/v1/work-reports/{report['id']}/submit", json={})

            pending = (await api.ok("GET", f"{HOME}/overview",
                                    params={"scope": "today", "refresh": 1}))["production"]
            assert pending["todayGoodQty"] == before["todayGoodQty"], "待审批报工不应计入产量"
            assert pending["todayReportCount"] == before["todayReportCount"]

            await api.ok("POST", f"/api/v1/work-reports/{report['id']}/approve", json={})
            after = (await api.ok("GET", f"{HOME}/overview",
                                  params={"scope": "today", "refresh": 1}))["production"]
            assert after["todayGoodQty"] == round(before["todayGoodQty"] + 3, 4)
            assert after["todayReportCount"] == before["todayReportCount"] + 1
            assert after["spark"][-1]["goodQty"] == after["todayGoodQty"]

    run(scenario())


def test_overview_matches_output_stats_summary(seeded):
    """首页「本期良品/不良」与 ``OUTPUT_STATS`` 同源同值。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            home = await api.ok("GET", f"{HOME}/overview",
                                params={"scope": "month", "refresh": 1})
            scope = home["scope"]
            stats = await api.ok("GET", f"{BASE}/OUTPUT_STATS/query", params={
                "dateFrom": scope["dateFrom"],
                "dateTo": scope["dateTo"],
                "dimensions": "time",
                "granularity": "DAY",
                "pageSize": 200,
                "refresh": 1,
            })
            production = home["production"]
            assert round(float(stats["summary"]["goodQty"]), 4) == production["goodQty"]
            assert round(float(stats["summary"]["defectQty"]), 4) == production["defectQty"]
            assert production["goodQty"] >= production["todayGoodQty"]

    run(scenario())


def test_custom_range_is_echoed_back(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", f"{HOME}/overview",
                                params={"dateFrom": "2024-01-01", "dateTo": "2024-01-31"})
            assert data["scope"] == {"key": "custom", "dateFrom": "2024-01-01",
                                     "dateTo": "2024-01-31"}

    run(scenario())


def test_reversed_range_rejected(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            body = await api.fail("GET", f"{HOME}/overview", 40001,
                                  params={"dateFrom": "2024-03-01", "dateTo": "2024-01-01"})
            assert "结束日期不能早于开始日期" in body["message"]

    run(scenario())


def test_todos_only_nonzero_and_always_linked(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", f"{HOME}/todos", params={"refresh": 1})
            items = data["items"]
            assert data["kinds"] == len(items)
            assert data["total"] == sum(item["count"] for item in items)
            for item in items:
                assert item["count"] > 0
                assert item["key"] and item["label"] and item["hint"]
                assert item["level"] in ("info", "warn", "danger")
                assert item["link"].startswith("/")
            keys = [item["key"] for item in items]
            assert len(keys) == len(set(keys))

    run(scenario())


def test_trends_categories_are_zero_filled(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", f"{HOME}/trends",
                                params={"days": 14, "granularity": "DAY", "refresh": 1})
            assert data["days"] == 14
            assert data["granularity"] == "DAY"
            assert len(data["categories"]) == 14
            names = [s["name"] for s in data["series"]]
            assert "良品数" in names and "不良数" in names
            for series in data["series"]:
                assert len(series["data"]) == len(data["categories"])

    run(scenario())


def test_trends_days_are_clamped(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            small = await api.ok("GET", f"{HOME}/trends", params={"days": 1, "refresh": 1})
            assert small["days"] == 7
            big = await api.ok("GET", f"{HOME}/trends", params={"days": 400, "refresh": 1})
            assert big["days"] == 90

    run(scenario())


def test_cache_hit_then_refresh_bypasses(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            params = {"scope": "today", "refresh": 1}
            first = await api.ok("GET", f"{HOME}/overview", params=params)
            assert first["cacheHit"] is False
            second = await api.ok("GET", f"{HOME}/overview", params={"scope": "today"})
            assert second["cacheHit"] is True
            third = await api.ok("GET", f"{HOME}/overview", params=params)
            assert third["cacheHit"] is False

    run(scenario())


def test_readonly_does_not_write_audit(seeded):
    async def scenario():
        watermark = tdb.scalar("SELECT COALESCE(MAX(id), 0) FROM audit_log")
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.ok("GET", f"{HOME}/overview", params={"refresh": 1})
            await api.ok("GET", f"{HOME}/todos", params={"refresh": 1})
            await api.ok("GET", f"{HOME}/trends", params={"refresh": 1})
        after = tdb.scalar("SELECT COALESCE(MAX(id), 0) FROM audit_log")
        assert after == watermark, "首页聚合接口不应写审计日志"

    run(scenario())


def test_requires_token(seeded):
    async def scenario():
        async with make_client() as client:
            for path in ("overview", "todos", "trends"):
                resp = await client.get(f"{HOME}/{path}")
                assert resp.status_code == 401, path

    run(scenario())
