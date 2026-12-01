"""销售模块演示数据生成器（SAL-01 ~ SAL-06 用）。

dev.db 里销售相关的单据几乎是空的（只有 1 个客户、0 张订单），
销售订单 / 销售明细 / 发货 / 退货 / 履约助手 / 客户价目表都看不到真实分布。
本脚本生成一套「30 张销售订单、14 张发货单、4 张退货单、12 张销售来源工单」
的演示数据，并配套补齐客户、成品、BOM、工艺路线、库存余额与销售价目表。

特性
----
* 单据号统一带 ``DEMO-`` 标记（``SO-DEMO-001``），默认**先清理上次生成的数据
  再重建**，可反复执行；加 ``--keep`` 追加一批（不建议）。
* 直接写 ORM 表，不产生库存流水（``stock_txn``）与库存占用，只调整演示成品的
  ``stock_balance`` 余额，让履约助手的「库存充足/短缺」有真实对比。
* ``--dry-run`` 只打印将要写入的行数，不落库。

用法::

    python -m tools.seed_sales_demo                # 清理旧演示数据并重建
    python -m tools.seed_sales_demo --keep         # 保留旧数据直接追加
    python -m tools.seed_sales_demo --clear-only   # 仅清理
    python -m tools.seed_sales_demo --dry-run      # 预演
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
from app.models.master import (
    Bom,
    BomLine,
    Customer,
    PriceList,
    PriceListLine,
    Product,
    Route,
    RouteStep,
)
from app.models.sales import (
    SalesOrder,
    SalesOrderLine,
    SalesReturn,
    SalesReturnLine,
    Shipment,
    ShipmentLine,
)
from app.models.stock import StockBalance
from app.models.work_order import WorkOrder

TAG = "DEMO-"
TENANT_ID = 1
WH_FINISHED = 2  # 成品仓
WH_RAW = 1  # 原料仓
UNIT_PIECE = 1  # 件
UNIT_KG = 2  # 千克
ADMIN_ID = 1
D = Decimal
RNG = random.Random(20260401)


def _q(value: float | Decimal) -> Decimal:
    return D(str(round(float(value), 4)))


def _m(value: float | Decimal) -> Decimal:
    return D(str(round(float(value), 2)))


# --------------------------------------------------------------------- 静态数据
# 客户：编码, 名称, 联系人, 电话, 地址, 信用额度(0=不限)
CUSTOMERS: list[tuple[str, str, str, str, str, float]] = [
    ("C101", "苏州精工机械有限公司", "周建国", "13812340001", "江苏省苏州市工业园区星湖街 88 号", 800000),
    ("C102", "宁波海天塑机集团", "陈立", "13812340002", "浙江省宁波市北仑区科技园区 12 号", 500000),
    ("C103", "广州南方电器股份", "林小梅", "13812340003", "广东省广州市黄埔区开创大道 6 号", 0),
    ("C104", "成都川力装备制造", "黄伟", "13812340004", "四川省成都市双流区空港大道 199 号", 1200000),
    ("C105", "青岛北车轨道装备", "王海涛", "13812340005", "山东省青岛市城阳区锦宏路 5 号", 300000),
]

# 成品：编码, 名称, 规格, 标准单价, 安全库存, 现有库存, 单位
PRODUCTS: list[tuple[str, str, str, float, float, float, int]] = [
    ("P101", "铝合金端盖", "AL-200×120", 268.00, 40, 520, UNIT_PIECE),
    ("P102", "不锈钢法兰", "SUS304-DN80", 415.50, 30, 130, UNIT_PIECE),
    ("P103", "精密齿轮箱体", "GB-320", 1280.00, 25, 35, UNIT_PIECE),
    ("P104", "液压阀块", "HY-45", 860.00, 30, 12, UNIT_PIECE),
    ("P105", "钣金控制柜", "CT-800", 1980.00, 10, 48, UNIT_PIECE),
    ("P106", "伺服安装座", "SV-150", 520.00, 100, 65, UNIT_PIECE),
]

# 辅助材料（BOM 用）：编码, 名称, 规格, 安全库存, 现有库存
MATERIALS: list[tuple[str, str, str, float, float]] = [
    ("P107", "标准紧固件包", "M8 组合件", 200, 300),
]

ORDER_STATUS_PLAN: list[str] = (
    ["DRAFT"] * 5
    + ["PENDING_AUDIT"] * 4
    + ["AUDITED"] * 8
    + ["PARTIALLY_EXECUTED"] * 7
    + ["CLOSED"] * 4
    + ["CANCELLED"] * 2
)

RETURN_REASONS = ["外观划伤", "尺寸超差", "客户取消订单", "运输破损"]


# --------------------------------------------------------------------- 清理
async def clear(session) -> dict[str, int]:
    """删除上次生成的演示数据（只删带 DEMO- 标记的行）。"""
    counts: dict[str, int] = {}

    async def _ids(model, column, pattern: str) -> list[int]:
        rows = (await session.execute(select(model.id).where(column.like(pattern)))).all()
        return [r[0] for r in rows]

    so_ids = await _ids(SalesOrder, SalesOrder.so_no, f"SO-{TAG}%")
    if so_ids:
        counts["sales_order_line"] = (
            await session.execute(delete(SalesOrderLine).where(SalesOrderLine.order_id.in_(so_ids)))
        ).rowcount or 0
        counts["sales_order"] = (
            await session.execute(delete(SalesOrder).where(SalesOrder.id.in_(so_ids)))
        ).rowcount or 0

    dn_ids = await _ids(Shipment, Shipment.shipment_no, f"DN-{TAG}%")
    if dn_ids:
        counts["shipment_line"] = (
            await session.execute(delete(ShipmentLine).where(ShipmentLine.shipment_id.in_(dn_ids)))
        ).rowcount or 0
        counts["shipment"] = (
            await session.execute(delete(Shipment).where(Shipment.id.in_(dn_ids)))
        ).rowcount or 0

    sr_ids = await _ids(SalesReturn, SalesReturn.return_no, f"SR-{TAG}%")
    if sr_ids:
        counts["sales_return_line"] = (
            await session.execute(
                delete(SalesReturnLine).where(SalesReturnLine.return_id.in_(sr_ids))
            )
        ).rowcount or 0
        counts["sales_return"] = (
            await session.execute(delete(SalesReturn).where(SalesReturn.id.in_(sr_ids)))
        ).rowcount or 0

    wo_ids = await _ids(WorkOrder, WorkOrder.wo_no, f"WO-{TAG}%")
    if wo_ids:
        counts["work_order"] = (
            await session.execute(delete(WorkOrder).where(WorkOrder.id.in_(wo_ids)))
        ).rowcount or 0

    pl_ids = await _ids(PriceList, PriceList.code, f"PL-{TAG}%")
    if pl_ids:
        counts["price_list_line"] = (
            await session.execute(
                delete(PriceListLine).where(PriceListLine.price_list_id.in_(pl_ids))
            )
        ).rowcount or 0
        counts["price_list"] = (
            await session.execute(delete(PriceList).where(PriceList.id.in_(pl_ids)))
        ).rowcount or 0

    prod_codes = [p[0] for p in PRODUCTS] + [m[0] for m in MATERIALS]
    prod_ids = [
        r[0]
        for r in (
            await session.execute(select(Product.id).where(Product.code.in_(prod_codes)))
        ).all()
    ]
    if prod_ids:
        bom_ids = [
            r[0]
            for r in (
                await session.execute(select(Bom.id).where(Bom.product_id.in_(prod_ids)))
            ).all()
        ]
        if bom_ids:
            counts["bom_line"] = (
                await session.execute(delete(BomLine).where(BomLine.bom_id.in_(bom_ids)))
            ).rowcount or 0
        counts["bom"] = (
            await session.execute(delete(Bom).where(Bom.product_id.in_(prod_ids)))
        ).rowcount or 0
        route_ids = [
            r[0]
            for r in (
                await session.execute(select(Route.id).where(Route.product_id.in_(prod_ids)))
            ).all()
        ]
        if route_ids:
            counts["route_step"] = (
                await session.execute(delete(RouteStep).where(RouteStep.route_id.in_(route_ids)))
            ).rowcount or 0
        counts["route"] = (
            await session.execute(delete(Route).where(Route.product_id.in_(prod_ids)))
        ).rowcount or 0
        counts["stock_balance"] = (
            await session.execute(
                delete(StockBalance).where(StockBalance.product_id.in_(prod_ids))
            )
        ).rowcount or 0
        counts["product"] = (
            await session.execute(delete(Product).where(Product.id.in_(prod_ids)))
        ).rowcount or 0

    cust_codes = [c[0] for c in CUSTOMERS]
    counts["customer"] = (
        await session.execute(delete(Customer).where(Customer.code.in_(cust_codes)))
    ).rowcount or 0

    await session.flush()
    return counts


# --------------------------------------------------------------------- 主数据
async def seed_master(session) -> dict[str, Any]:
    """客户 / 成品 / 材料 / BOM / 工艺路线 / 库存余额。"""
    customers: list[Customer] = []
    for code, name, contact, phone, address, limit in CUSTOMERS:
        row = Customer(
            tenant_id=TENANT_ID,
            code=code,
            name=name,
            contact=contact,
            phone=phone,
            address=address,
            credit_limit=_m(limit),
            status="ACTIVE",
        )
        session.add(row)
        customers.append(row)

    # 已有客户：补一个地址，便于发货单带出收货信息
    first = (
        await session.execute(select(Customer).where(Customer.code == "C001"))
    ).scalars().first()
    if first is not None:
        if not first.address:
            first.address = "上海市闵行区申富路 128 号"
        if not first.credit_limit:
            first.credit_limit = _m(1500000)
        if not first.contact:
            first.contact = "刘经理"
        customers.insert(0, first)

    products: dict[str, Product] = {}
    for code, name, spec, price, safety, _stock, unit_id in PRODUCTS + [
        (m[0], m[1], m[2], 0.0, m[3], m[4], UNIT_PIECE) for m in MATERIALS
    ]:
        is_material = code.startswith("P107")
        row = Product(
            tenant_id=TENANT_ID,
            code=code,
            name=name,
            spec=spec,
            category="MATERIAL" if is_material else "FINISHED",
            product_type="MATERIAL" if is_material else "FINISHED",
            unit_id=unit_id,
            unit_name="件",
            trace_mode="BATCH",
            safety_stock=_q(safety),
            standard_cost=_m(price * 0.6 if price else 12),
            default_warehouse_id=WH_RAW if is_material else WH_FINISHED,
            status="ACTIVE",
        )
        session.add(row)
        products[code] = row
    await session.flush()

    # 库存余额
    for code, _name, _spec, _price, _safety, stock, unit_id in PRODUCTS:
        session.add(
            StockBalance(
                tenant_id=TENANT_ID,
                product_id=products[code].id,
                warehouse_id=WH_FINISHED,
                location_id=0,
                batch_no="",
                qty=_q(stock),
                avg_cost=_q(_price * 0.6),
            )
        )
    for code, _name, _spec, _safety, stock in MATERIALS:
        session.add(
            StockBalance(
                tenant_id=TENANT_ID,
                product_id=products[code].id,
                warehouse_id=WH_RAW,
                location_id=0,
                batch_no="",
                qty=_q(stock),
                avg_cost=_q(8.5),
            )
        )
    await session.flush()

    steel = (
        await session.execute(select(Product).where(Product.code == "M001"))
    ).scalars().first()

    # BOM + 工艺路线（让齐套计算与生产周期估算有数据）
    for idx, (code, _name, _spec, _price, _safety, _stock, unit_id) in enumerate(PRODUCTS):
        product = products[code]
        bom = Bom(
            tenant_id=TENANT_ID,
            code=f"BOM-{code}",
            product_id=product.id,
            version_no="V1",
            base_qty=_q(1),
            unit_id=unit_id,
            is_default=1,
            status="ACTIVE",
        )
        session.add(bom)
        await session.flush()
        if steel is not None:
            session.add(
                BomLine(
                    tenant_id=TENANT_ID,
                    bom_id=bom.id,
                    seq=1,
                    material_id=steel.id,
                    qty=_q(1.5 + idx * 0.2),
                    unit_id=UNIT_KG,
                    loss_rate=_q(0.02),
                    warehouse_id=WH_RAW,
                )
            )
        session.add(
            BomLine(
                tenant_id=TENANT_ID,
                bom_id=bom.id,
                seq=2,
                material_id=products["P107"].id,
                qty=_q(4 + idx),
                unit_id=UNIT_PIECE,
                loss_rate=_q(0.01),
                warehouse_id=WH_RAW,
            )
        )

        route = Route(
            tenant_id=TENANT_ID,
            code=f"RT-{code}",
            name=f"{product.name}标准工艺",
            product_id=product.id,
            version_no="V1",
            is_default=1,
            status="ACTIVE",
        )
        session.add(route)
        await session.flush()
        product.default_route_id = route.id
        steps = [
            (1, "OP10 下料", 900, 1, 0),
            (2, "OP20 焊接", 600, 1, 0),
            (3, "OP30 打磨", 420, 0, 1),
        ]
        for seq, pname, minutes, is_key, is_last in steps:
            session.add(
                RouteStep(
                    tenant_id=TENANT_ID,
                    route_id=route.id,
                    seq=seq,
                    process_id=seq,
                    process_name=pname,
                    plan_factor=_q(1),
                    standard_minutes=_q(minutes),
                    is_key=is_key,
                    is_last=is_last,
                )
            )
    await session.flush()

    # 销售价目表
    price_lists = [
        (f"PL-{TAG}01", "国内标准销售价（2026 版）", None, 1.0, "2026-01-01", "2026-12-31"),
        (f"PL-{TAG}02", "华东区协议价", "C101", 0.95, "2026-01-01", "2026-06-30"),
        (f"PL-{TAG}03", "战略客户阶梯价", "C104", 0.88, "2026-03-01", "2026-12-31"),
    ]
    cust_by_code = {c.code: c for c in customers if c.code}
    for code, name, partner, factor, start, end in price_lists:
        partner_row = cust_by_code.get(partner) if partner else None
        pl = PriceList(
            tenant_id=TENANT_ID,
            code=code,
            name=name,
            type="SALES",
            partner_id=partner_row.id if partner_row else None,
            currency="CNY",
            effective_from=start,
            effective_to=end,
            status="ACTIVE",
        )
        session.add(pl)
        await session.flush()
        for idx, (pcode, _n, _s, price, *_rest) in enumerate(PRODUCTS):
            for tier, min_qty in enumerate((1, 50, 200)):
                session.add(
                    PriceListLine(
                        tenant_id=TENANT_ID,
                        price_list_id=pl.id,
                        product_id=products[pcode].id,
                        min_qty=_q(min_qty),
                        price=_m(price * factor * (1 - 0.04 * tier)),
                        discount=_q(round((1 - factor) * 100, 2)),
                    )
                )
    await session.flush()

    return {"customers": customers, "products": products}


# --------------------------------------------------------------------- 单据
async def seed_documents(session, master: dict[str, Any]) -> dict[str, int]:
    customers: list[Customer] = master["customers"]
    products: dict[str, Product] = master["products"]
    codes = [p[0] for p in PRODUCTS]
    price_map = {p[0]: p[3] for p in PRODUCTS}
    spec_map = {p[0]: p[2] for p in PRODUCTS}
    today = dt.date.today()
    counts: dict[str, int] = {
        "sales_order": 0,
        "sales_order_line": 0,
        "shipment": 0,
        "shipment_line": 0,
        "sales_return": 0,
        "sales_return_line": 0,
        "work_order": 0,
    }

    shippable: list[tuple[SalesOrder, list[SalesOrderLine]]] = []
    all_orders: list[tuple[SalesOrder, list[SalesOrderLine]]] = []

    for i, status in enumerate(ORDER_STATUS_PLAN, start=1):
        customer = customers[i % len(customers)]
        order_date = today - dt.timedelta(days=max(33 - i, 2))
        # 交期分布：-5 ~ +13 天，履约助手能看到逾期 / 预警 / 正常三类
        delivery_date = today + dt.timedelta(days=((i * 7) % 19) - 5)

        line_count = 1 + (i % 4)
        so = SalesOrder(
            tenant_id=TENANT_ID,
            so_no=f"SO-{TAG}{i:03d}",
            customer_id=customer.id,
            customer_name=customer.name,
            status=status,
            order_date=order_date,
            delivery_date=delivery_date,
            warehouse_id=WH_FINISHED,
            salesman_id=2 if i % 3 else ADMIN_ID,
            address=customer.address,
            note=None if i % 4 else f"客户指定分批交付（第 {i} 单）",
        )
        if status in ("AUDITED", "PARTIALLY_EXECUTED", "CLOSED"):
            so.audited_at = dt.datetime.combine(order_date + dt.timedelta(days=1), dt.time(10, 30))
            so.audited_by = ADMIN_ID
        if status == "CLOSED":
            so.closed_at = dt.datetime.combine(
                order_date + dt.timedelta(days=6), dt.time(16, 0)
            )
        if status == "CANCELLED":
            so.note = "客户临时取消，已协商退款"
        session.add(so)
        await session.flush()

        total_qty = 0.0
        total_amount = 0.0
        shipped_total = 0.0
        lines: list[SalesOrderLine] = []
        for j in range(line_count):
            pcode = codes[(i + j) % len(codes)]
            product = products[pcode]
            qty = float(10 * (1 + ((i + j * 3) % 8)) + 5)
            price = round(price_map[pcode] * (1 - 0.02 * j), 2)
            if status == "CLOSED":
                shipped = qty
            elif status == "PARTIALLY_EXECUTED":
                shipped = round(qty * (0.6 if j % 2 == 0 else 1.0), 4)
            else:
                shipped = 0.0
            if shipped >= qty:
                line_status = "DONE"
            elif shipped > 0:
                line_status = "PARTIAL"
            elif status == "CLOSED":
                line_status = "CLOSED"
            else:
                line_status = "OPEN"
            line = SalesOrderLine(
                tenant_id=TENANT_ID,
                order_id=so.id,
                seq=j + 1,
                product_id=product.id,
                product_code=pcode,
                product_name=product.name,
                unit_id=product.unit_id,
                unit_name=product.unit_name,
                price=_q(price),
                qty=_q(qty),
                amount=_m(qty * price),
                shipped_qty=_q(shipped),
                status=line_status,
                delivery_date=delivery_date,
                is_make_to_order=1 if (i + j) % 5 == 0 else 0,
            )
            session.add(line)
            lines.append(line)
            total_qty += qty
            total_amount += qty * price
            shipped_total += shipped
        await session.flush()
        so.total_qty = _q(total_qty)
        so.total_amount = _m(total_amount)
        so.shipped_qty = _q(shipped_total)
        counts["sales_order"] += 1
        counts["sales_order_line"] += line_count
        all_orders.append((so, lines))
        if status in ("PARTIALLY_EXECUTED", "CLOSED"):
            shippable.append((so, lines))

    # ---- 发货单：已执行订单全部开一张已审核发货单 + 3 张草稿发货单
    carriers = ["顺丰速运", "德邦物流", "中通快运", "京东物流"]
    dn_seq = 0
    for so, lines in shippable[:10]:
        dn_seq += 1
        shipment_date = (so.order_date or today) + dt.timedelta(days=4)
        shipment = Shipment(
            tenant_id=TENANT_ID,
            shipment_no=f"DN-{TAG}{dn_seq:03d}",
            so_id=so.id,
            so_no=so.so_no,
            customer_id=so.customer_id,
            customer_name=so.customer_name,
            status="AUDITED",
            warehouse_id=WH_FINISHED,
            shipment_date=shipment_date,
            logistics_no=f"SF{dn_seq:06d}{1000 + dn_seq}",
            carrier=carriers[dn_seq % len(carriers)],
            contact_name="收货部",
            contact_phone="400-800-1234",
            address=so.address,
            audited_at=dt.datetime.combine(shipment_date, dt.time(11, 0)),
            audited_by=ADMIN_ID,
        )
        session.add(shipment)
        await session.flush()
        total_qty = 0.0
        total_amount = 0.0
        for line in lines:
            qty = float(line.shipped_qty)
            if qty <= 0:
                continue
            price = float(line.price)
            session.add(
                ShipmentLine(
                    tenant_id=TENANT_ID,
                    shipment_id=shipment.id,
                    so_line_id=line.id,
                    product_id=line.product_id,
                    product_code=line.product_code,
                    product_name=line.product_name,
                    unit_id=line.unit_id,
                    qty=_q(qty),
                    price=_q(price),
                    amount=_m(qty * price),
                    batch_no=f"B{shipment_date:%y%m%d}{dn_seq:02d}",
                    location_id=0,
                )
            )
            total_qty += qty
            total_amount += qty * price
        shipment.total_qty = _q(total_qty)
        shipment.total_amount = _m(total_amount)
        counts["shipment"] += 1
        counts["shipment_line"] += sum(1 for ln in lines if float(ln.shipped_qty) > 0)

    draft_targets = [so for so, _l in shippable[10:13]] or [so for so, _l in shippable[:3]]
    for k, so in enumerate(draft_targets, start=1):
        dn_seq += 1
        shipment_date = today + dt.timedelta(days=1)
        shipment = Shipment(
            tenant_id=TENANT_ID,
            shipment_no=f"DN-{TAG}{dn_seq:03d}",
            so_id=so.id,
            so_no=so.so_no,
            customer_id=so.customer_id,
            customer_name=so.customer_name,
            status="DRAFT",
            warehouse_id=WH_FINISHED,
            shipment_date=shipment_date,
            logistics_no=None,
            carrier="待定",
            contact_name="收货部",
            contact_phone="400-800-1234",
            address=so.address,
            note="待确认物流后提交审核",
        )
        session.add(shipment)
        await session.flush()
        counts["shipment"] += 1

    # ---- 退货单：4 张（2 草稿 / 2 已审核），其中 2 张关联发货单
    audited_shipments = (
        await session.execute(
            select(Shipment)
            .where(
                Shipment.tenant_id == TENANT_ID,
                Shipment.shipment_no.like(f"DN-{TAG}%"),
                Shipment.status == "AUDITED",
            )
            .order_by(Shipment.id.asc())
        )
    ).scalars().all()
    ret_plan = [("DRAFT", 0), ("AUDITED", 0), ("AUDITED", 1), ("DRAFT", 1)]
    for n, (status, ship_idx) in enumerate(ret_plan, start=1):
        source = audited_shipments[ship_idx] if len(audited_shipments) > ship_idx else None
        reason = RETURN_REASONS[(n - 1) % len(RETURN_REASONS)]
        return_date = today - dt.timedelta(days=n * 2)
        ret = SalesReturn(
            tenant_id=TENANT_ID,
            return_no=f"SR-{TAG}{n:03d}",
            customer_id=source.customer_id if source else customers[n % len(customers)].id,
            customer_name=source.customer_name if source else customers[n % len(customers)].name,
            status=status,
            warehouse_id=WH_FINISHED,
            return_date=return_date,
            reason=reason,
            source_shipment_id=source.id if source else None,
            source_shipment_no=source.shipment_no if source else None,
            is_rework=1 if n % 3 == 0 else 0,
        )
        if status == "AUDITED":
            ret.audited_at = dt.datetime.combine(return_date, dt.time(15, 0))
            ret.audited_by = ADMIN_ID
        session.add(ret)
        await session.flush()
        counts["sales_return"] += 1
        if source is None:
            continue
        ship_lines = (
            await session.execute(
                select(ShipmentLine).where(ShipmentLine.shipment_id == source.id)
            )
        ).scalars().all()
        total_qty = 0.0
        total_amount = 0.0
        for line in ship_lines[:2]:
            qty = min(float(line.qty), 3.0 + n)
            if qty <= 0:
                continue
            price = float(line.price)
            session.add(
                SalesReturnLine(
                    tenant_id=TENANT_ID,
                    return_id=ret.id,
                    product_id=line.product_id,
                    product_code=line.product_code,
                    product_name=line.product_name,
                    unit_id=line.unit_id,
                    qty=_q(qty),
                    price=_q(price),
                    amount=_m(qty * price),
                    batch_no=line.batch_no,
                    location_id=0,
                )
            )
            total_qty += qty
            total_amount += qty * price
            counts["sales_return_line"] += 1
        ret.total_qty = _q(total_qty)
        ret.total_amount = _m(total_amount)

    # ---- 工单：销售来源，用于履约助手展示生产进度
    wo_targets: list[tuple[SalesOrder, SalesOrderLine]] = []
    track_status = ("PARTIALLY_EXECUTED", "AUDITED")
    wo_targets = [
        (so, line) for so, lines in all_orders if so.status in track_status for line in lines
    ]
    for idx, (so, line) in enumerate(wo_targets[:12], start=1):
        remain = float(line.qty) - float(line.shipped_qty)
        plan_qty = remain if remain > 0 else float(line.qty)
        delivery = so.delivery_date or (today + dt.timedelta(days=10))
        overdue = idx % 5 == 0
        plan_end = delivery - dt.timedelta(days=1)
        if overdue:
            plan_end = today - dt.timedelta(days=idx % 4 + 1)
        plan_start = plan_end - dt.timedelta(days=4)
        status = "RUNNING" if idx % 3 else "DRAFT"
        good = round(plan_qty * (0.35 if idx % 2 else 0.7), 4) if status == "RUNNING" else 0.0
        session.add(
            WorkOrder(
                tenant_id=TENANT_ID,
                wo_no=f"WO-{TAG}{idx:03d}",
                product_id=line.product_id,
                product_code=line.product_code,
                product_name=line.product_name,
                product_spec=spec_map.get(line.product_code or "", ""),
                plan_qty=_q(plan_qty),
                unit_id=line.unit_id,
                unit_name=line.unit_name,
                route_id=products[line.product_code or "P101"].default_route_id,
                bom_id=None,
                status=status,
                priority="HIGH" if idx % 4 == 0 else "NORMAL",
                source="SALES",
                customer_id=so.customer_id,
                customer_name=so.customer_name,
                sales_order_id=so.id,
                plan_start_at=dt.datetime.combine(plan_start, dt.time(8, 0)),
                plan_end_at=dt.datetime.combine(plan_end, dt.time(18, 0)),
                actual_start_at=(
                    dt.datetime.combine(plan_start, dt.time(9, 0)) if status == "RUNNING" else None
                ),
                good_qty_total=_q(good),
                defect_qty_total=_q(round(good * 0.02, 4)) if good else _q(0),
                report_count=2 if status == "RUNNING" else 0,
                is_delayed=1 if overdue else 0,
                dept_id=3,
                remark=f"由销售订单 {so.so_no} 履约安排生成",
            )
        )
        counts["work_order"] += 1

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
    parser = argparse.ArgumentParser(description="生成销售模块演示数据")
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

    print("=== 销售演示数据 ===")
    for key, value in result.items():
        print(f"{key:<16}{value}")


if __name__ == "__main__":
    main()
