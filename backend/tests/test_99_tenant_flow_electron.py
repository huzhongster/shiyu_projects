"""多租户跨行业流程验证 · 电子装配（MT-03 系列）。

电子装配在能力矩阵里是最「重」的行业：``SERIAL`` + ``BATCH`` 都是**行业必选**，
因此它是验证「单件序列号贯穿入库 → 追溯 → 出库」的最佳载体。

本文件验证三件事：

1. ``serialNos`` 落库后产生 ``serial_no`` 明细行，状态随出入库流转
   （``IN_STOCK`` → ``OUT_STOCK``），且结存数量 == 序列号件数；
2. 能力开关是**租户级**的：把 ``SERIAL`` 关掉后带序列号的入库被 40307 拒绝，
   不带序列号的普通入库不受影响（说明拦截点在能力校验，不是单据校验）；
3. 返工闭环（建单 → 开工 → 完工 → 回填报工）在**新租户**同样成立，
   并且返工单严格按 ``tenant_id`` 隔离 —— 同行业的另一个租户读不到。
"""

from __future__ import annotations

import pytest

import tests.factories as f
from tests.conftest import make_client, run, tdb
from tests.support import chain as ch
from tests.support import tenants as mt

TENANT_CODE = "MTELECTRON"
PEER_TENANT_CODE = "MTELECTRONB"   # 同行业第二个租户，用于隔离断言
INDUSTRY = mt.INDUSTRY_ELECTRON

# ---------------------------------------------------------------- 错误码
FEATURE_DISABLED = 40307
NOT_FOUND = 40401
INVALID_STATE = 40013


# ---------------------------------------------------------------- 自清理
@pytest.fixture(scope="module", autouse=True)
def _release_tenant():
    """模块跑完把本行业两个租户从库里删掉（会话级共享库，见 test_97 同名夹具）。"""
    yield
    mt.release(TENANT_CODE, PEER_TENANT_CODE)


# ============================================================ MT-10 序列号
def test_mt10_electron_serial_inbound_trace_and_outbound() -> None:
    """序列号入库 → 件件可查 → 出库改状态 → 账实一致。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            unit = await t.unit("PCS")
            warehouse = await t.warehouse("WH01")

            product = await mt.make_product(api, unit_id=unit, category="FINISHED",
                                            traceMode="SERIAL",
                                            name=f"电控主板{f.uniq('C')}")
            row = mt.table_rows("product", t.id, "id = ?", (product["id"],))[0]
            assert row["trace_mode"] == "SERIAL", row

            serials = [f.uniq("SN") for _ in range(3)]
            await mt.stock_in(api, product["id"], qty=3, warehouse_id=warehouse,
                              price="88", serial_nos=serials)

            # 1) 三件货 → 三条序列号明细，都在本租户、本仓库、在库
            serial_rows = mt.serial_rows(t.id, product["id"])
            assert len(serial_rows) == 3, serial_rows
            assert {item["serial_no"] for item in serial_rows} == set(serials)
            assert all(item["status"] == "IN_STOCK" for item in serial_rows), serial_rows
            assert all(int(item["warehouse_id"]) == warehouse for item in serial_rows)
            assert all(int(item["tenant_id"]) == t.id for item in serial_rows), "序列号必须带本租户"

            # 2) 结存 == 件数 == 台账
            mt.assert_conserved(t.id, product["id"], expected=3, label="电控主板")

            # 3) 单件追溯：默认 BACKWARD 只看出库，入库用 FORWARD
            trace = await api.ok("GET", "/api/v1/stock/trace",
                                 params={"productId": product["id"],
                                         "serialNo": serials[0],
                                         "direction": "FORWARD"})
            assert trace["serialNo"] == serials[0], trace
            assert trace["list"], "入库方向追溯不应为空"

            # 4) 出库一件 → 该序列号转 OUT_STOCK，结存 2
            await api.ok("POST", "/api/v1/stock/orders?confirm=true", json={
                "orderType": "OUT", "warehouseId": warehouse,
                "lines": [{"productId": product["id"], "qty": 1,
                           "serialNos": [serials[0]]}],
            })
            assert mt.serial_row_of(t.id, serials[0])["status"] == "OUT_STOCK"
            assert mt.serial_row_of(t.id, serials[1])["status"] == "IN_STOCK"
            mt.assert_conserved(t.id, product["id"], expected=2, label="电控主板")

            backward = await api.ok("GET", "/api/v1/stock/trace",
                                    params={"productId": product["id"],
                                            "serialNo": serials[0]})
            assert backward["list"], "出库方向追溯应有记录"

    run(_case())


# ============================================================ MT-11 能力开关
def test_mt11_electron_disabling_serial_blocks_serial_inbound_only() -> None:
    """``SERIAL`` 关掉后：带序列号入库 40307，普通入库照旧。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            unit = await t.unit("PCS")
            warehouse = await t.warehouse("WH01")
            product = await mt.make_product(api, unit_id=unit, category="FINISHED")

            try:
                await api.ok("PUT", "/api/v1/tenant/features/SERIAL", json={
                    "enabled": False, "ticketNo": f.uniq("T"),
                    "reason": "多租户验证：临时关闭序列号能力",
                })
                assert (await mt.feature_map(api))["SERIAL"] is False

                await api.fail("POST", "/api/v1/stock/orders?confirm=true",
                               FEATURE_DISABLED, json={
                                   "orderType": "IN", "warehouseId": warehouse,
                                   "lines": [{"productId": product["id"], "qty": 1,
                                              "serialNos": [f.uniq("SN")]}],
                               })
                # 不带序列号的入库不受影响（拦截点在能力校验）
                await mt.stock_in(api, product["id"], qty=1,
                                  warehouse_id=warehouse, price="1")
                mt.assert_conserved(t.id, product["id"], expected=1, label="无序列号入库")
            finally:
                await mt.ensure_features(api, SERIAL=True)
            assert (await mt.feature_map(api))["SERIAL"] is True

            # 能力恢复后可以带序列号入库
            await mt.stock_in(api, product["id"], qty=2, warehouse_id=warehouse,
                              price="1", serial_nos=[f.uniq("SN"), f.uniq("SN")])
            mt.assert_conserved(t.id, product["id"], expected=3, label="恢复序列号入库")

    run(_case())


