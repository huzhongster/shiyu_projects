"""第 105 组 · 移动端与工位机行为契约（`/api/v1/mobile`、`/api/v1/kiosk`）。

覆盖分工：

* `test_02_auth.py` 覆盖登录/令牌本身，`test_59` 一类覆盖报工业务规则；
* 本文件覆盖**车间现场这条链路**：工牌绑定生命周期、未绑定时「我的」取数口径、
  快捷报工的客户端幂等、扫码解析、工位机登录与看板默认筛选。

移动端与工位机共用同一批服务层方法，差别只在 ``device`` 标记与默认筛选条件，
因此这里既断言返回值，也断言落库的 ``device`` / ``reporter_id`` 事实。
"""

from __future__ import annotations

import contextlib
import urllib.parse
from typing import AsyncIterator

import pytest

from app.core.security import build_qr_payload
from tests.conftest import (
    STAFF_PASSWORD,
    api_by_role,
    api_of,
    db_id,
    make_client,
    run,
    tdb,
)
from tests.factories import (
    list_tasks,
    make_report,
    make_running_task,
    make_work_order,
)
from tests.support.api import Api, assert_envelope, error_detail
from tests.support.tenants import make_employee

MISSING_PARAM = 40002
VALIDATION = 40001
NOT_FOUND = 40401
INVALID_STATE = 40013
QTY_RULE = 40018
BATCH_DUPLICATED = 40911
UNAUTHENTICATED = 40101

#: 基础种子里的工人账号与其默认工牌
WORKER_ACCOUNT = "worker"
WORKER_BADGE = "E001"


@contextlib.asynccontextmanager
async def _kiosk(client, account: str = WORKER_ACCOUNT) -> AsyncIterator[Api]:
    """以 ``/kiosk/login`` 真实签发一个 ``device=KIOSK`` 会话。"""
    bootstrap = Api(client, None, device="KIOSK")
    data = await bootstrap.ok("POST", "/api/v1/kiosk/login",
                              json={"account": account, "password": STAFF_PASSWORD})
    try:
        yield Api(client, data["accessToken"], device="KIOSK")
    finally:
        pass


# ================================================================ 工牌绑定
@pytest.mark.flow
def test_mobile_badge_binding_lifecycle():
    """IF-30：绑卡/解绑/换卡全流程；空参数 40002、无效工牌 40401、一牌一账号 40013。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            worker = await api_by_role(client, "R3", device="PDA")
            try:
                bound = await worker.ok("GET", "/api/v1/mobile/bind")
                assert bound["bound"] is True
                assert bound["employee"]["employeeNo"] == WORKER_BADGE
                assert bound["employee"]["name"]

                released = await worker.ok("DELETE", "/api/v1/mobile/bind")
                assert released == {"success": True, "bound": False}
                assert (await worker.ok("GET", "/api/v1/mobile/bind"))["employee"] is None

                body = await worker.fail("POST", "/api/v1/mobile/bind",
                                         MISSING_PARAM, json={})
                assert error_detail(body)["field"] == "employeeNo"

                body = await worker.fail("POST", "/api/v1/mobile/bind",
                                         NOT_FOUND, json={"employeeNo": "NO-SUCH-BADGE"})
                assert error_detail(body)["employeeNo"] == "NO-SUCH-BADGE"

                fresh = await make_employee(admin)
                rebound = await worker.ok("POST", "/api/v1/mobile/bind",
                                          json={"employeeId": fresh["id"]})
                assert rebound["success"] is True
                assert rebound["employee"]["id"] == fresh["id"]

                # E002 已被 planner 账号占用：共用设备换人必须先解绑
                body = await worker.fail("POST", "/api/v1/mobile/bind",
                                         INVALID_STATE, json={"employeeNo": "E002"})
                assert "已被账号" in body["message"]
                assert error_detail(body)["employeeNo"] == "E002"
            finally:
                await worker.ok("POST", "/api/v1/mobile/bind",
                                json={"employeeNo": WORKER_BADGE})

    run(_case())


@pytest.mark.permission
def test_mobile_home_returns_zero_wage_when_unbound():
    """IF-31：未绑工牌时首页工资一律零值，不得把全租户报工算进个人收入。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            worker = await api_by_role(client, "R3", device="PDA")
            employee_id = db_id("employee", WORKER_BADGE)
            _order, task = await make_running_task(admin, assignee_id=employee_id,
                                                   plan_qty=20)
            await make_report(admin, task["id"], reporterId=employee_id, goodQty=6)

            try:
                await worker.ok("DELETE", "/api/v1/mobile/bind")
                home = await worker.ok("GET", "/api/v1/mobile/home")
                assert {"tasks", "recentReports", "dashboard", "myWage"} <= set(home)
                wage = home["myWage"]
                assert wage["bound"] is False
                assert wage["employeeId"] is None
                assert (wage["today"], wage["month"], wage["reportCount"]) == (0.0, 0.0, 0)
            finally:
                await worker.ok("POST", "/api/v1/mobile/bind",
                                json={"employeeNo": WORKER_BADGE})

            home = await worker.ok("GET", "/api/v1/mobile/home")
            wage = home["myWage"]
            assert wage["bound"] is True
            assert wage["employeeId"] == employee_id
            assert wage["reportCount"] >= 1
            assert isinstance(home["tasks"], dict) and "list" in home["tasks"]

    run(_case())


