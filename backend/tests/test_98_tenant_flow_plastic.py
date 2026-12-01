"""多租户跨行业流程验证 · 注塑（MT-02 系列）。

注塑行业的差异化特征（见 ``app/cli.py::INDUSTRY_MATRIX``）：

* ``QUALITY`` / ``BATCH`` 是**行业必选**能力 —— 关掉它们必须带工单号；
* ``FORMULA_BOM``（配方 BOM，按「每 100 份配比」记料）是**可用但默认关闭**的能力；
* 领料需求按配方**爆炸**成具体数量，缺口拦在「领料」这一环，而不是报工。

因此本文件验证的四件事都在公共骨架之外、注塑才有的路径上：

1. 能力开关是**租户级**状态（同一份表里 A 租户开、B 租户关互不影响）；
2. 配方 BOM 的 ``baseQty`` 参与需求量计算（计划 200 / 配方 100 → 系数 2）；
3. 库存不足时领料整体失败，且**不留半张单据**；
4. 不良必须落明细（``40019``），不良数不进完工入库量。
"""

from __future__ import annotations

import pytest

import tests.factories as f
from tests.conftest import make_client, run
from tests.support import tenants as mt

TENANT_CODE = "MTPLASTIC"
INDUSTRY = mt.INDUSTRY_PLASTIC

# ---------------------------------------------------------------- 错误码
DEFECT_SUM_MISMATCH = 40019
INSUFFICIENT_STOCK = 40904
RULE_VIOLATION = 40014


# ---------------------------------------------------------------- 自清理
@pytest.fixture(scope="module", autouse=True)
def _release_tenant():
    """模块跑完把本行业租户从库里删掉（测试库会话级共享，见 test_97 同名夹具）。"""
    yield
    mt.release(TENANT_CODE)


# ============================================================ MT-06 能力开关
def test_mt06_plastic_bootstrap_features_and_required_guard() -> None:
    """注塑租户的能力默认值 + 「行业必选能力不可无工单关闭」。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api

            # 1) 默认值来自 FEATURE_SPECS（与行业矩阵解耦：开户不按行业裁剪）
            features = await mt.feature_map(api)
            assert features["QUALITY"] is True, features
            assert features["BATCH"] is True, features
            assert features["FORMULA_BOM"] is False, features
            assert features["PARALLEL_ROUTE"] is True, features

            # 2) 配方 BOM 可开，且依赖的能力自动带开
            opened = await mt.ensure_features(api, FORMULA_BOM=True)
            assert opened["FORMULA_BOM"] is True
            assert opened["MASTER_DATA"] is True

            # 3) 行业必选能力（BATCH）关闭必须带工单号 → 40002 + detail.field
            body = await api.fail("PUT", "/api/v1/tenant/features/BATCH",
                                  mt.MISSING_PARAM, json={"enabled": False})
            assert body["data"]["detail"]["field"] == "ticketNo", body
            assert (await mt.feature_map(api))["BATCH"] is True, "被拒绝的关闭不应生效"

            # 4) 带工单号可以关闭，也能再打开（状态归属本租户）
            try:
                await api.ok("PUT", "/api/v1/tenant/features/BATCH", json={
                    "enabled": False, "ticketNo": f.uniq("T"),
                    "reason": "多租户验证：临时关闭行业必选能力",
                })
                assert (await mt.feature_map(api))["BATCH"] is False
            finally:
                await mt.ensure_features(api, BATCH=True)
            assert (await mt.feature_map(api))["BATCH"] is True

    run(_case())


# ============================================================ MT-07 配方爆炸
def test_mt07_plastic_formula_bom_explodes_by_base_qty() -> None:
    """``baseQty=100`` 的三料配方，计划 200 → 需求量 = 配比 × 2 × (1+损耗)。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            unit = await t.unit("PCS")

            finished = await mt.make_product(api, unit_id=unit, category="FINISHED",
                                             name=f"注塑外壳{f.uniq('P')}")
            materials = [
                await mt.make_product(api, unit_id=unit, category="RAW",
                                      name=f"粒料{i}{f.uniq('M')}")
                for i in range(1, 4)
            ]
            bom = await mt.make_bom(api, finished["id"], base_qty=100, lines=[
                {"materialId": materials[0]["id"], "qty": 60, "lossRate": 0},
                {"materialId": materials[1]["id"], "qty": 30, "lossRate": 0},
                {"materialId": materials[2]["id"], "qty": 10, "lossRate": 0.02},
            ])

            # 计划 200 / 配方 100 → 系数 2
            wo = await mt.make_work_order(api, finished["id"], qty=200,
                                          bomId=bom["id"])
            data = await api.ok("GET", f"/api/v1/work-orders/{wo['id']}/materials")
            items = {int(item["productId"]): item for item in data["items"]}
            assert len(items) == 3, data

            assert mt.d(items[materials[0]["id"]]["requireQty"]) == mt.d(120)   # 60×2
            assert mt.d(items[materials[1]["id"]]["requireQty"]) == mt.d(60)    # 30×2
            assert mt.d(items[materials[2]["id"]]["requireQty"]) == mt.d("20.4")  # 10×2×1.02
            assert mt.d(items[materials[0]["id"]]["qtyPerUnit"]) == mt.d(60)
            assert mt.d(items[materials[2]["id"]]["lossRate"]) == mt.d("0.02")

            summary = data["summary"]
            assert mt.d(summary["requiredTotal"]) == mt.d("200.4"), summary
            assert mt.d(summary["issuedTotal"]) == mt.d(0)
            assert summary["allIssued"] is False
            # 尚未入库，缺料量为全额
            assert mt.d(items[materials[0]["id"]]["remainingQty"]) == mt.d(120)
            assert mt.d(items[materials[0]["id"]]["stockQty"]) == mt.d(0)

    run(_case())


