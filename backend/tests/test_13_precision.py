"""数值精度测试：Decimal 一律 ROUND_HALF_UP，金额 2 位、数量 4 位、成本 6 位。

覆盖两层：
1. 计薪引擎纯函数（``pay_engine``）——舍入、阶梯、表达式、不良/返工、分配；
2. 真实接口链路——报工落库工资、单据汇总金额、库存均价精度。
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.errors import AppError
from app.services.pay_engine import (
    PayInput,
    apply_clamp,
    calculate,
    money,
    qty,
    split_amount,
)
from tests import factories as f
from tests.conftest import api_by_role, make_client, run, tdb


class _Tier:
    def __init__(self, min_qty, price, max_qty=None):
        self.min_qty, self.price, self.max_qty = min_qty, price, max_qty


# ------------------------------------------------------------------ 引擎：舍入
def test_money_round_half_up():
    assert money("2.345") == Decimal("2.35")
    assert money("2.344") == Decimal("2.34")
    assert money("0.005") == Decimal("0.01"), "0.005 必须进位（HALF_UP 而非银行家舍入）"
    assert money("-2.345") == Decimal("-2.35"), "负数按绝对值进位"
    assert money(None) == Decimal("0.00")


def test_qty_keeps_four_decimals():
    assert qty("1.00005") == Decimal("1.0001")
    assert qty("1.00004") == Decimal("1.0000")
    assert qty(2) == Decimal("2.0000")


def test_decimal_math_has_no_float_drift():
    """0.1 + 0.2 累加 100 次必须精确等于 10.00。"""
    total = Decimal("0")
    for _ in range(100):
        total += money("0.1") + money("0.2")
    assert money(total) == Decimal("30.00")


# ------------------------------------------------------------------ 引擎：计价
def test_piece_amount_rounding():
    result = calculate(PayInput(good_qty=Decimal("3"), unit_price=Decimal("1.2345")))
    assert result.amount == Decimal("3.70")  # 3.7035 → 3.70
    assert str(result.unit_price) == "1.2345"


def test_quantity_precision_amount():
    """125.5 × 0.8 = 100.40，不允许出现 100.40000000000001。"""
    result = calculate(PayInput(good_qty=Decimal("125.5"), unit_price=Decimal("0.8")))
    assert result.amount == Decimal("100.40")
    assert str(result.amount) == "100.40"


def test_tier_picks_bracket_price():
    """阶梯命中后按该段单价计价（≤1000 用 0.35，>1000 用 0.32）。"""
    tiers = [_Tier(0, "0.35", 1000), _Tier(1000, "0.32", None)]
    low = calculate(PayInput(good_qty=Decimal("800"), tiers=tiers))
    assert low.amount == Decimal("280.00")
    assert low.unit_price == Decimal("0.3500")

    high = calculate(PayInput(good_qty=Decimal("1200"), tiers=tiers))
    assert high.unit_price == Decimal("0.3200")
    assert high.amount == Decimal("384.00")  # 1200 × 0.32
    assert high.tier_min_qty == Decimal("1000")


def test_expression_evaluated_and_rounded():
    payload = PayInput(
        good_qty=Decimal("7"), unit_price=Decimal("2"),
        expression="max(20, good_qty * unit_price + defect_qty)",
        defect_qty=Decimal("1"),
    )
    assert calculate(payload).amount == Decimal("20.00"), "max() 生效"


def test_expression_rejects_unsafe_code():
    for expr in ("__import__('os').system('ls')", "open('/etc/passwd')", "unknown_var * 2"):
        with pytest.raises(AppError) as err:
            calculate(PayInput(good_qty=Decimal("1"), expression=expr))
        assert err.value.code == 40011


def test_expression_division_by_zero_rejected():
    with pytest.raises(AppError) as err:
        calculate(PayInput(good_qty=Decimal("1"), expression="good_qty / 0"))
    assert err.value.code == 40011


def test_defect_pricing_modes():
    base = dict(good_qty=Decimal("10"), defect_qty=Decimal("2"),
                unit_price=Decimal("1"))
    assert calculate(PayInput(**base, defect_pricing="ZERO")).amount == Decimal("10.00")
    assert calculate(PayInput(**base, defect_pricing="HALF")).amount == Decimal("11.00")
    assert calculate(PayInput(**base, defect_pricing="FULL")).amount == Decimal("12.00")
    assert calculate(PayInput(**base, defect_pricing="DEDUCT")).amount == Decimal("8.00")


def test_rework_pricing_zero():
    payload = PayInput(good_qty=Decimal("10"), unit_price=Decimal("2"),
                       is_rework=True, rework_pricing="ZERO")
    assert calculate(payload).amount == Decimal("0.00")


def test_time_template_hourly_rate():
    payload = PayInput(template="TIME", duration_min=Decimal("37.5"),
                       hourly_rate=Decimal("20"))
    assert calculate(payload).amount == Decimal("12.50")  # 20 × 37.5 / 60


def test_split_amount_largest_remainder():
    parts = split_amount(Decimal("100.00"), [1, 1, 1])
    assert sum(parts) == Decimal("100.00"), "分项之和必须等于总额"
    assert parts == [Decimal("33.34"), Decimal("33.33"), Decimal("33.33")]


def test_clamp_min_max():
    assert apply_clamp(Decimal("5"), 10, None) == Decimal("10.00")
    assert apply_clamp(Decimal("50"), None, 30) == Decimal("30.00")
    assert apply_clamp(Decimal("20"), 10, 30) == Decimal("20.00")


# ------------------------------------------------------------------ 接口链路
def test_api_report_wage_precision():
    """产品绑定 1.2345 单价 → 3 件工资 3.70，快照同时留存 4 位单价。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            _order, task = await f.make_running_task(api, plan_qty=10)
            scheme = await f.make_pay_scheme(
                api, processId=task["processId"], unitPrice="1.2345", priority=999,
            )
            report = await f.make_report(api, task["id"], goodQty=3)
            assert Decimal(str(report["wageAmount"])) == Decimal("3.70")
            snapshot = report.get("paySnapshot") or {}
            assert snapshot.get("schemeId") == scheme["id"]
            assert Decimal(str(snapshot.get("unitPrice"))) == Decimal("1.2345")

            row = tdb.fetch_one(
                "SELECT wage_amount FROM work_report WHERE id = ?", (report["id"],)
            )
            assert str(row["wage_amount"]).startswith("3.7"), "库内应存 3.70"

    run(scenario())


