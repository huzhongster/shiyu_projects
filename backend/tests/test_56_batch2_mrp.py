"""第二批验收：MRP 物料需求运算（PU-006~016）。

覆盖点：
- PU-007 需求来源三范围（全部订单 / 选定订单 / 选定物料）
- PU-008 BOM 逐层展开 + 低层码（同物料多层只汇总一层）
- PU-009 净需求 = 毛需求 − 现存 − 在途 − 在制 + 安全库存
- PU-010~013 批量规则（L4L / 固定 / MOQ / 倍数 / 覆盖天数）
- PU-015 提前期倒推与逾期标记
- PU-006 正式运算落库 + 运算日志可追溯
- PU-014 建议转采购订单 / 忽略建议
- 物料计划参数 CRUD 与入参校验
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import tests.factories as f
from tests.conftest import api_by_role, api_of, make_client, run, tdb

# --------------------------------------------------------------------------- 工具
def _iso(days: int) -> str:
    return (dt.date.today() + dt.timedelta(days=days)).isoformat()


def _d(value) -> Decimal:
    return Decimal(str(value))


def _entry(trace: list[dict], product_id: int) -> dict:
    rows = [row for row in trace if int(row["productId"]) == int(product_id)]
    assert rows, f"trace 里缺少物料 {product_id}"
    return rows[0]


def _sugg(items: list[dict], product_id: int) -> dict | None:
    for row in items:
        if int(row["productId"]) == int(product_id):
            return row
    return None


async def _product(api, *, name: str, category: str, cost: str = "0") -> dict:
    return await f.make_product(
        api, category=category, name=f"{name}{f.uniq('X')}", standardCost=cost
    )


async def _bom(api, *, product_id: int, lines: list[dict]) -> dict:
    return await api.ok("POST", "/api/v1/boms", json={
        "code": f.uniq("BOM"),
        "productId": product_id,
        "baseQty": 1,
        "isDefault": 1,
        "status": "ACTIVE",
        "lines": lines,
    })


async def _chain(
    api, *, so_qty: int = 10, delivery_in: int = 10, m1_cost: str = "10",
) -> dict:
    """成品(P) → 半成品(1) + 原料2(3) ；半成品 → 原料1(2)，并下已审核销售订单。"""
    m1 = await _product(api, name="MRP原料1", category="RAW", cost=m1_cost)
    m2 = await _product(api, name="MRP原料2", category="RAW", cost="4")
    semi = await _product(api, name="MRP半成品", category="FINISHED")
    fg = await _product(api, name="MRP成品", category="FINISHED")
    await _bom(api, product_id=fg["id"], lines=[
        {"materialId": semi["id"], "qty": 1, "lossRate": 0},
        {"materialId": m2["id"], "qty": 3, "lossRate": 0},
    ])
    await _bom(api, product_id=semi["id"], lines=[
        {"materialId": m1["id"], "qty": 2, "lossRate": 0},
    ])
    so = await f.make_sales_order(api, deliveryDate=_iso(delivery_in), lines=[
        {"productId": fg["id"], "qty": so_qty, "price": 200},
    ])
    await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit", json={"force": True})
    so = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit", json={})
    assert so["status"] == "AUDITED"
    return {"m1": m1, "m2": m2, "semi": semi, "fg": fg, "so": so,
            "warehouseId": f.seed_id("warehouse", "WH01")}


async def _stock_in(api, product_id: int, qty: int, price: str = "3") -> dict:
    return await f.make_stock_order(
        api, warehouse_id=f.seed_id("warehouse", "WH01"), confirm=True,
        lines=[{"productId": product_id, "qty": qty, "price": price}],
    )


async def _supplier(api) -> dict:
    return await f.make_supplier(api, name=f"MRP供应{f.uniq('S')}")


async def _plan(api, product_id: int, **fields) -> dict:
    payload = {"productId": product_id}
    payload.update(fields)
    return await api.ok("POST", "/api/v1/mrp/plans", json=payload)


# --------------------------------------------------------------------------- PU-016
def test_meta_and_scope_validation(seeded) -> None:
    """MRP 字典 + 入参校验。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            meta = await api.ok("GET", "/api/v1/mrp/meta")
            assert [item["value"] for item in meta["scopes"]] == [
                "ALL_ORDERS", "SELECTED_ORDERS", "SELECTED_MATERIALS",
            ]
            assert [item["value"] for item in meta["lotRules"]] == [
                "L4L", "FIXED", "MOQ", "MULTIPLE", "COVER_DAYS",
            ]
            assert len(meta["runStatuses"]) == 3
            assert len(meta["suggestStatuses"]) == 3
            assert meta["scopes"][0]["label"] == "全部销售订单"

            await api.fail("POST", "/api/v1/mrp/simulate", code=40001,
                           json={"scope": "BAD_SCOPE"})
            await api.fail("POST", "/api/v1/mrp/simulate", code=40002,
                           json={"scope": "SELECTED_ORDERS"})
            await api.fail("POST", "/api/v1/mrp/simulate", code=40002,
                           json={"scope": "SELECTED_MATERIALS"})

    run(scenario())


