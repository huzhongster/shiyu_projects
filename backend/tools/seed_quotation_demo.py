"""报价链演示数据生成器（SAL-07 / SAL-08 用）。

dev.db 里 ``quotation`` 相关表是空的，报价列表、报价工作台（取价 / 成本 / 建议价）
与打印页都看不到真实分布。本脚本直接写 ORM 表，生成一套「14 张报价单 + 明细 +
成本构成 + 历史价引用」的演示数据，覆盖 DRAFT / PENDING_AUDIT / AUDITED /
REJECTED / CLOSED / EXPIRED 六种状态，以及 3 层价位（低毛 / 正常 / 高毛）。

特性
----
* 单据号统一带 ``BJ-DEMO-`` 标记，默认**先清理上次生成的数据再重建**，可反复执行；
  加 ``--keep`` 追加一批（不建议）。
* 客户与物料全部取自库里已有数据（``customer`` / ``product``），不新建主数据；
  库里没有足够物料时脚本会提示先跑 ``seed_sales_demo``。
* 只写报价链自己的 4 张表，不动库存/订单，因此不会污染其它模块的演示数据。
* ``--dry-run`` 只打印将要写入的行数，不落库。

用法::

    python -m tools.seed_quotation_demo                # 清理旧演示数据并重建
    python -m tools.seed_quotation_demo --keep         # 保留旧数据直接追加
    python -m tools.seed_quotation_demo --clear-only   # 仅清理
    python -m tools.seed_quotation_demo --dry-run      # 预演
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import random
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select

from app.infra.db import session_scope
from app.models.master import Customer, Product, Unit
from app.models.quotation import (
    Quotation,
    QuotationCostLine,
    QuotationPriceRef,
    QuotationLine,
)

TAG = "BJ-DEMO-"
TENANT_ID = 1
ADMIN_ID = 1
D = Decimal
RNG = random.Random(20260520)

#: 状态分布：数量, 状态
STATUS_PLAN: list[tuple[int, str]] = [
    (3, "DRAFT"),
    (2, "PENDING_AUDIT"),
    (4, "AUDITED"),
    (1, "REJECTED"),
    (1, "CLOSED"),
    (1, "EXPIRED"),
]

#: 报价毛利档次：(目标毛利率, 标记)
MARGIN_BANDS: list[tuple[float, str]] = [
    (0.12, "低毛"),      # 逼近保底价，工作台应提示风险
    (0.22, "正常"),
    (0.30, "正常"),
    (0.38, "高毛"),
]

#: 成本构成占比（物料 / 人工 / 包装 / 制造费用）
COST_MIX: list[tuple[str, float]] = [
    ("MATERIAL", 0.60),
    ("LABOR", 0.22),
    ("PACK", 0.04),
    ("OVERHEAD", 0.14),
]

CURRENCIES = ["CNY"] * 12 + ["USD", "EUR"]


def _q(value: float | Decimal | str) -> Decimal:
    return D(str(round(float(value), 4)))


def _m(value: float | Decimal | str) -> Decimal:
    return D(str(round(float(value), 2)))


def _r(value: float | Decimal | str) -> Decimal:
    return D(str(round(float(value), 4)))


# --------------------------------------------------------------------- 取数
async def _customers(session) -> list[Customer]:
    stmt = (
        select(Customer)
        .where(Customer.tenant_id == TENANT_ID, Customer.is_deleted == 0)
        .order_by(Customer.id.asc())
        .limit(20)
    )
    return list((await session.execute(stmt)).scalars().all())


async def _products(session) -> list[Product]:
    """只取有标准成本的启用物料，报价行才有成本可算。"""
    stmt = (
        select(Product)
        .where(
            Product.tenant_id == TENANT_ID,
            Product.is_deleted == 0,
            Product.status == "ACTIVE",
            Product.standard_cost > 0,
        )
        .order_by(Product.id.asc())
        .limit(120)
    )
    return list((await session.execute(stmt)).scalars().all())


async def _unit_names(session) -> dict[int, str]:
    rows = (await session.execute(select(Unit.id, Unit.name))).all()
    return {int(unit_id): name for unit_id, name in rows}


# --------------------------------------------------------------------- 清理
async def clear(session, *, dry_run: bool = False) -> int:
    ids = list(
        (
            await session.execute(
                select(Quotation.id).where(Quotation.quote_no.like(f"{TAG}%"))
            )
        ).scalars().all()
    )
    if not ids:
        return 0
    if dry_run:
        print(f"[dry-run] 将删除 {len(ids)} 张演示报价及其明细")
        return len(ids)
    for model in (QuotationCostLine, QuotationPriceRef, QuotationLine):
        await session.execute(delete(model).where(model.quote_id.in_(ids)))
    await session.execute(delete(Quotation).where(Quotation.id.in_(ids)))
    return len(ids)


# --------------------------------------------------------------------- 写入
def _build_line(
    quote: Quotation, seq: int, product: Product, qty: Decimal, price: Decimal, units: dict[int, str]
) -> tuple[QuotationLine, list[QuotationCostLine], QuotationPriceRef]:
    cost_unit = _q(product.standard_cost)
    cost_amount = _m(cost_unit * qty)
    amount = _m(price * qty)
    margin = _r((amount - cost_amount) / amount) if amount else D("0")
    line = QuotationLine(
        tenant_id=TENANT_ID,
        quote_id=0,  # 落库前置为 0，flush 后回填
        seq=seq,
        product_id=product.id,
        product_code=product.code,
        product_name=product.name,
        spec=product.spec,
        is_temp_product=0,
        qty=qty,
        unit_id=product.unit_id,
        unit_name=units.get(int(product.unit_id or 0)) or product.unit_name,
        price=price,
        amount=amount,
        cost_unit=cost_unit,
        cost_amount=cost_amount,
        gross_margin=margin,
        lead_days=7 * seq + 3,
        delivery_date=(quote.valid_from or dt.date.today()) + dt.timedelta(days=7 * seq + 3),
        price_list_id=None,
        price_list_line_id=None,
        remark="演示数据" if seq == 1 else None,
        created_by=ADMIN_ID,
    )
    costs: list[QuotationCostLine] = []
    allocated = D("0")
    for index, (category, ratio) in enumerate(COST_MIX):
        if index == len(COST_MIX) - 1:
            part = cost_amount - allocated
        else:
            part = _m(cost_amount * _q(ratio))
            allocated += part
        costs.append(
            QuotationCostLine(
                tenant_id=TENANT_ID,
                quote_id=0,
                category=category,
                item_name={
                    "MATERIAL": product.name,
                    "LABOR": "工序人工",
                    "PACK": "包装材料",
                    "OVERHEAD": "制造费用分摊",
                }[category],
                item_code=product.code if category == "MATERIAL" else None,
                spec=product.spec if category == "MATERIAL" else None,
                qty=qty if category == "MATERIAL" else None,
                unit=units.get(int(product.unit_id or 0)) if category == "MATERIAL" else None,
                unit_cost=_q(part / qty) if qty else part,
                amount=part,
                source="STD_COST" if category == "MATERIAL" else "DEFAULT_RATE",
                is_manual=0,
                created_by=ADMIN_ID,
            )
        )
    ref = QuotationPriceRef(
        tenant_id=TENANT_ID,
        quote_id=0,
        product_id=product.id,
        ref_type="SALES_ORDER",
        ref_no=f"SO-DEMO-HIST-{product.id % 20 + 1:03d}",
        ref_price=_q(price * _q(RNG.uniform(0.92, 1.08))),
        ref_qty=qty,
        ref_date=(quote.valid_from or dt.date.today()) - dt.timedelta(days=RNG.randint(20, 150)),
        customer_name=quote.customer_name,
        similarity=D("1.0000"),
        created_by=ADMIN_ID,
    )
    return line, costs, ref


def _status_fields(status: str, today: dt.date) -> dict[str, Any]:
    if status == "PENDING_AUDIT":
        return {}
    if status == "AUDITED":
        return {"audited_at": dt.datetime.combine(today - dt.timedelta(days=2), dt.time(10, 30)),
                "audited_by": ADMIN_ID}
    if status == "REJECTED":
        return {"rejected_reason": "客户目标价低于保底价，请重新核价后再报"}
    if status == "CLOSED":
        return {
            "audited_at": dt.datetime.combine(today - dt.timedelta(days=12), dt.time(9, 15)),
            "audited_by": ADMIN_ID,
            "converted_order_id": None,
            "converted_order_no": "SO-DEMO-QUOTE-001",
            "converted_at": dt.datetime.combine(today - dt.timedelta(days=9), dt.time(14, 5)),
            "locked_at": dt.datetime.combine(today - dt.timedelta(days=9), dt.time(14, 5)),
        }
    if status == "EXPIRED":
        return {"audited_at": dt.datetime.combine(today - dt.timedelta(days=80), dt.time(11, 0)),
                "audited_by": ADMIN_ID}
    return {}


async def seed(session, *, keep: bool = False, dry_run: bool = False) -> dict[str, int]:
    customers = await _customers(session)
    products = await _products(session)
    units = await _unit_names(session)
    if not customers:
        raise SystemExit("库里没有客户，请先执行 python -m tools.seed_sales_demo")
    if len(products) < 4:
        raise SystemExit("库里可用物料（有标准成本）不足 4 个，请先执行 python -m tools.seed_sales_demo")

    removed = 0 if keep else await clear(session, dry_run=dry_run)

    today = dt.date.today()
    counters = {"quotation": 0, "quotation_line": 0, "quotation_cost_line": 0,
                "quotation_price_ref": 0}
    seq_no = 0
    for count, status in STATUS_PLAN:
        for _ in range(count):
            seq_no += 1
            customer = customers[seq_no % len(customers)]
            margin_rate, band = MARGIN_BANDS[seq_no % len(MARGIN_BANDS)]
            valid_from = today - dt.timedelta(days=RNG.randint(3, 40))
            if status == "EXPIRED":
                valid_until = today - dt.timedelta(days=RNG.randint(2, 20))
            else:
                valid_until = today + dt.timedelta(days=RNG.randint(5, 45))
            quote = Quotation(
                tenant_id=TENANT_ID,
                quote_no=f"{TAG}{seq_no:03d}",
                inquiry_no=f"INQ-{today:%Y%m%d}-{seq_no:03d}",
                customer_id=customer.id,
                customer_name=customer.name,
                status=status,
                version_no=1,
                version_group=f"{TAG}{seq_no:03d}",
                is_final=1,
                valid_from=valid_from,
                valid_until=valid_until,
                currency=CURRENCIES[seq_no % len(CURRENCIES)],
                tax_rate=D("0.13"),
                min_margin_rate=D("0.10"),
                price_source="MIXED" if seq_no % 3 == 0 else "PRICE_LIST",
                applicant_id=ADMIN_ID,
                applicant_name="演示业务员",
                created_by=ADMIN_ID,
                note=f"演示报价（{band}）",
                **_status_fields(status, today),
            )
            session.add(quote)
            await session.flush()
            counters["quotation"] += 1

            line_count = 1 + seq_no % 3
            total_qty = D("0")
            total_amount = D("0")
            cost_total = D("0")
            for seq in range(1, line_count + 1):
                product = products[(seq_no * 3 + seq) % len(products)]
                qty = D(str(RNG.choice([1, 2, 5, 10, 20, 50])))
                price = _q(_q(product.standard_cost) * _q(1 + margin_rate))
                line, costs, ref = _build_line(quote, seq, product, qty, price, units)
                line.quote_id = quote.id
                session.add(line)
                await session.flush()
                for cost in costs:
                    cost.quote_id = quote.id
                    cost.line_id = line.id
                    session.add(cost)
                ref.quote_id = quote.id
                ref.line_id = line.id
                session.add(ref)
                total_qty += qty
                total_amount += line.amount
                cost_total += line.cost_amount
                counters["quotation_line"] += 1
                counters["quotation_cost_line"] += len(costs)
                counters["quotation_price_ref"] += 1

            quote.total_qty = _q(total_qty)
            quote.total_amount = _m(total_amount)
            quote.cost_total = _m(cost_total)
            quote.gross_margin = (
                _r((total_amount - cost_total) / total_amount) if total_amount else D("0")
            )
            if dry_run:
                session.expunge(quote)

    if dry_run:
        print("[dry-run] 预计写入：")
        for key, value in counters.items():
            print(f"  {key:<24}{value:>6}")
    return {"removed": removed, **counters}


async def _run(args: argparse.Namespace) -> None:
    async with session_scope() as session:
        if args.clear_only:
            removed = await clear(session, dry_run=args.dry_run)
            print(f"已清理 {removed} 张演示报价")
            if not args.dry_run:
                await session.commit()
            return
        result = await seed(session, keep=args.keep, dry_run=args.dry_run)
        if not args.dry_run:
            await session.commit()
        print("演示报价数据生成完成：")
        for key, value in result.items():
            print(f"  {key:<24}{value:>6}")


def main() -> None:
    parser = argparse.ArgumentParser(description="生成报价链演示数据")
    parser.add_argument("--keep", action="store_true", help="保留旧演示数据直接追加")
    parser.add_argument("--clear-only", action="store_true", help="仅清理演示数据")
    parser.add_argument("--dry-run", action="store_true", help="只预演，不落库")
    asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    main()