@pytest.mark.permission
def test_mobile_reports_default_to_bound_employee():
    """IF-31：`/mobile/reports` 默认只返回本人报工，别人的记录不可见。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            worker = await api_by_role(client, "R3", device="PDA")
            mine_id = db_id("employee", WORKER_BADGE)
            other_id = db_id("employee", "E002")

            _o1, task1 = await make_running_task(admin, assignee_id=mine_id)
            mine = await make_report(admin, task1["id"], reporterId=mine_id, goodQty=2)
            _o2, task2 = await make_running_task(admin, assignee_id=other_id)
            other = await make_report(admin, task2["id"], reporterId=other_id, goodQty=3)

            page = await worker.ok("GET", "/api/v1/mobile/reports?pageSize=50")
            assert {"list", "total"} <= set(page)
            ids = {item["id"] for item in page["list"]}
            assert mine["id"] in ids
            assert other["id"] not in ids
            assert {item["reporterId"] for item in page["list"]} == {mine_id}

    run(_case())


# ================================================================ 报工表单
@pytest.mark.contract
def test_mobile_report_form_preview_and_needs_reporter():
    """IF-32：未绑定工牌仍能打开表单（先选人）；带报工人才试算工资与超报标记。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            employee_id = db_id("employee", WORKER_BADGE)
            _order, task = await make_running_task(admin, assignee_id=employee_id,
                                                   plan_qty=20)

            form = await admin.ok("GET", f"/api/v1/mobile/report-form/{task['id']}")
            assert form["task"]["id"] == task["id"]
            assert form["needsReporter"] is True
            preview = form["preview"]
            assert preview["reportQty"] == 0.0
            assert preview["wageAmount"] == 0.0
            assert preview["priceMissing"] is True
            assert preview["paySnapshot"] is None
            assert preview["remainingQty"] > 0

            form = await admin.ok(
                "GET",
                f"/api/v1/mobile/report-form/{task['id']}?reporterId={employee_id}"
                f"&goodQty=5",
            )
            assert form["needsReporter"] is False
            preview = form["preview"]
            assert preview["reportQty"] == 5.0
            assert preview["priceMissing"] is False
            assert preview["overReport"] is False
            assert preview["wageAmount"] >= 0

            form = await admin.ok(
                "GET",
                f"/api/v1/mobile/report-form/{task['id']}?reporterId={employee_id}"
                f"&goodQty=9999",
            )
            assert form["preview"]["overReport"] is True

            await admin.fail("GET", "/api/v1/mobile/report-form/999999", NOT_FOUND)

    run(_case())


