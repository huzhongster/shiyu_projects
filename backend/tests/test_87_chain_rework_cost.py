"""C02 不良记录 → 返工单 → 完工守恒 → 回填报工（不重复计产）→ 工资期间锁。

链路图
------

::

    工单开工 ──▶ 任务报工 4 件（正常产出）
                     │
               返工单（qty=2，挂 task）
                     │
        start ──▶ finish(done=1, scrap=1)   ← done+scrap 必须等于 qty
                     │
              backfill ──▶ work_report(source=REWORK, is_counted=0, wage_amount=0)
                     │
        ① 任务累计产出不变（不重复计产）
        ② 工资期间锁定时回填被拒（D-2 缺陷回归）
        ③ 返工成本不进订单成本（D-5 已知缺口）

本链路守的三个不变量
--------------------

1. **数量守恒**：返工完工必须 ``doneQty + scrapQty == qty``，否则 40018；
2. **不重复计产**：回填的报工单 ``is_counted=0``，工序产出累计不得再涨一次；
3. **锁定期不可写**：工资期间 LOCKED 之后，任何新的报工（含返工回填）
   都必须被 40908 挡住。

三条纪律（与 ``test_80`` / ``test_81`` 一致）
-------------------------------------------

1. **断言读两端**：接口回吐 + 库内事实，两边必须同时成立；
2. **业务结论优先**：不断言 HTTP 200，只断言数量、状态、计数口径；
3. **不回滚断言**：``is_counted``、``wage_amount`` 这类"看起来正常但可能
   悄悄错"的字段，全部写成硬断言。
"""

from __future__ import annotations

import pytest

from tests.support.chain import (
    INVALID_STATE,
    NOT_FOUND,
    PERIOD_LOCKED,
    QTY_RULE,
    RULE_VIOLATION,
    api_by_role,
    api_second_tenant,
    d,
    db_state,
    factory,
    make_client,
    month,
    rework_order,
    rework_roundtrip,
    run,
    tdb,
    wo_to_running,
)

pytestmark = pytest.mark.contract


def _counted_qty(task_id: int) -> int:
    """任务上「已计入产出」的合格数量（is_counted=1 才计入）。"""
    return int(d(tdb.scalar(
        "SELECT COALESCE(SUM(good_qty), 0) FROM work_report "
        "WHERE task_id = ? AND is_counted = 1 AND is_deleted = 0",
        (task_id,), 0)))


def _period_status() -> str | None:
    value = tdb.scalar("SELECT status FROM wage_period WHERE period_month = ?",
                       (month(),))
    return str(value) if value else None


# --------------------------------------------------------------------------
# 正向：返工完工 → 回填 → 不重复计产
def test_rework_backfill_keeps_output_unchanged():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api)
            wo, tasks = await wo_to_running(api, ctx["finished"]["id"], qty=10)
            task = tasks[0]

            before = _counted_qty(task["id"])
            rework = await rework_order(api, wo=wo, task_id=task["id"],
                                        process_id=task["processId"], qty=2)
            assert rework["status"] == "PENDING"

            result = await rework_roundtrip(api, rework["id"], scrap_qty=1)
            finished = result["finished"]
            assert finished["status"] == "COMPLETED"
            assert d(finished["doneQty"]) == d(1)
            assert d(finished["scrapQty"]) == d(1)
            assert db_state("rework_order", rework["id"], "backfilled") == 1

            report_id = int(result["backfill"]["reportId"])
            report = await api.ok("GET", f"/api/v1/work-reports/{report_id}")
            assert report["source"] == "REWORK"
            assert int(report["isCounted"]) == 0, "返工回填不得计入产出累计"
            assert d(report["wageAmount"]) == d(0), "回填报工不产生工资"
            assert int(report["priceMissing"]) == 1, "回填应标记单价缺失"
            assert report["approveStatus"] == "NONE"
            assert d(report["goodQty"]) == d(1), "回填数量取返工完成数"

            assert _counted_qty(task["id"]) == before, "返工回填不能让任务产出涨一次"

            # 二次回填直接拒绝（幂等保护）
            await api.fail("POST", f"/api/v1/quality/reworks/{rework['id']}/backfill",
                           code=INVALID_STATE, json={})
            assert _counted_qty(task["id"]) == before

    run(scenario())


# --------------------------------------------------------------------------
# 负向 1：完工数量必须守恒
def test_finish_rework_requires_qty_conservation():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api)
            wo, tasks = await wo_to_running(api, ctx["finished"]["id"], qty=10)
            task = tasks[0]
            rework = await rework_order(api, wo=wo, task_id=task["id"],
                                        process_id=task["processId"], qty=4)
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/start",
                         json={})

            await api.fail("POST", f"/api/v1/quality/reworks/{rework['id']}/finish",
                           code=QTY_RULE,
                           json={"doneQty": 3, "scrapQty": 0, "hours": 1})
            row = await api.ok("GET", f"/api/v1/quality/reworks/{rework['id']}")
            assert row["status"] == "IN_PROGRESS", "守恒失败不能完工"

            done = await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/finish",
                                json={"doneQty": 3, "scrapQty": 1, "hours": 1})
            assert done["status"] == "COMPLETED"
            assert db_state("rework_order", rework["id"], "backfilled") == 0

    run(scenario())


