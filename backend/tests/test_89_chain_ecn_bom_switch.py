"""C04 工程变更：BOM 换版 → 工单 BOM 快照 → 影响分析 → 执行后核对。

链路图
------

::

    基础数据（BOM V1 默认 / 工艺路线 V1 默认）
        │
        ├── 换版前建单 WO-A ──▶ bom_id 固化 V1（快照，不随换版漂移）
        │
    ECN(DRAFT) ──明细──▶ submit ──▶ PENDING ──▶ approve ──▶ APPROVED
        │
    execute ──▶ BOM 复制为 V2 且 is_default=1，V1 降为 0
        │      （明细 UPDATE/DELETE/ADD 落到新版本，旧版本原样保留）
        │
        ├── 换版后建单 WO-B ──▶ bom_id 取新默认 V2
        │
    verify ──▶ 重算影响并与执行快照比对（新增的工单会被 diff 抓到）

本链路守的四个不变量
--------------------

1. **版本不可变**：换版只新增版本，旧版本的物料行必须原样保留；
2. **默认唯一**：``product_id`` 下同时只有一条 ``is_default=1`` 的 BOM；
3. **工单快照**：已建工单的 ``bom_id`` 不被换版改写，否则在制工单会
   「领料前是旧料、领料后变新料」；新工单才吃新默认版本；
4. **影响可核对**：执行时落快照，``verify`` 重算后 ``added/removed/changed``
   必须解释得清（换版后新建的工单属于合法新增）。

三条纪律（与 ``test_80``~``test_82`` 一致）
------------------------------------------

1. **断言读两端**：接口回吐 + 库内事实（``bom.is_default``）同时成立；
2. **业务结论优先**：断言版本号、默认标记、物料用量、状态衔接；
3. **不回滚断言**：BOM 默认标记这种跨单据的副作用写死，避免「悄悄换了版本」。
"""

from __future__ import annotations

import pytest

from tests.support.chain import (
    INVALID_STATE,
    NOT_FOUND,
    api_by_role,
    api_second_tenant,
    d,
    ecn_execute,
    f,
    factory,
    make_client,
    run,
    tdb,
)

pytestmark = pytest.mark.contract


async def _bom_count(product_id: int) -> int:
    return int(tdb.scalar(
        "SELECT COUNT(*) FROM bom WHERE product_id = ? AND is_deleted = 0",
        (product_id,), 0))


async def _ecn_draft(api, *, product_id: int, bom_id: int, **payload) -> dict:
    body = {
        "title": f"链路变更{f.uniq('ECN')}",
        "changeType": "BOM",
        "riskLevel": "MID",
        "effectMode": "IMMEDIATE",
        "productId": product_id,
        "bomId": bom_id,
        "reason": "链路验证",
    }
    body.update(payload)
    return await api.ok("POST", "/api/v1/ecn", json=body)


async def _approve_all(api, ecn_id: int) -> dict:
    await api.ok("POST", f"/api/v1/ecn/{ecn_id}/submit", json={})
    return await api.ok("POST", f"/api/v1/ecn/{ecn_id}/approve", json={})


async def _wo_materials(api, wo_id: int) -> dict:
    detail = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
    return detail


