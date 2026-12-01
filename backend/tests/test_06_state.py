"""状态机层：9 台机器的迁移矩阵 + 关键业务的 HTTP 落点。

对应计划 item 19（``test_06_state.py``）。矩阵部分直接以
``app.services.state_machines`` 为准生成期望，避免手抄规则表漂移；
HTTP 部分验证服务层确实把非法流转翻译成 ``40013`` 并回吐
``detail.allowedEvents``。
"""

from __future__ import annotations

import pytest

from app.core.errors import AppError, ErrorCode
from app.services.state_machines import LABELS, MACHINES, allowed_events, transit
from tests.conftest import api_of, make_client, run
from tests.factories import (
    make_approved_report,
    make_purchase_order,
    make_running_task,
    make_stock_order,
    make_work_order,
    start_work_order,
)

ALL_EVENTS = sorted({event for machine in MACHINES.values()
                     for row in machine.values() for event in row} | set(LABELS))


def _legal_pairs() -> list[tuple[str, str, str, str]]:
    return [
        (name, state, event, target)
        for name, machine in sorted(MACHINES.items())
        for state, row in sorted(machine.items())
        for event, target in sorted(row.items())
    ]


def _illegal_pairs() -> list[tuple[str, str, str]]:
    return [
        (name, state, event)
        for name, machine in sorted(MACHINES.items())
        for state, row in sorted(machine.items())
        for event in ALL_EVENTS
        if event not in row
    ]


# --------------------------------------------------------------------------- 矩阵
@pytest.mark.parametrize("name,state,event,target", _legal_pairs(),
                         ids=lambda value: str(value))
def test_legal_transitions(name: str, state: str, event: str, target: str) -> None:
    if target == "DELETED":
        # 删除统一走删除接口，状态机拒绝 DELETED 事件
        with pytest.raises(AppError) as excinfo:
            transit(name, state, event)
        assert excinfo.value.code == ErrorCode.VALIDATION
        return
    assert transit(name, state, event) == target


@pytest.mark.parametrize("name,state,event", _illegal_pairs(),
                         ids=lambda value: str(value))
def test_illegal_transitions_return_40013(name: str, state: str, event: str) -> None:
    with pytest.raises(AppError) as excinfo:
        transit(name, state, event)
    error = excinfo.value
    assert error.code == ErrorCode.INVALID_STATE
    assert error.detail["machine"] == name
    assert error.detail["current"] == state
    assert error.detail["event"] == event
    assert error.detail["allowedEvents"] == allowed_events(name, state)


def test_every_supported_event_has_label() -> None:
    missing = [event for event in ALL_EVENTS if event not in LABELS]
    assert not missing, f"缺少事件中文名：{missing}"


def test_terminal_states_allow_nothing() -> None:
    terminals = {
        name: sorted(state for state, row in machine.items() if not row)
        for name, machine in MACHINES.items()
    }
    assert terminals["work_order"] == ["CANCELLED", "MERGED", "SPLIT"]
    assert terminals["report"] == ["REVERSED"]
    assert terminals["stock_order"] == ["VOID"]
    # EXPIRED 为第三批新增：报价单/合同超有效期后由 EXPIRE 事件进入，属于终态
    assert terminals["biz_doc"] == ["CANCELLED", "CLOSED", "EXPIRED"]
    assert terminals["rework"] == ["COMPLETED", "SCRAPPED"]
    assert terminals["stocktake"] == ["DONE", "VOID"]
    assert terminals["inspection"] == ["VOID"]
    assert terminals["ecn"] == ["CANCELLED", "CLOSED"]
    assert terminals["concession"] == ["CANCELLED", "CLOSED"]
    for name, states in terminals.items():
        for state in states:
            assert allowed_events(name, state) == [], f"{name}.{state} 应为终态"


def test_unknown_state_is_terminal() -> None:
    """未知状态（历史脏数据）一律视为无可用事件。"""
    for name in MACHINES:
        assert allowed_events(name, "NO_SUCH_STATE") == []


# --------------------------------------------------------------------------- 工单
def test_work_order_draft_rejects_finish() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api)
            body = await api.fail("POST", f"/api/v1/work-orders/{order['id']}/finish",
                                  json={}, code=40013)
            detail = body["data"]["detail"]
            assert detail["machine"] == "work_order"
            assert detail["current"] == "DRAFT"
            assert detail["allowedEvents"] == allowed_events("work_order", "DRAFT")

    run(_case())