# --------------------------------------------------------------------------
# 负向 2：未完工不能回填
def test_backfill_requires_completed_rework():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api)
            wo, tasks = await wo_to_running(api, ctx["finished"]["id"], qty=10)
            task = tasks[0]
            rework = await rework_order(api, wo=wo, task_id=task["id"],
                                        process_id=task["processId"], qty=2)

            await api.fail("POST", f"/api/v1/quality/reworks/{rework['id']}/backfill",
                           code=INVALID_STATE, json={})
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/start",
                         json={})
            await api.fail("POST", f"/api/v1/quality/reworks/{rework['id']}/backfill",
                           code=INVALID_STATE, json={})
            assert db_state("rework_order", rework["id"], "backfilled") == 0

    run(scenario())


# --------------------------------------------------------------------------
# 负向 3：D-2 工资期间锁定后回填必须被拒
def test_backfill_blocked_by_locked_wage_period():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api)
            wo, tasks = await wo_to_running(api, ctx["finished"]["id"], qty=10)
            task = tasks[0]
            rework = await rework_order(api, wo=wo, task_id=task["id"],
                                        process_id=task["processId"], qty=2)
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/start",
                         json={})
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/finish",
                         json={"doneQty": 2, "scrapQty": 0, "hours": 1})

            # 兜底：别的用例可能留下锁，先解锁再走本用例
            if _period_status() == "LOCKED":
                await api.ok("POST", "/api/v1/wage/periods/unlock",
                             json={"month": month()})
            locked = await api.ok("POST", "/api/v1/wage/periods/lock",
                                  json={"month": month()})
            assert locked["status"] == "LOCKED"
            try:
                await api.fail(
                    "POST", f"/api/v1/quality/reworks/{rework['id']}/backfill",
                    code=PERIOD_LOCKED, json={})
                assert db_state("rework_order", rework["id"], "backfilled") == 0, \
                    "被拒的回填不能留下已回填标记"
            finally:
                await api.ok("POST", "/api/v1/wage/periods/unlock",
                             json={"month": month()})
            assert _period_status() == "OPEN"

            # 解锁后同一条返工单可以正常回填（说明拒绝的原因确实是工资期间）
            backfill = await api.ok(
                "POST", f"/api/v1/quality/reworks/{rework['id']}/backfill", json={})
            assert backfill["reportId"]

    run(scenario())


# --------------------------------------------------------------------------
# 负向 4：跨租户不能回填别人的返工单
def test_cross_tenant_backfill_blocked(second_tenant: dict) -> None:
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            other = await api_second_tenant(client)
            ctx = await factory(api)
            wo, tasks = await wo_to_running(api, ctx["finished"]["id"], qty=10)
            task = tasks[0]
            rework = await rework_order(api, wo=wo, task_id=task["id"],
                                        process_id=task["processId"], qty=2)
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/start",
                         json={})
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/finish",
                         json={"doneQty": 2, "scrapQty": 0, "hours": 1})

            await other.fail(
                "POST", f"/api/v1/quality/reworks/{rework['id']}/backfill",
                code=NOT_FOUND, json={})
            await other.fail("GET", f"/api/v1/quality/reworks/{rework['id']}",
                             code=NOT_FOUND)
            assert db_state("rework_order", rework["id"], "backfilled") == 0

    run(scenario())


# --------------------------------------------------------------------------
# 已知缺口 D-5：返工成本不进入订单成本
@pytest.mark.xfail(
    strict=True,
    reason=("D-5 返工成本未纳入订单成本（仅 QUALITY_COST 报表计入）；"
            "修好后本用例会 xpass 并让门禁失败，届时请同步更新 docs/21 缺陷台账"),
)
def test_rework_cost_bucket_exists_in_order_cost():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            meta = await api.ok("GET", "/api/v1/cost/meta")
            buckets = {item["value"] for item in meta["costTypes"]}
            assert "REWORK" in buckets, f"订单成本成本类型缺少返工桶：{sorted(buckets)}"

    run(scenario())


# --------------------------------------------------------------------------
# 边界：返工单必须有任务才能回填（否则只做质量记录）
def test_backfill_without_task_is_rejected():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api)
            rework = await rework_order(api, qty=2)
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/start",
                         json={})
            await api.ok("POST", f"/api/v1/quality/reworks/{rework['id']}/finish",
                         json={"doneQty": 2, "scrapQty": 0, "hours": 1})
            await api.fail("POST", f"/api/v1/quality/reworks/{rework['id']}/backfill",
                           code=RULE_VIOLATION, json={})
            assert db_state("rework_order", rework["id"], "backfilled") == 0

    run(scenario())
