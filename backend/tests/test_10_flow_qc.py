"""质量主链路 E2E：不良登记与处置、返工单、检验单、批次追溯。

对应计划 Phase 6 item 23（``test_10_flow_qc.py``）。核心不变量：
- 不良数量必须 > 0，处置方式必须合法且只能处置一次；
- 处置为 ``REWORK`` 时自动生成返工单，返工完成/报废后不良记录关闭；
- 返工 ``doneQty + scrapQty ≤ 返工数量``；
- 报工不良数必须等于不良明细合计（`40019`）；
- 批次追溯返回库存流水，且**不包含**工资/成本字段。
"""

from __future__ import annotations

from tests.conftest import api_by_role, make_client, run, tdb
from tests.factories import (
    make_report,
    make_running_task,
    make_stock_order,
    seed_id,
    uniq,
)

REWORK_SCRAPPED = "SCRAPPED"
REWORK_COMPLETED = "COMPLETED"


def _defect_item(code: str = "D01") -> int:
    return seed_id("defect_item", code)


# --------------------------------------------------------------------------
# 不良品
def test_defect_qty_must_be_positive():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("POST", "/api/v1/quality/defects", code=40018, json={
                "defectItemId": _defect_item(), "qty": 0,
            })

    run(scenario())


def test_defect_create_defaults_open_and_aggregates_in_stats():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            before = {row["name"]: row["qty"] for row in
                      (await api.ok("GET", "/api/v1/quality/defects/stats"))["list"]}
            record = await api.ok("POST", "/api/v1/quality/defects", json={
                "defectItemId": _defect_item("D02"), "qty": 3,
            })
            assert record["status"] == "OPEN"
            assert float(record["qty"]) == 3
            after = {row["name"]: row["qty"] for row in
                     (await api.ok("GET", "/api/v1/quality/defects/stats"))["list"]}
            name = record["defectItemName"]
            assert after[name] == before.get(name, 0) + 3

    run(scenario())


def test_handle_rework_creates_rework_order():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            record = await api.ok("POST", "/api/v1/quality/defects", json={
                "defectItemId": _defect_item(), "qty": 4,
            })
            handled = await api.ok(
                "POST", f"/api/v1/quality/defects/{record['id']}/handle",
                json={"handling": "REWORK", "reason": "可修复"},
            )
            assert handled["status"] == "HANDLING"
            assert handled["handling"] == "REWORK"

            reworks = await api.ok("GET", "/api/v1/quality/reworks")
            mine = [row for row in reworks["list"]
                    if row.get("defectRecordId") == record["id"]]
            assert len(mine) == 1
            assert mine[0]["status"] == "PENDING"
            assert float(mine[0]["qty"]) == 4

    run(scenario())


def test_handle_scrap_closes_record():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            record = await api.ok("POST", "/api/v1/quality/defects", json={
                "defectItemId": _defect_item(), "qty": 1,
            })
            handled = await api.ok(
                "POST", f"/api/v1/quality/defects/{record['id']}/handle",
                json={"handling": "SCRAP"},
            )
            assert handled["status"] == "CLOSED"

    run(scenario())


def test_handle_rejects_invalid_handling_and_double_handle():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            record = await api.ok("POST", "/api/v1/quality/defects", json={
                "defectItemId": _defect_item(), "qty": 2,
            })
            await api.fail(
                "POST", f"/api/v1/quality/defects/{record['id']}/handle",
                code=40007, json={"handling": "MAGIC"},
            )
            await api.ok(
                "POST", f"/api/v1/quality/defects/{record['id']}/handle",
                json={"handling": "CONCESSION"},
            )
            await api.fail(
                "POST", f"/api/v1/quality/defects/{record['id']}/handle",
                code=40013, json={"handling": "SCRAP"},
            )

    run(scenario())


# --------------------------------------------------------------------------
# 返工单
async def _make_rework(api) -> tuple[dict, dict]:
    record = await api.ok("POST", "/api/v1/quality/defects", json={
        "defectItemId": _defect_item(), "qty": 5,
    })
    await api.ok(
        "POST", f"/api/v1/quality/defects/{record['id']}/handle",
        json={"handling": "REWORK", "reworkQty": 5},
    )
    page = await api.ok("GET", "/api/v1/quality/reworks")
    row = next(item for item in page["list"]
               if item.get("defectRecordId") == record["id"])
    return record, row


def test_rework_start_and_finish_closes_defect():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            record, rework = await _make_rework(api)

            started = await api.ok(
                "POST", f"/api/v1/quality/reworks/{rework['id']}/start"
            )
            assert started["status"] == "IN_PROGRESS"

            finished = await api.ok(
                "POST", f"/api/v1/quality/reworks/{rework['id']}/finish",
                json={"doneQty": 4, "scrapQty": 1},
            )
            assert finished["status"] == REWORK_COMPLETED
            assert float(finished["doneQty"]) == 4
            assert float(finished["scrapQty"]) == 1

            detail = await api.ok("GET", f"/api/v1/quality/defects")
            row = next(item for item in detail["list"] if item["id"] == record["id"])
            assert row["status"] == "CLOSED"

    run(scenario())


def test_rework_finish_cannot_exceed_qty():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _, rework = await _make_rework(api)
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/start")
            body = await api.fail(
                "POST", f"/api/v1/quality/reworks/{rework['id']}/finish",
                code=40018, json={"doneQty": 5, "scrapQty": 1},
            )
            assert float(body["data"]["detail"]["qty"]) == 5

    run(scenario())


