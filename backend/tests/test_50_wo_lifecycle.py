"""工单生命周期：状态机补齐（MF-005）+ 完工自动入库（WM-009）。

PRD §15.2 要求工单能表达「已排产 / 已派工 / 已暂停 / 已入库」，
本文件把它压成一条可以真跑的链路，并断言**数据库事实**：

1. 每个状态只能由对应事件进入，跳步要报 40013；
2. 暂停必须填原因；
3. 末道工序报工完成后自动生成 ``biz_type=PROD_IN`` 的完工入库单与成品批次；
4. 完工入库幂等（重复触发不会重复入库），入库单可撤回。
"""

from __future__ import annotations

from tests.conftest import api_of, make_client, run, tdb
from tests.factories import (
    list_tasks,
    make_approved_report,
    make_work_order,
    seed_id,
)

#: 状态流转不允许
INVALID_STATE = 40013
#: 缺少必填参数
MISSING_PARAM = 40002


def _emp() -> int:
    return seed_id("employee", "E001")


async def _assign(api, task: dict) -> dict:
    """把任务指给 E001（已指派的直接返回）。"""
    if task["status"] in ("DISPATCHED", "RUNNING"):
        return task
    return await api.ok(
        "POST",
        f"/api/v1/tasks/{task['id']}/dispatch",
        json={"assigneeType": "EMPLOYEE", "assigneeId": _emp()},
    )


async def _assign_all(api, wo_id: int) -> list[dict]:
    tasks = await list_tasks(api, wo_id)
    for task in tasks:
        await _assign(api, task)
    return await list_tasks(api, wo_id)


async def _run_through(api, wo_id: int, qty: int) -> list[dict]:
    """按工序顺序「派工 → 开工 → 足量报工」，把整条路线跑完。"""
    for _ in range(12):
        tasks = await list_tasks(api, wo_id)
        todo = [t for t in tasks if t["status"] not in ("DONE", "SKIPPED")]
        if not todo:
            return tasks
        task = todo[0]
        if task["status"] == "PENDING":
            # 前置未完成的并行分支不动它，避免死循环
            if not any(t["status"] in ("READY", "DISPATCHED", "RUNNING") for t in tasks):
                break
            continue
        task = await _assign(api, task)
        if task["status"] != "RUNNING":
            task = await api.ok("POST", f"/api/v1/tasks/{task['id']}/start", json={})
        await make_approved_report(api, task["id"], goodQty=qty, defectQty=0)
    return await list_tasks(api, wo_id)


def _receipts(wo_id: int) -> list[dict]:
    return tdb.fetch_all(
        "SELECT * FROM stock_order WHERE wo_id = ? AND biz_type = 'PROD_IN' "
        "AND is_deleted = 0 ORDER BY id",
        (wo_id,),
    )


# --------------------------------------------------------------------------- 状态机
def test_work_order_lifecycle_hits_every_prd_state() -> None:
    """待生产 → 已排产 → 已派工 → 生产中 → 已暂停 → 生产中 → 已完工 → 已入库。"""
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=6)
            wo_id = order["id"]
            assert order["status"] == "DRAFT"

            planned = await api.ok("POST", f"/api/v1/work-orders/{wo_id}/plan", json={})
            assert planned["status"] == "PLANNED"
            assert planned["plannedAt"]

            tasks = await _assign_all(api, wo_id)
            detail = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
            assert detail["status"] == "DISPATCHED"

            # 撤销派工回到已排产，再显式派工一次（此时任务已有指派对象）
            back = await api.ok("POST", f"/api/v1/work-orders/{wo_id}/undispatch", json={})
            assert back["status"] == "PLANNED"
            dispatched = await api.ok("POST", f"/api/v1/work-orders/{wo_id}/dispatch", json={})
            assert dispatched["status"] == "DISPATCHED"

            running = await api.ok("POST", f"/api/v1/work-orders/{wo_id}/start", json={})
            assert running["status"] == "RUNNING"
            assert [t["status"] for t in tasks][0] in ("DISPATCHED", "READY")

            await api.fail(
                "POST", f"/api/v1/work-orders/{wo_id}/pause", json={},
                code=MISSING_PARAM,
            )
            paused = await api.ok(
                "POST", f"/api/v1/work-orders/{wo_id}/pause",
                json={"reason": "缺料等待"},
            )
            assert paused["status"] == "PAUSED"
            assert paused["pauseReason"] == "缺料等待"

            # 暂停中不允许开新工序
            task = (await list_tasks(api, wo_id))[0]
            await api.fail(
                "POST", f"/api/v1/tasks/{task['id']}/start", json={},
                code=INVALID_STATE,
            )

            resumed = await api.ok("POST", f"/api/v1/work-orders/{wo_id}/resume", json={})
            assert resumed["status"] == "RUNNING"

    run(_case())


