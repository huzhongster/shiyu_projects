"""第二批验收 · 订单成本与毛利（FN-016~023 / RPT-15 / UAT-12 / SM-025）。

需求映射：

* FN-016 材料成本 = 领料 − 退料，单价取移动加权平均；
* FN-017 加工成本 = 报工工资（计件单价 / 工时费率）；
* FN-018 外协成本 = 回厂量 × 外协单价；
* FN-019 制造费用按工时 / 产量 / 材料成本三种基数分摊；
* FN-020 毛利 = 收入 − 总成本，毛利率百分比；
* FN-021 成本快照：在制为 DRAFT，完工或强制为 FROZEN；
* FN-022 亏损订单识别；
* FN-023 订单 → 工单 → 领料/报工 下钻。

断言尽量以「服务算出来的数」对「测试自己造的数」，不硬编码演示数据。
"""

from __future__ import annotations

from decimal import Decimal

import tests.factories as f
from tests.conftest import api_by_role, make_client, run, tdb

INVALID_STATE = 40013
MISSING_PARAM = 40002
VALIDATION = 40001
FORBIDDEN = 40302


def _d(value: object) -> Decimal:
    return Decimal(str(value))


async def _product_with_bom(api, *, need: float = 2, price: float = 6.0,
                            stock: float = 100) -> dict:
    """成品 + 原料 + BOM（1 成品耗 need 个原料）+ 原料入库（单价 price）。"""
    finished = await f.make_product(api, category="FINISHED", name=f"成本成品{f.uniq('C')}")
    component = await f.make_product(api, category="RAW", name=f"成本原料{f.uniq('M')}")
    warehouse_id = f.seed_id("warehouse", "WH01")
    await api.ok("POST", "/api/v1/boms", json={
        "code": f.uniq("BOM"),
        "productId": finished["id"],
        "baseQty": 1,
        "isDefault": 1,
        "status": "ACTIVE",
        "lines": [{
            "materialId": component["id"],
            "qty": need,
            "lossRate": 0,
            "warehouseId": warehouse_id,
        }],
    })
    await f.make_stock_order(
        api,
        warehouse_id=warehouse_id,
        confirm=True,
        lines=[{"productId": component["id"], "qty": stock, "price": price}],
    )
    return {
        "finished": finished,
        "component": component,
        "warehouseId": warehouse_id,
        "need": need,
        "price": price,
    }


async def _order_with_work_order(api, ctx: dict, *, plan_qty: int = 10,
                                 so_price: float = 100.0, so_qty: int = 10) -> dict:
    """销售订单（挂成品）+ 关联工单。"""
    so = await f.make_sales_order(api, lines=[{
        "productId": ctx["finished"]["id"],
        "qty": so_qty,
        "price": so_price,
    }])
    wo = await f.make_work_order(
        api, productId=ctx["finished"]["id"], planQty=plan_qty,
        salesOrderId=so["id"],
    )
    return {"so": so, "wo": wo}


def _cost(api, so_id: int):
    return api.ok("GET", f"/api/v1/cost/orders/{so_id}")


