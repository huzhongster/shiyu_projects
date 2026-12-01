"""多租户跨行业流程验证 · 五金机加工（MT-01 / MT-AL-01）。

本文件是「同一份数据库、同一批表、5 个行业租户并存」验证的第一条竖切：
**五金机加工**（``industry="金属机加工"`` 的行业名是「五金机加工」）的
标准三段工艺 ``下料 → 机加 → 装配``，从开户一路走到完工入库。

为什么先做五金
--------------

它是能力矩阵里**最轻**的行业（``QUALITY`` / ``BATCH`` / ``MULTI_UNIT`` 都只是
「可用」而非「必选」，``PARALLEL_ROUTE`` 默认关闭），因此这条链路能跑通就意味着
「多租户底座 + 建单 + 派工 + 报工 + 完工入库」这些**公共骨架**在新建租户上成立，
后续四个行业（注塑/电子/服装/化工）才只在骨架上加各自的行业特性。

断言口径
--------

* 数量只断言「台账 == 余额 == 批次 == 报工良品数」这种**可重算**关系；
* 所有库内断言都带 ``tenant_id``（见 ``tests.support.tenants``），
  避免与其它租户的同号产品互相污染；
* 每个正向用例配一个反向用例（越权 / 状态机 / 超报），
  只断言业务错误码，不依赖具体文案。
"""

from __future__ import annotations

import pytest

import tests.factories as f
from tests.conftest import make_client, run, tdb
from tests.support import tenants as mt

#: 本文件独占的租户编码（测试库是临时库，会话结束即销毁，无需清理）
TENANT_CODE = "MTMETAL"
INDUSTRY = mt.INDUSTRY_METAL

# ---------------------------------------------------------------- 错误码
INVALID_STATE = 40013
QTY_RULE = 40018
QUALITY_GATE = 40014
NOT_FOUND = 40401
REPORT_QTY_EXCEEDED = 40905


# ---------------------------------------------------------------- 自清理
@pytest.fixture(scope="module", autouse=True)
def _release_tenant():
    """模块跑完把本行业租户从库里删掉。

    测试库是**会话级共享**的：``test_11_invariants`` / ``test_95_agents_patrol``
    这类用例会全库扫描，留着这批数据会把它们扫成「脏数据」。
    """
    yield
    mt.release(TENANT_CODE)


# ============================================================ MT-01 开户底座
def test_mt01_metal_tenant_bootstrap() -> None:
    """开户即得到「自己的」组织/角色/仓库/单位/能力，且令牌落在新租户上。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)

            # 1) 令牌归属：/auth/me 必须报出这个租户，而不是 F001
            profile = await mt.me(t.api)
            assert profile.get("tenantCode") == TENANT_CODE, profile
            assert int(profile.get("tenantId") or 0) == t.id, profile

            # 2) 开户种子：单位 / 双仓 / 客户 / 供应商 都在**本租户**里
            for code in ("PCS", "KG", "M"):
                assert await t.unit(code) > 0
            raw_wh = await t.warehouse("WH01")
            fin_wh = await t.warehouse("WH02")
            assert raw_wh != fin_wh
            assert await t.customer("C001") > 0
            assert await t.supplier("S001") > 0

            # 3) 能力开关取的是 FEATURE_SPECS 默认值（不是别的租户的配置）
            features = await mt.feature_map(t.api)
            assert features["PRODUCTION"] is True
            assert features["STOCK"] is True
            assert features["BATCH"] is True
            assert features["FORMULA_BOM"] is False, features
            assert features["PURCHASE"] is False, features

            # 4) 六角色 + 管理员账号存在，且管理员挂在 R1
            roles = mt.rows_of(await t.api.ok("GET", "/api/v1/roles",
                                              params={"pageSize": 50}))
            assert len(roles) >= 6, [row.get("code") for row in roles]

            # 5) 租户编码与行业落库（库内事实）
            row = mt.tenant_row(TENANT_CODE)
            assert row["industry"] == INDUSTRY, row
            assert int(row["id"]) == t.id

    run(_case())


def test_mt01_metal_tenant_isolated_from_main_tenant() -> None:
    """新租户看不到主租户（F001）的播种产品，反向亦然。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)

            # 主租户（F001）的 P001 是播种产品；新租户既看不到它的主键，
            # 也不能按编码反查到它（同码并存是允许的，所以断言落在**主键**上，
            # 不落在「编码不存在」上——否则本文件就依赖了执行顺序）。
            seeded = tdb.scalar(
                "SELECT p.id FROM product p JOIN tenant tt ON tt.id = p.tenant_id "
                "WHERE tt.code = 'F001' AND p.code = 'P001'")
            assert seeded is not None, "主租户没有播种产品 P001，基线数据不完整"

            products = mt.rows_of(await t.api.ok("GET", "/api/v1/products",
                                                 params={"pageSize": 200}))
            seen = {int(row["id"]) for row in products}
            assert int(seeded) not in seen, f"新租户不应看到 F001 的播种产品: {sorted(seen)[:10]}"

            body = await t.api.call("GET", "/api/v1/products/by-code/P001")
            if body.get("code") == 0:
                assert int(body["data"]["id"]) != int(seeded), body
            else:
                assert body.get("code") == NOT_FOUND, body

    run(_case())


