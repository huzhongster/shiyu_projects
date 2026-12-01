"""委外单（WO-09）接口契约。

委外单挂在**工序任务**上（也可用 ``woId + processId`` 反查任务），
状态机 ``DRAFT → SENT → PARTIAL → RETURNED → CLOSED``，取消只允许在
``DRAFT/SENT/PARTIAL`` 且**尚未回厂**时进行。

关键不变量：
1. 委外数量不能超过任务剩余可委外数量（``plan_qty - 在途委外量``）；
2. 回厂数量（含不良）累计不能超过委外数量；
3. 状态流转会同步回写任务的 ``outsource_order_id`` / ``outsource_status``，
   取消/删除时清空，避免任务上残留悬空引用。
"""

from __future__ import annotations

import datetime as dt

import pytest

from tests import factories as f
from tests.conftest import api_of, make_client, run
from tests.support.api import Api

pytestmark = pytest.mark.contract


async def _prepare(api: Api, *, plan_qty: int = 20) -> dict:
    order, task = await f.make_running_task(api, plan_qty=plan_qty)
    supplier = await f.make_supplier(api)
    return {"wo": order, "task": task, "supplier": supplier}


async def _task_of(api: Api, task_id: int) -> dict:
    return await api.ok("GET", f"/api/v1/tasks/{task_id}")