# --------------------------------------------------------------------------- FN-016
def test_material_cost_uses_weighted_average_and_returns(seeded) -> None:
    """FN-016：材料成本 = 领料 × 加权平均 − 退料冲减。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=2, price=6.0)
            pair = await _order_with_work_order(api, ctx, plan_qty=10)
            so_id, wo_id = pair["so"]["id"], pair["wo"]["id"]

            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/issue-material", json={
                "warehouseId": ctx["warehouseId"],
                "lines": [{"productId": ctx["component"]["id"], "qty": 20}],
            })
            cost = await _cost(api, so_id)
            assert _d(cost["materialCost"]) == Decimal("120.00"), "20 × 6.0"
            bucket = cost["workOrders"][0]
            assert bucket["woId"] == wo_id
            assert bucket["productId"] == ctx["finished"]["id"]
            material_items = [
                item for item in bucket["items"] if item["costType"] == "MATERIAL"
            ]
            assert material_items, "下钻明细里应有材料行"
            assert material_items[0]["priceSource"] == "AVG_COST"
            assert material_items[0]["productId"] == ctx["component"]["id"]

            # 退料 5 个 → 冲减 30
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/return-material", json={
                "warehouseId": ctx["warehouseId"],
                "lines": [{"productId": ctx["component"]["id"], "qty": 5}],
            })
            cost = await _cost(api, so_id)
            assert _d(cost["materialCost"]) == Decimal("90.00"), "120 − 30"

            assert cost["revenue"] == "1000.00"
            assert _d(cost["totalCost"]) == Decimal("90.00")
            assert _d(cost["grossProfit"]) == Decimal("910.00")
            assert _d(cost["grossMargin"]) == Decimal("91.00")

    run(scenario())


# --------------------------------------------------------------------------- FN-017
def test_labor_cost_from_approved_reports(seeded) -> None:
    """FN-017：加工成本按报工工资累计，未审批报工不计入。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = f.seed_id("product", "P001")
            so = await f.make_sales_order(api, lines=[
                {"productId": product, "qty": 10, "price": 100}
            ])
            wo = await f.make_work_order(
                api, productId=product, planQty=10, salesOrderId=so["id"]
            )
            await f.start_work_order(api, wo["id"])
            tasks = await f.list_tasks(api, wo["id"])
            assert tasks, "工单开工后应生成工序任务"
            task = tasks[0]
            await api.ok("POST", f"/api/v1/tasks/{task['id']}/dispatch", json={
                "assigneeType": "EMPLOYEE",
                "assigneeId": f.seed_id("employee", "E001"),
            })
            await api.ok("POST", f"/api/v1/tasks/{task['id']}/start", json={})
            await f.make_pay_scheme(
                api,
                processId=task["processId"],
                employeeId=f.seed_id("employee", "E001"),
                unitPrice="2.5000",
                priority=100000,
            )
            # 草稿报工：不计入成本
            await f.make_report(api, task["id"], goodQty=4)
            cost = await _cost(api, so["id"])
            assert _d(cost["laborCost"]) == Decimal("0")

            # 审批后计入：4 × 2.5 = 10
            await f.make_approved_report(api, task["id"], goodQty=4)
            cost = await _cost(api, so["id"])
            assert _d(cost["laborCost"]) == Decimal("10.00")
            labor_items = [
                item
                for item in cost["workOrders"][0]["items"]
                if item["costType"] == "LABOR"
            ]
            assert labor_items and labor_items[0]["priceSource"] == "PIECE_RATE"
            assert cost["workOrders"][0]["isFinished"] is False
            assert cost["stage"] == "WIP"
            assert cost["stageLabel"] == "在制（预估）"

    run(scenario())


# --------------------------------------------------------------------------- FN-018
def test_outsource_cost_from_returned_qty(seeded) -> None:
    """FN-018：外协成本 = 回厂数量 × 外协单价。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = f.seed_id("product", "P001")
            supplier = await f.make_supplier(api, name="外协成本供应商")
            so = await f.make_sales_order(api, lines=[
                {"productId": product, "qty": 10, "price": 100}
            ])
            wo = await f.make_work_order(
                api, productId=product, planQty=10, salesOrderId=so["id"]
            )
            await f.start_work_order(api, wo["id"])
            task = (await f.list_tasks(api, wo["id"]))[0]

            order = await api.ok("POST", "/api/v1/outsource-orders", json={
                "taskId": task["id"],
                "supplierId": supplier["id"],
                "qty": 6,
                "unitPrice": "3.5",
            })
            # 草稿状态不计入成本
            cost = await _cost(api, so["id"])
            assert _d(cost["outsourceCost"]) == Decimal("0")

            await api.ok("POST", f"/api/v1/outsource-orders/{order['id']}/send", json={})
            received = await api.ok(
                "POST", f"/api/v1/outsource-orders/{order['id']}/receive",
                json={"qty": 4},
            )
            assert _d(received["returnedQty"]) == Decimal("4")
            cost = await _cost(api, so["id"])
            assert _d(cost["outsourceCost"]) == Decimal("14.00"), "4 × 3.5"
            items = [
                item
                for item in cost["workOrders"][0]["items"]
                if item["costType"] == "OUTSOURCE"
            ]
            assert items[0]["refNo"] == order["osNo"]
            assert items[0]["priceSource"] == "OUTSOURCE_PRICE"

    run(scenario())


# --------------------------------------------------------------------------- FN-019
def test_overhead_allocation_by_material_cost(seeded) -> None:
    """FN-019：制造费用可按材料成本比例分摊，并出现分摊明细。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=2, price=6.0)
            pair = await _order_with_work_order(api, ctx, plan_qty=10)
            so_id, wo_id = pair["so"]["id"], pair["wo"]["id"]
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/issue-material", json={
                "lines": [{"productId": ctx["component"]["id"], "qty": 20}],
                "warehouseId": ctx["warehouseId"],
            })
            rule = await api.ok("POST", "/api/v1/cost/rules", json={
                "ruleName": "按材料成本 10%",
                "basis": "MATERIAL_COST",
                "rate": 10,
            })
            try:
                cost = await _cost(api, so_id)
                assert _d(cost["materialCost"]) == Decimal("120.00")
                assert _d(cost["overheadCost"]) == Decimal("12.00"), "120 × 10%"
                assert _d(cost["totalCost"]) == Decimal("132.00")
                assert cost["overheadRules"][0]["ruleNo"] == rule["ruleNo"]
                assert cost["overheadRules"][0]["basis"] == "MATERIAL_COST"
                assert _d(cost["overheadRules"][0]["pool"]) == Decimal("12.00")
                overhead_items = [
                    item
                    for item in cost["workOrders"][0]["items"]
                    if item["costType"] == "OVERHEAD"
                ]
                assert overhead_items and overhead_items[0]["priceSource"] == "ALLOCATED"

                # 列表页 summary 与明细一致
                listed = await api.ok("GET", "/api/v1/cost/orders", params={
                    "keyword": pair["so"]["soNo"],
                })
                row = next(
                    item for item in listed["list"] if item["soId"] == so_id
                )
                assert _d(row["overheadCost"]) == Decimal("12.00")
                assert listed["summary"]["count"] >= 1
            finally:
                await api.ok("DELETE", f"/api/v1/cost/rules/{rule['id']}")

    run(scenario())


