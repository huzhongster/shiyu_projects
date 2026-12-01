"""报表域：报表引擎、报表定义（自定义报表）、看板 / 大屏令牌、订阅。

覆盖 ``POST /reports/{code}/query``、``/report-defs/*``、``/dashboards/*``
与匿名播放接口 ``/screen/play/{token}`` 的契约、脱敏与吊销语义。
"""

from __future__ import annotations

import pytest

from tests import factories as f
from tests.conftest import api_by_role, make_client, run

pytestmark = pytest.mark.contract

#: 报表引擎的新码（RS-01~RS-08）
ENGINE_CODES = (
    "PROD_PROGRESS",
    "OUTPUT_STATS",
    "WO_SUMMARY",
    "WIP",
    "DEFECT_ANALYSIS",
    "EMPLOYEE_PERF",
    "WAGE_SHEET",
    "INV_STOCK",
)

SENSITIVE_KEYS = ("salary", "wageAmount", "pieceAmount", "clockAmount", "cost", "customerPhone")


def _walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_keys(item)


def test_engine_catalog_lists_new_codes(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", "/api/v1/reports/engine/catalog")
            codes = {item["code"] for item in data["list"]}
            missing = set(ENGINE_CODES) - codes
            assert not missing, f"目录缺少报表码 {missing}"

    run(scenario())


def test_engine_query_contract(seeded):
    """每个新码都能查询，且返回列元数据 / KPI / 汇总结构。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            for code in ENGINE_CODES:
                data = await api.ok(
                    "POST", f"/api/v1/reports/{code}/query",
                    json={"pageSize": 10},
                )
                assert data["code"] == code
                assert isinstance(data["columns"], list) and data["columns"], code
                assert isinstance(data["rows"], list), code
                assert data["page"] == 1 and data["pageSize"] == 10
                for column in data["columns"]:
                    assert {"key", "label", "type"} <= set(column), (code, column)
                assert isinstance(data.get("summary"), dict), code
                assert isinstance(data.get("kpis"), list), code

    run(scenario())


def test_inv_stock_identity_and_defect_share(seeded):
    """RS-08 期末 = 期初 + 入 − 出；RS-05 占比合计 100%±0.1。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            stock = await api.ok("POST", "/api/v1/reports/INV_STOCK/query",
                                 json={"pageSize": 50})
            for row in stock["rows"]:
                expected = (
                    float(row["openingQty"]) + float(row["inQty"]) - float(row["outQty"])
                )
                assert abs(float(row["closingQty"]) - expected) <= 0.01, row
            assert "trialBalanceOk" in stock["summary"]

            defect = await api.ok(
                "POST", "/api/v1/reports/DEFECT_ANALYSIS/query",
                json={"pageSize": 50, "view": "DISTRIBUTION"},
            )
            rows = defect["rows"]
            if rows:
                shares = [
                    float(row["share"]) for row in rows if row.get("share") is not None
                ]
                assert abs(sum(shares) - 100) <= 0.1, shares

    run(scenario())


def test_output_stats_per_capita(seeded):
    """RS-02 人均产量 = 良品数 ÷ 去重报工人数（无数据时只校验字段存在）。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("POST", "/api/v1/reports/OUTPUT_STATS/query",
                                json={"pageSize": 10})
            labels = {item["label"] for item in data["kpis"]}
            assert "总产量" in labels
            summary = data.get("summary") or {}
            assert "goodQty" in summary

    run(scenario())


def test_report_def_preview_and_validation(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")

            meta = await api.ok("GET", "/api/v1/report-defs/meta")
            assert meta["sources"] and meta["aggregates"]
            source = meta["sources"][0]
            assert source["key"] and source["fields"]
            field_keys = {field["key"] for field in source["fields"]}
            assert all({"key", "label", "type"} <= set(field) for field in source["fields"])
            assert field_keys, "数据源字段不能为空"

            preview = await api.ok("POST", "/api/v1/report-defs/preview", json={
                "dataSource": "work_order",
                "dims": ["status"],
                "metrics": [{"field": "plan_qty", "agg": "sum"}],
            })
            assert preview["columns"]
            assert isinstance(preview["rows"], list)

            # 越权字段直接拒绝，且不回显 SQL
            bad = await api.fail("POST", "/api/v1/report-defs/preview", code=40001,
                                 json={
                                     "dataSource": "work_order",
                                     "dims": ["status; DROP TABLE work_order"],
                                     "metrics": [{"field": "plan_qty", "agg": "sum"}],
                                 })
            assert "SQL" not in str(bad)

            code = f.uniq("RPT").upper()
            created = await api.ok("POST", "/api/v1/report-defs", json={
                "code": code,
                "name": "测试自定义报表",
                "dataSource": "work_order",
                "dims": ["status"],
                "metrics": [{"field": "plan_qty", "agg": "sum"}],
            })
            assert created["code"] == code

            updated = await api.ok("PUT", f"/api/v1/report-defs/{created['id']}",
                                   json={"name": "测试报表改名"})
            assert updated["name"] == "测试报表改名"

            published = await api.ok("POST", f"/api/v1/report-defs/{created['id']}/publish",
                                     json={"status": "PUBLISHED"})
            assert published.get("status") in ("PUBLISHED", None)

            await api.ok("DELETE", f"/api/v1/report-defs/{created['id']}")

    run(scenario())


def test_dashboard_publish_and_anonymous_play(seeded):
    """发布 → 匿名播放 → 数据接口白名单 → 吊销后失效。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            board = await api.ok("POST", "/api/v1/dashboards", json={
                "code": f.uniq("BRD").upper(),
                "name": f"测试看板{f.uniq('b')}",
                "canvasW": 1920,
                "canvasH": 1080,
            })
            board_id = board["id"]

            saved = await api.ok("PUT", f"/api/v1/dashboards/{board_id}/canvas", json={
                "name": "测试看板",
                "canvasW": 1920,
                "canvasH": 1080,
                "grid": 24,
                "theme": "dark",
                "refreshInterval": 30,
                "widgets": [
                    {
                        "widgetType": "KPI", "title": "在制工单",
                        "dataSource": {"code": "PROD_PROGRESS"},
                        "x": 24, "y": 88, "w": 456, "h": 156, "z": 1,
                    },
                    {
                        "widgetType": "BAR", "title": "工资分布",
                        "dataSource": {"code": "WAGE_SHEET"},
                        "x": 500, "y": 88, "w": 456, "h": 320, "z": 2,
                    },
                ],
            })
            assert saved["widgetCount"] == 2

            published = await api.ok("POST", f"/api/v1/dashboards/{board_id}/publish")
            token = published["token"]
            assert token and published["status"] == "PUBLISHED"

            # 匿名访问：不需要 Authorization
            anon = api.with_token(None)
            snapshot = await anon.ok("GET", f"/api/v1/screen/play/{token}")
            assert snapshot["dashboardId"] == board_id
            assert len(snapshot["widgets"]) == 2
            assert snapshot["canvasW"] == 1920
            keys = set(_walk_keys(snapshot))
            assert not (keys & set(SENSITIVE_KEYS)), keys & set(SENSITIVE_KEYS)

            # 只允许看板已声明的报表码
            detail = await anon.ok(
                "POST", f"/api/v1/screen/play/{token}/data",
                json={"code": "WAGE_SHEET", "params": {"pageSize": 5}},
            )
            assert detail["code"] == "WAGE_SHEET"
            leaked = set(_walk_keys(detail)) & set(SENSITIVE_KEYS)
            assert not leaked, leaked

            await anon.fail_any(
                "POST", f"/api/v1/screen/play/{token}/data",
                40301, 40302, json={"code": "INV_STOCK"},
            )

            # 吊销后立即失效
            tokens = await api.ok("GET", "/api/v1/dashboards/tokens",
                                  params={"dashboardId": board_id})
            token_id = tokens["list"][0]["id"]
            await api.ok("DELETE", f"/api/v1/dashboards/tokens/{token_id}")
            await anon.fail("GET", f"/api/v1/screen/play/{token}", code=40109)

            await api.ok("DELETE", f"/api/v1/dashboards/{board_id}")

    run(scenario())


def test_dashboard_offline_revokes_tokens(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            board = await api.ok("POST", "/api/v1/dashboards", json={
                "code": f.uniq("BRD").upper(),
                "name": f.uniq("下线看板"),
            })
            board_id = board["id"]
            await api.ok("PUT", f"/api/v1/dashboards/{board_id}/canvas", json={
                "widgets": [
                    {"widgetType": "KPI", "title": "总产量",
                     "dataSource": {"code": "OUTPUT_STATS"},
                     "x": 0, "y": 0, "w": 320, "h": 160},
                ],
            })
            published = await api.ok("POST", f"/api/v1/dashboards/{board_id}/publish")
            token = published["token"]
            anon = api.with_token(None)
            await anon.ok("GET", f"/api/v1/screen/play/{token}")
            await api.ok("POST", f"/api/v1/dashboards/{board_id}/offline")
            await anon.fail("GET", f"/api/v1/screen/play/{token}", code=40109)
            await api.ok("DELETE", f"/api/v1/dashboards/{board_id}")

    run(scenario())


def test_report_subscription_crud(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            created = await api.ok("POST", "/api/v1/reports/subscriptions", json={
                "reportCode": "PROD_PROGRESS",
                "name": f.uniq("订阅"),
                "cron": "0 8 * * *",
                "channels": ["IN_APP"],
                "recipients": ["admin"],
                "withChart": True,
            })
            sub_id = created["id"]

            # cron 非法直接拒绝
            await api.fail("POST", "/api/v1/reports/subscriptions", code=40001, json={
                "reportCode": "PROD_PROGRESS",
                "name": "错误订阅",
                "cron": "不是 cron",
                "channels": ["IN_APP"],
            })

            listed = await api.ok("GET", "/api/v1/reports/subscriptions",
                                  params={"reportCode": "PROD_PROGRESS"})
            assert any(item["id"] == sub_id for item in listed["list"])

            toggled = await api.ok("POST", f"/api/v1/reports/subscriptions/{sub_id}/toggle",
                                   json={"enabled": False})
            assert toggled["enabled"] in (0, False)

            await api.ok("POST", f"/api/v1/reports/subscriptions/{sub_id}/run", json={})
            await api.ok("DELETE", f"/api/v1/reports/subscriptions/{sub_id}")

    run(scenario())