@pytest.mark.idem
def test_mobile_quick_report_is_idempotent_by_client_uuid():
    """IF-33：clientUuid 重放只落一单（duplicated 标记），缺参数/零数量各有专属错误码。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            worker = await api_by_role(client, "R3", device="PDA")
            employee_id = db_id("employee", WORKER_BADGE)
            _order, task = await make_running_task(admin, assignee_id=employee_id,
                                                   plan_qty=10)
            client_uuid = "MOB-UUID-0001"
            payload = {"taskId": task["id"], "goodQty": 2, "clientUuid": client_uuid}
            count_sql = "SELECT COUNT(*) FROM work_report WHERE client_uuid = ?"

            created = await worker.ok("POST", "/api/v1/mobile/reports", json=payload)
            assert created["duplicated"] is False
            assert created["reporterId"] == employee_id
            assert created["reportNo"].startswith("RP")
            assert tdb.scalar(count_sql, (client_uuid,)) == 1

            replay = await worker.ok("POST", "/api/v1/mobile/reports", json=payload)
            assert replay["duplicated"] is True
            assert replay["id"] == created["id"]
            assert tdb.scalar(count_sql, (client_uuid,)) == 1

            # 服务层 required() 报 40001（不是开放平台的 40002），字段名走 data.detail
            body = await worker.fail("POST", "/api/v1/mobile/reports",
                                     VALIDATION, json={"goodQty": 1})
            assert error_detail(body)["field"] == "taskId"

            await worker.fail("POST", "/api/v1/mobile/reports", QTY_RULE,
                              json={"taskId": task["id"], "goodQty": 0})

    run(_case())


@pytest.mark.xfail(strict=True, reason=(
    "D-13：create() 对 PENDING 报工也写工资明细，但 reject() 只在 "
    "before in COUNTED 时回冲，于是待审批报工被驳回后工资仍然虚增"
))
@pytest.mark.invariant
def test_rejected_pending_report_reverses_wage_detail():
    """IF-35：待审批报工被驳回后，当天计件工资明细应回到 0（当前不回冲）。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            employee_id = db_id("employee", WORKER_BADGE)
            _order, task = await make_running_task(
                admin, assignee_id=employee_id, plan_qty=10)
            report = await make_report(admin, task["id"], reporterId=employee_id,
                                       goodQty=4)
            assert report["approveStatus"] == "PENDING"

            sql = ("SELECT COALESCE(SUM(piece_qty), 0) FROM wage_detail "
                   "WHERE employee_id = ? AND is_deleted = 0")
            assert float(tdb.scalar(sql, (employee_id,), default=0)) == 4.0

            await admin.ok("POST", f"/api/v1/work-reports/{report['id']}/reject",
                           json={"reason": "尺寸超差返工"})
            assert float(tdb.scalar(sql, (employee_id,), default=0)) == 0.0

    run(_case())