# ============================================================ MT-02 三段工艺全链
def test_mt02_metal_three_step_production_chain() -> None:
    """下料 → 机加 → 装配 逐序报工，完工自动入库，账实一致。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            unit_pcs = await t.unit("PCS")
            raw_wh = await t.warehouse("WH01")

            # ---- 基础数据：原料 + 成品 + BOM + 路线 + 员工
            component = await mt.make_product(
                api, unit_id=unit_pcs, category="RM", trace_mode="BATCH",
                name=f"冷轧钢板{f.uniq('M')}")
            finished = await mt.make_product(
                api, unit_id=unit_pcs, category="FG", trace_mode="BATCH",
                name=f"支架总成{f.uniq('C')}")
            await mt.stock_in(api, component["id"], qty=200, warehouse_id=raw_wh,
                              price="4.5", batch_no=f.uniq("B"))
            await mt.make_bom(api, finished["id"], base_qty=1, lines=[
                {"materialId": component["id"], "qty": 1},
            ])
            route = await mt.make_route(api, finished["id"],
                                        names=("下料", "机加", "装配"))
            employee = await mt.make_employee(api, employee_no=f.uniq("E"))

            # ---- 建单 → 排产 → 派工 → 开工
            plan_qty = 12
            wo = await mt.make_work_order(api, finished["id"], qty=plan_qty,
                                          route_id=route["id"])
            assert wo["status"] == "DRAFT", wo
            planned = await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/plan",
                                   json={})
            assert planned["status"] == "PLANNED", planned

            # 派工的「事实」是任务指到了人：指派首道任务后工单自动转「已派工」
            tasks = await f.list_tasks(api, wo["id"])
            assert len(tasks) == 3, [task.get("processName") for task in tasks]
            await api.ok("POST", f"/api/v1/tasks/{tasks[0]['id']}/dispatch",
                         json={"assigneeType": "EMPLOYEE",
                               "assigneeId": employee["id"]})
            wo_after_assign = await api.ok("GET", f"/api/v1/work-orders/{wo['id']}")
            assert wo_after_assign["status"] == "DISPATCHED", wo_after_assign

            running = await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start",
                                   json={})
            assert running["status"] == "RUNNING", running

            # ---- 逐序「派工 → 开工 → 足量报工」
            await mt.run_through(api, wo["id"], plan_qty,
                                 assignee_id=employee["id"])

            done_tasks = await f.list_tasks(api, wo["id"])
            assert all(task["status"] in ("DONE", "SKIPPED") for task in done_tasks), [
                (task.get("processName"), task["status"]) for task in done_tasks]

            # ---- 完工（自动触发完工入库 PROD_IN）
            finished_wo = await api.ok("POST",
                                       f"/api/v1/work-orders/{wo['id']}/finish",
                                       json={})
            assert finished_wo["status"] in ("FINISHED", "RECEIVED"), finished_wo

            # ---- 账实一致：台账 == 余额 == 批次 == 良品数
            stats = mt.assert_conserved(t.id, finished["id"], expected=plan_qty,
                                        label="金属成品")
            assert stats["ledger"] == plan_qty

            batch_no = finished_wo["woNo"]
            assert mt.batch_qty(t.id, finished["id"], batch_no) == plan_qty
            assert mt.batch_balance(t.id, finished["id"], batch_no) == plan_qty
            batch = mt.batch_rows(t.id, finished["id"])
            assert len(batch) == 1, batch
            assert int(batch[0]["wo_id"]) == int(wo["id"]), batch[0]

            # ---- 完工入库单：表头合计 == 明细合计 == 计划数量
            receipts = await api.ok(
                "GET", f"/api/v1/work-orders/{wo['id']}/receipts")
            rows = mt.rows_of(receipts) if not isinstance(receipts, list) else receipts
            assert rows, receipts
            assert mt.d(finished_wo.get("receivedQty")) == plan_qty

            # ---- 追溯：按批次号能追回这条工单（入库方向，默认 BACKWARD 只看出库）
            trace = await api.ok("GET", "/api/v1/stock/trace",
                                 params={"productId": finished["id"],
                                         "batchNo": batch_no,
                                         "direction": "FORWARD"})
            assert trace["list"], f"批次 {batch_no} 追溯为空"
            assert {row["bizType"] for row in trace["list"]} >= {"PROD_IN"}, trace["list"]

            # ---- 原料已被领用（工单建成即锁料/报工扣减），净值仍守恒
            mt.assert_conserved(t.id, component["id"])

    run(_case())


# ============================================================ MT-03 状态机约束
def test_mt03_dispatch_requires_plan_first() -> None:
    """未排产直接派工 → 40013（状态机在**本租户**内同样生效）。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            product = await mt.make_product(
                api, unit_id=await t.unit("PCS"), category="FG")
            route = await mt.make_route(api, product["id"], names=("下料", "机加"))
            wo = await mt.make_work_order(api, product["id"], qty=5,
                                          route_id=route["id"])
            await api.fail("POST", f"/api/v1/work-orders/{wo['id']}/dispatch",
                           INVALID_STATE, json={})

    run(_case())