# --------------------------------------------------------------------------- PU-008
def test_explode_multi_level_with_low_level_code(seeded) -> None:
    """BOM 逐层展开 + 低层码：成品 10 → 半成品 10 → 原料1 20、原料2 30。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _chain(api, so_qty=10)
            res = await api.ok("POST", "/api/v1/mrp/simulate",
                               json={"scope": "SELECTED_ORDERS", "sourceIds": [ctx["so"]["id"]]})
            assert res["isSimulation"] is True
            assert res["scope"] == "SELECTED_ORDERS"
            assert res["scopeLabel"] == "选定销售订单"
            assert res["orderCount"] == 1
            assert res["materialCount"] == 2
            assert res["suggestionCount"] == 2
            assert res["overdueCount"] == 0

            fg = _entry(res["trace"], ctx["fg"]["id"])
            assert fg["level"] == 0 and fg["hasBom"] is True
            assert _d(fg["grossQty"]) == Decimal("10.0000")
            semi = _entry(res["trace"], ctx["semi"]["id"])
            assert semi["level"] == 1 and semi["hasBom"] is True
            assert _d(semi["grossQty"]) == Decimal("10.0000")
            m2 = _entry(res["trace"], ctx["m2"]["id"])
            assert m2["level"] == 1 and m2["hasBom"] is False
            assert _d(m2["grossQty"]) == Decimal("30.0000")
            # 同一物料出现在更深层时取最深层级（低层码）
            m1 = _entry(res["trace"], ctx["m1"]["id"])
            assert m1["level"] == 2
            assert _d(m1["grossQty"]) == Decimal("20.0000")
            assert len([r for r in res["trace"] if r["productId"] == ctx["m1"]["id"]]) == 1

            m1_sugg = _sugg(res["suggestions"], ctx["m1"]["id"])
            assert m1_sugg is not None, "原料1 应有采购建议"
            assert _d(m1_sugg["suggestQty"]) == Decimal("20.0000")
            assert _d(m1_sugg["netQty"]) == Decimal("20.0000")
            assert m1_sugg["lotRule"] == "L4L"
            assert m1_sugg["lotRuleLabel"] == "按需定量（L4L）"
            assert m1_sugg["status"] == "OPEN"
            assert m1_sugg["statusLabel"] == "待处理"
            assert m1_sugg["id"] is None, "试算不落库，建议无主键"
            assert _d(m1_sugg["refPrice"]) == Decimal("10")
            assert _d(m1_sugg["amount"]) == Decimal("200.00")
            assert m1_sugg["sources"][0]["type"] == "BOM"
            assert m1_sugg["sources"][0]["parentId"] == ctx["semi"]["id"]

            m2_sugg = _sugg(res["suggestions"], ctx["m2"]["id"])
            assert m2_sugg is not None
            assert _d(m2_sugg["suggestQty"]) == Decimal("30.0000")
            assert _d(m2_sugg["amount"]) == Decimal("120.00")

    run(scenario())


# --------------------------------------------------------------------------- PU-009
def test_netting_uses_onhand_and_intransit(seeded) -> None:
    """净需求 = 毛需求 − 现存 − 在途（− 在制）+ 安全库存。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _chain(api, so_qty=10)
            await _stock_in(api, ctx["m2"]["id"], 5)
            supplier = await _supplier(api)
            po = await f.make_purchase_order(
                api, supplierId=supplier["id"],
                lines=[{"productId": ctx["m2"]["id"], "qty": 4, "price": 3}],
            )
            await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit", json={})
            await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit", json={})

            # 安全库存 6 → 30 − 5 − 4 + 6 = 27
            await _plan(api, ctx["m2"]["id"], safetyStock=6)
            res = await api.ok("POST", "/api/v1/mrp/simulate",
                               json={"scope": "SELECTED_ORDERS", "sourceIds": [ctx["so"]["id"]]})
            m2 = _entry(res["trace"], ctx["m2"]["id"])
            assert _d(m2["grossQty"]) == Decimal("30.0000")
            assert _d(m2["onHandQty"]) == Decimal("5.0000")
            assert _d(m2["inTransitQty"]) == Decimal("4.0000")
            assert _d(m2["wipQty"]) == Decimal("0.0000")
            assert _d(m2["safetyStock"]) == Decimal("6.0000")
            assert _d(m2["netQty"]) == Decimal("27.0000")
            assert _d(m2["suggestQty"]) == Decimal("27.0000")

            # 现存 + 在途已满足需求 → 不产生建议
            await _stock_in(api, ctx["m1"]["id"], 30)
            res = await api.ok("POST", "/api/v1/mrp/simulate",
                               json={"scope": "SELECTED_ORDERS", "sourceIds": [ctx["so"]["id"]]})
            m1 = _entry(res["trace"], ctx["m1"]["id"])
            assert _d(m1["netQty"]) == Decimal("-10.0000")
            assert _d(m1["suggestQty"]) == Decimal("0")
            assert _sugg(res["suggestions"], ctx["m1"]["id"]) is None

    run(scenario())


