"""性能与并发路径（``-m slow`` 才执行）。

断言采用**相对基线**与**业务不变量**，不写死毫秒数——不同机器差异太大。
绝对预算只作为宽松兜底（SQLite + 单进程）。
"""

from __future__ import annotations

import statistics
import time
import uuid

import pytest

from tests import factories as f
from tests.conftest import api_by_role, make_client, run
from tests.support import db

pytestmark = pytest.mark.slow

ROUNDS = 30
P95_BUDGET_MS = 800.0


def _p95(samples: list[float]) -> float:
    if len(samples) < 5:
        return max(samples)
    ordered = sorted(samples)
    index = max(int(round(0.95 * (len(ordered) - 1))), 0)
    return ordered[index]


async def _time_calls(api, path: str, rounds: int = ROUNDS, **kwargs) -> list[float]:
    samples: list[float] = []
    for _ in range(rounds):
        started = time.perf_counter()
        await api.ok("GET", path, **kwargs)
        samples.append((time.perf_counter() - started) * 1000)
    return samples


def test_list_endpoint_p95_within_relative_baseline(seeded):
    """业务列表的 P95 不得超过基础资料列表的 10 倍（相对基线）。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            base = await _time_calls(api, "/api/v1/units", rounds=ROUNDS)
            heavy = await _time_calls(api, "/api/v1/work-orders", rounds=ROUNDS)
            base_p95, heavy_p95 = _p95(base), _p95(heavy)
            assert base_p95 < P95_BUDGET_MS, f"基础列表过慢：{base_p95:.1f}ms"
            assert heavy_p95 < max(P95_BUDGET_MS, base_p95 * 10), (
                f"业务列表相对基线过慢：{heavy_p95:.1f}ms vs {base_p95:.1f}ms"
            )

    run(scenario())


def test_report_query_p95_budget(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R6")
            samples = await _time_calls(
                api, "/api/v1/reports/production_output/query",
                params={"dim": "process"},
            )
            assert _p95(samples) < P95_BUDGET_MS, f"报表 P95 过高：{_p95(samples):.1f}ms"

    run(scenario())


def test_trace_endpoint_soft_budget(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order, task = await f.make_running_task(api, plan_qty=10)
            product_id = order["lines"][0]["productId"] if order.get("lines") else None
            if product_id is None:
                product_id = f.seed_id("product", "P001")
            samples = await _time_calls(
                api, "/api/v1/stock/trace", rounds=10,
                params={"productId": product_id},
            )
            assert max(samples) < 3000, f"追溯最慢 {max(samples):.1f}ms，超过 3s 软预算"

    run(scenario())


def test_deep_paging_rejected():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail(
                "GET", "/api/v1/work-orders", code=40012,
                params={"page": 10000, "pageSize": 200},
            )
            await api.fail("GET", "/api/v1/work-orders", code=40001,
                           params={"pageSize": 5000})
            data = await api.ok("GET", "/api/v1/work-orders",
                                params={"pageSize": 200})
            assert data["pageSize"] == 200

    run(scenario())


def test_hundred_report_submissions_never_over_produce(seeded):
    """顺序连续报工 100 次：任务良品始终不超过派工量。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            order, task = await f.make_running_task(api, plan_qty=20)
            accepted = 0
            for _ in range(100):
                body = await api.raw("POST", "/api/v1/work-reports", json={
                    "taskId": task["id"],
                    "reporterId": f.seed_id("employee", "E001"),
                    "goodQty": 1,
                    "clientUuid": str(uuid.uuid4()),
                })
                payload = body.json()
                if payload.get("code") == 0:
                    accepted += 1
                else:
                    assert payload["code"] in {40905, 40013, 40001}, payload
            current = await api.ok("GET", f"/api/v1/tasks/{task['id']}")
            good = float(current.get("goodQty") or 0)
            assert good <= 20, f"良品 {good} 超过派工量"
            counted = db.scalar(
                "SELECT COALESCE(SUM(good_qty), 0) FROM work_report"
                " WHERE task_id = ? AND is_deleted = 0 AND is_reverse = 0"
                " AND approve_status = 'APPROVED'",
                (task["id"],),
            )
            assert float(counted) == pytest.approx(good, abs=1e-6)
            submitted = db.scalar(
                "SELECT COALESCE(SUM(good_qty), 0) FROM work_report"
                " WHERE task_id = ? AND is_deleted = 0 AND is_reverse = 0",
                (task["id"],),
            )
            assert accepted >= 1 and float(submitted) == pytest.approx(
                float(accepted), abs=1e-6
            )

    run(scenario())


def test_numbering_no_duplicates_in_hundred_calls(seeded):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            numbers = set()
            for _ in range(100):
                order = await f.make_work_order(api, planQty=1)
                assert order["woNo"] not in numbers, f"工单号重复：{order['woNo']}"
                numbers.add(order["woNo"])
            assert len(numbers) == 100

    run(scenario())


def test_pagination_latency_stays_flat(seeded):
    """深分页相对首页不应爆炸（有索引 + 上限保护）。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            first = await _time_calls(api, "/api/v1/work-orders",
                                      params={"page": 1, "pageSize": 50}, rounds=10)
            deeper = await _time_calls(api, "/api/v1/work-orders",
                                       params={"page": 20, "pageSize": 50}, rounds=10)
            assert _p95(deeper) < max(P95_BUDGET_MS, _p95(first) * 5)

    run(scenario())


def test_latency_distribution_is_not_bimodal(seeded):
    """大量请求下中位数与 P95 不应差一个数量级（避免偶发长尾）。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            samples = await _time_calls(api, "/api/v1/products", rounds=50)
            median = statistics.median(samples)
            assert _p95(samples) < max(P95_BUDGET_MS, median * 10)

    run(scenario())