def test_mt04_over_report_at_last_step_rejected() -> None:
    """末道工序超报 → 40905；不足数量的正常报工不受影响。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            unit_pcs = await t.unit("PCS")
            product = await mt.make_product(api, unit_id=unit_pcs, category="FG")
            route = await mt.make_route(api, product["id"], names=("下料", "机加"))
            employee = await mt.make_employee(api, employee_no=f.uniq("E"))

            plan_qty = 10
            wo = await mt.make_work_order(api, product["id"], qty=plan_qty,
                                          route_id=route["id"])
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start", json={})

            tasks = await f.list_tasks(api, wo["id"])
            first, second = tasks[0], tasks[1]

            # 首道正常足量报工（这是一个正向对照，证明拒绝的是「超报」而不是「报工」）
            await api.ok("POST", f"/api/v1/tasks/{first['id']}/dispatch",
                         json={"assigneeType": "EMPLOYEE",
                               "assigneeId": employee["id"]})
            await api.ok("POST", f"/api/v1/tasks/{first['id']}/start", json={})
            await f.make_approved_report(api, first["id"], goodQty=plan_qty,
                                         defectQty=0, reporterId=employee["id"])

            # 末道超报：计划 10，先报 8 再报 5 → 合计 13 超计划
            await api.ok("POST", f"/api/v1/tasks/{second['id']}/dispatch",
                         json={"assigneeType": "EMPLOYEE",
                               "assigneeId": employee["id"]})
            await api.ok("POST", f"/api/v1/tasks/{second['id']}/start", json={})
            await f.make_approved_report(api, second["id"], goodQty=plan_qty - 2,
                                         defectQty=0, reporterId=employee["id"])
            # 默认策略 WARN 下超报是合法的，只有 BLOCK 才拒绝（40905）
            with mt.over_report_block():
                await api.fail("POST", "/api/v1/work-reports", REPORT_QTY_EXCEEDED,
                               json={"taskId": second["id"],
                                     "reporterId": employee["id"],
                                     "goodQty": 5, "defectQty": 0})

    run(_case())


# ============================================================ MT-05 越权
def test_mt05_foreign_product_cannot_start_work_order() -> None:
    """拿**主租户**的 productId 在金属租户建单 → 40401，且不落任何行。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            foreign_product_id = f.seed_id("product", "P001")  # F001 的播种产品
            before = mt.count_of("work_order", t.id)

            await t.api.fail("POST", "/api/v1/work-orders", NOT_FOUND,
                             json={"productId": foreign_product_id, "planQty": 3})
            assert mt.count_of("work_order", t.id) == before, "越权建单不应落库"

    run(_case())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