# --------------------------------------------------------------------------
# 正向：换版 → 旧单保持快照 / 新单吃新版本 / 核对能解释新增影响
def test_bom_ecn_repins_new_work_orders():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api, need=5)
            finished, component = ctx["finished"]["id"], ctx["component"]["id"]
            row = tdb.fetch_one(
                "SELECT id FROM bom WHERE product_id = ? AND is_default = 1 "
                "AND is_deleted = 0", (finished,))
            bom_v1 = row["id"]

            wo_a = await f.make_work_order(api, productId=finished, planQty=20)
            assert wo_a["bomId"] == bom_v1, "建单时应固化当时默认 BOM"
            detail_a = await _wo_materials(api, wo_a["id"])
            assert float(detail_a["materials"][0]["requireQty"]) == 100.0, "20 × 5"

            executed = await ecn_execute(
                api, product_id=finished, bom_id=bom_v1, change_type="BOM",
                action="UPDATE", material_id=component, old_qty=5, new_qty=8)
            assert executed["status"] == "EXECUTED"
            assert executed["newBomVersion"] == "V2"
            bom_v2 = executed["newBomId"]
            assert bom_v2 != bom_v1

            old = await api.ok("GET", f"/api/v1/boms/{bom_v1}")
            new = await api.ok("GET", f"/api/v1/boms/{bom_v2}")
            assert old["isDefault"] is False and new["isDefault"] is True
            assert new["code"] == old["code"], "同编码换版本，不改编码"
            assert len(old["lines"]) == 1, "旧版本物料行必须原样保留"
            assert float(old["lines"][0]["qty"]) == 5.0
            assert float(new["lines"][0]["qty"]) == 8.0
            assert await _bom_count(finished) == 2

            # 老工单读到的是自己的快照，不会被换版改口径
            after_a = await _wo_materials(api, wo_a["id"])
            assert after_a["bomId"] == bom_v1
            assert float(after_a["materials"][0]["requireQty"]) == 100.0

            wo_b = await f.make_work_order(api, productId=finished, planQty=20)
            assert wo_b["bomId"] == bom_v2, "换版后的新工单应取新默认版本"
            after_b = await _wo_materials(api, wo_b["id"])
            assert float(after_b["materials"][0]["requireQty"]) == 160.0, "20 × 8"

            # 核对：换版后新增的工单属于合法新增，必须被 diff 抓到
            verified = await api.ok("POST", f"/api/v1/ecn/{executed['id']}/verify",
                                    json={})
            assert verified["verifyResult"] == "DONE"
            assert verified["diff"]["removed"] == 0
            assert verified["diff"]["added"] == 1, "新增的 WO-B 应计入 added"
            wo_rows = {item["objectId"]: item for item in verified["items"]
                       if item["objectType"] == "WORK_ORDER"}
            assert wo_a["id"] in wo_rows and wo_b["id"] in wo_rows
            assert wo_rows[wo_a["id"]]["detail"]["bomId"] == bom_v1
            assert wo_rows[wo_a["id"]]["detail"]["bomPinned"] is True

    run(scenario())


# --------------------------------------------------------------------------
# 负向 1：未审批 / 未提交都不能执行
def test_execute_blocked_before_approval():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api, need=5)
            finished, component = ctx["finished"]["id"], ctx["component"]["id"]
            bom = tdb.fetch_one(
                "SELECT id FROM bom WHERE product_id = ? AND is_default = 1 "
                "AND is_deleted = 0", (finished,))["id"]

            ecn = await _ecn_draft(api, product_id=finished, bom_id=bom)
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "UPDATE", "materialId": component,
                               "oldQty": 5, "newQty": 8})
            # 草稿：状态机直接拒绝
            await api.fail("POST", f"/api/v1/ecn/{ecn['id']}/execute",
                           code=INVALID_STATE, json={})
            assert await _bom_count(finished) == 1

            # 已提交但未审批通过：仍然拒绝
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/submit", json={})
            await api.fail("POST", f"/api/v1/ecn/{ecn['id']}/execute",
                           code=INVALID_STATE, json={})
            assert await _bom_count(finished) == 1, "被拒的执行不能留下新版本"
            row = await api.ok("GET", f"/api/v1/ecn/{ecn['id']}")
            assert row["status"] == "PENDING"
            assert row["newBomId"] in (None, 0)

    run(scenario())


