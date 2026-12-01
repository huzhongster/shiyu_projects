"""生产域列表/详情的富化字段契约（生产管理页改造的后端支撑）。

前端 WO-01/04/05/09/10 与 RPT-01 都是「一次请求渲染整页」，因此列表与详情
必须自带展示所需的中文标签、进度、剩余数量和可执行动作，前端不再逐行补查。

本文件锁住这些字段名，避免后续重构悄悄改名导致页面上出现空白列。
"""

from __future__ import annotations

import datetime as dt

import pytest

from tests import factories as f
from tests.conftest import api_of, make_client, run
from tests.support.api import Api

pytestmark = pytest.mark.contract

WO_LIST_KEYS = (
    "taskTotal", "taskDone", "percent", "statusLabel", "priorityLabel",
    "sourceLabel", "ownerName", "delayLabel", "isDelayed",
)
WO_DETAIL_KEYS = (
    "tasks", "processNodes", "progress", "materials", "materialSummary",
    "allowedEvents", "reports", "statusLabel", "priorityLabel",
)
TASK_KEYS = (
    "woNo", "productId", "productCode", "productName", "unitName", "woStatus",
    "processName", "statusLabel", "taskTypeLabel", "remainingQty",
    "dispatchableQty", "allowedEvents", "canDispatch", "canStart", "canFinish",
)
OUTSOURCE_KEYS = (
    "woNo", "productId", "productCode", "productName", "unitName", "processId",
    "processName", "taskSeq", "taskStatus", "statusLabel", "receivedQty",
    "remainingQty", "percent", "allowedEvents", "isOverdue",
)
REPORT_KEYS = (
    "approveStatusLabel", "sourceLabel", "deviceLabel", "counted", "statusText",
    "processName", "teamName",
)


def _assert_keys(row: dict, keys: tuple[str, ...], where: str) -> None:
    missing = [key for key in keys if key not in row]
    assert not missing, f"{where} 缺少富化字段 {missing}"