# --------------------------------------------------------------------------- PU-010~013
def test_lot_rules(seeded) -> None:
    """批量规则：L4L / 固定批量 / MOQ / 倍数取整 / 覆盖天数。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _chain(api, so_qty=10)
            scope = {"scope": "SELECTED_ORDERS", "sourceIds": [ctx["so"]["id"]]}

            async def suggest_qty() -> Decimal:
                res = await api.ok("POST", "/api/v1/mrp/simulate", json=scope)
                row = _sugg(res["suggestions"], ctx["m1"]["id"])
                assert row is not None
                return _d(row["suggestQty"])

            # 净需求 20
            assert await suggest_qty() == Decimal("20.0000")

            await _plan(api, ctx["m1"]["id"], lotRule="FIXED", lotSize=12)
            assert await suggest_qty() == Decimal("24.0000"), "ceil(20/12)=2 × 12"

            await _plan(api, ctx["m1"]["id"], lotRule="MOQ", minOrderQty=50)
            assert await suggest_qty() == Decimal("50.0000")

            await _plan(api, ctx["m1"]["id"], lotRule="MULTIPLE", lotSize=7)
            assert await suggest_qty() == Decimal("21.0000"), "ceil(20/7)=3 × 7"

            await _plan(api, ctx["m1"]["id"], lotRule="COVER_DAYS", coverDays=5)
            assert await suggest_qty() == Decimal("20.0000"), "无日均消耗时退化为按需"

            await _plan(api, ctx["m1"]["id"], lotRule="L4L")
            assert await suggest_qty() == Decimal("20.0000")

    run(scenario())


# --------------------------------------------------------------------------- PU-015
def test_lead_time_backward_and_overdue(seeded) -> None:
    """提前期 + 检验期倒推建议下单日，倒推结果为过去时标记逾期。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _chain(api, so_qty=10, delivery_in=10)
            await _plan(api, ctx["m1"]["id"], leadTimeDays=5, inspectionDays=2)
            res = await api.ok("POST", "/api/v1/mrp/simulate", json={
                "scope": "SELECTED_ORDERS", "sourceIds": [ctx["so"]["id"]]})
            m1 = _entry(res["trace"], ctx["m1"]["id"])
            assert m1["needDate"] == _iso(10)
            assert m1["suggestDate"] == _iso(10 - 7), "提前期 5 + 检验 2"
            assert m1["isOverdue"] is False

            # 交期只剩 1 天，倒推落到 6 天前 → 逾期
            tight = await _chain(api, so_qty=5, delivery_in=1)
            await _plan(api, tight["m1"]["id"], leadTimeDays=5, inspectionDays=2)
            res2 = await api.ok("POST", "/api/v1/mrp/simulate", json={
                "scope": "SELECTED_ORDERS", "sourceIds": [tight["so"]["id"]]})
            tight_m1 = _entry(res2["trace"], tight["m1"]["id"])
            assert tight_m1["isOverdue"] is True
            assert res2["overdueCount"] >= 1
            sugg = _sugg(res2["suggestions"], tight["m1"]["id"])
            assert sugg is not None
            assert sugg["isOverdue"] is True
            assert sugg["leadTimeDays"] == 5

    run(scenario())