# --------------------------------------------------------------------------
# 负向 2：工艺变更不碰 BOM（不许「顺手」换版本）
def test_route_ecn_does_not_clone_bom():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api, need=5, steps=2)
            finished = ctx["finished"]["id"]
            component = ctx["component"]["id"]
            route_v1 = ctx["route"]["id"]
            detail = await api.ok("GET", f"/api/v1/routes/{route_v1}")
            old_process = detail["steps"][0]["processId"]
            new_process = (await api.ok("POST", "/api/v1/processes",
                                        json={"code": f.uniq("PRC"),
                                              "name": "精磨"}))["id"]
            bom = tdb.fetch_one(
                "SELECT id FROM bom WHERE product_id = ? AND is_default = 1 "
                "AND is_deleted = 0", (finished,))["id"]

            ecn = await _ecn_draft(api, product_id=finished, bom_id=bom,
                                   changeType="ROUTE", routeId=route_v1)
            # 纯工艺变更当前仍被「修改行必须指定原物料」卡住（见 D-8），
            # 这里带一个本方物料只为过校验；断言目标是「换版不碰 BOM」。
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "UPDATE", "materialId": component,
                               "oldProcessId": old_process,
                               "newProcessId": new_process})
            await _approve_all(api, ecn["id"])
            executed = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/execute",
                                    json={})
            assert executed["status"] == "EXECUTED"
            assert executed["newRouteId"]
            assert executed["newBomId"] in (None, 0), "工艺变更不得发布新 BOM"

            route_v2 = await api.ok("GET", f"/api/v1/routes/{executed['newRouteId']}")
            route_v1_after = await api.ok("GET", f"/api/v1/routes/{route_v1}")
            assert route_v2["versionNo"] == "V2" and route_v2["isDefault"] is True
            assert route_v1_after["isDefault"] is False
            assert [s["processId"] for s in route_v2["steps"]][0] == new_process
            assert len(route_v2["steps"]) == len(route_v1_after["steps"]) == 2

            assert await _bom_count(finished) == 1, "工艺变更不许复制 BOM"
            bom_row = await api.ok("GET", f"/api/v1/boms/{bom}")
            assert bom_row["isDefault"] is True and bom_row["versionNo"] == "V1"

    run(scenario())


# --------------------------------------------------------------------------
# 负向 3：USE_UP 生效方式必须回写旧料可用量与库存影响
def test_use_up_mode_computes_old_material_threshold():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api, need=5, stock=44)
            finished, component = ctx["finished"]["id"], ctx["component"]["id"]
            new_material = await f.make_product(api, category="RAW",
                                                name=f"链路新料{f.uniq('M')}")
            bom = tdb.fetch_one(
                "SELECT id FROM bom WHERE product_id = ? AND is_default = 1 "
                "AND is_deleted = 0", (finished,))["id"]

            ecn = await _ecn_draft(api, product_id=finished, bom_id=bom,
                                   changeType="MATERIAL", effectMode="USE_UP")
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "UPDATE", "materialId": component,
                               "newMaterialId": new_material["id"], "newQty": 5})
            await _approve_all(api, ecn["id"])
            executed = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/execute",
                                    json={})
            assert executed["status"] == "EXECUTED"
            assert float(executed["switchWhenQty"]) == 44.0, "旧料可用量应回写阈值"
            assert "旧料可用" in (executed["executeNote"] or "")

            new_bom = await api.ok("GET", f"/api/v1/boms/{executed['newBomId']}")
            assert new_bom["lines"][0]["materialId"] == new_material["id"]
            assert float(new_bom["lines"][0]["qty"]) == 5.0

            impacts = await api.ok("GET", f"/api/v1/ecn/{executed['id']}/impacts")
            stock_rows = [i for i in impacts["items"] if i["objectType"] == "STOCK"]
            assert stock_rows, "旧料有库存就必须产生库存影响"
            assert stock_rows[0]["productId"] == component
            assert float(stock_rows[0]["qty"]) == 44.0
            assert impacts["summary"]["hasHighRisk"] is True

    run(scenario())


