"""C03 工序委外：发出 → 回厂 → 外协成本归集（单链贯通库存与成本）。

链路图
------

::

    工单开工 ──▶ 任务（可委外量 = plan_qty − 已委外）
                     │
              委外单 DRAFT（qty=6, unit_price=3.5）   ← 草稿不进成本
                     │
              send(postStock) ──▶ OUTSOURCE_OUT 出库 6
                     │
        receive(4, postStock) ──▶ OUTSOURCE_IN 入库 4 / returned_qty=4
                     │              └─▶ 外协成本 4 × 3.5 = 14.00
        receive(2, postStock) ──▶ 状态 RETURNED / returned_qty=6
                                    └─▶ 外协成本 6 × 3.5 = 21.00

本链路守的四个不变量
--------------------

1. **状态机不许跳步**：DRAFT 不能回厂，SENT 之后才能收；
2. **数量守恒**：``returned_qty + defect_qty <= qty``，超收一律 40018；
3. **库存两端守恒**：发出/回厂各自过账，``stock_txn`` 净额 == ``stock_balance``；
4. **成本按回厂数量认**：``outsourceCost = returned_qty × unit_price``，
   草稿单不参与归集（FN-018）。

三条纪律（与 ``test_80`` / ``test_81`` 一致）
-------------------------------------------

1. **断言读两端**：接口回吐 + 库内事实，两边必须同时成立；
2. **业务结论优先**：不断言 HTTP 200，只断言数量、金额、状态衔接；
3. **不回滚断言**：库存台账、外协成本这类容易被悄悄跳过的副作用，全部写成硬断言。
"""

from __future__ import annotations

import pytest

from tests.support.chain import (
    INVALID_STATE,
    NOT_FOUND,
    QTY_RULE,
    RULE_VIOLATION,
    api_by_role,
    api_second_tenant,
    assert_stock_conserved,
    d,
    db_state,
    f,
    factory,
    ledger_of,
    make_client,
    outsource_order,
    run,
    stock_in,
    tdb,
)

pytestmark = pytest.mark.contract

OS_QTY = 6
OS_PRICE = 3.5


async def _order_ctx(api, *, stock: float = 10) -> dict:
    """成品 + 关联销售订单的在制工单（外协成本要挂到订单成本上）。"""
    ctx = await factory(api)
    finished_id = ctx["finished"]["id"]
    await stock_in(api, finished_id, qty=stock, price="20")
    so = await f.make_sales_order(api, lines=[
        {"productId": finished_id, "qty": 10, "price": 100}])
    wo = await f.make_work_order(
        api, productId=finished_id, planQty=10, salesOrderId=so["id"])
    await f.start_work_order(api, wo["id"])
    task = (await f.list_tasks(api, wo["id"]))[0]
    return {"ctx": ctx, "so": so, "wo": wo, "task": task,
            "finished": finished_id, "warehouseId": ctx["warehouseId"]}


async def _cost(api, so_id: int) -> dict:
    return await api.ok("GET", f"/api/v1/cost/orders/{so_id}")


def _os_path(order_id: int, action: str) -> str:
    return f"/api/v1/outsource-orders/{order_id}/{action}"


# --------------------------------------------------------------------------
# 正向：发出 → 分批回厂 → 成本按回厂数量累计
def test_outsource_roundtrip_moves_stock_and_accumulates_cost():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            env = await _order_ctx(api)
            finished_id = env["finished"]
            wh = env["warehouseId"]
            base = ledger_of(finished_id)

            order = await outsource_order(
                api, task_id=env["task"]["id"], qty=OS_QTY, unit_price=OS_PRICE)
            assert order["status"] == "DRAFT"
            assert d((await _cost(api, env["so"]["id"]))["outsourceCost"]) == d(0), \
                "草稿委外单不进成本"

            sent = await api.ok("POST", _os_path(order["id"], "send"),
                                json={"postStock": True, "warehouseId": wh})
            assert sent["status"] == "SENT"
            assert ledger_of(finished_id) == base - d(OS_QTY), "发出应出库 6"
            assert_stock_conserved(finished_id)

            part = await api.ok("POST", _os_path(order["id"], "receive"),
                                json={"qty": 4, "postStock": True, "warehouseId": wh})
            assert part["status"] == "PARTIAL"
            assert d(part["returnedQty"]) == d(4)
            assert ledger_of(finished_id) == base - d(OS_QTY) + d(4)
            assert_stock_conserved(finished_id)

            cost = await _cost(api, env["so"]["id"])
            assert d(cost["outsourceCost"]) == d(4) * d(OS_PRICE), "4 × 3.5"
            items = [item for item in cost["workOrders"][0]["items"]
                     if item["costType"] == "OUTSOURCE"]
            assert items and items[0]["refNo"] == order["osNo"]
            assert items[0]["priceSource"] == "OUTSOURCE_PRICE"

            rest = await api.ok("POST", _os_path(order["id"], "receive"),
                                json={"qty": 2, "postStock": True, "warehouseId": wh})
            assert rest["status"] == "RETURNED", "收满后应置 RETURNED"
            assert d(rest["returnedQty"]) == d(OS_QTY)
            assert db_state("outsource_order", order["id"], "returned_qty") == OS_QTY
            assert ledger_of(finished_id) == base, "一进一出应回到原库存"
            assert_stock_conserved(finished_id)

            cost = await _cost(api, env["so"]["id"])
            assert d(cost["outsourceCost"]) == d(OS_QTY) * d(OS_PRICE), "6 × 3.5"

    run(scenario())