def test_state_machine_rejects_skipping_states() -> None:
    """不能从待生产直接「完工入库」，也不能撤销派工到不存在的状态。"""
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=3)
            wo_id = order["id"]

            await api.fail(
                "POST", f"/api/v1/work-orders/{wo_id}/stock-in", json={},
                code=INVALID_STATE,
            )
            await api.fail(
                "POST", f"/api/v1/work-orders/{wo_id}/undispatch", json={},
                code=INVALID_STATE,
            )
            await api.fail(
                "POST", f"/api/v1/work-orders/{wo_id}/resume", json={},
                code=INVALID_STATE,
            )

            # 撤销排产回到待生产
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/plan", json={})
            back = await api.ok("POST", f"/api/v1/work-orders/{wo_id}/unplan", json={})
            assert back["status"] == "DRAFT"

    run(_case())


def test_assign_task_auto_moves_planned_order_to_dispatched() -> None:
    """派工的**事实**是有任务指到了人，所以指派任务后工单自动变成已派工。"""
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=4)
            wo_id = order["id"]
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/plan", json={})
            task = (await list_tasks(api, wo_id))[0]
            await _assign(api, task)
            detail = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
            assert detail["status"] == "DISPATCHED"

    run(_case())


# --------------------------------------------------------------------------- 自动入库
def test_finish_receipt_creates_batch_and_stock_in() -> None:
    """末道工序报完 → 自动入库单 + 成品批次；完工入库后状态到已入库。"""
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=6)
            wo_id = order["id"]
            product_id = order["productId"]
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/start", json={})

            tasks = await _run_through(api, wo_id, 6)
            assert all(task["status"] == "DONE" for task in tasks), tasks

            receipts = _receipts(wo_id)
            assert len(receipts) == 1, receipts
            assert float(receipts[0]["total_qty"]) == 6.0
            assert receipts[0]["status"] == "CONFIRMED"
            assert receipts[0]["src_doc_type"] == "work_order"

            batch = tdb.fetch_one(
                "SELECT * FROM batch WHERE product_id = ? AND batch_no = ?",
                (product_id, order["woNo"]),
            )
            assert batch is not None, "完工入库应生成成品批次"

            finished = await api.ok(
                "POST", f"/api/v1/work-orders/{wo_id}/finish", json={"force": True},
            )
            assert finished["status"] == "FINISHED"
            # 幂等：完工不会重复入库
            assert len(_receipts(wo_id)) == 1
            assert finished["receivedQty"] == 6.0

            received = await api.ok("POST", f"/api/v1/work-orders/{wo_id}/stock-in", json={})
            assert received["status"] == "RECEIVED"
            assert received["receivedAt"]

            await api.fail(
                "POST", f"/api/v1/work-orders/{wo_id}/withdraw-stock-in", json={},
                code=MISSING_PARAM,
            )
            back = await api.ok(
                "POST", f"/api/v1/work-orders/{wo_id}/withdraw-stock-in",
                json={"reason": "数量填错"},
            )
            assert back["status"] == "FINISHED"
            assert all(row["status"] == "VOID" for row in _receipts(wo_id))

    run(_case())


def test_auto_receive_is_idempotent_across_repeated_reports() -> None:
    """同一工序多次报工，只按「产出量 − 已入库量」补差额，不重复建单。"""
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=10)
            wo_id = order["id"]
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/start", json={})

            tasks = await _run_through(api, wo_id, 10)
            assert all(task["status"] == "DONE" for task in tasks)
            first = _receipts(wo_id)
            assert len(first) == 1

            # 末道工序再补报 4 件（超产）：应新增差额入库
            last = tasks[-1]
            await make_approved_report(api, last["id"], goodQty=4, defectQty=0)
            rows = _receipts(wo_id)
            assert len(rows) == 2, rows
            assert float(rows[-1]["total_qty"]) == 4.0

    run(_case())


def test_auto_receive_waits_until_last_process_done() -> None:
    """中间工序报完不该入库，避免半成品提前记成品。"""
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            order = await make_work_order(api, planQty=5)
            wo_id = order["id"]
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/start", json={})

            task = (await list_tasks(api, wo_id))[0]
            task = await _assign(api, task)
            await api.ok("POST", f"/api/v1/tasks/{task['id']}/start", json={})
            await make_approved_report(api, task["id"], goodQty=5, defectQty=0)

            assert _receipts(wo_id) == []

    run(_case())