def test_overhead_rule_validation(seeded) -> None:
    """FN-019：分摊规则必须有名有义，非法基数要被拒绝。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("POST", "/api/v1/cost/rules", code=VALIDATION,
                           json={"ruleName": "错误基数", "basis": "WRONG", "rate": 1})
            await api.fail("POST", "/api/v1/cost/rules", code=MISSING_PARAM,
                           json={"basis": "LABOR_HOURS", "rate": 1})
            rule = await api.ok("POST", "/api/v1/cost/rules", json={
                "ruleName": "按工时 20 元/小时",
                "basis": "LABOR_HOURS",
                "rate": 20,
            })
            assert rule["basisLabel"] == "按工时"
            updated = await api.ok("POST", "/api/v1/cost/rules", json={
                "id": rule["id"],
                "ruleName": "按产量 5 元/件",
                "basis": "OUTPUT_QTY",
                "rate": 5,
            })
            assert updated["id"] == rule["id"]
            assert updated["basis"] == "OUTPUT_QTY"
            meta = await api.ok("GET", "/api/v1/cost/meta")
            assert {item["value"] for item in meta["overheadBases"]} == {
                "LABOR_HOURS",
                "OUTPUT_QTY",
                "MATERIAL_COST",
            }
            assert {item["value"] for item in meta["costTypes"]} == {
                "MATERIAL",
                "LABOR",
                "OUTSOURCE",
                "OVERHEAD",
                "SCRAP",
            }
            await api.ok("DELETE", f"/api/v1/cost/rules/{rule['id']}")
            left = await api.ok("GET", "/api/v1/cost/rules", params={"keyword": "按产量"})
            assert all(item["id"] != rule["id"] for item in left["list"])

    run(scenario())


# --------------------------------------------------------------------------- FN-020 / FN-022
def test_loss_orders_identified_by_margin(seeded) -> None:
    """FN-020 / FN-022：成本大于收入即亏损订单，毛利率为负。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=2, price=100.0)
            pair = await _order_with_work_order(
                api, ctx, plan_qty=10, so_price=10.0
            )
            so_id, wo_id = pair["so"]["id"], pair["wo"]["id"]
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/issue-material", json={
                "lines": [{"productId": ctx["component"]["id"], "qty": 20}],
                "warehouseId": ctx["warehouseId"],
            })
            cost = await _cost(api, so_id)
            assert _d(cost["materialCost"]) == Decimal("2000.00")
            assert _d(cost["revenue"]) == Decimal("100.00")
            assert _d(cost["grossProfit"]) == Decimal("-1900.00")
            assert _d(cost["grossMargin"]) == Decimal("-1900.00")

            loss = await api.ok("GET", "/api/v1/cost/orders/loss")
            row = next(item for item in loss["list"] if item["soId"] == so_id)
            assert row["isLoss"] is True
            assert loss["summary"]["lossCount"] >= 1

            healthy = await api.ok("GET", "/api/v1/cost/orders", params={
                "keyword": pair["so"]["soNo"],
            })
            assert healthy["list"][0]["isLoss"] is True

    run(scenario())