# --------------------------------------------------------------------------
# 负向 1：回厂数量不能超过委外数量
def test_receive_blocks_over_qty():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            env = await _order_ctx(api)
            order = await outsource_order(
                api, task_id=env["task"]["id"], qty=OS_QTY, unit_price=OS_PRICE)
            await api.ok("POST", _os_path(order["id"], "send"), json={})

            await api.fail("POST", _os_path(order["id"], "receive"),
                           code=QTY_RULE, json={"qty": OS_QTY + 1})
            row = await api.ok("GET", f"/api/v1/outsource-orders/{order['id']}")
            assert d(row["returnedQty"]) == d(0), "被拒的回厂不能留下数量"
            assert row["status"] == "SENT"

            # 先收 5，再收 2 依旧超收
            await api.ok("POST", _os_path(order["id"], "receive"), json={"qty": 5})
            await api.fail("POST", _os_path(order["id"], "receive"),
                           code=QTY_RULE, json={"qty": 2})
            assert db_state("outsource_order", order["id"], "returned_qty") == 5

    run(scenario())


# --------------------------------------------------------------------------
# 负向 2：已有回厂记录不能取消委外单
def test_cancel_after_receive_blocked():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            env = await _order_ctx(api)
            order = await outsource_order(
                api, task_id=env["task"]["id"], qty=OS_QTY, unit_price=OS_PRICE)
            await api.ok("POST", _os_path(order["id"], "send"), json={})
            await api.ok("POST", _os_path(order["id"], "receive"), json={"qty": 2})

            await api.fail("POST", _os_path(order["id"], "cancel"),
                           code=RULE_VIOLATION, json={"reason": "计划变更"})
            assert db_state("outsource_order", order["id"], "status") == "PARTIAL"

    run(scenario())


# --------------------------------------------------------------------------
# 负向 3：DRAFT 不能直接回厂
def test_receive_before_send_blocked():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            env = await _order_ctx(api)
            order = await outsource_order(
                api, task_id=env["task"]["id"], qty=OS_QTY, unit_price=OS_PRICE)

            await api.fail("POST", _os_path(order["id"], "receive"),
                           code=INVALID_STATE, json={"qty": 1})
            row = await api.ok("GET", f"/api/v1/outsource-orders/{order['id']}")
            assert d(row["returnedQty"]) == d(0)
            assert db_state("outsource_order", order["id"], "status") == "DRAFT"

    run(scenario())


# --------------------------------------------------------------------------
# 负向 4：跨租户不能操作别人的委外单
def test_cross_tenant_outsource_blocked(second_tenant: dict) -> None:
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            other = await api_second_tenant(client)
            env = await _order_ctx(api)
            order = await outsource_order(
                api, task_id=env["task"]["id"], qty=OS_QTY, unit_price=OS_PRICE)

            await other.fail("POST", _os_path(order["id"], "send"), code=NOT_FOUND,
                             json={})
            await other.fail("GET", f"/api/v1/outsource-orders/{order['id']}",
                             code=NOT_FOUND)
            assert db_state("outsource_order", order["id"], "status") == "DRAFT"

    run(scenario())


# --------------------------------------------------------------------------
# 已知缺口 D-6：委外单不记批次，往返一次追溯就断链
@pytest.mark.xfail(
    strict=True,
    reason=("D-6 委外单无批次字段，回厂无法续接批次（追溯断链）；"
            "修好后本用例会 xpass 并让门禁失败，届时请同步更新 docs/21 缺陷台账"),
)
def test_outsource_order_carries_batch_no():
    cols = tdb.table_columns("outsource_order")
    assert "batch_no" in cols, f"委外单缺少批次字段：{sorted(cols)}"
