"""报表接口测试：目录 / 通用查询 / 看板 / 大屏 / 导出与鉴权。

断言重点是：报表口径与库内真实数据一致（只统计已审核、非冲销的报工），
并且全量报表代码都能被查询到，不会因维度缺失返回 5xx。
"""

from __future__ import annotations

import datetime as dt

import pytest

from tests.conftest import api_by_role, make_client, run

CODES = [
    "production_output",
    "employee_efficiency",
    "defect_rate",
    "wage_stats",
    "stock_turnover",
    "delivery_rate",
    "task_progress",
]

TODAY = dt.date.today().isoformat()
LONG_AGO = {"dateFrom": "2000-01-01", "dateTo": "2000-01-31"}


@pytest.fixture(scope="module")
def produced(seeded):
    """造一条今天审核通过的报工，供报表口径比对。"""

    async def build():
        from tests import factories as f

        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order, task = await f.make_running_task(api, plan_qty=15)
            report = await f.make_approved_report(
                api, task["id"], goodQty=5, defectQty=2,
                defectItems=[{"defectItemId": f.seed_id("defect_item"), "qty": 2}],
            )
            return {"order": order, "task": task, "report": report}

    return run(build())


def test_catalog_lists_all_reports():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            catalog = await api.ok("GET", "/api/v1/reports/catalog")
            assert isinstance(catalog, list)
            assert {item["code"] for item in catalog} == set(CODES)
            for item in catalog:
                assert item["name"] and item["group"]
                assert item["dims"], f"{item['code']} 缺少可用维度"

    run(scenario())


