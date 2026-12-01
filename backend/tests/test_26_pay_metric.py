"""按计量维度计价（F-PLT-001 / BR-PLT-001~008）。

覆盖 PRD-15 验收条款：

* AC-PLT-001：≤1000 件 0.35 / >1000 件 0.32、按日累计、分段累加
  → 单日 1200 件 = 1000×0.35 + 200×0.32 = 414.00；
* AC-PLT-002：计重方案（kg，0.8 元/kg）报 125.5kg → 100.40；
* AC-PLT-003：表达式含未知函数保存被拒，提示精确到字符位置；
* AC-PLT-005：报工后改方案单价，历史报工金额与快照不变。
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.errors import AppError
from app.services.pay_engine import PayInput, calculate, cumulative_tier_amount
from tests import factories as f
from tests.conftest import api_by_role, make_client, run
from tests.support.api import Api
from tests.support import db as tdb


class _Tier:
    def __init__(self, min_qty, price, max_qty=None):
        self.min_qty, self.price, self.max_qty = min_qty, price, max_qty


TIERS = [_Tier(0, "0.35", 1000), _Tier(1000, "0.32", None)]


# --------------------------------------------------------------- 纯函数
def test_progressive_tier_is_cumulative():
    """AC-PLT-001：分段累加，而不是命中段单价 × 全量。"""
    assert cumulative_tier_amount(TIERS, Decimal("800")) == Decimal("280.00")
    assert cumulative_tier_amount(TIERS, Decimal("1200")) == Decimal("414.00")
    assert cumulative_tier_amount(TIERS, Decimal("0")) == Decimal("0.00")


def test_progressive_daily_offset():
    """按日累计：当日已报 1000 件，本单 200 件只落 0.32 段。"""
    payload = PayInput(
        good_qty=Decimal("200"),
        metric="QTY",
        tier_mode="PROGRESSIVE",
        tier_scope="DAY",
        tier_offset=Decimal("1000"),
        tiers=tuple(TIERS),
    )
    result = calculate(payload)
    assert result.amount == Decimal("64.00")
    assert result.breakdown["tierMode"] == "PROGRESSIVE"
    assert Decimal(str(result.breakdown["tierOffset"])) == Decimal("1000")


def test_flat_tier_keeps_legacy_semantics():
    """FLAT（默认）仍是「命中段单价 × 总量」，保护历史行为。"""
    result = calculate(PayInput(good_qty=Decimal("1200"), tiers=tuple(TIERS)))
    assert result.amount == Decimal("384.00")
    assert result.unit_price == Decimal("0.3200")


def test_weight_metric_priced_per_kg():
    """AC-PLT-002：125.5kg × 0.8 = 100.40。"""
    result = calculate(
        PayInput(
            good_qty=Decimal("0"),
            metric="WEIGHT",
            metric_value=Decimal("125.5"),
            unit_price=Decimal("0.8"),
            template="PIECE",
        )
    )
    assert result.amount == Decimal("100.40")


def test_weight_metric_without_value_is_zero():
    """BR-PLT-007：计重维度不静默退化为数量。"""
    result = calculate(
        PayInput(good_qty=Decimal("50"), metric="WEIGHT", unit_price=Decimal("0.8"))
    )
    assert result.amount == Decimal("0.00")


def test_unknown_function_reports_position():
    """AC-PLT-003：未知函数被拒且带字符位置。"""
    with pytest.raises(AppError) as exc:
        calculate(
            PayInput(
                good_qty=Decimal("1"),
                unit_price=Decimal("1"),
                expression="unit_price * metric_value + SUM(1)",
            )
        )
    detail = getattr(exc.value, "detail", None) or {}
    assert detail.get("function") == "SUM"
    assert detail.get("position") == 29


def test_if_and_zeroif_helpers():
    """表达式允许 IF / ZEROIF（归一为 if_ / zeroif）。"""
    assert calculate(
        PayInput(good_qty=Decimal("10"), unit_price=Decimal("2"),
                 expression="IF(good_qty > 5, 20, 5)")
    ).amount == Decimal("20.00")
    assert calculate(
        PayInput(good_qty=Decimal("0"), unit_price=Decimal("2"),
                 expression="ZEROIF(100, good_qty == 0)")
    ).amount == Decimal("0.00")


# --------------------------------------------------------------- 接口链路
def test_api_simulate_progressive_and_offset():
    """AC-PLT-001 接口侧：日累计偏移 + 分段累加。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_by_role(client, "R1")
            scheme = await f.make_pay_scheme(
                api,
                metric="QTY",
                tierMode="PROGRESSIVE",
                tierScope="DAY",
                tiers=[
                    {"minQty": 0, "price": "0.35"},
                    {"minQty": 1000, "price": "0.32"},
                ],
            )

            first = await api.ok(
                "GET",
                f"/api/v1/pay-schemes/{scheme['id']}/simulate",
                params={"qty": 1200},
            )
            assert Decimal(str(first["amount"])) == Decimal("414.00")
            assert first["tierMode"] == "PROGRESSIVE"
            assert first["tierScope"] == "DAY"

            second = await api.ok(
                "GET",
                f"/api/v1/pay-schemes/{scheme['id']}/simulate",
                params={"qty": 200, "tierOffset": 1000},
            )
            assert Decimal(str(second["amount"])) == Decimal("64.00")

            flat = await f.make_pay_scheme(
                api,
                metric="QTY",
                tiers=[{"minQty": 0, "price": "0.35"},
                       {"minQty": 1000, "price": "0.32"}],
            )
            legacy = await api.ok(
                "GET", f"/api/v1/pay-schemes/{flat['id']}/simulate", params={"qty": 1200}
            )
            assert Decimal(str(legacy["amount"])) == Decimal("384.00")
            assert legacy["tierMode"] == "FLAT"

    run(scenario())


