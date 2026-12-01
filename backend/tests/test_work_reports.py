"""报工：创建 → 提交 → 审批，以及不良明细校验与工资明细联动。"""

from __future__ import annotations

from tests.conftest import auth_headers, db_id, make_client, run


async def _prepare_task(client, headers, plan_qty: int = 20) -> int:
    """建工单 → 开工 → 派工 → 任务开工，返回任务 ID。"""
    product_id = db_id("product", "P001")
    employee_id = db_id("employee", "E001")
    resp = await client.post("/api/v1/work-orders", headers=headers,
                             json={"productId": product_id, "planQty": plan_qty})
    wo_id = resp.json()["data"]["id"]
    await client.post(f"/api/v1/work-orders/{wo_id}/start", headers=headers, json={})
    tasks = (await client.get(f"/api/v1/work-orders/{wo_id}/tasks",
                             headers=headers)).json()["data"]
    task_id = tasks[0]["id"]
    await client.post(f"/api/v1/tasks/{task_id}/dispatch", headers=headers,
                      json={"assigneeType": "EMPLOYEE", "assigneeId": employee_id})
    await client.post(f"/api/v1/tasks/{task_id}/start", headers=headers, json={})
    return task_id


def test_report_submit_and_approve() -> None:
    async def _case() -> None:
        async with make_client() as client:
            headers = await auth_headers(client)
            employee_id = db_id("employee", "E001")
            task_id = await _prepare_task(client, headers)

            resp = await client.post(
                "/api/v1/work-reports", headers=headers,
                json={"taskId": task_id, "reporterId": employee_id,
                      "goodQty": 8, "defectQty": 0, "durationMin": 30},
            )
            body = resp.json()
            assert body["code"] == 0, body
            report = body["data"]
            assert float(report["goodQty"]) == 8.0
            report_id = report["id"]

            resp = await client.post(f"/api/v1/work-reports/{report_id}/submit",
                                     headers=headers, json={})
            assert resp.json()["code"] == 0, resp.json()

            resp = await client.post(f"/api/v1/work-reports/{report_id}/approve",
                                     headers=headers, json={})
            approved = resp.json()["data"]
            assert approved["approveStatus"] == "APPROVED"

            resp = await client.get(f"/api/v1/work-reports/{report_id}",
                                    headers=headers)
            detail = resp.json()["data"]
            assert detail["approveStatus"] == "APPROVED"
            assert float(detail["wageAmount"]) >= 0

    run(_case())


def test_report_requires_defect_details() -> None:
    async def _case() -> None:
        async with make_client() as client:
            headers = await auth_headers(client)
            employee_id = db_id("employee", "E001")
            task_id = await _prepare_task(client, headers)

            resp = await client.post(
                "/api/v1/work-reports", headers=headers,
                json={"taskId": task_id, "reporterId": employee_id,
                      "goodQty": 5, "defectQty": 2},
            )
            body = resp.json()
            assert resp.status_code == 400
            assert body["code"] != 0
            assert "不良" in body["message"]

    run(_case())


def test_report_with_defect_item() -> None:
    async def _case() -> None:
        async with make_client() as client:
            headers = await auth_headers(client)
            employee_id = db_id("employee", "E001")
            defect_item_id = db_id("defect_item", "D01")
            task_id = await _prepare_task(client, headers)

            resp = await client.post(
                "/api/v1/work-reports", headers=headers,
                json={"taskId": task_id, "reporterId": employee_id,
                      "goodQty": 5, "defectQty": 1,
                      "defectItems": [{"defectItemId": defect_item_id, "qty": 1,
                                       "description": "尺寸超差"}]},
            )
            body = resp.json()
            assert body["code"] == 0, body
            assert float(body["data"]["defectQty"]) == 1.0

    run(_case())
