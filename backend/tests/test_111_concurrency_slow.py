"""第 111 组 · 并发写（默认不跑，用 ``-m slow`` 显式执行）。

默认 ``addopts = "-m 'not slow'"`` 会跳过本文件：并发用例对时序敏感、耗时也长，
不适合进每次回归。需要验证时：

    python -m pytest tests/test_111_concurrency_slow.py -q -m slow

两个真问题：

1. **同一幂等键并发**：中间件是「先查、再插占位」的两步，理论上两个并发请求
   都能通过查询。若真的都放行，客户表会出现两行 —— 幂等键形同虚设。
2. **超报并发**：报工数量校验读的是「已报总量」，两个并发请求可能都读到旧值，
   双双通过校验，超出计划数量。

SQLite 在写事务上是串行的，所以这里跑通不代表 MySQL 下也安全，但它能抓到
应用层「先读后写」的窗口。
"""

from __future__ import annotations

import asyncio

import pytest

from tests.conftest import api_of, make_client, run
from tests.factories import make_running_task, seed_id, uniq
from tests.support import db as tdb

pytestmark = [pytest.mark.slow, pytest.mark.idem]

IDEMPOTENT_IN_PROGRESS = 40903


async def _gather(api, calls: list[tuple[str, str, dict]]) -> list[dict]:
    """并发发出多个请求，返回各自的响应信封（顺序与入参一致）。"""
    return await asyncio.gather(*(
        api.call(method, path, **kwargs) for method, path, kwargs in calls))


@pytest.mark.xfail(strict=True, reason=(
    "D-17：幂等中间件是“先查再插占位”的两步，同一 Idempotency-Key 并发两次都放行，"
    "两个请求都 code=0"))
@pytest.mark.idem
def test_same_idempotency_key_twice_writes_one_row(seeded):
    """同一 ``Idempotency-Key`` 并发两次：只允许一次成功、只落一行。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            key = uniq("race_")
            code = uniq("RC")
            payload = {"code": code, "name": "并发幂等客户"}
            calls = [
                ("POST", "/api/v1/customers",
                 {"json": payload, "headers": {"Idempotency-Key": key}}),
                ("POST", "/api/v1/customers",
                 {"json": payload, "headers": {"Idempotency-Key": key}}),
            ]
            bodies = await _gather(admin, calls)
            codes = sorted(body["code"] for body in bodies)
            rows = tdb.count("customer", "code = ?", (code,))

            assert (codes.count(0), rows) == (1, 1), (
                f"幂等键并发失效：codes={codes}，客户行数={rows}")

    run(_case())


@pytest.mark.xfail(strict=True, reason=(
    "D-18：报工数量校验先读累计再写入，无行锁/唯一约束，并发两次都通过，"
    "累计 2 件超出计划 1 件"))
@pytest.mark.invariant
def test_concurrent_reports_do_not_overshoot_plan_qty(seeded):
    """计划 1 件、两个并发报工各报 1 件：累计允许量不得被突破。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            _order, task = await make_running_task(admin, plan_qty=1)
            payload = {
                "taskId": task["id"],
                "reporterId": seed_id("employee", "E001"),
                "goodQty": 1,
                "defectQty": 0,
            }
            bodies = await _gather(admin, [
                ("POST", "/api/v1/work-reports", {"json": payload}),
                ("POST", "/api/v1/work-reports", {"json": payload}),
            ])
            codes = [body["code"] for body in bodies]

            reported = tdb.scalar(
                "SELECT COALESCE(SUM(good_qty), 0) FROM work_report "
                "WHERE task_id = ?", (task["id"],))
            assert float(reported or 0) <= 1, (
                f"并发报工累计 {reported} 件，超出计划 1 件；codes={codes}")

    run(_case())