# --------------------------------------------------------------------------- FN-021
def test_snapshot_draft_then_frozen(seeded) -> None:
    """FN-021：在制订单快照为 DRAFT，强制冻结后为 FROZEN 且固化金额。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=2, price=6.0)
            pair = await _order_with_work_order(api, ctx, plan_qty=10)
            so_id, wo_id = pair["so"]["id"], pair["wo"]["id"]
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/issue-material", json={
                "lines": [{"productId": ctx["component"]["id"], "qty": 20}],
                "warehouseId": ctx["warehouseId"],
            })

            draft = await api.ok("POST", f"/api/v1/cost/orders/{so_id}/snapshot",
                                 json={"note": "半年结预估"})
            assert draft["status"] == "DRAFT"
            assert draft["statusLabel"] == "在制预估"
            assert draft["frozenAt"] is None
            assert _d(draft["materialCost"]) == Decimal("120.00")
            assert draft["detail"]["workOrders"], "快照要固化工单级明细"

            frozen = await api.ok(
                "POST", f"/api/v1/cost/orders/{so_id}/snapshot",
                json={"force": True, "note": "强制冻结"},
            )
            assert frozen["status"] == "FROZEN"
            assert frozen["frozenAt"], "冻结必须记录时间"
            assert frozen["snapshotNo"].startswith("CB")

            page = await api.ok("GET", "/api/v1/cost/snapshots", params={
                "keyword": pair["so"]["soNo"],
            })
            assert {item["id"] for item in page["list"]} >= {draft["id"], frozen["id"]}
            assert page["list"][0]["statusLabel"] in ("在制预估", "已冻结")

            detail = await api.ok("GET", f"/api/v1/cost/snapshots/{frozen['id']}")
            assert detail["id"] == frozen["id"]
            assert _d(detail["totalCost"]) == Decimal("120.00")

    run(scenario())


# --------------------------------------------------------------------------- FN-023
def test_drill_down_and_collect_are_idempotent(seeded) -> None:
    """FN-023：下钻能看到领料/报工原始单据；归集重算幂等。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=2, price=6.0)
            pair = await _order_with_work_order(api, ctx, plan_qty=10)
            so_id, wo_id = pair["so"]["id"], pair["wo"]["id"]
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/issue-material", json={
                "lines": [{"productId": ctx["component"]["id"], "qty": 20}],
                "warehouseId": ctx["warehouseId"],
            })
            drill = await api.ok("GET", f"/api/v1/cost/orders/{so_id}/drill")
            assert drill["order"]["soId"] == so_id
            assert drill["materials"], "应能下钻到领料明细"
            issue = drill["materials"][0]
            assert issue["bizType"] == "WO_ISSUE"
            assert issue["woId"] == wo_id
            assert issue["productId"] == ctx["component"]["id"]
            assert _d(issue["qty"]) == Decimal("20.0000")
            assert _d(issue["amount"]) == Decimal("120.00")
            assert drill["reports"] == [] or isinstance(drill["reports"], list)

            first = await api.ok("POST", f"/api/v1/cost/orders/{so_id}/collect")
            assert _d(first["materialCost"]) == Decimal("120.00")
            count_before = tdb.scalar(
                "SELECT COUNT(*) FROM cost_collect WHERE so_id = ? AND is_deleted = 0",
                (so_id,),
            )
            assert count_before >= 1
            second = await api.ok("POST", f"/api/v1/cost/orders/{so_id}/collect")
            count_after = tdb.scalar(
                "SELECT COUNT(*) FROM cost_collect WHERE so_id = ? AND is_deleted = 0",
                (so_id,),
            )
            assert count_after == count_before, "重复归集不能产生重复明细"
            assert first["totalCost"] == second["totalCost"]

            collects = await api.ok("GET", "/api/v1/cost/collects", params={
                "keyword": pair["so"]["soNo"],
            })
            assert collects["list"], "归集明细应可查询"
            assert collects["list"][0]["costTypeLabel"]

    run(scenario())


def test_cost_permission_guard(seeded) -> None:
    """权限：工人角色不能查看订单成本。"""

    async def scenario() -> None:
        async with make_client() as client:
            worker = await api_by_role(client, "R3")
            await worker.fail("GET", "/api/v1/cost/orders", code=FORBIDDEN)
            await worker.fail("GET", "/api/v1/cost/meta", code=FORBIDDEN)

    run(scenario())