# ============================================================ MT-12 返工闭环
def test_mt12_electron_rework_roundtrip_and_tenant_isolation() -> None:
    """返工「建单 → 开工 → 完工 → 回填报工」跑通；同行业另一个租户读不到。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            unit = await t.unit("PCS")

            product = await mt.make_product(api, unit_id=unit, category="FINISHED",
                                            name=f"电源板{f.uniq('C')}")
            route = await mt.make_route(api, product["id"], names=("贴片", "回流焊"))
            employee = await mt.make_employee(api, employee_no=f.uniq("E"))

            wo = await mt.make_work_order(api, product["id"], qty=6,
                                          route_id=route["id"])
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start", json={})
            task = (await f.list_tasks(api, wo["id"]))[0]
            await api.ok("POST", f"/api/v1/tasks/{task['id']}/dispatch",
                         json={"assigneeType": "EMPLOYEE",
                               "assigneeId": employee["id"]})

            # ---- 返工单：必须挂工序任务，否则无法回填报工
            rework = await ch.rework_order(
                api, wo=wo, productId=product["id"], task_id=task["id"], qty=2,
                defectItemName="虚焊", processName="回流焊",
                assigneeEmployeeId=employee["id"], reason="多租户返工验证")
            assert rework["status"] == "PENDING", rework
            assert str(rework["rwNo"]), rework

            # 未完工不能回填（40013）
            await api.fail("POST", f"/api/v1/quality/reworks/{rework['id']}/backfill",
                           INVALID_STATE, json={})

            result = await ch.rework_roundtrip(api, rework["id"], done_qty=2,
                                               scrap_qty=0, hours=1.5, cost=30)
            finished = result["finished"]
            assert finished["status"] == "COMPLETED", finished
            assert mt.d(finished["doneQty"]) == mt.d(2), finished
            assert mt.d(finished["scrapQty"]) == mt.d(0), finished

            # 回填产生一条 source=REWORK 且不计入产出的报工单
            # 注意 ``backfill`` 的返回值是**返工单详情**再挂上 reportId/reportNo，
            # 不能拿它的 id 当报工单主键（两者是不同的表）
            backfill_id = int(result["backfill"]["reportId"])
            report = tdb.fetch_one(
                "SELECT * FROM work_report WHERE id = ? AND tenant_id = ?",
                (backfill_id, t.id))
            assert report is not None, "回填报工必须落在本租户"
            assert report["report_no"] == result["backfill"]["reportNo"], report
            assert report["source"] == "REWORK", report
            assert int(report["is_counted"]) == 0, report

            # 同一张返工单不能回填两次
            await api.fail("POST", f"/api/v1/quality/reworks/{rework['id']}/backfill",
                           INVALID_STATE, json={})

            # ---- 隔离：同行业第二个租户也有返工单，但本租户看不到
            peer = await mt.scene(client, industry=INDUSTRY,
                                  tenant_code=PEER_TENANT_CODE)
            peer_product = await mt.make_product(peer.api,
                                                 unit_id=await peer.unit("PCS"))
            peer_rework = await ch.rework_order(
                peer.api, productId=peer_product["id"], qty=1,
                defectItemName="虚焊", processName="回流焊")
            assert peer_rework["status"] == "PENDING", peer_rework

            await api.fail("GET", f"/api/v1/quality/reworks/{peer_rework['id']}",
                           NOT_FOUND)
            await api.fail("PUT", f"/api/v1/quality/reworks/{peer_rework['id']}",
                           NOT_FOUND, json={"reason": "越权修改"})
            await api.fail("POST",
                           f"/api/v1/quality/reworks/{peer_rework['id']}/start",
                           NOT_FOUND, json={})
            # 反向：对方读得到自己的
            mine = await peer.api.ok("GET",
                                     f"/api/v1/quality/reworks/{peer_rework['id']}")
            assert int(mine["id"]) == int(peer_rework["id"]), mine

            # 列表口径也隔离：本租户列表里没有对方的返工单
            listed = await api.ok("GET", "/api/v1/quality/reworks",
                                  params={"pageSize": 200})
            ids = {int(item["id"]) for item in mt.rows_of(listed)}
            assert int(rework["id"]) in ids, "自己的返工单必须在列表里"
            assert int(peer_rework["id"]) not in ids, "对方租户的返工单不应出现"

    run(_case())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