def test_rework_scrap_marks_scrapped():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _, rework = await _make_rework(api)
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/start")
            scrapped = await api.ok(
                "POST", f"/api/v1/quality/reworks/{rework['id']}/scrap",
                json={"scrapQty": 5},
            )
            assert scrapped["status"] == REWORK_SCRAPPED
            assert float(scrapped["scrapQty"]) == 5

    run(scenario())


def test_rework_start_twice_is_rejected():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _, rework = await _make_rework(api)
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/start")
            await api.fail(
                "POST", f"/api/v1/quality/reworks/{rework['id']}/start",
                code=40013,
            )

    run(scenario())


# --------------------------------------------------------------------------
# 检验单
def test_inspection_defect_cannot_exceed_sample():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("POST", "/api/v1/quality/inspections", code=40018, json={
                "sampleQty": 10, "defectQty": 11,
            })

    run(scenario())


def test_inspection_result_derived_from_defect_qty():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            passed = await api.ok("POST", "/api/v1/quality/inspections", json={
                "sampleQty": 10, "defectQty": 0, "batchNo": uniq("B"),
            })
            assert passed["result"] == "PASS"

            failed = await api.ok("POST", "/api/v1/quality/inspections", json={
                "sampleQty": 10, "defectQty": 2, "batchNo": uniq("B"),
            })
            assert failed["result"] == "FAIL"

            forced = await api.ok("POST", "/api/v1/quality/inspections", json={
                "sampleQty": 10, "defectQty": 2, "result": "CONCESSION",
            })
            assert forced["result"] == "CONCESSION"

    run(scenario())


def test_inspection_missing_sample_qty_rejected():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("POST", "/api/v1/quality/inspections", code=40001, json={
                "defectQty": 0,
            })

    run(scenario())


# --------------------------------------------------------------------------
# 报工不良明细一致性
def test_report_defect_qty_must_match_detail_sum():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _, task = await make_running_task(api)
            body = await api.fail("POST", "/api/v1/work-reports", code=40019, json={
                "taskId": task["id"],
                "reporterId": seed_id("employee", "E001"),
                "goodQty": 5,
                "defectQty": 5,
                "defectItems": [{"defectItemId": _defect_item(), "qty": 3}],
            })
            assert float(body["data"]["detail"]["defectQty"]) == 5
            assert float(body["data"]["detail"]["sum"]) == 3

    run(scenario())


def test_report_defect_qty_without_details_rejected():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _, task = await make_running_task(api)
            await api.fail("POST", "/api/v1/work-reports", code=40019, json={
                "taskId": task["id"],
                "reporterId": seed_id("employee", "E001"),
                "goodQty": 5,
                "defectQty": 2,
            })

    run(scenario())


def test_report_with_matching_defect_details_accepted():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _, task = await make_running_task(api)
            report = await make_report(
                api, task["id"], goodQty=3, defectQty=2,
                defectItems=[{"defectItemId": _defect_item(), "qty": 2}],
            )
            assert float(report["defectQty"]) == 2
            assert len(report.get("defectItems") or []) == 1

    run(scenario())


# --------------------------------------------------------------------------
# 批次追溯
def test_trace_returns_txns_and_hides_cost_fields():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            batch_no = uniq("TR")
            product = await api.ok("POST", "/api/v1/products", json={
                "code": uniq("TP"), "name": "追溯料",
                "unitId": seed_id("unit", "PCS"),
                "type": "MATERIAL", "status": "ACTIVE",
            })
            await make_stock_order(
                api, order_type="IN", confirm=True,
                lines=[{
                    "productId": product["id"], "qty": 12, "price": 7,
                    "batchNo": batch_no,
                }],
            )
            data = await api.ok(
                "GET", f"/api/v1/quality/trace/batch/{batch_no}"
            )
            assert data["batchNo"] == batch_no
            assert data["direction"] == "BACKWARD"
            txns = data["txns"]
            assert txns, "应返回该批次的库存流水"
            assert all(row["batchNo"] == batch_no for row in txns)
            banned = {"wageAmount", "pieceRate", "hourlyRate", "wageDetail"}
            for row in txns:
                assert not (banned & set(row)), "追溯结果不应包含成本/工资字段"

    run(scenario())


def test_trace_link_and_forward_direction():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            batch_no = uniq("LK")
            product_id = seed_id("product", "P001")
            link = await api.ok("POST", "/api/v1/quality/trace/link", json={
                "productId": product_id, "batchNo": batch_no,
                "srcType": "PURCHASE_RECEIPT", "srcId": 1,
                "dstType": "WORK_ORDER", "dstId": 2,
                "qty": 5, "level": 1,
            })
            assert link["batchNo"] == batch_no

            data = await api.ok(
                "GET", f"/api/v1/quality/trace/batch/{batch_no}",
                params={"direction": "FORWARD"},
            )
            assert data["direction"] == "FORWARD"
            assert any(row["batchNo"] == batch_no for row in data["links"])

    run(scenario())


def test_trace_link_requires_required_fields():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("POST", "/api/v1/quality/trace/link", code=40001,
                           json={"productId": seed_id("product", "P001")})

    run(scenario())


def test_defect_list_scope_and_paging_keys():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            page = await api.ok("GET", "/api/v1/quality/defects",
                                params={"page": 1, "pageSize": 5})
            assert set(page) == {"list", "total", "page", "pageSize", "totalPages"}
            assert len(page["list"]) <= 5
            if page["list"]:
                row = page["list"][0]
                assert "handlingLabel" in row

    run(scenario())