# --------------------------------------------------------------------------
# 在制工单的影响分级：未开工 NOT_ISSUED / 已开工 ISSUED
def test_wip_work_order_impact_stage():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api, need=5)
            finished, component = ctx["finished"]["id"], ctx["component"]["id"]
            bom = tdb.fetch_one(
                "SELECT id FROM bom WHERE product_id = ? AND is_default = 1 "
                "AND is_deleted = 0", (finished,))["id"]

            wo_draft = await f.make_work_order(api, productId=finished, planQty=10)
            wo_running = await f.make_work_order(api, productId=finished, planQty=6)
            await f.start_work_order(api, wo_running["id"])

            ecn = await _ecn_draft(api, product_id=finished, bom_id=bom)
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "UPDATE", "materialId": component,
                               "oldQty": 5, "newQty": 6})
            await _approve_all(api, ecn["id"])
            analyzed = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/analyze",
                                    json={})
            stages = {item["objectId"]: item["stage"] for item in analyzed["items"]
                      if item["objectType"] == "WORK_ORDER"}
            assert stages[wo_draft["id"]] == "NOT_ISSUED"
            assert stages[wo_running["id"]] == "ISSUED", "已开工 = 已投入，属于已发料影响"

            executed = await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/execute",
                                    json={})
            kept = await api.ok("GET", f"/api/v1/ecn/{executed['id']}/impacts")
            after = {item["objectId"]: item for item in kept["items"]
                     if item["objectType"] == "WORK_ORDER"}
            assert after[wo_running["id"]]["stage"] == "ISSUED"
            assert after[wo_running["id"]]["detail"]["planQty"] == "6.0000"
            assert after[wo_running["id"]]["detail"]["bomPinned"] is True

            verified = await api.ok("POST", f"/api/v1/ecn/{executed['id']}/verify",
                                    json={})
            assert verified["diff"]["added"] == 0, "执行前后工单集合未变"
            assert verified["diff"]["changed"] == 0

    run(scenario())


# --------------------------------------------------------------------------
# 已知缺口 D-8：纯工艺变更明细无法录入（UPDATE/DELETE 强制 materialId）
@pytest.mark.xfail(
    strict=True,
    reason=("D-8 工艺变更明细强制原物料，纯工艺改序录不进去；"
            "修好后本用例会 xpass 并让门禁失败，届时请同步更新 docs/21 缺陷台账"),
)
def test_pure_route_line_without_material():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api, need=5, steps=2)
            finished = ctx["finished"]["id"]
            detail = await api.ok("GET", f"/api/v1/routes/{ctx['route']['id']}")
            bom = tdb.fetch_one(
                "SELECT id FROM bom WHERE product_id = ? AND is_default = 1 "
                "AND is_deleted = 0", (finished,))["id"]
            ecn = await _ecn_draft(api, product_id=finished, bom_id=bom,
                                   changeType="ROUTE",
                                   routeId=ctx["route"]["id"])
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "UPDATE",
                               "oldProcessId": detail["steps"][0]["processId"],
                               "newProcessId": detail["steps"][1]["processId"]})

    run(scenario())


# --------------------------------------------------------------------------
# 负向 4：跨租户不能看/执行别人的变更单
def test_cross_tenant_ecn_blocked(second_tenant: dict) -> None:
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            other = await api_second_tenant(client)
            ctx = await factory(api, need=5)
            finished, component = ctx["finished"]["id"], ctx["component"]["id"]
            bom = tdb.fetch_one(
                "SELECT id FROM bom WHERE product_id = ? AND is_default = 1 "
                "AND is_deleted = 0", (finished,))["id"]

            ecn = await _ecn_draft(api, product_id=finished, bom_id=bom)
            await api.ok("POST", f"/api/v1/ecn/{ecn['id']}/lines",
                         json={"action": "UPDATE", "materialId": component,
                               "oldQty": 5, "newQty": 8})
            await _approve_all(api, ecn["id"])

            await other.fail("GET", f"/api/v1/ecn/{ecn['id']}", code=NOT_FOUND)
            await other.fail("POST", f"/api/v1/ecn/{ecn['id']}/execute",
                             code=NOT_FOUND, json={})
            assert tdb.scalar("SELECT status FROM ecn_doc WHERE id = ?",
                              (ecn["id"],)) == "APPROVED"
            assert await _bom_count(finished) == 1

    run(scenario())