def test_work_order_list_and_detail_enrichment(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            order, task = await f.make_running_task(api, plan_qty=20)

            page = await api.ok("GET", "/api/v1/work-orders",
                                params={"keyword": order["woNo"], "pageSize": 10})
            row = next(item for item in page["list"] if item["id"] == order["id"])
            _assert_keys(row, WO_LIST_KEYS, "工单列表")
            assert row["statusLabel"] == "执行中"
            assert row["taskTotal"] >= 1
            assert 0 <= row["percent"] <= 100
            assert not row["isDelayed"]            # SmallInteger 0/1 而非 bool

            detail = await api.ok("GET", f"/api/v1/work-orders/{order['id']}")
            _assert_keys(detail, WO_DETAIL_KEYS, "工单详情")
            assert isinstance(detail["reports"], int)
            assert isinstance(detail["materials"], list)
            assert isinstance(detail["materialSummary"]["items"], list)
            assert isinstance(detail["progress"], dict)
            node_ids = {str(node["id"]) for node in detail["processNodes"]}
            assert str(task["id"]) in node_ids
            assert len(node_ids) == len(detail["tasks"])
            assert "START" not in detail["allowedEvents"]  # 已开工

            # 未开工的草稿单可执行开工
            draft = await f.make_work_order(api, planQty=5)
            draft_detail = await api.ok("GET", f"/api/v1/work-orders/{draft['id']}")
            assert "START" in draft_detail["allowedEvents"]

    run(scenario())


def test_task_list_enrichment(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            order, task = await f.make_running_task(api, plan_qty=20)

            rows = await api.ok("GET", "/api/v1/tasks",
                                params={"woId": order["id"], "pageSize": 20})
            row = next(item for item in rows["list"] if item["id"] == task["id"])
            _assert_keys(row, TASK_KEYS, "任务列表")
            assert row["woNo"] == order["woNo"]
            assert row["statusLabel"] == "进行中"
            assert row["remainingQty"] == 20.0
            assert row["canStart"] is False          # 已在生产中
            assert row["canFinish"] is True
            assert "FINISH" in row["allowedEvents"]

            # 任务详情：派工记录带动作中文名与指派对象名称
            detail = await api.ok("GET", f"/api/v1/tasks/{task['id']}")
            records = detail["dispatchRecords"]
            assert records, "派工 + 开工后应至少有一条派工记录"
            for record in records:
                assert record["actionLabel"], record
                assert "fromName" in record and "toName" in record
            dispatched = next(r for r in records if r["action"] == "DISPATCH")
            assert dispatched["actionLabel"] == "派工"
            assert dispatched["toType"] == "EMPLOYEE"
            assert dispatched["toName"], "指派对象为员工时应回填姓名"

            listed = await api.ok("GET", f"/api/v1/tasks/{task['id']}/dispatch-records")
            assert [r["actionLabel"] for r in listed] == [
                r["actionLabel"] for r in records
            ], "记录列表接口应与详情保持一致的动作名称"

    run(scenario())


def test_outsource_list_enrichment(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            order, task = await f.make_running_task(api, plan_qty=20)
            supplier = await f.make_supplier(api)
            created = await api.ok("POST", "/api/v1/outsource-orders", json={
                "taskId": task["id"], "supplierId": supplier["id"], "qty": 4,
                "expectReturnAt": (dt.date.today() + dt.timedelta(days=2)).isoformat(),
            })
            _assert_keys(created, OUTSOURCE_KEYS, "委外单详情")

            rows = await api.ok("GET", "/api/v1/outsource-orders",
                                params={"woId": order["id"], "pageSize": 10})
            row = next(item for item in rows["list"] if item["id"] == created["id"])
            _assert_keys(row, OUTSOURCE_KEYS, "委外单列表")
            assert row["statusLabel"] == "草稿"
            assert row["percent"] == 0.0
            assert row["remainingQty"] == 4.0

    run(scenario())


def test_report_list_and_detail_enrichment(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            order, task = await f.make_running_task(api, plan_qty=20)
            report = await f.make_approved_report(api, task["id"], goodQty=3, defectQty=0)

            rows = await api.ok("GET", "/api/v1/work-reports",
                                params={"woId": order["id"], "pageSize": 10})
            row = next(item for item in rows["list"] if item["id"] == report["id"])
            _assert_keys(row, REPORT_KEYS, "报工列表")
            assert row["approveStatusLabel"] == "已通过"
            assert row["statusText"] == "已计入"
            assert row["counted"] is True
            assert row["processName"] == task["processNameSnapshot"]
            assert row["sourceLabel"]
            assert row["deviceLabel"] is not None

            detail = await api.ok("GET", f"/api/v1/work-reports/{report['id']}")
            _assert_keys(detail, REPORT_KEYS, "报工详情")
            assert detail["processName"] == task["processNameSnapshot"]
            assert detail["counted"] is True
            assert isinstance(detail["defects"], list)
            assert isinstance(detail["auditLogs"], list)

            # 冲销：原单转为 REVERSED 且不再计入，同时生成一张负向冲销单
            await api.ok("POST", f"/api/v1/work-reports/{report['id']}/reverse",
                         json={"reason": "录错了"})
            after = await api.ok("GET", "/api/v1/work-reports",
                                 params={"woId": order["id"], "pageSize": 10})
            original = next(
                item for item in after["list"] if item["id"] == report["id"])
            assert original["approveStatus"] == "REVERSED"
            assert original["statusText"] == "已冲销"
            assert original["counted"] is False
            reversed_rows = [i for i in after["list"] if i["isReverse"]]
            assert reversed_rows, "冲销后应生成负向冲销单"
            assert reversed_rows[0]["statusText"] == "冲销单"
            assert reversed_rows[0]["counted"] is False
            assert reversed_rows[0]["processName"] == task["processNameSnapshot"]

    run(scenario())


def test_kiosk_board_default_status(seeded) -> None:
    """工位机看板不传 status 时只看在制任务（READY/DISPATCHED/RUNNING）。"""
    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_of(client)
            order, task = await f.make_running_task(api, plan_qty=10)

            # ids 收窄到刚建的任务，避免共享库里累积的任务把它挤出分页窗口
            board = await api.ok("GET", "/api/v1/kiosk/board",
                                 params={"pageSize": 200, "ids": task["id"]})
            statuses = {row["status"] for row in board["list"]}
            assert statuses, "默认筛选不应把看板筛成空列表"
            assert statuses <= {"READY", "DISPATCHED", "RUNNING"}, statuses
            assert any(row["id"] == task["id"] for row in board["list"]), (
                "刚开工的任务（RUNNING）应出现在看板里"
            )
            assert all("statusLabel" in row for row in board["list"])

    run(scenario())