def test_outsource_lifecycle_syncs_task(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _prepare(api)
            task_id = ctx["task"]["id"]
            supplier_id = ctx["supplier"]["id"]
            expect = (dt.date.today() + dt.timedelta(days=3)).isoformat()

            created = await api.ok("POST", "/api/v1/outsource-orders", json={
                "taskId": task_id,
                "supplierId": supplier_id,
                "qty": 10,
                "unitPrice": "2.5",
                "expectReturnAt": expect,
                "note": "外发热处理",
            })
            assert created["status"] == "DRAFT"
            assert created["osNo"].startswith("WW") or created["osNo"]
            assert created["woNo"] == ctx["wo"]["woNo"]
            assert created["processName"] == ctx["task"]["processNameSnapshot"]
            assert created["supplierName"] == ctx["supplier"]["name"]
            assert float(created["amount"]) == 25.0
            assert created["receivedQty"] == 0.0
            assert created["remainingQty"] == 10.0
            assert created["allowedEvents"] == ["CANCEL", "SEND"]
            # 草稿尚未占用任务
            assert (await _task_of(api, task_id))["outsourceStatus"] is None

            sent = await api.ok("POST",
                                f"/api/v1/outsource-orders/{created['id']}/send",
                                json={})
            assert sent["status"] == "SENT"
            assert sent["sentAt"]
            assert sent["allowedEvents"] == ["CANCEL", "FULL", "RECEIVE"]
            task = await _task_of(api, task_id)
            assert task["outsourceOrderId"] == created["id"]
            assert task["outsourceStatus"] == "SENT"

            partial = await api.ok(
                "POST", f"/api/v1/outsource-orders/{created['id']}/receive",
                json={"qty": 4, "defectQty": 1, "note": "首批回厂"},
            )
            assert partial["status"] == "PARTIAL"
            assert float(partial["returnedQty"]) == 4.0
            assert float(partial["defectQty"]) == 1.0
            assert partial["receivedQty"] == 5.0
            assert partial["remainingQty"] == 5.0
            assert partial["percent"] == 50.0
            assert (await _task_of(api, task_id))["outsourceStatus"] == "PARTIAL"

            # 不传数量 = 剩余量一次回齐
            full = await api.ok(
                "POST", f"/api/v1/outsource-orders/{created['id']}/receive",
                json={},
            )
            assert full["status"] == "RETURNED"
            assert full["returnedAt"]
            assert full["percent"] == 100.0
            assert full["allowedEvents"] == ["CLOSE"]
            assert (await _task_of(api, task_id))["outsourceStatus"] == "RETURNED"

            closed = await api.ok(
                "POST", f"/api/v1/outsource-orders/{created['id']}/close", json={})
            assert closed["status"] == "CLOSED"
            assert closed["allowedEvents"] == []

    run(scenario())


def test_outsource_qty_guards(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _prepare(api, plan_qty=20)
            task_id = ctx["task"]["id"]
            supplier_id = ctx["supplier"]["id"]

            # 缺少必填（``required`` 统一抛 40001，detail 带 field）
            await api.fail("POST", "/api/v1/outsource-orders",
                           json={"supplierId": supplier_id, "qty": 1}, code=40001)
            await api.fail("POST", "/api/v1/outsource-orders",
                           json={"taskId": task_id, "qty": 1}, code=40001)
            # 数量为 0
            await api.fail("POST", "/api/v1/outsource-orders",
                           json={"taskId": task_id, "supplierId": supplier_id,
                                 "qty": 0}, code=40018)
            # 超过任务可委外数量
            over = await api.fail(
                "POST", "/api/v1/outsource-orders",
                json={"taskId": task_id, "supplierId": supplier_id, "qty": 999},
                code=40018,
            )
            assert over["data"]["detail"]["limit"] == 20.0

            first = await api.ok("POST", "/api/v1/outsource-orders", json={
                "taskId": task_id, "supplierId": supplier_id, "qty": 15,
            })
            # 在途量占用后只剩 5
            second = await api.fail(
                "POST", "/api/v1/outsource-orders",
                json={"taskId": task_id, "supplierId": supplier_id, "qty": 6},
                code=40018,
            )
            assert second["data"]["detail"]["limit"] == 5.0

            # 草稿可改，改大同样受限
            await api.ok("PUT", f"/api/v1/outsource-orders/{first['id']}",
                         json={"qty": 12, "unitPrice": "3"})
            await api.fail("PUT", f"/api/v1/outsource-orders/{first['id']}",
                           json={"qty": 21}, code=40018)

            await api.ok("POST", f"/api/v1/outsource-orders/{first['id']}/send",
                         json={})
            # 已发外不可改、不可删
            await api.fail("PUT", f"/api/v1/outsource-orders/{first['id']}",
                           json={"note": "改备注"}, code=40013)
            await api.fail("DELETE",
                           f"/api/v1/outsource-orders/{first['id']}", code=40013)

            await api.ok("POST", f"/api/v1/outsource-orders/{first['id']}/receive",
                         json={"qty": 5})
            # 超过剩余
            await api.fail("POST",
                           f"/api/v1/outsource-orders/{first['id']}/receive",
                           json={"qty": 8}, code=40018)
            # 已有回厂记录 → 不能取消
            await api.fail("POST",
                           f"/api/v1/outsource-orders/{first['id']}/cancel",
                           json={"reason": "不需要了"}, code=40014)

            # 草稿单可删；新建/删除草稿都不会动已同步到任务上的委外状态
            draft = await api.ok("POST", "/api/v1/outsource-orders", json={
                "taskId": task_id, "supplierId": supplier_id, "qty": 3,
            })
            assert (await _task_of(api, task_id))["outsourceStatus"] == "PARTIAL"
            await api.ok("DELETE", f"/api/v1/outsource-orders/{draft['id']}")
            assert (await _task_of(api, task_id))["outsourceStatus"] == "PARTIAL"
            await api.fail("GET", f"/api/v1/outsource-orders/{draft['id']}",
                           code=40401)

    run(scenario())


def test_outsource_resolve_task_by_wo_and_process(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _prepare(api)
            supplier_id = ctx["supplier"]["id"]
            task = ctx["task"]

            created = await api.ok("POST", "/api/v1/outsource-orders", json={
                "woId": ctx["wo"]["id"],
                "processId": task["processId"],
                "supplierId": supplier_id,
                "qty": 2,
            })
            assert created["taskId"] == task["id"]
            assert created["processId"] == task["processId"]

            # 该工单没有对应工序
            await api.fail("POST", "/api/v1/outsource-orders",
                           json={"woId": ctx["wo"]["id"], "processId": 999999,
                                 "supplierId": supplier_id, "qty": 1},
                           code=40401)
            # 工单不存在
            await api.fail("POST", "/api/v1/outsource-orders",
                           json={"woId": 999999, "processId": task["processId"],
                                 "supplierId": supplier_id, "qty": 1},
                           code=40401)

    run(scenario())


def test_outsource_list_filters_and_enrichment(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _prepare(api)
            supplier_id = ctx["supplier"]["id"]

            first = await api.ok("POST", "/api/v1/outsource-orders", json={
                "taskId": ctx["task"]["id"], "supplierId": supplier_id, "qty": 2,
                "expectReturnAt": "2020-01-01",
            })
            second = await api.ok("POST", "/api/v1/outsource-orders", json={
                "taskId": ctx["task"]["id"], "supplierId": supplier_id, "qty": 3,
            })
            await api.ok("POST", f"/api/v1/outsource-orders/{second['id']}/send",
                         json={})
            # 已发外且期望回厂已过期 → 逾期
            late = await api.ok("POST", "/api/v1/outsource-orders", json={
                "taskId": ctx["task"]["id"], "supplierId": supplier_id, "qty": 1,
                "expectReturnAt": "2021-05-05",
            })
            await api.ok("POST", f"/api/v1/outsource-orders/{late['id']}/send",
                         json={})

            # 关键字命中供应商名称（``keyword`` 只搜 os_no / supplier_name）
            page = await api.ok("GET", "/api/v1/outsource-orders",
                                params={"pageSize": 50,
                                        "keyword": ctx["supplier"]["name"]})
            ids = {row["id"] for row in page["list"]}
            assert {first["id"], second["id"]} <= ids
            row = next(item for item in page["list"] if item["id"] == first["id"])
            for key in ("osNo", "supplierName", "processName", "statusLabel",
                        "receivedQty", "remainingQty", "percent", "allowedEvents"):
                assert key in row, f"委外列表缺少富化字段 {key}"
            assert row["statusLabel"] == "草稿"
            # 逾期只对在途状态（SENT/PARTIAL）生效
            assert row["isOverdue"] is False
            late_row = next(i for i in page["list"] if i["id"] == late["id"])
            assert late_row["isOverdue"] is True

            sent = await api.ok("GET", "/api/v1/outsource-orders",
                                params={"status": "SENT", "pageSize": 50})
            assert all(item["status"] == "SENT" for item in sent["list"])
            assert all(item["id"] != first["id"] for item in sent["list"])

            by_supplier = await api.ok(
                "GET", "/api/v1/outsource-orders",
                params={"supplierId": supplier_id, "pageSize": 50})
            assert {item["id"] for item in by_supplier["list"]} >= {
                first["id"], second["id"]}

            # 期望回厂区间筛选
            ranged = await api.ok(
                "GET", "/api/v1/outsource-orders",
                params={"expectReturnAtStart": "2019-12-01",
                        "expectReturnAtEnd": "2020-01-02", "pageSize": 50})
            assert [item["id"] for item in ranged["list"]] == [first["id"]]

    run(scenario())
