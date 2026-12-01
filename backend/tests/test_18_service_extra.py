"""补充服务层覆盖：工序任务全生命周期、报工审批/冲销、工资核算与调整单。

这些用例走真实 HTTP 接口（同生产路径），目的是把
``task_service`` / ``work_report_service`` / ``wage_service`` 的分支补齐。
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.core.security import qr_checksum
from tests import factories as f
from tests.conftest import api_by_role, make_client, run
from tests.support import db

pytestmark = pytest.mark.flow


def _month() -> str:
    return dt.date.today().strftime("%Y-%m")


def _emp() -> int:
    return f.seed_id("employee", "E001")


# --------------------------------------------------------------------- 任务
def test_task_dispatch_reassign_claim_release(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order, _task = await f.make_running_task(api, plan_qty=20)
            tasks = await f.list_tasks(api, order["id"])
            assert len(tasks) >= 2

            second = tasks[1]
            employee_id = _emp()
            # 派工：数量超过剩余可派工 → 40018
            await api.fail(
                "POST", f"/api/v1/tasks/{second['id']}/dispatch", code=40018,
                json={"assigneeType": "EMPLOYEE", "assigneeId": employee_id,
                      "qty": 999},
            )
            dispatched = await api.ok(
                "POST", f"/api/v1/tasks/{second['id']}/dispatch",
                json={"assigneeType": "EMPLOYEE", "assigneeId": employee_id,
                      "qty": 5},
            )
            assert dispatched["assigneeId"] == employee_id
            assert float(dispatched["dispatchedQty"]) == 5.0

            # 改派必须有原因
            await api.fail(
                "POST", f"/api/v1/tasks/{second['id']}/reassign", code=40002,
                json={"assigneeType": "EMPLOYEE", "assigneeId": employee_id},
            )
            # 不支持的指派类型
            await api.fail(
                "POST", f"/api/v1/tasks/{second['id']}/reassign", code=40001,
                json={"assigneeType": "ALIEN", "assigneeId": employee_id,
                      "reason": "测试"},
            )
            reassigned = await api.ok(
                "POST", f"/api/v1/tasks/{second['id']}/reassign",
                json={"assigneeType": "TEAM", "assigneeId": f.seed_id("team"),
                      "reason": "产线调整"},
            )
            assert reassigned["assigneeType"] == "TEAM"

            records = await api.ok(
                "GET", f"/api/v1/tasks/{second['id']}/dispatch-records"
            )
            actions = {row["action"] for row in records}
            assert {"DISPATCH", "REASSIGN"} <= actions

            # 领取 / 释放（仅未派工任务可领取）
            fresh_order = await f.make_work_order(api, planQty=10)
            await f.start_work_order(api, fresh_order["id"])
            fresh_tasks = await f.list_tasks(api, fresh_order["id"])
            claimed = await api.ok(
                "POST", f"/api/v1/tasks/{fresh_tasks[0]['id']}/claim", json={}
            )
            assert claimed["status"] == "DISPATCHED"
            released = await api.ok(
                "POST", f"/api/v1/tasks/{fresh_tasks[0]['id']}/release", json={}
            )
            assert released["assigneeId"] in (None, 0)
            assert float(released["dispatchedQty"]) == 0.0

            # 设备派工（释放后回到 READY，可再次派工）
            device = await api.ok("POST", "/api/v1/devices", json={
                "code": f.uniq("DV"), "name": "测试设备",
            })
            by_device = await api.ok(
                "POST", f"/api/v1/tasks/{fresh_tasks[0]['id']}/dispatch",
                json={"assigneeType": "DEVICE", "assigneeId": device["id"]},
            )
            assert by_device["deviceId"] == device["id"]

            # 列表筛选
            mine = await api.ok("GET", "/api/v1/tasks/mine")
            assert "list" in mine
            available = await api.ok("GET", "/api/v1/tasks/available")
            assert "list" in available
            detail = await api.ok("GET", f"/api/v1/tasks/{second['id']}")
            assert detail["workOrder"]["id"] == order["id"]
            assert "allowedEvents" in detail

    run(scenario())


def test_task_start_guard_finish_skip_reopen_reset(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order = await f.make_work_order(api, planQty=10)
            tasks = await f.list_tasks(api, order["id"])
            # 工单未开工 → 无法开始工序
            await api.fail(
                "POST", f"/api/v1/tasks/{tasks[0]['id']}/start", code=40013, json={}
            )
            await f.start_work_order(api, order["id"])
            tasks = await f.list_tasks(api, order["id"])
            await api.ok("POST", f"/api/v1/tasks/{tasks[0]['id']}/start", json={})
            finished = await api.ok(
                "POST", f"/api/v1/tasks/{tasks[0]['id']}/finish", json={"goodQty": 10}
            )
            assert float(finished["goodQty"]) == 10.0
            # 重开后可再次完成（RUNNING 状态不允许释放）
            await api.ok("POST", f"/api/v1/tasks/{tasks[0]['id']}/reopen", json={})
            await api.ok(
                "POST", f"/api/v1/tasks/{tasks[0]['id']}/finish", json={"goodQty": 10}
            )
            # 重置：仅 READY/DISPATCHED 可重置，第二道未开工→派工→重置
            dispatched = await api.ok(
                "POST", f"/api/v1/tasks/{tasks[1]['id']}/dispatch",
                json={"assigneeType": "EMPLOYEE", "assigneeId": _emp()},
            )
            assert dispatched["status"] == "DISPATCHED"
            reset = await api.ok("POST", f"/api/v1/tasks/{tasks[1]['id']}/reset", json={})
            assert reset["status"] == "PENDING"

            # 跳过后续工序（会推进下一道）
            skipped = await api.ok(
                "POST", f"/api/v1/tasks/{tasks[1]['id']}/skip",
                json={"reason": "工艺免检"},
            )
            assert skipped["status"] == "SKIPPED"

    run(scenario())


def test_task_reset_blocked_by_counted_report(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order, task = await f.make_running_task(api, plan_qty=10)
            created = await f.make_report(api, task["id"], goodQty=3)
            assert created["id"]
            # 已有效报工的任务不能重置：状态机先拦住 RUNNING → RESET
            await api.fail(
                "POST", f"/api/v1/tasks/{task['id']}/reset", code=40013, json={}
            )

    run(scenario())


def test_task_batch_dispatch_partial_failure(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order = await f.make_work_order(api, planQty=20)
            await f.start_work_order(api, order["id"])
            tasks = await f.list_tasks(api, order["id"])
            result = await api.ok(
                "POST", "/api/v1/tasks/batch-dispatch",
                json={"taskIds": [tasks[0]["id"], 999999, tasks[1]["id"]],
                      "assigneeType": "EMPLOYEE", "assigneeId": _emp()},
            )
            assert tasks[0]["id"] in result["success"]
            assert any(row["id"] == 999999 for row in result["failed"])

    run(scenario())


# --------------------------------------------------------------------- 报工
def test_report_lifecycle_and_reverse(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order, task = await f.make_running_task(api, plan_qty=20)

            reportable = await api.ok("GET", "/api/v1/work-reports/reportable-tasks")
            assert isinstance(reportable, list)

            preview = await api.ok(
                "POST", "/api/v1/work-reports/preview",
                json={"taskId": task["id"], "goodQty": 5, "reporterId": _emp()},
            )
            assert "wageAmount" in preview and float(preview["reportQty"]) == 5.0

            report = await f.make_report(api, task["id"], goodQty=5, defectQty=0)
            assert report["duplicated"] is False

            # 修改（未审批）
            updated = await api.ok(
                "PUT", f"/api/v1/work-reports/{report['id']}",
                json={"goodQty": 6, "remark": "修正数量"},
            )
            assert float(updated["goodQty"]) == 6.0

            await api.ok("POST", f"/api/v1/work-reports/{report['id']}/submit", json={})
            # 提交幂等：重复提交仍返回待审批状态
            again_submit = await api.ok(
                "POST", f"/api/v1/work-reports/{report['id']}/submit", json={}
            )
            assert again_submit["approveStatus"] == "PENDING"
            approved = await api.ok(
                "POST", f"/api/v1/work-reports/{report['id']}/approve", json={}
            )
            assert approved["approveStatus"] == "APPROVED"
            # 幂等重复审批
            again = await api.ok(
                "POST", f"/api/v1/work-reports/{report['id']}/approve", json={}
            )
            assert again["approveStatus"] == "APPROVED"

            current = await api.ok("GET", f"/api/v1/tasks/{task['id']}")
            assert float(current["goodQty"]) == 6.0

            # 冲销必须有原因
            await api.fail(
                "POST", f"/api/v1/work-reports/{report['id']}/reverse", code=40002,
                json={},
            )
            reversed_doc = await api.ok(
                "POST", f"/api/v1/work-reports/{report['id']}/reverse",
                json={"reasonCode": "MISTAKE", "reason": "数量录错"},
            )
            assert reversed_doc["isReverse"] in (1, True)

            # 冲销单不能再冲销
            await api.fail(
                "POST", f"/api/v1/work-reports/{reversed_doc['id']}/reverse",
                code=40907, json={"reasonCode": "MISTAKE"},
            )
            # 原单已冲销
            await api.fail(
                "POST", f"/api/v1/work-reports/{report['id']}/reverse",
                code=40907, json={"reasonCode": "MISTAKE"},
            )
            current = await api.ok("GET", f"/api/v1/tasks/{task['id']}")
            assert float(current["goodQty"]) == 0.0

            recent = await api.ok("GET", "/api/v1/work-reports/recent")
            assert isinstance(recent, list)
            wo_no = order["woNo"]
            qr = f"WO:F001:{wo_no}:{qr_checksum(f'WO:F001:{wo_no}')}"
            scanned = await api.ok("GET", f"/api/v1/work-reports/scan/{qr}")
            assert "kind" in scanned or "workOrder" in scanned
            sop = await api.ok(
                "POST", f"/api/v1/work-reports/{report['id']}/sop-viewed", json={}
            )
            assert sop is not None

    run(scenario())


def test_report_reject_batch_and_delete(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order, task = await f.make_running_task(api, plan_qty=20)

            rejected = await f.make_report(api, task["id"], goodQty=2)
            await api.fail(
                "POST", f"/api/v1/work-reports/{rejected['id']}/reject", code=40002,
                json={},
            )
            result = await api.ok(
                "POST", f"/api/v1/work-reports/{rejected['id']}/reject",
                json={"reason": "数量不符"},
            )
            assert result["approveStatus"] == "REJECTED"
            assert result["rejectReason"] == "数量不符"
            # 已驳回不能再驳回
            await api.fail(
                "POST", f"/api/v1/work-reports/{rejected['id']}/reject",
                code=40013, json={"reason": "再次驳回"},
            )

            draft = await f.make_report(api, task["id"], goodQty=1)
            batch = await api.ok(
                "POST", "/api/v1/work-reports/batch-approve",
                json={"ids": [draft["id"], 999999]},
            )
            assert draft["id"] in batch["success"]
            assert any(row["id"] == 999999 for row in batch["failed"])
            await api.fail(
                "POST", "/api/v1/work-reports/batch-approve", code=40002, json={}
            )

            other = await f.make_report(api, task["id"], goodQty=1)
            deleted = await api.ok("DELETE", f"/api/v1/work-reports/{other['id']}")
            assert deleted is not None
            await api.fail("GET", f"/api/v1/work-reports/{other['id']}", code=40401)

            listed = await api.ok(
                "GET", "/api/v1/work-reports",
                params={"page": 1, "pageSize": 10, "taskId": task["id"]},
            )
            assert "list" in listed

    run(scenario())


# --------------------------------------------------------------------- 工资
def test_wage_recalc_summary_and_period_lock(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order, task = await f.make_running_task(api, plan_qty=20)
            await f.make_approved_report(api, task["id"], goodQty=4)

            month = _month()
            recalc = await api.ok("POST", "/api/v1/wage/recalc", json={"month": month})
            assert recalc["month"] == month
            assert recalc["syncedReports"] >= 1
            assert recalc["logId"]

            daily = await api.ok(
                "GET", "/api/v1/wage/daily",
                params={"month": month, "employeeId": _emp()},
            )
            assert "list" in daily and daily["month"] == month
            summary = await api.ok("GET", "/api/v1/wage/summary", params={"month": month})
            assert summary["month"] == month and summary["count"] >= 1
            # 管理员未绑定员工 → 个人工资视图拒绝（40303）
            await api.fail("GET", "/api/v1/wage/mine", code=40303)
            detail = await api.ok(
                "GET", f"/api/v1/wage/employees/{_emp()}", params={"month": month}
            )
            assert detail["month"] == month
            logs = await api.ok("GET", "/api/v1/wage/recalc-logs")
            assert logs["total"] >= 1
            periods_before = await api.ok("GET", "/api/v1/wage/periods")
            assert isinstance(periods_before, list)

            # 期间锁定 → 重算/新增调整被拒
            locked = await api.ok(
                "POST", "/api/v1/wage/periods/lock", json={"month": month}
            )
            assert locked["status"] == "LOCKED"
            try:
                await api.fail(
                    "POST", "/api/v1/wage/periods/lock", code=40908,
                    json={"month": month},
                )
                await api.fail(
                    "POST", "/api/v1/wage/recalc", code=40908, json={"month": month}
                )
                await api.fail(
                    "POST", "/api/v1/wage/adjustments", code=40908,
                    json={"employeeId": _emp(), "amount": 100, "month": month},
                )
                summary_locked = await api.ok(
                    "GET", "/api/v1/wage/summary", params={"month": month}
                )
                assert summary_locked["locked"] is True
            finally:
                await api.ok(
                    "POST", "/api/v1/wage/periods/unlock", json={"month": month}
                )
            await api.fail(
                "POST", "/api/v1/wage/periods/unlock", code=40013,
                json={"month": month},
            )

    run(scenario())


def test_wage_adjustment_full_cycle(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            month = _month()

            await api.fail(
                "POST", "/api/v1/wage/adjustments", code=40018,
                json={"employeeId": _emp(), "amount": 0, "month": month},
            )
            created = await api.ok(
                "POST", "/api/v1/wage/adjustments",
                json={"employeeId": _emp(), "amount": 100, "adjustType": "BONUS",
                      "reason": "季度奖励", "month": month},
            )
            assert created["approvalStatus"] == "DRAFT"

            submitted = await api.ok(
                "POST", f"/api/v1/wage/adjustments/{created['id']}/submit", json={}
            )
            assert submitted["approvalStatus"] == "PENDING"

            approved = await api.ok(
                "POST", f"/api/v1/wage/adjustments/{created['id']}/approve", json={}
            )
            assert approved["approvalStatus"] == "APPROVED"

            recalc = await api.ok("POST", "/api/v1/wage/recalc", json={"month": month})
            assert recalc["syncedReports"] >= 0
            daily = await api.ok(
                "GET", "/api/v1/wage/daily",
                params={"month": month, "employeeId": _emp()},
            )
            assert daily["list"], "核算后应有工资明细"
            assert float(daily["list"][0]["adjustAmount"]) >= 100.0

            # 已审批不可删除
            await api.fail(
                "DELETE", f"/api/v1/wage/adjustments/{created['id']}", code=40014
            )

            second = await api.ok(
                "POST", "/api/v1/wage/adjustments",
                json={"employeeId": _emp(), "amount": -50, "adjustType": "DEDUCT",
                      "reason": "扣款", "month": month},
            )
            # 草稿状态不可直接驳回（原因校验先于状态校验）
            await api.fail(
                "POST", f"/api/v1/wage/adjustments/{second['id']}/reject",
                code=40013, json={"reason": "依据不足"},
            )
            await api.ok(
                "POST", f"/api/v1/wage/adjustments/{second['id']}/submit", json={}
            )
            rejected = await api.ok(
                "POST", f"/api/v1/wage/adjustments/{second['id']}/reject",
                json={"reason": "依据不足"},
            )
            assert rejected["approvalStatus"] == "REJECTED"
            await api.fail(
                "POST", f"/api/v1/wage/adjustments/{second['id']}/reject",
                code=40013, json={"reason": "再次驳回"},
            )

            third = await api.ok(
                "POST", "/api/v1/wage/adjustments",
                json={"employeeId": _emp(), "amount": 30, "reason": "补发",
                      "month": month},
            )
            batch = await api.ok(
                "POST", "/api/v1/wage/adjustments/batch-approve",
                json={"ids": [third["id"], 999999]},
            )
            assert third["id"] in batch["success"]
            assert any(row["id"] == 999999 for row in batch["failed"])

            fourth = await api.ok(
                "POST", "/api/v1/wage/adjustments",
                json={"employeeId": _emp(), "amount": 10, "reason": "作废",
                      "month": month},
            )
            await api.ok("DELETE", f"/api/v1/wage/adjustments/{fourth['id']}")
            listed = await api.ok("GET", "/api/v1/wage/adjustments",
                                  params={"page": 1, "pageSize": 20})
            assert "list" in listed

    run(scenario())


def test_wage_adjustment_requires_existing_employee(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail(
                "POST", "/api/v1/wage/adjustments", code=40401,
                json={"employeeId": 999999, "amount": 10},
            )
            await api.fail(
                "GET", "/api/v1/wage/employees/999999", code=40401
            )

    run(scenario())


def test_wage_detail_tables_persisted(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order, task = await f.make_running_task(api, plan_qty=20)
            await f.make_approved_report(api, task["id"], goodQty=3)
            month = _month()
            await api.ok("POST", "/api/v1/wage/recalc", json={"month": month})
            rows = db.fetch_all(
                "SELECT * FROM wage_detail WHERE period_month = ?", (month,)
            )
            assert rows, "核算应写入 wage_detail"
            assert all(float(row["total_amount"]) >= 0 for row in rows)

    run(scenario())