@pytest.mark.parametrize("code", CODES)
def test_query_every_report_returns_list(code, produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", f"/api/v1/reports/{code}/query")
            assert isinstance(data, dict)
            assert data, f"{code} 返回体为空"
            # 除交付率是汇总型报表外，其余报表都返回明细列表
            if code == "delivery_rate":
                assert "finishRate" in data and "onTimeRate" in data
            else:
                assert "list" in data, f"{code} 返回体缺少 list"
                assert isinstance(data["list"], list)

    run(scenario())


def test_unknown_report_code_returns_404():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("GET", "/api/v1/reports/nope/query", code=40401)
            await api.fail("GET", "/api/v1/reports/nope/export", code=40401)

    run(scenario())


def test_production_output_matches_today_reports(produced):
    """产量报表：今日合格/不良量与报工记录一致，且行合计等于总计。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok(
                "GET", "/api/v1/reports/production_output/query",
                params={"dim": "date", "dateFrom": TODAY, "dateTo": TODAY},
            )
            assert data["dim"] == "date"
            assert data["totalGoodQty"] >= 5
            assert data["totalDefectQty"] >= 2
            assert abs(
                data["totalGoodQty"] - sum(r["goodQty"] for r in data["list"])
            ) < 1e-6
            assert abs(
                data["totalDefectQty"] - sum(r["defectQty"] for r in data["list"])
            ) < 1e-6
            total_qty = data["totalGoodQty"] + data["totalDefectQty"]
            expected_rate = round(data["totalDefectQty"] / total_qty, 4) if total_qty else 0
            assert abs(data["defectRate"] - expected_rate) < 1e-6

    run(scenario())


def test_report_range_filter_excludes_out_of_range(produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok(
                "GET", "/api/v1/reports/production_output/query",
                params=LONG_AGO,
            )
            assert data["list"] == []
            assert data["totalGoodQty"] == 0
            assert data["totalDefectQty"] == 0
            assert data["dateFrom"] == "2000-01-01"
            assert data["dateTo"] == "2000-01-31"

    run(scenario())


@pytest.mark.parametrize("dim", ["product", "process", "employee"])
def test_production_output_dimensions(dim, produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok(
                "GET", "/api/v1/reports/production_output/query",
                params={"dim": dim, "dateFrom": TODAY, "dateTo": TODAY},
            )
            assert data["dim"] == dim
            assert data["list"], f"维度 {dim} 应有数据"
            for row in data["list"]:
                assert row["key"]
                assert row["label"]
                assert row["reportCount"] >= 1

    run(scenario())


def test_defect_rate_counts_our_defects(produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok(
                "GET", "/api/v1/reports/defect_rate/query",
                params={"dim": "process", "dateFrom": TODAY, "dateTo": TODAY},
            )
            total_defect = sum(row["defectQty"] for row in data["list"])
            assert total_defect >= 2
            assert all(0 <= row["defectRate"] <= 1 for row in data["list"])

    run(scenario())


def test_employee_efficiency_has_derived_rates(produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok(
                "GET", "/api/v1/reports/employee_efficiency/query",
                params={"dateFrom": TODAY, "dateTo": TODAY},
            )
            assert data["list"]
            for row in data["list"]:
                assert row["goodQty"] >= 0
                assert row["durationMinutes"] >= 0
                if row["durationMinutes"]:
                    expected = round(row["goodQty"] / (row["durationMinutes"] / 60), 4)
                    assert abs(row["qtyPerHour"] - expected) < 1e-6
                else:
                    assert row["qtyPerHour"] == 0

    run(scenario())


def test_wage_stats_total_equals_row_sum(produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", "/api/v1/reports/wage_stats/query")
            assert data["month"]
            rows_sum = round(sum(row["totalAmount"] for row in data["list"]), 2)
            assert abs(data["totalAmount"] - rows_sum) < 0.011
            assert data["totalAmount"] >= 0

    run(scenario())


def test_stock_turnover_does_not_return_negative_qty(produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", "/api/v1/reports/stock_turnover/query")
            for row in data["list"]:
                for key, value in row.items():
                    if key.lower().endswith("qty") and isinstance(value, (int, float)):
                        assert value >= 0, f"{key} 不应为负：{row}"

    run(scenario())


def test_delivery_rate_rates_within_unit_interval(produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", "/api/v1/reports/delivery_rate/query")
            assert data["totalOrders"] >= data["finishedOrders"] >= data["onTimeOrders"]
            assert 0 <= data["finishRate"] <= 1
            assert 0 <= data["onTimeRate"] <= 1

    run(scenario())


def test_task_progress_groups_by_status(produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", "/api/v1/reports/task_progress/query")
            assert data["list"]
            statuses = [row["status"] for row in data["list"]]
            assert len(statuses) == len(set(statuses)), "同一状态不应重复分组"
            assert all(row["count"] > 0 for row in data["list"])

    run(scenario())


def test_dashboard_shape_and_today_numbers(produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", "/api/v1/reports/dashboard")
            assert data["date"] == TODAY
            assert data["todayGoodQty"] >= 5
            assert data["todayDefectQty"] >= 2
            assert data["todayReportCount"] >= 1
            assert data["runningWorkOrders"] >= 0
            assert data["pendingApprovals"] >= 0
            assert isinstance(data["trend"], list)

    run(scenario())


def test_screen_payload(produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", "/api/v1/reports/screen")
            assert data["generatedAt"]
            assert isinstance(data["output"], list)
            assert isinstance(data["tasks"], list)
            assert isinstance(data["defects"], list)
            assert isinstance(data["workOrders"], list)
            assert len(data["workOrders"]) <= 10

    run(scenario())


def test_export_matches_query_and_has_metadata(produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            params = {"dateFrom": TODAY, "dateTo": TODAY}
            query = await api.ok(
                "GET", "/api/v1/reports/production_output/query", params=params
            )
            export = await api.ok(
                "GET", "/api/v1/reports/production_output/export",
                params={**params, "dim": "date"},
            )
            assert export["code"] == "production_output"
            assert export["total"] == len(export["rows"])
            assert export["generatedAt"]
            assert export["columns"] == (list(query["list"][0].keys()) if query["list"] else [])
            assert export["rows"] == query["list"]

    run(scenario())


@pytest.mark.parametrize("code", ["production_output", "task_progress", "wage_stats"])
def test_export_columns_are_dict_keys(code, produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            resp = await api.raw("GET", f"/api/v1/reports/{code}/export")
            body = resp.json()
            if body.get("code") == 42904:
                pytest.skip("导出限流（10 次/分钟），由限流用例单独覆盖")
            assert body["code"] == 0, body
            data = body["data"]
            for row in data["rows"]:
                assert set(row.keys()) == set(data["columns"])

    run(scenario())


def test_export_requires_export_permission(produced):
    """车间工人没有 report:export，导出必须 403；查询接口只要求 report:view。"""

    async def scenario():
        async with make_client() as client:
            worker = await api_by_role(client, "R3")
            resp = await worker.raw("GET", "/api/v1/reports/production_output/export")
            body = resp.json()
            if body.get("code") == 42904:
                pytest.skip("导出限流（10 次/分钟），权限用例无法区分")
            assert resp.status_code == 403, body
            assert body["code"] == 40302, body
            assert body["data"]["detail"]["required"]

    run(scenario())


def test_reports_require_auth():
    async def scenario():
        async with make_client() as client:
            for path in (
                "/api/v1/reports/catalog",
                "/api/v1/reports/dashboard",
                "/api/v1/reports/screen",
                "/api/v1/reports/production_output/query",
            ):
                resp = await client.get(path)
                assert resp.status_code == 401
                assert resp.json()["code"] == 40101

    run(scenario())


def test_invalid_dim_falls_back_to_default(produced):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok(
                "GET", "/api/v1/reports/production_output/query",
                params={"dim": "unknown-dimension"},
            )
            assert data["dim"] == "unknown-dimension"
            assert isinstance(data["list"], list)

    run(scenario())
