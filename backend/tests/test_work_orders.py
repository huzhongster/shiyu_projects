"""生产工单：创建 → 开工 → 派工 → 任务开工 的主链路。"""

from __future__ import annotations

from tests.conftest import auth_headers, db_id, make_client, run


def test_work_order_full_flow() -> None:
    async def _case() -> None:
        async with make_client() as client:
            headers = await auth_headers(client)
            product_id = db_id("product", "P001")
            employee_id = db_id("employee", "E001")

            resp = await client.post(
                "/api/v1/work-orders", headers=headers,
                json={"productId": product_id, "planQty": 30},
            )
            body = resp.json()
            assert resp.status_code == 200, body
            assert body["code"] == 0
            order = body["data"]
            assert order["status"] == "DRAFT"
            assert float(order["planQty"]) == 30.0
            wo_id = order["id"]

            resp = await client.post(f"/api/v1/work-orders/{wo_id}/start",
                                     headers=headers, json={})
            assert resp.json()["data"]["status"] == "RUNNING"

            resp = await client.get(f"/api/v1/work-orders/{wo_id}/tasks",
                                    headers=headers)
            tasks = resp.json()["data"]
            assert tasks, "工单开工后应自动生成工序任务"
            task_id = tasks[0]["id"]

            resp = await client.post(
                f"/api/v1/tasks/{task_id}/dispatch", headers=headers,
                json={"assigneeType": "EMPLOYEE", "assigneeId": employee_id},
            )
            assert resp.json()["code"] == 0, resp.json()

            resp = await client.post(f"/api/v1/tasks/{task_id}/start",
                                     headers=headers, json={})
            assert resp.json()["data"]["status"] == "RUNNING"

            resp = await client.get(f"/api/v1/work-orders/{wo_id}/progress",
                                    headers=headers)
            progress = resp.json()["data"]
            assert "planQty" in progress or "percent" in progress

    run(_case())


def test_work_order_rejects_invalid_qty() -> None:
    async def _case() -> None:
        async with make_client() as client:
            headers = await auth_headers(client)
            resp = await client.post(
                "/api/v1/work-orders", headers=headers,
                json={"productId": db_id("product", "P001"), "planQty": 0},
            )
            body = resp.json()
            assert resp.status_code == 400
            assert body["code"] != 0
            assert body["message"]

    run(_case())


def test_work_order_not_found() -> None:
    async def _case() -> None:
        async with make_client() as client:
            headers = await auth_headers(client)
            resp = await client.get("/api/v1/work-orders/999999", headers=headers)
            body = resp.json()
            assert resp.status_code in (400, 404)
            assert body["code"] != 0

    run(_case())