# --------------------------------------------------------------------------- PU-007
def test_selected_orders_and_materials_scope(seeded) -> None:
    """选定订单只算该订单；选定物料只输出该物料的建议。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            first = await _chain(api, so_qty=10)
            second = await _chain(api, so_qty=4)

            res = await api.ok("POST", "/api/v1/mrp/simulate", json={
                "scope": "SELECTED_ORDERS", "sourceIds": [first["so"]["id"]]})
            pids = {row["productId"] for row in res["trace"]}
            assert pids == {first["fg"]["id"], first["semi"]["id"],
                            first["m1"]["id"], first["m2"]["id"]}
            assert second["fg"]["id"] not in pids

            res = await api.ok("POST", "/api/v1/mrp/simulate", json={
                "scope": "SELECTED_MATERIALS", "sourceIds": [first["m1"]["id"]]})
            assert res["scopeLabel"] == "选定物料"
            assert res["suggestions"], "选定物料应产出建议"
            assert {row["productId"] for row in res["suggestions"]} == {first["m1"]["id"]}

            await api.fail("POST", "/api/v1/mrp/simulate", code=40002,
                           json={"scope": "SELECTED_ORDERS", "sourceIds": []})

    run(scenario())


# --------------------------------------------------------------------------- PU-006 / PU-014
def test_run_persists_and_suggestion_lifecycle(seeded) -> None:
    """正式运算落库 → 运算日志可追溯 → 建议转采购 / 忽略。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _chain(api, so_qty=10)
            supplier = await _supplier(api)
            for key in ("m1", "m2"):
                await _plan(api, ctx[key]["id"], supplierId=supplier["id"],
                            supplierName=supplier["name"], refPrice="8")

            run_row = await api.ok("POST", "/api/v1/mrp/run", json={
                "scope": "SELECTED_ORDERS", "sourceIds": [ctx["so"]["id"]]})
            assert run_row["runNo"].startswith("MRP")
            assert run_row["status"] == "COMPLETED"
            assert run_row["statusLabel"] == "已完成"
            assert run_row["scope"] == "SELECTED_ORDERS"
            assert run_row["scopeLabel"] == "选定销售订单"
            assert run_row["orderCount"] == 1
            assert run_row["materialCount"] == 2
            assert run_row["suggestionCount"] == 2
            assert run_row["overdueCount"] == 0
            assert run_row["isSimulation"] is False
            assert len(run_row["trace"]) >= 3
            assert run_row["suggestions"], "运算详情应带建议明细"
            assert all(item["id"] for item in run_row["suggestions"])
            assert all(item["runId"] == run_row["id"] for item in run_row["suggestions"])

            page = await api.ok("GET", "/api/v1/mrp/runs", params={"pageSize": 50})
            assert run_row["id"] in [item["id"] for item in page["list"]]
            listed = next(item for item in page["list"] if item["id"] == run_row["id"])
            assert "trace" not in listed, "列表不带逐层明细"

            detail = await api.ok("GET", f"/api/v1/mrp/runs/{run_row['id']}")
            assert detail["id"] == run_row["id"]
            assert len(detail["suggestions"]) == 2
            await api.fail("GET", "/api/v1/mrp/runs/999999", code=40401)

            sug_page = await api.ok("GET", "/api/v1/mrp/suggestions", params={"pageSize": 50})
            ids = [item["id"] for item in sug_page["list"]]
            assert set(item["id"] for item in run_row["suggestions"]) <= set(ids)
            assert _d(sug_page["summary"]["amount"]) >= Decimal("40")
            assert sug_page["summary"]["overdueCount"] >= 0

            converted = await api.ok("POST", "/api/v1/mrp/suggestions/convert", json={
                "suggestionIds": [item["id"] for item in run_row["suggestions"]],
                "warehouseId": ctx["warehouseId"],
                "note": "MRP 验收",
            })
            assert converted["success"] is True
            assert converted["converted"] == 2
            assert len(converted["orders"]) == 1, "同供应商合并为一张采购订单"
            po_id = converted["orders"][0]["poId"]
            assert converted["orders"][0]["poNo"].startswith("PO")
            po = await api.ok("GET", f"/api/v1/purchase/orders/{po_id}")
            assert po["supplierId"] == supplier["id"]
            assert len(po["lines"]) == 2
            assert _d(sum(_d(line["qty"]) for line in po["lines"])) == Decimal("50")
            assert "MRP 验收" in (po.get("note") or "")

            after = await api.ok("GET", "/api/v1/mrp/suggestions", params={"pageSize": 50})
            converted_ids = {item["id"] for item in run_row["suggestions"]}
            for item in after["list"]:
                if item["id"] in converted_ids:
                    assert item["status"] == "CONVERTED"
                    assert item["statusLabel"] == "已转采购"
                    assert item["poId"] == po_id
                    assert item["poNo"] == converted["orders"][0]["poNo"]

            # 已处理的建议不能再次转采购
            await api.fail("POST", "/api/v1/mrp/suggestions/convert", code=40013, json={
                "suggestionIds": [item["id"] for item in run_row["suggestions"]],
            })

            # 再算一次 → 忽略建议
            again = await api.ok("POST", "/api/v1/mrp/run", json={
                "scope": "SELECTED_ORDERS", "sourceIds": [ctx["so"]["id"]]})
            ignored = await api.ok("POST", "/api/v1/mrp/suggestions/ignore", json={
                "suggestionIds": [item["id"] for item in again["suggestions"]],
            })
            assert ignored["success"] is True
            assert ignored["updated"] == 2
            await api.fail("POST", "/api/v1/mrp/suggestions/convert", code=40013, json={
                "suggestionIds": [item["id"] for item in again["suggestions"]],
            })
            await api.fail("POST", "/api/v1/mrp/suggestions/ignore", code=40002, json={})

    run(scenario())