# ================================================================== 扫码
@pytest.mark.boundary
def test_mobile_scan_resolves_work_order_and_employee():
    """IF-34：工单码/工牌码可解析，跨租户码不泄露存在性，坏码统一「二维码无效」。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            worker = await api_by_role(client, "R3", device="PDA")
            order, _task = await make_running_task(
                admin, assignee_id=db_id("employee", WORKER_BADGE))

            def qr(code: str) -> str:
                return urllib.parse.quote(code, safe="")

            data = await worker.ok(
                "GET", f"/api/v1/mobile/scan/{qr(build_qr_payload('WO', 'F001', order['woNo']))}")
            assert data["type"] == "WORK_ORDER"
            assert data["workOrder"]["woNo"] == order["woNo"]
            assert data["tasks"], "工单二维码应同时返回工序任务"

            data = await worker.ok(
                "GET", f"/api/v1/mobile/scan/{qr(build_qr_payload('EMP', 'F001', WORKER_BADGE))}")
            assert data["type"] == "EMPLOYEE"
            assert data["employee"]["employeeNo"] == WORKER_BADGE

            foreign = build_qr_payload("WO", "F002", order["woNo"])
            body = await worker.fail("GET", f"/api/v1/mobile/scan/{qr(foreign)}", NOT_FOUND)
            assert body["message"] == "工单不存在"

            body = await worker.fail("GET", "/api/v1/mobile/scan/BAD-CODE",
                                     BATCH_DUPLICATED)
            assert body["message"] == "二维码无效，请重新打印"

    run(_case())


# ================================================================ 工位机
@pytest.mark.auth
def test_kiosk_login_unknown_tenant_and_session_device():
    """IF-35：工位机登录校验租户号；签发的会话在 ``/kiosk/device`` 回显 KIOSK。"""

    async def _case() -> None:
        async with make_client() as client:
            anonymous = Api(client, None, device="KIOSK")

            resp = await anonymous.raw("POST", "/api/v1/kiosk/login", json={
                "tenantCode": "NO-SUCH", "account": WORKER_ACCOUNT,
                "password": STAFF_PASSWORD,
            })
            body = assert_envelope(resp, http_status=404)
            assert body["code"] == NOT_FOUND
            assert error_detail(body)["tenantCode"] == "NO-SUCH"

            resp = await anonymous.raw("GET", "/api/v1/kiosk/board")
            body = assert_envelope(resp, http_status=401)
            assert body["code"] == UNAUTHENTICATED

            async with _kiosk(client) as kiosk:
                info = await kiosk.ok("GET", "/api/v1/kiosk/device")
                assert info["device"] == "KIOSK"
                assert info["clientDevice"] == "KIOSK"

    run(_case())


@pytest.mark.contract
def test_kiosk_board_defaults_to_work_in_progress():
    """IF-36：看板默认只取 READY/DISPATCHED/RUNNING，显式传 status 时才按传入值筛。

    用全量数据范围的 admin 断言，才能把「默认筛选」和「数据范围」两件事分开；
    工人身份下的数据范围缺陷见 ``test_kiosk_board_worker_sees_assigned_task``。
    """

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            _order, running = await make_running_task(
                admin, assignee_id=db_id("employee", WORKER_BADGE))
            pending_wo = await make_work_order(admin)
            pending = (await list_tasks(admin, pending_wo["id"]))[0]
            assert pending["status"] == "PENDING"

            board = await admin.ok(
                "GET", "/api/v1/kiosk/board",
                params={"pageSize": 200, "ids": running["id"]})
            assert {"list", "total"} <= set(board)
            ids = {item["id"] for item in board["list"]}
            assert running["id"] in ids
            assert pending["id"] not in ids
            assert {item["status"] for item in board["list"]} <= {
                "READY", "DISPATCHED", "RUNNING"}

            explicit = await admin.ok(
                "GET", "/api/v1/kiosk/board",
                params={"status": "PENDING", "pageSize": 200,
                        "ids": pending["id"]})
            assert {item["status"] for item in explicit["list"]} == {"PENDING"}
            assert pending["id"] in {item["id"] for item in explicit["list"]}

            async with _kiosk(client) as kiosk:
                tasks = await kiosk.ok("GET", "/api/v1/kiosk/tasks")
                assert {"list", "total"} <= set(tasks)

    run(_case())


@pytest.mark.xfail(strict=True, reason=(
    "D-12：R3 的数据范围是 SELF，任务表按 created_by 落实范围，"
    "于是工人看不到管理员派给自己的任务，工位机看板为空"
))
@pytest.mark.permission
def test_kiosk_board_worker_sees_assigned_task():
    """IF-37：工人登录工位机后，应能看到派给自己的在制任务（当前不成立）。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            employee_id = db_id("employee", WORKER_BADGE)
            _order, task = await make_running_task(admin, assignee_id=employee_id)

            async with _kiosk(client) as kiosk:
                board = await kiosk.ok(
                    "GET", "/api/v1/kiosk/board",
                    params={"pageSize": 200, "ids": task["id"]})
                assert {"list", "total"} <= set(board)
                assert task["id"] in {item["id"] for item in board["list"]}

    run(_case())


@pytest.mark.flow
def test_kiosk_report_uses_bound_badge_and_marks_device():
    """IF-37：工位机报工沿用会话绑定的工牌，落库 device=KIOSK。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            employee_id = db_id("employee", WORKER_BADGE)
            _order, task = await make_running_task(admin, assignee_id=employee_id,
                                                   plan_qty=10)

            async with _kiosk(client) as kiosk:
                created = await kiosk.ok("POST", "/api/v1/kiosk/reports",
                                         json={"taskId": task["id"], "goodQty": 1})
                assert created["reporterId"] == employee_id
                assert tdb.scalar(
                    "SELECT device FROM work_report WHERE id = ?", (created["id"],)
                ) == "KIOSK"
                assert tdb.scalar(
                    "SELECT reporter_id FROM work_report WHERE id = ?", (created["id"],)
                ) == employee_id

                metrics = await kiosk.ok("GET", "/api/v1/kiosk/metrics")
                assert isinstance(metrics, dict) and metrics

                scan = await kiosk.ok(
                    "GET", "/api/v1/kiosk/scan/"
                           + urllib.parse.quote(
                               build_qr_payload("WO", "F001", _order["woNo"]), safe=""))
                assert scan["type"] == "WORK_ORDER"

    run(_case())


__all__ = []
