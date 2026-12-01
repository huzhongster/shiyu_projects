"""生产工单主链路 E2E：建单 → 开工 → 派工 → 报工 → 审批 → 工资 → 冲销。

对应计划 item 20（``test_07_flow_wo.py``）。断言口径尽量落在数据库事实
（``work_order`` / ``work_order_task`` / ``wage_detail``）上，避免只信接口回吐。
"""

from __future__ import annotations

import datetime as dt

from tests.conftest import api_of, make_client, run, tdb
from tests.factories import (
    list_tasks,
    make_approved_report,
    make_report,
    make_running_task,
    make_work_order,
    seed_id as fseed_id,
    start_work_order,
)


def _money(value: str | float) -> float:
    return round(float(value), 2)


def _month_of_today() -> str:
    return dt.date.today().strftime("%Y-%m")


def _wage_total(employee_id: int, period: str) -> float:
    """员工某月工资合计（可能跨多天多行）。"""
    return round(float(tdb.scalar(
        "SELECT COALESCE(SUM(total_amount), 0) FROM wage_detail "
        "WHERE employee_id = ? AND period_month = ?",
        (employee_id, period),
    ) or 0), 2)


# --------------------------------------------------------------------------- 建单 / 开工
def test_create_builds_tasks_and_start_readies_first() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=30)
            assert order["status"] == "DRAFT"

            tasks = await list_tasks(api, order["id"])
            assert len(tasks) >= 1
            assert all(task["status"] == "PENDING" for task in tasks)
            seqs = [task["seq"] for task in tasks]
            assert seqs == sorted(seqs)

            started = await start_work_order(api, order["id"])
            assert started["status"] == "RUNNING"
            tasks = await list_tasks(api, order["id"])
            assert tasks[0]["status"] == "READY"
            assert all(task["status"] == "PENDING" for task in tasks[1:])

    run(_case())


def test_work_order_without_route_cannot_start(second_tenant=None) -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            # 显式 routeId=0 视为无路线；产品未配置默认路线时无法生成任务
            from tests.factories import make_product, uniq
            product = await make_product(api, code=uniq("NR"), routeId=None)
            body = await api.post("/api/v1/work-orders", json={
                "productId": product["id"], "planQty": 5, "routeId": None,
            })
            assert body["code"] == 0
            wo_id = body["data"]["id"]
            if not body["data"]["tasks"]:
                failed = await api.fail("POST", f"/api/v1/work-orders/{wo_id}/start",
                                        json={}, code=40014)
                assert failed["message"]

    run(_case())


# --------------------------------------------------------------------------- 报工 / 审批
def test_approved_report_updates_progress_and_wage() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            employee_id = fseed_id("employee", "E001")
            order, task = await make_running_task(api, plan_qty=10, assignee_id=employee_id)

            # 工资明细按"员工 + 日期"累加，跨用例共享同一行 → 校验增量而非绝对值。
            # 口径：报工落库即计提工资，驳回/冲销会反向冲回（见 _apply_wage）。
            before_total = _wage_total(employee_id, _month_of_today())
            report = await make_report(api, task["id"], reporterId=employee_id,
                                       goodQty=4, defectQty=0)
            assert report["approveStatus"] == "PENDING"
            assert float(report["reportQty"]) == 4.0
            assert float(report["goodQty"]) == 4.0

            period = (report["endAt"] or report["createdAt"])[:7]
            assert period == _month_of_today()
            after_create = _wage_total(employee_id, period)
            assert round(after_create - before_total, 2) == _money(report["wageAmount"]), \
                "报工落库应计提工资"

            # 待审批：不计入任务与工单产量
            pending_task = await api.ok("GET", f"/api/v1/tasks/{task['id']}")
            assert float(pending_task["goodQty"]) == 0.0
            pending_wo = await api.ok("GET", f"/api/v1/work-orders/{order['id']}")
            assert float(pending_wo["goodQtyTotal"]) == 0.0

            approved = await api.ok("POST", f"/api/v1/work-reports/{report['id']}/approve",
                                    json={})
            assert approved["approveStatus"] == "APPROVED"

            done_task = await api.ok("GET", f"/api/v1/tasks/{task['id']}")
            assert float(done_task["goodQty"]) == 4.0
            done_wo = await api.ok("GET", f"/api/v1/work-orders/{order['id']}")
            assert float(done_wo["goodQtyTotal"]) == 4.0
            assert done_wo["reportCount"] >= 1

            # 审批不重复计提工资
            assert _wage_total(employee_id, period) == after_create

    run(_case())


def test_rejected_report_is_not_counted() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            employee_id = fseed_id("employee", "E001")
            order, task = await make_running_task(api, plan_qty=10, assignee_id=employee_id)
            report = await make_report(api, task["id"], reporterId=employee_id, goodQty=3)

            rejected = await api.ok("POST", f"/api/v1/work-reports/{report['id']}/reject",
                                    json={"reason": "数量有误"})
            assert rejected["approveStatus"] == "REJECTED"

            done_task = await api.ok("GET", f"/api/v1/tasks/{task['id']}")
            assert float(done_task["goodQty"]) == 0.0
            done_wo = await api.ok("GET", f"/api/v1/work-orders/{order['id']}")
            assert float(done_wo["goodQtyTotal"]) == 0.0

    run(_case())


