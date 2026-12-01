"""多租户跨行业流程验证 · 服装纺织（MT-04 系列）。

服装是能力矩阵里唯一「重工艺编排、轻质量追溯」的行业：``REPORT`` 必选，
``QUALITY`` / ``BATCH`` 都不要求，而 ``PARALLEL_ROUTE`` 与 ``PAY_DSL``（计件工资）
是它的主场。因此本文件不重复验证建单/报工这些公共骨架，而是挑三件服装特有的事：

1. **并行 + 汇合工序**：``s1 → (s2 ‖ s3) → s4``，末道唯一（``mainLastKey=s4``），
   且 ``PARALLEL_ROUTE`` 关掉时不允许保存这种路线（40307）；
2. **委外收发**：把一道工序整包给供应商，发出 → 回厂 → 齐套，走的是
   ``outsource`` 状态机（``SENT → FULL``），并与工序任务的 ``outsourceStatus`` 联动；
3. **计件工资**：绑定计件方案的员工报工后，报工单自带单价与金额，
   月度重算把这些报工汇总成 ``wage_detail``（工资归集同样按 ``tenant_id`` 隔离）。
"""

from __future__ import annotations

import datetime as dt

import pytest

import tests.factories as f
from tests.conftest import make_client, run, tdb
from tests.support import chain as ch
from tests.support import tenants as mt

TENANT_CODE = "MTGARMENT"
INDUSTRY = mt.INDUSTRY_GARMENT

# ---------------------------------------------------------------- 错误码
FEATURE_DISABLED = 40307
QTY_RULE = 40018


# ---------------------------------------------------------------- 自清理
@pytest.fixture(scope="module", autouse=True)
def _release_tenant():
    """模块跑完把本行业租户从库里删掉（会话级共享库，见 test_97 同名夹具）。"""
    yield
    mt.release(TENANT_CODE)


# ============================================================ MT-13 并行路线
def test_mt13_garment_parallel_merge_route_runs_through() -> None:
    """并行分支 + 汇合末道：四道工序跑完，完工入库数量守恒。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            unit = await t.unit("PCS")

            product = await mt.make_product(api, unit_id=unit, category="FINISHED",
                                            name=f"衬衫{f.uniq('C')}")
            names = ("裁剪", "缝制A", "缝制B", "整烫包装")
            steps = [
                {"stepKey": "s1", "seq": 1, "processId": None},
                {"stepKey": "s2", "seq": 2, "processId": None,
                 "preKeys": ["s1"], "relType": "PARALLEL"},
                {"stepKey": "s3", "seq": 3, "processId": None,
                 "preKeys": ["s1"], "relType": "PARALLEL"},
                {"stepKey": "s4", "seq": 4, "processId": None,
                 "preKeys": ["s2", "s3"], "relType": "MERGE"},
            ]
            for index, step in enumerate(steps):
                step["processId"] = (await mt.make_process(api, name=names[index]))["id"]
                step["planFactor"] = "1"

            # 1) 能力关闭时不允许保存并行路线
            payload = {"code": f.uniq("RT"), "name": "并行整烫路线",
                       "productId": product["id"], "steps": steps,
                       "mainLastKey": "s4"}
            try:
                await api.ok("PUT", "/api/v1/tenant/features/PARALLEL_ROUTE",
                             json={"enabled": False, "ticketNo": f.uniq("T"),
                                   "reason": "多租户验证：临时关闭并行路线"})
                await api.fail("POST", "/api/v1/routes", FEATURE_DISABLED,
                               json=payload)
            finally:
                await mt.ensure_features(api, PARALLEL_ROUTE=True)

            # 2) 打开后保存成功：图非线形、汇合边 4 条、末道唯一
            route = await api.ok("POST", "/api/v1/routes", json=payload)
            graph = route["graph"]
            assert graph["linear"] is False, graph
            assert graph["edges"] == 4, graph
            assert graph["lastKeys"] == ["s4"], graph
            assert graph["mainLastKey"] == "s4", graph

            # 3) 生产：四道工序全部跑完（s2/s3 并行分支都会被解锁）
            employee = await mt.make_employee(api, employee_no=f.uniq("E"))
            plan_qty = 12
            wo = await mt.make_work_order(api, product["id"], qty=plan_qty,
                                          route_id=route["id"])
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/plan", json={})
            tasks = await f.list_tasks(api, wo["id"])
            assert len(tasks) == 4, [task.get("processName") for task in tasks]
            await api.ok("POST", f"/api/v1/tasks/{tasks[0]['id']}/dispatch",
                         json={"assigneeType": "EMPLOYEE",
                               "assigneeId": employee["id"]})
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start", json={})
            await mt.run_through(api, wo["id"], plan_qty, assignee_id=employee["id"])

            done = await f.list_tasks(api, wo["id"])
            assert all(task["status"] in ("DONE", "SKIPPED") for task in done), [
                (task.get("processName"), task["status"]) for task in done]

            finished = await api.ok("POST",
                                    f"/api/v1/work-orders/{wo['id']}/finish",
                                    json={})
            assert finished["status"] in ("FINISHED", "RECEIVED"), finished
            mt.assert_conserved(t.id, product["id"], expected=plan_qty, label="衬衫")

    run(_case())


# ============================================================ MT-14 委外收发
def test_mt14_garment_outsource_send_and_receive_full() -> None:
    """工序整包委外：发出 → 回厂数量不足转 PARTIAL → 补齐转 FULL。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            unit = await t.unit("PCS")
            supplier_id = await t.supplier("S001")

            product = await mt.make_product(api, unit_id=unit, category="FINISHED",
                                            name=f"针织衫{f.uniq('C')}")
            route = await mt.make_route(api, product["id"], names=("编织", "染色"))
            employee = await mt.make_employee(api, employee_no=f.uniq("E"))
            wo = await mt.make_work_order(api, product["id"], qty=10,
                                          route_id=route["id"])
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start", json={})
            task = (await f.list_tasks(api, wo["id"]))[0]
            await api.ok("POST", f"/api/v1/tasks/{task['id']}/dispatch",
                         json={"assigneeType": "EMPLOYEE",
                               "assigneeId": employee["id"]})

            order = await ch.outsource_order(
                api, task_id=task["id"], supplier_id=supplier_id, qty=6,
                unit_price=12)
            assert order["status"] == "DRAFT", order
            assert mt.d(order["amount"]) == mt.d(72), order      # 6 × 12

            sent = await api.ok("POST",
                                f"/api/v1/outsource-orders/{order['id']}/send",
                                json={})
            assert sent["status"] == "SENT", sent

            # 回厂 4 件 → 部分回厂
            partial = await api.ok("POST",
                                   f"/api/v1/outsource-orders/{order['id']}/receive",
                                   json={"qty": 4})
            assert partial["status"] == "PARTIAL", partial
            assert mt.d(partial["returnedQty"]) == mt.d(4), partial

            # 再回厂 2 件 → 齐套（FULL 事件的落点是 RETURNED）
            full = await api.ok("POST",
                                f"/api/v1/outsource-orders/{order['id']}/receive",
                                json={"qty": 2})
            assert full["status"] == "RETURNED", full
            assert mt.d(full["returnedQty"]) == mt.d(6), full

            # 已齐套不能再回厂（状态机 40013）
            await api.fail("POST", f"/api/v1/outsource-orders/{order['id']}/receive",
                           40013, json={"qty": 1})

            # 工序任务的委外状态跟着单据走
            task_after = (await f.list_tasks(api, wo["id"]))[0]
            assert task_after.get("outsourceStatus") == "RETURNED", task_after

    run(_case())