# ============================================================ MT-08 缺料拦截
def test_mt08_plastic_material_shortage_blocks_issue_without_half_doc() -> None:
    """领料时库存不足 → 40904，且不生成半张出库单；备齐后一次领清。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            unit = await t.unit("PCS")
            raw_wh = await t.warehouse("WH01")

            finished = await mt.make_product(api, unit_id=unit, category="FINISHED",
                                             name=f"注塑端盖{f.uniq('P')}")
            a = await mt.make_product(api, unit_id=unit, category="RAW")
            b = await mt.make_product(api, unit_id=unit, category="RAW")
            bom = await mt.make_bom(api, finished["id"], base_qty=1, lines=[
                {"materialId": a["id"], "qty": 3, "lossRate": 0},
                {"materialId": b["id"], "qty": 1, "lossRate": 0},
            ])
            wo = await mt.make_work_order(api, finished["id"], qty=10,
                                          bomId=bom["id"])

            # 只备了 20 份 A（需要 30），B 一份都没有
            await mt.stock_in(api, a["id"], qty=20, warehouse_id=raw_wh, price="3")
            before_orders = mt.count_of("stock_order", t.id)
            await api.fail("POST", f"/api/v1/work-orders/{wo['id']}/issue-material",
                           INSUFFICIENT_STOCK, json={"warehouseId": raw_wh})
            assert mt.count_of("stock_order", t.id) == before_orders, "失败不应留下半张单据"
            assert mt.balance_of(t.id, a["id"]) == mt.d(20), "失败不应扣减库存"

            # 备齐后一次领清
            await mt.stock_in(api, a["id"], qty=10, warehouse_id=raw_wh, price="3")
            await mt.stock_in(api, b["id"], qty=10, warehouse_id=raw_wh, price="2")
            doc = await api.ok("POST",
                               f"/api/v1/work-orders/{wo['id']}/issue-material",
                               json={"warehouseId": raw_wh, "remark": "整单领料"})
            assert doc["orderType"] == "OUT", doc
            assert doc["bizType"] == "WO_ISSUE", doc
            assert doc["status"] == "CONFIRMED", doc

            summary = await api.ok("GET", f"/api/v1/work-orders/{wo['id']}/materials")
            assert summary["summary"]["allIssued"] is True, summary
            assert mt.d(summary["summary"]["issuedTotal"]) == mt.d(40)
            for item in summary["items"]:
                assert mt.d(item["remainingQty"]) == mt.d(0), item

            # 账实一致：A 30-30=0，B 10-10=0
            mt.assert_conserved(t.id, a["id"], expected=0, label="粒料A")
            mt.assert_conserved(t.id, b["id"], expected=0, label="粒料B")

            # 已领齐再领 → 40014（不是缺料，而是没有待领量）
            await api.fail("POST", f"/api/v1/work-orders/{wo['id']}/issue-material",
                           RULE_VIOLATION, json={})

    run(_case())


# ============================================================ MT-09 不良与入库
def test_mt09_plastic_defect_requires_detail_and_short_receipt() -> None:
    """不良数必须落明细；完工入库只计**良品数**，不良不进成品库存。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            unit = await t.unit("PCS")

            product = await mt.make_product(api, unit_id=unit, category="FINISHED",
                                            trace_mode="BATCH",
                                            name=f"注塑盖板{f.uniq('C')}")
            route = await mt.make_route(api, product["id"], names=("注塑",))
            employee = await mt.make_employee(api, employee_no=f.uniq("E"))
            defect_item = await api.ok("POST", "/api/v1/defect-items", json={
                "code": f.uniq("DF"), "name": "飞边", "category": "APPEARANCE",
            })

            plan_qty = 10
            wo = await mt.make_work_order(api, product["id"], qty=plan_qty,
                                          route_id=route["id"])
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start", json={})
            task = (await f.list_tasks(api, wo["id"]))[0]
            await api.ok("POST", f"/api/v1/tasks/{task['id']}/dispatch",
                         json={"assigneeType": "EMPLOYEE",
                               "assigneeId": employee["id"]})
            await api.ok("POST", f"/api/v1/tasks/{task['id']}/start", json={})

            base = {"taskId": task["id"], "reporterId": employee["id"],
                    "goodQty": 9, "defectQty": 1}

            # 1) 有不良数但没明细 → 40019
            await api.fail("POST", "/api/v1/work-reports", DEFECT_SUM_MISMATCH,
                           json=dict(base))
            # 2) 明细合计与不良数不一致 → 40019
            await api.fail("POST", "/api/v1/work-reports", DEFECT_SUM_MISMATCH,
                           json={**base, "defectQty": 2,
                                 "defectItems": [{"defectItemId": defect_item["id"],
                                                  "qty": 1}]})

            # 3) 数量对得上就能落库，且报工数 = 良品 + 不良
            report = await api.ok("POST", "/api/v1/work-reports", json={
                **base, "defectItems": [{"defectItemId": defect_item["id"], "qty": 1}],
            })
            assert mt.d(report["goodQty"]) == mt.d(9), report
            assert mt.d(report["defectQty"]) == mt.d(1), report
            assert mt.d(report["reportQty"]) == mt.d(10), report
            assert report["defectItems"], "不良明细应随报工保存"

            await api.ok("POST", f"/api/v1/work-reports/{report['id']}/submit", json={})
            await api.ok("POST", f"/api/v1/work-reports/{report['id']}/approve", json={})

            # 4) 良品只有 9（计划 10）→ 工序未完成，工单不允许完工（40014 带待办任务）
            body = await api.fail("POST", f"/api/v1/work-orders/{wo['id']}/finish",
                                  RULE_VIOLATION, json={})
            assert body["data"]["detail"]["pendingTaskIds"] == [task["id"]], body

            # 5) 补足 1 件良品后工序完成，可以完工；入库量 = 良品合计 10（不含不良）
            await f.make_approved_report(api, task["id"], goodQty=1, defectQty=0,
                                         reporterId=employee["id"])
            finished_wo = await api.ok("POST",
                                       f"/api/v1/work-orders/{wo['id']}/finish",
                                       json={})
            assert mt.d(finished_wo.get("goodQtyTotal")) == mt.d(plan_qty), finished_wo
            assert mt.d(finished_wo.get("defectQtyTotal")) == mt.d(1), finished_wo
            assert mt.d(finished_wo.get("receivedQty")) == mt.d(plan_qty), finished_wo
            mt.assert_conserved(t.id, product["id"], expected=plan_qty, label="注塑成品")

            batch_no = finished_wo["woNo"]
            assert mt.batch_qty(t.id, product["id"], batch_no) == mt.d(plan_qty)

    run(_case())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