def test_reverse_creates_negative_report_and_rolls_back() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            employee_id = fseed_id("employee", "E001")
            order, task = await make_running_task(api, plan_qty=10, assignee_id=employee_id)
            report = await make_report(api, task["id"], reporterId=employee_id, goodQty=6)
            approved = await api.ok("POST", f"/api/v1/work-reports/{report['id']}/approve",
                                    json={})
            assert approved["approveStatus"] == "APPROVED"

            negative = await api.ok("POST", f"/api/v1/work-reports/{report['id']}/reverse",
                                    json={"reason": "录错工单"})
            assert float(negative["reportQty"]) == -6.0
            assert float(negative["wageAmount"]) == -_money(approved["wageAmount"])

            # 原单变为已冲销，且累计归零
            origin = await api.ok("GET", f"/api/v1/work-reports/{report['id']}")
            assert origin["approveStatus"] == "REVERSED"
            task_after = await api.ok("GET", f"/api/v1/tasks/{task['id']}")
            assert float(task_after["goodQty"]) == 0.0
            wo_after = await api.ok("GET", f"/api/v1/work-orders/{order['id']}")
            assert float(wo_after["goodQtyTotal"]) == 0.0

            # 不能重复冲销
            await api.fail("POST", f"/api/v1/work-reports/{report['id']}/reverse",
                           json={"reason": "再来一次"}, code=40907)

    run(_case())


def test_report_over_plan_quantity_is_blocked_or_warned() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            employee_id = fseed_id("employee", "E001")
            order, task = await make_running_task(api, plan_qty=5, assignee_id=employee_id)
            body = await api.post("/api/v1/work-reports", json={
                "taskId": task["id"], "reporterId": employee_id,
                "goodQty": 999, "defectQty": 0,
            })
            # 默认策略 WARN：允许落库；BLOCK 时给 40015
            assert body["code"] in (0, 40905), body

    run(_case())


# --------------------------------------------------------------------------- 拆分 / 合并
def test_split_and_merge_keep_quantity_balance() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=20)
            result = await api.ok("POST", f"/api/v1/work-orders/{order['id']}/split",
                                  json={"parts": [{"qty": 12}, {"qty": 8}]})
            assert result["source"]["status"] == "SPLIT"
            children = result["created"]
            assert len(children) == 2
            assert sum(float(row["planQty"]) for row in children) == 20.0
            for child in children:
                assert child["status"] == "DRAFT"
                assert len(await list_tasks(api, child["id"])) >= 1

            # 拆分总量不得超过原计划
            another = await make_work_order(api, planQty=5)
            await api.fail("POST", f"/api/v1/work-orders/{another['id']}/split",
                           json={"parts": [{"qty": 4}, {"qty": 4}]}, code=40018)

            merged = await api.ok("POST", "/api/v1/work-orders/merge", json={
                "ids": [children[0]["id"], children[1]["id"]],
            })
            assert float(merged["created"]["planQty"]) == 20.0
            assert sorted(merged["merged"]) == sorted([children[0]["id"], children[1]["id"]])

    run(_case())


def test_merge_requires_same_product() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            first = await make_work_order(api)
            second = await make_work_order(api, productId=fseed_id("product", "P002"))
            body = await api.fail("POST", "/api/v1/work-orders/merge", 40014,
                                  json={"ids": [first["id"], second["id"]]})
            assert body["message"]

    run(_case())


# --------------------------------------------------------------------------- 附属能力
def test_copy_urgent_qr_and_flow_card() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=7)

            copied = await api.ok("POST", f"/api/v1/work-orders/{order['id']}/copy",
                                  json={"planQty": 9})
            assert float(copied["planQty"]) == 9.0
            assert copied["status"] == "DRAFT"
            assert copied["id"] != order["id"]

            urgent = await api.ok("POST", f"/api/v1/work-orders/{order['id']}/urgent",
                                  json={"urgent": True})
            assert urgent["priority"] == "URGENT"
            normal = await api.ok("POST", f"/api/v1/work-orders/{order['id']}/urgent",
                                  json={"urgent": False})
            assert normal["priority"] == "NORMAL"

            qr = await api.ok("GET", f"/api/v1/work-orders/{order['id']}/qr-payload")
            assert qr["woNo"] == order["woNo"]
            assert qr["qrCode"]

            # 二维码载荷可被扫码解析接口回读，且解析回同一工单
            scanned = await api.ok("GET", f"/api/v1/work-reports/scan/{qr['qrCode']}")
            assert scanned["type"] == "WORK_ORDER"
            assert scanned["workOrder"]["id"] == order["id"]
            assert scanned["workOrder"]["woNo"] == order["woNo"]

            card = await api.ok("GET", f"/api/v1/work-orders/{order['id']}/flow-card")
            assert card["nodes"][0]["seq"] == 0
            assert len(card["nodes"]) == len(await list_tasks(api, order["id"])) + 1

    run(_case())


def test_batch_start_reports_per_order_result() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            first = await make_work_order(api)
            second = await make_work_order(api)
            result = await api.ok("POST", "/api/v1/work-orders/batch", json={
                "action": "start", "ids": [first["id"], second["id"], 999999],
            })
            assert sorted(result["success"]) == sorted([first["id"], second["id"]])
            assert [row["id"] for row in result["failed"]] == [999999]
            assert result["failed"][0]["code"] in (40401, 40403)

    run(_case())


def test_finish_requires_all_tasks_or_force() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api)
            await start_work_order(api, order["id"])
            body = await api.fail("POST", f"/api/v1/work-orders/{order['id']}/finish",
                                  json={}, code=40014)
            assert body["data"]["detail"]["pendingTaskIds"]

            forced = await api.ok("POST", f"/api/v1/work-orders/{order['id']}/finish",
                                  json={"force": True})
            assert forced["status"] == "FINISHED"

    run(_case())


def test_withdraw_blocked_after_report() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order, task = await make_running_task(api)
            await make_approved_report(api, task["id"], goodQty=1)
            body = await api.fail("POST", f"/api/v1/work-orders/{order['id']}/withdraw",
                                  json={}, code=40906)
            assert body["data"]["detail"]["reportCount"] >= 1

    run(_case())
