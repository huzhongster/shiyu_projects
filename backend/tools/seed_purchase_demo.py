"""采购模块演示数据生成器（PUR-01 ~ PUR-06 用）。

dev.db 里采购相关单据几乎是空的，采购订单 / 采购收货 / 采购退货 / 采购明细 /
智能补货 / 履约跟踪 都看不到真实分布。本脚本生成一套演示数据：

* 6 家供应商、8 个原材料（含安全库存，驱动智能补货建议）；
* 24 张采购订单（草稿 3 / 待审核 3 / 已审核 8 / 部分执行 6 / 已关闭 3 / 已取消 1）；
* 约 14 张采购入库单（含 3 张草稿、2 张带不良品）；
* 约 6 张采购退货单（含 2 张草稿）；
* 4 张未完工工单，用于让智能补货的「在制需求」不为 0。

特性
----
* 单据号统一带 ``DEMO-`` 标记（``PO-DEMO-001``），默认**先清理上次生成的数据
  再重建**，可反复执行；加 ``--keep`` 追加一批（不建议）。
* 直接写 ORM 表，**不写库存流水（stock_txn）与库存余额**，避免污染库存不变量；
  入库单 ``stock_order_id`` 留空并标注为演示数据。
* ``--dry-run`` 只统计，不落库。

用法::

    python -m tools.seed_purchase_demo                # 清理旧演示数据并重建
    python -m tools.seed_purchase_demo --keep         # 保留旧数据直接追加
    python -m tools.seed_purchase_demo --clear-only   # 仅清理
    python -m tools.seed_purchase_demo --dry-run      # 预演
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
from app.models.master import Product, Supplier, Unit
from app.models.purchase import (
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReceipt,
    PurchaseReceiptLine,
    PurchaseReturn,
    PurchaseReturnLine,
)
from app.models.work_order import WorkOrder

TAG = "DEMO-"
TENANT_ID = 1
ADMIN_ID = 1
WH_RAW = 1
D = Decimal
RNG = random.Random(20260506)
TODAY = dt.date.today()


def _q(value: Any) -> Decimal:
    return D(str(round(float(value), 4)))


def _m(value: Any) -> Decimal:
    return D(str(round(float(value), 2)))


# --------------------------------------------------------------------- 静态数据
# 供应商：编码, 名称, 联系人, 电话
SUPPLIERS: list[tuple[str, str, str, str]] = [
    ("SUP-DEMO-01", "苏州恒昌金属材料有限公司", "张明", "13906220001"),
    ("SUP-DEMO-02", "宁波东升紧固件制造", "李建平", "13906220002"),
    ("SUP-DEMO-03", "常州华鑫包装科技", "吴倩", "13906220003"),
    ("SUP-DEMO-04", "佛山南方电子元件", "陈志强", "13906220004"),
    ("SUP-DEMO-05", "上海精工轴承贸易", "顾晓东", "13906220005"),
    ("SUP-DEMO-06", "青岛远洋润滑油品", "刘振华", "13906220006"),
]

# 原材料：编码, 名称, 规格, 单价, 安全库存
MATERIALS: list[tuple[str, str, str, float, float]] = [
    ("RM-DEMO-101", "304 不锈钢板", "SUS304-2.0×1219", 18.60, 300),
    ("RM-DEMO-102", "6061 铝棒", "AL6061-Φ80", 24.50, 220),
    ("RM-DEMO-103", "M8×25 内六角螺钉", "GB70.1-M8×25", 0.35, 5000),
    ("RM-DEMO-104", "深沟球轴承", "6205-2RS", 12.80, 400),
    ("RM-DEMO-105", "耐油橡胶密封圈", "O-RING-75×3.5", 2.40, 1200),
    ("RM-DEMO-106", "瓦楞纸箱", "K=K-500×400×300", 6.80, 800),
    ("RM-DEMO-107", "工业润滑脂", "EP2-15KG", 168.00, 60),
    ("RM-DEMO-108", "贴片电阻", "0805-10KΩ", 0.02, 20000),
]

# 订单状态分布（24 张）
PO_STATUSES: list[str] = (
    ["DRAFT"] * 3
    + ["PENDING_AUDIT"] * 3
    + ["AUDITED"] * 8
    + ["PARTIALLY_EXECUTED"] * 6
    + ["CLOSED"] * 3
    + ["CANCELLED"] * 1
)

# 退货原因
RETURN_REASONS = ["来料尺寸超差", "表面划伤", "数量短装", "来料检验不合格", "包装破损"]


async def _unit_id(session, code: str) -> int | None:
    stmt = select(Unit.id).where(Unit.tenant_id == TENANT_ID, Unit.code == code).limit(1)
    return (await session.execute(stmt)).scalar()


# --------------------------------------------------------------------- 清理
async def clear(session) -> dict[str, int]:
    """删除上一次生成的演示数据（按编号 TAG 匹配，含明细行）。"""
    counts: dict[str, int] = {}

    po_ids = [
        row for row in (await session.execute(
            select(PurchaseOrder.id).where(PurchaseOrder.po_no.like(f"%{TAG}%"))
        )).scalars().all()
    ]
    pr_ids = [
        row for row in (await session.execute(
            select(PurchaseReceipt.id).where(PurchaseReceipt.receipt_no.like(f"%{TAG}%"))
        )).scalars().all()
    ]
    pt_ids = [
        row for row in (await session.execute(
            select(PurchaseReturn.id).where(PurchaseReturn.return_no.like(f"%{TAG}%"))
        )).scalars().all()
    ]
    if po_ids:
        result = await session.execute(
            delete(PurchaseOrderLine).where(PurchaseOrderLine.order_id.in_(po_ids))
        )
        counts["采购订单明细"] = result.rowcount or 0
    if pr_ids:
        result = await session.execute(
            delete(PurchaseReceiptLine).where(PurchaseReceiptLine.receipt_id.in_(pr_ids))
        )
        counts["入库明细"] = result.rowcount or 0
    if pt_ids:
        result = await session.execute(
            delete(PurchaseReturnLine).where(PurchaseReturnLine.return_id.in_(pt_ids))
        )
        counts["退货明细"] = result.rowcount or 0
    if po_ids:
        result = await session.execute(
            delete(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids))
        )
        counts["采购订单"] = result.rowcount or 0
    if pr_ids:
        result = await session.execute(
            delete(PurchaseReceipt).where(PurchaseReceipt.id.in_(pr_ids))
        )
        counts["采购入库单"] = result.rowcount or 0
    if pt_ids:
        result = await session.execute(
            delete(PurchaseReturn).where(PurchaseReturn.id.in_(pt_ids))
        )
        counts["采购退货单"] = result.rowcount or 0
    result = await session.execute(
        delete(Product).where(Product.code.like("RM-DEMO-%"))
    )
    counts["演示原材料"] = result.rowcount or 0
    result = await session.execute(
        delete(Supplier).where(Supplier.code.like("SUP-DEMO-%"))
    )
    counts["演示供应商"] = result.rowcount or 0
    result = await session.execute(
        delete(WorkOrder).where(WorkOrder.wo_no.like("WO-PUR-%"))
    )
    counts["演示工单"] = result.rowcount or 0
    await session.flush()
    return counts


# --------------------------------------------------------------------- 主数据
async def seed_master(session) -> dict[str, Any]:
    unit_piece = await _unit_id(session, "PCS")
    unit_kg = await _unit_id(session, "KG")

    suppliers: list[Supplier] = []
    for code, name, contact, phone in SUPPLIERS:
        row = Supplier(
            tenant_id=TENANT_ID,
            code=code,
            name=name,
            contact=contact,
            phone=phone,
            status="ACTIVE",
            created_by=ADMIN_ID,
        )
        session.add(row)
        suppliers.append(row)
    await session.flush()

    materials: list[Product] = []
    for code, name, spec, price, safety in MATERIALS:
        is_kg = "板" in name or "棒" in name or "润滑脂" in name
        row = Product(
            tenant_id=TENANT_ID,
            code=code,
            name=name,
            spec=spec,
            category="RM",
            unit_id=unit_kg if is_kg else unit_piece,
            unit_name="千克" if is_kg else "件",
            safety_stock=_q(safety),
            standard_cost=_q(price),
            default_warehouse_id=WH_RAW,
            status="ACTIVE",
            created_by=ADMIN_ID,
        )
        session.add(row)
        materials.append(row)
    await session.flush()

    # 在制需求：4 张未完工工单，让智能补货的 WIP 项非 0
    for index, material in enumerate(materials[:4], start=1):
        session.add(
            WorkOrder(
                tenant_id=TENANT_ID,
                wo_no=f"WO-PUR-{index:03d}",
                product_id=material.id,
                product_code=material.code,
                product_name=material.name,
                plan_qty=_q([120, 260, 90, 480][index - 1]),
                unit_id=material.unit_id,
                unit_name=material.unit_name,
                status="RUNNING" if index % 2 else "DRAFT",
                source="MANUAL",
                created_by=ADMIN_ID,
            )
        )
    await session.flush()
    return {"suppliers": suppliers, "materials": materials}


# --------------------------------------------------------------------- 单据
async def seed_documents(session, master: dict[str, Any]) -> dict[str, int]:
    suppliers: list[Supplier] = master["suppliers"]
    materials: list[Product] = master["materials"]
    counts = {
        "采购订单": 0,
        "采购订单明细": 0,
        "采购入库单": 0,
        "入库明细": 0,
        "采购退货单": 0,
        "退货明细": 0,
    }
    audited_receipts: list[tuple[PurchaseReceipt, list[PurchaseReceiptLine]]] = []

    for index, status in enumerate(PO_STATUSES, start=1):
        supplier = suppliers[index % len(suppliers)]
        order_date = TODAY - dt.timedelta(days=RNG.randint(1, 120))
        expect_date = order_date + dt.timedelta(days=RNG.choice([7, 10, 15, 20, 30]))
        if status in ("AUDITED", "PARTIALLY_EXECUTED") and index % 3 == 0:
            expect_date = TODAY - dt.timedelta(days=RNG.randint(2, 12))  # 逾期单

        order = PurchaseOrder(
            tenant_id=TENANT_ID,
            po_no=f"PO-{TAG}{index:03d}",
            supplier_id=supplier.id,
            supplier_name=supplier.name,
            status=status,
            order_date=order_date,
            expect_date=expect_date,
            warehouse_id=WH_RAW,
            buyer_id=ADMIN_ID,
            tax_amount=_q(0),
            note="演示数据",
            created_by=ADMIN_ID,
        )
        session.add(order)
        await session.flush()

        total_qty = D("0")
        total_amount = D("0")
        received_total = D("0")
        line_objs: list[PurchaseOrderLine] = []
        picked = RNG.sample(materials, RNG.randint(1, 3))
        for seq, material in enumerate(picked, start=1):
            qty = _q(RNG.choice([50, 100, 120, 200, 300, 500]))
            price = _q(float(material.standard_cost))
            amount = _m(qty * price)
            if status == "CLOSED":
                received = qty
                line_status = "DONE"
            elif status == "PARTIALLY_EXECUTED":
                if seq == 1 and len(picked) > 1:
                    received = qty  # 一行已到齐
                    line_status = "DONE"
                else:
                    received = _q(qty * D(str(RNG.choice([0.3, 0.5, 0.6, 0.75]))))
                    line_status = "PARTIAL"
            else:
                received = D("0")
                line_status = "NOT_EXECUTED"
            line = PurchaseOrderLine(
                tenant_id=TENANT_ID,
                order_id=order.id,
                seq=seq,
                product_id=material.id,
                product_code=material.code,
                product_name=material.name,
                unit_id=material.unit_id,
                unit_name=material.unit_name,
                price=price,
                qty=qty,
                amount=amount,
                received_qty=received,
                closed_qty=D("0"),
                status=line_status,
                expect_date=expect_date,
                created_by=ADMIN_ID,
            )
            session.add(line)
            line_objs.append(line)
            total_qty += qty
            total_amount += amount
            received_total += received
            counts["采购订单明细"] += 1

        order.total_qty = _q(total_qty)
        order.total_amount = _m(total_amount)
        order.received_qty = _q(received_total)
        if status in ("AUDITED", "PENDING_AUDIT", "PARTIALLY_EXECUTED", "CLOSED"):
            order.audited_at = dt.datetime.combine(
                order_date + dt.timedelta(days=1), dt.time(10, 30)
            )
            order.audited_by = ADMIN_ID
        if status == "CLOSED":
            order.closed_at = dt.datetime.combine(
                expect_date, dt.time(16, 0)
            )
        counts["采购订单"] += 1
        await session.flush()

        # 已到货的订单生成一张已审核入库单
        if received_total > 0:
            receipt = PurchaseReceipt(
                tenant_id=TENANT_ID,
                receipt_no=f"PR-{TAG}{index:03d}",
                po_id=order.id,
                po_no=order.po_no,
                supplier_id=order.supplier_id,
                supplier_name=order.supplier_name,
                status="AUDITED",
                warehouse_id=WH_RAW,
                receipt_date=min(TODAY, expect_date),
                total_qty=D("0"),
                total_amount=D("0"),
                audited_at=dt.datetime.combine(
                    min(TODAY, expect_date), dt.time(11, 0)
                ),
                audited_by=ADMIN_ID,
                note="演示数据",
                created_by=ADMIN_ID,
            )
            session.add(receipt)
            await session.flush()
            r_qty = D("0")
            r_amount = D("0")
            r_lines: list[PurchaseReceiptLine] = []
            for line in line_objs:
                if line.received_qty <= 0:
                    continue
                # 每 5 张入库单挑一张带不良品
                defect = D("0")
                qualified = line.received_qty
                disposal = None
                if index % 5 == 0 and line is line_objs[0]:
                    defect = _q(line.received_qty * D("0.2"))
                    qualified = _q(line.received_qty - defect)
                    disposal = "RETURN" if index % 10 == 0 else "CONCESSION"
                amount = _m(line.received_qty * line.price)
                r_line = PurchaseReceiptLine(
                    tenant_id=TENANT_ID,
                    receipt_id=receipt.id,
                    po_line_id=line.id,
                    product_id=line.product_id,
                    product_code=line.product_code,
                    product_name=line.product_name,
                    unit_id=line.unit_id,
                    qty=line.received_qty,
                    price=line.price,
                    amount=amount,
                    qualified_qty=qualified,
                    defect_qty=defect,
                    disposal=disposal,
                    batch_no=f"B{order_date:%y%m}{index:02d}",
                    created_by=ADMIN_ID,
                )
                session.add(r_line)
                r_lines.append(r_line)
                r_qty += line.received_qty
                r_amount += amount
                counts["入库明细"] += 1
            receipt.total_qty = _q(r_qty)
            receipt.total_amount = _m(r_amount)
            counts["采购入库单"] += 1
            audited_receipts.append((receipt, r_lines))

    # 草稿入库单：从已审核但未到货的订单里挑 3 张
    draft_po_ids = [
        row for row in (await session.execute(
            select(PurchaseOrder.id).where(
                PurchaseOrder.po_no.like(f"PO-{TAG}%"),
                PurchaseOrder.status == "AUDITED",
            ).limit(3)
        )).scalars().all()
    ]
    for offset, po_id in enumerate(draft_po_ids, start=1):
        po = (await session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id == po_id)
        )).scalars().first()
        if po is None:
            continue
        po_lines = list((await session.execute(
            select(PurchaseOrderLine).where(PurchaseOrderLine.order_id == po.id)
        )).scalars().all())
        receipt = PurchaseReceipt(
            tenant_id=TENANT_ID,
            receipt_no=f"PR-{TAG}D{offset:02d}",
            po_id=po.id,
            po_no=po.po_no,
            supplier_id=po.supplier_id,
            supplier_name=po.supplier_name,
            status="DRAFT",
            warehouse_id=WH_RAW,
            receipt_date=TODAY,
            total_qty=D("0"),
            total_amount=D("0"),
            note="演示数据（草稿）",
            created_by=ADMIN_ID,
        )
        session.add(receipt)
        await session.flush()
        r_qty = D("0")
        r_amount = D("0")
        for line in po_lines[:1]:
            qty = _q(line.qty * D("0.5"))
            amount = _m(qty * line.price)
            session.add(
                PurchaseReceiptLine(
                    tenant_id=TENANT_ID,
                    receipt_id=receipt.id,
                    po_line_id=line.id,
                    product_id=line.product_id,
                    product_code=line.product_code,
                    product_name=line.product_name,
                    unit_id=line.unit_id,
                    qty=qty,
                    price=line.price,
                    amount=amount,
                    qualified_qty=qty,
                    defect_qty=D("0"),
                    created_by=ADMIN_ID,
                )
            )
            r_qty += qty
            r_amount += amount
            counts["入库明细"] += 1
        receipt.total_qty = _q(r_qty)
        receipt.total_amount = _m(r_amount)
        counts["采购入库单"] += 1

    await session.flush()

    # 退货单：从已审核入库单里挑 6 张，前 2 张留草稿
    chosen = audited_receipts[:6]
    for offset, (receipt, r_lines) in enumerate(chosen, start=1):
        status = "DRAFT" if offset <= 2 else "AUDITED"
        return_date = min(TODAY, receipt.receipt_date or TODAY) + dt.timedelta(days=2)
        row = PurchaseReturn(
            tenant_id=TENANT_ID,
            return_no=f"PT-{TAG}{offset:03d}",
            supplier_id=receipt.supplier_id,
            supplier_name=receipt.supplier_name,
            status=status,
            warehouse_id=receipt.warehouse_id,
            return_date=return_date,
            reason=RNG.choice(RETURN_REASONS),
            receipt_id=receipt.id,
            receipt_no=receipt.receipt_no,
            po_id=receipt.po_id,
            po_no=receipt.po_no,
            total_qty=D("0"),
            total_amount=D("0"),
            audited_at=(
                dt.datetime.combine(return_date, dt.time(15, 0))
                if status == "AUDITED" else None
            ),
            audited_by=ADMIN_ID if status == "AUDITED" else None,
            remark="演示数据",
            created_by=ADMIN_ID,
        )
        session.add(row)
        await session.flush()
        t_qty = D("0")
        t_amount = D("0")
        for line in r_lines[:2]:
            qty = _q(Decimal("0") + line.qualified_qty * D("0.4"))
            if qty <= 0:
                continue
            amount = _m(qty * line.price)
            session.add(
                PurchaseReturnLine(
                    tenant_id=TENANT_ID,
                    return_id=row.id,
                    receipt_line_id=line.id,
                    product_id=line.product_id,
                    product_code=line.product_code,
                    product_name=line.product_name,
                    unit_id=line.unit_id,
                    qty=qty,
                    price=line.price,
                    amount=amount,
                    batch_no=line.batch_no,
                    created_by=ADMIN_ID,
                )
            )
            t_qty += qty
            t_amount += amount
            counts["退货明细"] += 1
        if t_qty <= 0:
            await session.delete(row)
            continue
        row.total_qty = _q(t_qty)
        row.total_amount = _m(t_amount)
        counts["采购退货单"] += 1

    await session.flush()
    return counts


# --------------------------------------------------------------------- 入口
async def run(keep: bool = False, dry_run: bool = False) -> dict[str, int]:
    async with session_scope() as session:
        cleared: dict[str, int] = {}
        if not keep:
            cleared = await clear(session)
        if dry_run:
            await session.rollback()
            return {f"清除·{k}": v for k, v in cleared.items()}
        master = await seed_master(session)
        counts = await seed_documents(session, master)
        await session.commit()
        result = {f"清除·{k}": v for k, v in cleared.items()}
        result.update({f"写入·{k}": v for k, v in counts.items()})
        return result


def main() -> None:
    parser = argparse.ArgumentParser(description="生成采购模块演示数据")
    parser.add_argument("--keep", action="store_true", help="保留上次生成的演示数据")
    parser.add_argument("--clear-only", action="store_true", help="仅清理演示数据")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    args = parser.parse_args()

    if args.clear_only:
        async def _clear() -> dict[str, int]:
            async with session_scope() as session:
                counts = await clear(session)
                await session.commit()
                return counts

        result = asyncio.run(_clear())
    else:
        result = asyncio.run(run(keep=args.keep, dry_run=args.dry_run))

    print("=== 采购演示数据 ===")
    for key, value in result.items():
        print(f"{key:<16}{value}")


if __name__ == "__main__":
    main()