# ============================================================ MT-15 计件工资
def test_mt15_garment_piece_wage_and_monthly_recalc() -> None:
    """计件方案绑到员工 → 报工自带单价金额 → 月度重算汇总到 ``wage_detail``。"""

    async def _case() -> None:
        async with make_client() as client:
            t = await mt.scene(client, industry=INDUSTRY, tenant_code=TENANT_CODE)
            api = t.api
            unit = await t.unit("PCS")
            month = dt.date.today().strftime("%Y-%m")

            scheme = await mt.make_pay_scheme(api, unitPrice="1.5000", metric="QTY",
                                              template="PIECE", name=f"计件方案{f.uniq('W')}")
            employee = await mt.make_employee(api, employee_no=f.uniq("E"),
                                              pay_scheme_id=scheme["id"])
            product = await mt.make_product(api, unit_id=unit, category="FINISHED",
                                            name=f"连衣裙{f.uniq('C')}")
            route = await mt.make_route(api, product["id"], names=("车缝",))

            wo = await mt.make_work_order(api, product["id"], qty=10,
                                          route_id=route["id"])
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start", json={})
            task = (await f.list_tasks(api, wo["id"]))[0]

            # 1) 报工单自带单价与金额：10 件 × 1.5 = 15
            report = await f.make_report(api, task["id"],
                                         reporterId=employee["id"], goodQty=10)
            assert int(report["reporterId"]) == int(employee["id"]), report
            assert report.get("pricingType") == "PIECE", report
            assert mt.d(report["unitPrice"]) == mt.d("1.5"), report
            assert mt.d(report["wageAmount"]) == mt.d(15), report
            assert int(report["priceMissing"]) == 0, report

            # 2) 月度重算 → 生成工资明细
            recalc = await api.ok("POST", "/api/v1/wage/recalc",
                                  json={"month": month})
            assert int(recalc["syncedReports"]) >= 1, recalc

            detail = await api.ok("GET", f"/api/v1/wage/employees/{employee['id']}",
                                  params={"month": month})
            daily = mt.rows_of(detail)
            assert daily, detail
            mine = [row for row in daily if int(row.get("employeeId") or 0)
                    == int(employee["id"])]
            assert mine, daily
            assert mt.d(mine[0]["pieceQty"]) == mt.d(10), mine[0]
            assert mt.d(mine[0]["pieceAmount"]) == mt.d(15), mine[0]

            # 3) 工资归集也带租户：本租户员工的工资明细不会落到别的 tenant_id 下
            leaked = tdb.scalar(
                "SELECT COUNT(*) FROM wage_detail w JOIN employee e "
                "ON e.id = w.employee_id WHERE e.tenant_id = ? AND w.tenant_id <> ?",
                (t.id, t.id), 0)
            assert int(leaked) == 0, f"{leaked} 条工资明细的 tenant_id 与员工不一致"

    run(_case())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