def test_api_pay_scheme_metric_validation():
    """BR-PLT-007 / AC-PLT-003：维度与表达式在保存时即校验。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_by_role(client, "R1")

            await api.fail(
                "POST",
                "/api/v1/pay-schemes",
                code=40007,
                json={"code": f.uniq("PS"), "name": "坏维度", "metric": "MONEY"},
            )
            await api.fail(
                "POST",
                "/api/v1/pay-schemes",
                code=40001,
                json={"code": f.uniq("PS"), "name": "缺单位", "metric": "WEIGHT"},
            )
            bad = await api.fail(
                "POST",
                "/api/v1/pay-schemes",
                code=40011,
                json={
                    "code": f.uniq("PS"),
                    "name": "坏公式",
                    "metric": "QTY",
                    "expression": "unit_price * metric_value + SUM(1)",
                },
            )
            assert "SUM" in bad["message"]
            assert "29" in bad["message"]

            unit = await f.make_unit(api, name="千克", dimension="WEIGHT", isBase=1)
            ok = await f.make_pay_scheme(
                api, metric="WEIGHT", metricUnitId=unit["id"], unitPrice="0.8"
            )
            assert ok["metric"] == "WEIGHT"
            assert ok["metricUnitId"] == unit["id"]

            sim = await api.ok(
                "GET",
                f"/api/v1/pay-schemes/{ok['id']}/simulate",
                params={"qty": 0, "metricQty": "125.5"},
            )
            assert Decimal(str(sim["amount"])) == Decimal("100.40")

    run(scenario())


def test_api_price_change_keeps_history():
    """AC-PLT-005：改价只影响新报工，历史金额与快照不变。"""

    async def scenario() -> None:
        async with make_client() as client:
            api: Api = await api_by_role(client, "R1")
            _order, task = await f.make_running_task(api, plan_qty=50)
            scheme = await f.make_pay_scheme(
                api,
                processId=task["processId"],
                employeeId=f.seed_id("employee", "E001"),
                unitPrice="1.2345",
                priority=100000,
            )
            old = await f.make_report(api, task["id"], goodQty=10)
            assert Decimal(str(old["wageAmount"])) == Decimal("12.35")

            await api.ok(
                "PUT", f"/api/v1/pay-schemes/{scheme['id']}", json={"unitPrice": "2.0000"}
            )

            again = await api.ok("GET", f"/api/v1/work-reports/{old['id']}")
            assert Decimal(str(again["wageAmount"])) == Decimal("12.35")
            snapshot = again.get("paySnapshot") or {}
            assert Decimal(str(snapshot.get("unitPrice"))) == Decimal("1.2345")

            fresh = await f.make_report(api, task["id"], goodQty=10)
            assert Decimal(str(fresh["wageAmount"])) == Decimal("20.00")

            row = tdb.fetch_one(
                "SELECT wage_amount FROM work_report WHERE id = ?", (old["id"],)
            )
            assert Decimal(str(row["wage_amount"])) == Decimal("12.35")

            # 自清理：不把高优先级方案留给后续用例
            await api.ok("DELETE", f"/api/v1/pay-schemes/{scheme['id']}")

    run(scenario())