# --------------------------------------------------------------------------- 计划参数
def test_plan_parameters_crud(seeded) -> None:
    """物料计划参数：校验、保存、更新、删除。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await _product(api, name="计划参数料", category="RAW", cost="5")
            await api.fail("POST", "/api/v1/mrp/plans", code=40001, json={"lotRule": "L4L"})
            await api.fail("POST", "/api/v1/mrp/plans", code=40001,
                           json={"productId": product["id"], "lotRule": "BAD"})

            plan = await _plan(api, product["id"], lotRule="FIXED", lotSize=12,
                               leadTimeDays=3, safetyStock=2)
            assert plan["productId"] == product["id"]
            assert plan["lotRuleLabel"] == "固定批量"
            assert _d(plan["lotSize"]) == Decimal("12")
            assert plan["leadTimeDays"] == 3

            updated = await _plan(api, product["id"], id=plan["id"], lotRule="MOQ",
                                  minOrderQty=30)
            assert updated["id"] == plan["id"], "同一物料应复用计划行"
            assert updated["lotRule"] == "MOQ"
            assert _d(updated["minOrderQty"]) == Decimal("30")

            page = await api.ok("GET", "/api/v1/mrp/plans", params={"pageSize": 100})
            assert plan["id"] in [item["id"] for item in page["list"]]

            deleted = await api.ok("DELETE", f"/api/v1/mrp/plans/{plan['id']}")
            assert deleted["success"] is True
            page = await api.ok("GET", "/api/v1/mrp/plans", params={"pageSize": 100})
            assert plan["id"] not in [item["id"] for item in page["list"]]
            await api.fail("DELETE", "/api/v1/mrp/plans/999999", code=40401)

    run(scenario())


# --------------------------------------------------------------------------- 权限
def test_simulation_has_no_side_effect_and_permissions(seeded) -> None:
    """试算不落库；无 mrp:run / mrp:convert 权限的角色被拒。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _chain(api, so_qty=10)
            before = tdb.scalar("SELECT COUNT(*) FROM mrp_run", default=0)
            before_sug = tdb.scalar("SELECT COUNT(*) FROM mrp_suggestion", default=0)
            res = await api.ok("POST", "/api/v1/mrp/simulate", json={
                "scope": "SELECTED_ORDERS", "sourceIds": [ctx["so"]["id"]]})
            assert res["suggestionCount"] == 2
            assert tdb.scalar("SELECT COUNT(*) FROM mrp_run", default=0) == before
            assert tdb.scalar("SELECT COUNT(*) FROM mrp_suggestion", default=0) == before_sug

            worker = await api_by_role(client, "R5")
            await worker.fail("POST", "/api/v1/mrp/run", code=40302,
                              json={"scope": "ALL_ORDERS"})
            await worker.fail("POST", "/api/v1/mrp/suggestions/convert", code=40302,
                              json={"suggestionIds": [1]})

    run(scenario())