def test_api_purchase_amount_rounding():
    """3 × 0.335 = 1.005 → 行金额与表头金额均为 1.01。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            po = await f.make_purchase_order(api, lines=[
                {"productId": product["id"], "qty": 3, "price": 0.335}
            ])
            assert Decimal(str(po["totalAmount"])) == Decimal("1.01")
            assert Decimal(str(po["lines"][0]["amount"])) == Decimal("1.01")

    run(scenario())


def test_api_stock_avg_cost_precision():
    """两次不同单价入库后，均价保留 6 位有效精度且余额数量 4 位。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            warehouse = await f.make_warehouse(api)
            for price in ("1.1111", "2.2222"):
                await f.make_stock_order(
                    api, order_type="IN", warehouse_id=warehouse["id"],
                    lines=[{"productId": product["id"], "qty": 3, "price": price}],
                    confirm=True,
                )
            row = tdb.fetch_one(
                "SELECT qty, avg_cost FROM stock_balance "
                "WHERE product_id = ? AND warehouse_id = ?",
                (product["id"], warehouse["id"]),
            )
            assert Decimal(str(row["qty"])) == Decimal("6.0000")
            cost = Decimal(str(row["avg_cost"]))
            assert abs(cost - Decimal("1.6667")) < Decimal("0.0001"), f"均价异常: {cost}"

    run(scenario())
