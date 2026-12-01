"""幂等性测试：客户端 UUID 去重、重复状态操作被拦截、单号唯一。

设计要点（对齐 ``docs/12`` 幂等要求）：
- 移动端断网重发必须靠 ``clientUuid`` 去重，一次业务动作只落一条报工；
- 已审核/已确认单据的重复动作返回状态错误码而非产生第二笔账；
- 编号生成器在高频创建下不得重复。
"""

from __future__ import annotations

import uuid

from tests import factories as f
from tests.conftest import api_by_role, make_client, run, tdb


def test_client_uuid_dedupes_report():
    """同一 clientUuid 重复提交：返回同一条报工，库内只有一条。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _order, task = await f.make_running_task(api, plan_qty=10)
            token = uuid.uuid4().hex
            payload = {
                "taskId": task["id"],
                "reporterId": f.seed_id("employee", "E001"),
                "goodQty": 3,
                "clientUuid": token,
            }
            first = await api.ok("POST", "/api/v1/work-reports", json=payload)
            before = tdb.fetch_one(
                "SELECT good_qty FROM work_order_task WHERE id = ?",
                (task["id"],),
            )
            second = await api.ok("POST", "/api/v1/work-reports", json=payload)
            assert first["id"] == second["id"], "重发必须命中同一条报工"
            assert first["reportNo"] == second["reportNo"]

            count = tdb.scalar(
                "SELECT COUNT(*) FROM work_report WHERE client_uuid = ?", (token,)
            )
            assert count == 1

            after = tdb.fetch_one(
                "SELECT good_qty FROM work_order_task WHERE id = ?",
                (task["id"],),
            )
            assert float(after["good_qty"]) == float(before["good_qty"]), "幂等命中不得重复累加"

    run(scenario())


def test_client_uuid_scoped_per_action():
    """不同 clientUuid 视为不同动作，正常产生两条报工。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _order, task = await f.make_running_task(api, plan_qty=10)
            base = {
                "taskId": task["id"],
                "reporterId": f.seed_id("employee", "E001"),
                "goodQty": 2,
            }
            a = await api.ok("POST", "/api/v1/work-reports",
                             json={**base, "clientUuid": uuid.uuid4().hex})
            b = await api.ok("POST", "/api/v1/work-reports",
                             json={**base, "clientUuid": uuid.uuid4().hex})
            assert a["id"] != b["id"]
            assert a["reportNo"] != b["reportNo"]

    run(scenario())


def test_repeated_audit_is_rejected():
    """已审核单据重复审核：返回状态错误，不产生第二笔库存流水。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            warehouse = await f.make_warehouse(api)
            order = await f.make_stock_order(
                api, order_type="IN", warehouse_id=warehouse["id"],
                lines=[{"productId": product["id"], "qty": 5, "price": 3}],
            )
            await api.ok("POST", f"/api/v1/stock/orders/{order['id']}/confirm")
            before = tdb.scalar(
                "SELECT COUNT(*) FROM stock_txn WHERE product_id = ?", (product["id"],)
            )
            await api.fail(
                "POST", f"/api/v1/stock/orders/{order['id']}/confirm", code=40909
            )
            after = tdb.scalar(
                "SELECT COUNT(*) FROM stock_txn WHERE product_id = ?", (product["id"],)
            )
            assert before == after == 1

    run(scenario())


def test_repeated_report_approve_is_idempotent():
    """报工重复审核：幂等返回同一状态，工资不会被重复计提。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _order, task = await f.make_running_task(api, plan_qty=10)
            report = await f.make_report(api, task["id"], goodQty=2)
            await api.ok("POST", f"/api/v1/work-reports/{report['id']}/submit", json={})
            approved = await api.ok(
                "POST", f"/api/v1/work-reports/{report['id']}/approve", json={}
            )
            wage = float(approved["wageAmount"])
            again = await api.ok(
                "POST", f"/api/v1/work-reports/{report['id']}/approve", json={}
            )
            assert again["approveStatus"] == "APPROVED"
            assert float(again["wageAmount"]) == wage, "重复审核不得重复计提工资"
            row = tdb.fetch_one(
                "SELECT wage_amount, approve_status FROM work_report WHERE id = ?",
                (report["id"],),
            )
            assert float(row["wage_amount"]) == wage
            assert row["approve_status"] == "APPROVED"

    run(scenario())


def test_document_numbers_unique_under_burst():
    """连续创建 12 张库存单，单号必须两两不同。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            warehouse = await f.make_warehouse(api)
            nos = []
            for _ in range(12):
                order = await f.make_stock_order(
                    api, order_type="IN", warehouse_id=warehouse["id"],
                    lines=[{"productId": product["id"], "qty": 1, "price": 1}],
                )
                nos.append(order["orderNo"])
            assert len(set(nos)) == len(nos), f"单号重复: {nos}"

    run(scenario())