def test_work_order_start_twice_is_rejected() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api)
            await start_work_order(api, order["id"])
            body = await api.fail("POST", f"/api/v1/work-orders/{order['id']}/start",
                                  json={}, code=40013)
            assert body["data"]["detail"]["current"] == "RUNNING"
            assert body["data"]["detail"]["allowedEvents"] == allowed_events(
                "work_order", "RUNNING")

    run(_case())


def test_work_order_full_path_is_reachable() -> None:
    """DRAFT → RUNNING → RUNNING（撤回）→ CANCELLED 全链路可达。"""

    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api)
            assert order["status"] == "DRAFT"
            wo = order["id"]

            running = await start_work_order(api, wo)
            assert running["status"] == "RUNNING"

            # 完工需全部工序完成（40014），本用例只验证状态机可达性
            unfinished = await api.fail("POST", f"/api/v1/work-orders/{wo}/finish",
                                        json={}, code=40014)
            assert unfinished["data"]["detail"]

            # 撤回把工单退回草稿（RUNNING -WITHDRAW-> DRAFT）
            withdrawn = await api.ok("POST", f"/api/v1/work-orders/{wo}/withdraw", json={})
            assert withdrawn["status"] == "DRAFT"

            cancelled = await api.ok("POST", f"/api/v1/work-orders/{wo}/cancel",
                                     json={"reason": "状态机用例"})
            assert cancelled["status"] == "CANCELLED"

            # 终态：任何事件都不允许
            body = await api.fail("POST", f"/api/v1/work-orders/{wo}/start", json={},
                                  code=40013)
            assert body["data"]["detail"]["allowedEvents"] == []

    run(_case())


# --------------------------------------------------------------------------- 任务
def test_task_claim_twice_is_rejected() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api)
            await start_work_order(api, order["id"])
            task = (await api.ok("GET", f"/api/v1/work-orders/{order['id']}/tasks"))[0]
            if task["status"] == "PENDING":
                await api.ok("POST", f"/api/v1/tasks/{task['id']}/reset", json={})
            await api.ok("POST", f"/api/v1/tasks/{task['id']}/claim", json={})
            body = await api.fail("POST", f"/api/v1/tasks/{task['id']}/claim", json={},
                                  code=40013)
            detail = body["data"]["detail"]
            assert detail["machine"] == "task"
            assert "CLAIM" not in detail["allowedEvents"]

    run(_case())


# --------------------------------------------------------------------------- 报工
def test_report_reject_after_approve_is_rejected() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            _, task = await make_running_task(api)
            report = await make_approved_report(api, task["id"])
            assert report["approveStatus"] == "APPROVED"
            # 审批本身幂等；这里验证 APPROVED 后不允许「驳回」
            body = await api.fail("POST", f"/api/v1/work-reports/{report['id']}/reject",
                                  json={"reason": "状态机用例"}, code=40013)
            assert body["message"]

    run(_case())


# --------------------------------------------------------------------------- 库存单
def test_stock_order_void_then_confirm_is_rejected() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            # 只有已确认单据可以作废（业务规则比状态机更严）
            confirmed = await make_stock_order(api, confirm=True)
            await api.ok("POST", f"/api/v1/stock/orders/{confirmed['id']}/void",
                         json={"reason": "状态机用例"})
            body = await api.fail("POST", f"/api/v1/stock/orders/{confirmed['id']}/confirm",
                                  json={}, code=40013)
            assert body["message"]

    run(_case())


# --------------------------------------------------------------------------- 购销单
def test_purchase_order_audit_twice_is_rejected() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_purchase_order(api)
            await api.ok("POST", f"/api/v1/purchase/orders/{order['id']}/audit", json={})
            body = await api.fail("POST", f"/api/v1/purchase/orders/{order['id']}/audit",
                                  json={}, code=40013)
            detail = body["data"]["detail"]
            assert detail["machine"] == "biz_doc"
            assert detail["current"] == "AUDITED"
            assert "AUDIT" not in detail["allowedEvents"]

    run(_case())
