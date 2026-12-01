"""库存模块演示数据生成器（INV-01 ~ INV-10 用）。

dev.db 原本只有极少量库存单据（``stock_order`` 为空），库存余额、流水、
批次台账、盘点单、预警都看不到真实分布。本脚本生成一套完整演示数据：

* 2 个物料仓 + 2 个演示仓（半成品仓 / 不良品仓），7 个演示物料（含安全库存）；
* 8 张入库单 / 8 张出库单 / 4 张调拨单 / 3 张调整单（草稿、已确认、已作废混合）；
* 3 张盘点单（草稿 / 盘点中 / 已完成，已完成单含差异率 > 5% 的调整）；
* 通过批量出库让 2 个物料跌破安全库存，自动生成 OPEN 预警；另关闭 1 条作为闭环样例；
* ``INV-DEMO-ACK`` 专门用于账实恒等式验收：先入 100@10、再入 100@12，
  结存数量 200、金额 2200.00、移动平均成本 11.00（AC-INV-001）。

实现要点
--------
* **全部通过 StockService 记账**（create → 改单号 → confirm），保证
  ``stock_txn`` 与 ``stock_balance`` 始终满足「流水累加 = 结存」的恒等式；
  不直接写余额表，避免污染不变量。
* 单号统一改写为 ``<类型>-SEED-INV-###``，默认**先清理上次生成的数据再重建**，
  可反复执行；``--keep`` 追加、``--clear-only`` 只清理、``--dry-run`` 预演。

用法::

    python -m tools.seed_inv_demo                 # 清理旧演示数据并重建
    python -m tools.seed_inv_demo --keep          # 保留旧数据直接追加
    python -m tools.seed_inv_demo --clear-only    # 仅清理
    python -m tools.seed_inv_demo --dry-run       # 预演
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import random
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, or_, select

from app.core.context import RequestContext, reset_ctx, set_ctx
from app.infra.db import session_scope
from app.models.master import Location, Product, Unit, Warehouse
from app.models.stock import (
    Batch,
    InventoryAlert,
    SerialNo,
    StockBalance,
    StockOrder,
    StockOrderLine,
    StockTxn,
    StocktakeLine,
    StocktakeOrder,
)
from app.services.stock_service import StockService

TAG = "SEED-INV"
DEMO_REMARK = "演示数据（tools/seed_inv_demo.py）"
TENANT_ID = 1
ADMIN_ID = 1
RNG = random.Random(20260507)
TODAY = dt.date.today()
D = Decimal


def _q(value: Any) -> Decimal:
    return D(str(round(float(value), 4)))


# --------------------------------------------------------------------- 静态数据
# 演示仓：编码, 名称, 类型
WAREHOUSES: list[tuple[str, str, str]] = [
    ("WH-DEMO-WIP", "半成品仓", "WIP"),
    ("WH-DEMO-DEFECT", "不良品仓", "DEFECT"),
]

# 演示物料：编码, 名称, 规格, 分类, 单位, 安全库存, 标准成本, 追溯方式
PRODUCTS: list[tuple[str, str, str, str, str, float, float, str]] = [
    ("INV-DEMO-01", "伺服电机", "MSMF042L1U2M", "FG", "PCS", 20, 980.00, "SERIAL"),
    ("INV-DEMO-02", "行星减速机", "PLF90-10", "FG", "PCS", 15, 1650.00, "BATCH"),
    ("INV-DEMO-03", "铝合金端盖", "ADC12-Φ120", "SFG", "PCS", 200, 36.50, "BATCH"),
    ("INV-DEMO-04", "深沟球轴承", "6205-2RS", "RM", "PCS", 800, 12.80, "BATCH"),
    ("INV-DEMO-05", "工业润滑脂", "EP2-15KG", "RM", "KG", 60, 168.00, "BATCH"),
    ("INV-DEMO-06", "瓦楞纸箱", "K=K-500×400×300", "RM", "PCS", 500, 6.80, "NONE"),
    # 恒等式验收专用件（AC-INV-001）
    ("INV-DEMO-ACK", "账实校验件", "ACK-TEST", "RM", "PCS", 0, 10.00, "NONE"),
]

# 入库单：物料编码, 仓库编码, 数量, 单价, 业务类型, 是否确认
INBOUNDS: list[tuple[str, str, float, float, str, bool]] = [
    ("INV-DEMO-01", "WH02", 60, 962.00, "PUR_IN", True),
    ("INV-DEMO-01", "WH02", 40, 998.00, "PROD_IN", True),
    ("INV-DEMO-02", "WH02", 30, 1618.00, "PROD_IN", True),
    ("INV-DEMO-03", "WH-DEMO-WIP", 900, 35.20, "PROD_IN", True),
    ("INV-DEMO-04", "WH01", 1200, 12.45, "PUR_IN", True),
    ("INV-DEMO-05", "WH01", 90, 165.00, "PUR_IN", True),
    ("INV-DEMO-06", "WH01", 300, 6.70, "PUR_IN", True),
    ("INV-DEMO-ACK", "WH01", 100, 10.00, "IN_MANUAL", True),
]

# 出库单：物料编码, 仓库编码, 数量, 单价, 业务类型, 是否确认
OUTBOUNDS: list[tuple[str, str, float, float, str, bool]] = [
    ("INV-DEMO-01", "WH02", 35, 962.00, "SALES_OUT", True),
    ("INV-DEMO-02", "WH02", 22, 1618.00, "SALES_OUT", True),
    ("INV-DEMO-03", "WH-DEMO-WIP", 760, 35.20, "PICK_OUT", True),
    ("INV-DEMO-04", "WH01", 700, 12.45, "PICK_OUT", True),
    ("INV-DEMO-05", "WH01", 55, 165.00, "PICK_OUT", True),
    ("INV-DEMO-06", "WH01", 120, 6.70, "OUT_MANUAL", True),
    ("INV-DEMO-04", "WH01", 260, 12.45, "OUT_MANUAL", True),  # 跌破安全库存 → 预警
    ("INV-DEMO-06", "WH01", 60, 6.70, "OUT_MANUAL", False),   # 草稿出库单
]

# 调拨单：物料编码, 调出仓, 调入仓, 数量, 单价, 是否确认
TRANSFERS: list[tuple[str, str, str, float, float, bool]] = [
    ("INV-DEMO-01", "WH02", "WH-DEMO-WIP", 10, 962.00, True),
    ("INV-DEMO-03", "WH-DEMO-WIP", "WH-DEMO-DEFECT", 40, 35.20, True),
    ("INV-DEMO-04", "WH01", "WH-DEMO-WIP", 120, 12.45, True),
    ("INV-DEMO-05", "WH01", "WH-DEMO-WIP", 5, 165.00, False),
]

# 调整单：物料编码, 仓库编码, 数量, 单价, 方向(1 盘盈 / -1 盘亏), 是否确认
ADJUSTS: list[tuple[str, str, float, float, int, bool]] = [
    ("INV-DEMO-03", "WH-DEMO-WIP", 6, 35.20, 1, True),
    ("INV-DEMO-02", "WH02", 2, 1618.00, -1, True),
    ("INV-DEMO-04", "WH01", 4, 12.45, -1, False),
]


def _wh_name(code: str) -> str:
    return dict((c, n) for c, n, _ in WAREHOUSES).get(code, code)


def _batch_of(code: str) -> str | None:
    """批次台账演示：只有 trace_mode=BATCH 的物料带批次，且出入库必须同批次。"""
    trace = next((item[7] for item in PRODUCTS if item[0] == code), "NONE")
    if trace != "BATCH":
        return None
    return f"B{code.split('-')[-1]}-01"


# --------------------------------------------------------------------- 清理
async def clear(session) -> dict[str, int]:
    """按单号 TAG 清理上一次生成的演示数据（含流水/余额/预警/盘点）。"""
    counts: dict[str, int] = {}

    order_ids = list((await session.execute(
        select(StockOrder.id).where(StockOrder.order_no.like(f"%{TAG}%"))
    )).scalars().all())
    # 上一轮中途失败时可能残留未改名的单据，按备注兜底清理
    leftover = list((await session.execute(
        select(StockOrder.id).where(StockOrder.remark == DEMO_REMARK)
    )).scalars().all())
    order_ids = sorted(set(order_ids) | set(leftover))
    st_ids = list((await session.execute(
        select(StocktakeOrder.id).where(StocktakeOrder.st_no.like(f"%{TAG}%"))
    )).scalars().all())
    product_ids = list((await session.execute(
        select(Product.id).where(Product.code.like("INV-DEMO-%"))
    )).scalars().all())

    if order_ids:
        result = await session.execute(
            delete(StockTxn).where(or_(
                StockTxn.biz_no.like(f"%{TAG}%"),
                StockTxn.biz_id.in_(order_ids),
            ))
        )
        counts["库存流水"] = result.rowcount or 0
        result = await session.execute(
            delete(StockOrderLine).where(StockOrderLine.order_id.in_(order_ids))
        )
        counts["单据明细"] = result.rowcount or 0
        result = await session.execute(delete(StockOrder).where(StockOrder.id.in_(order_ids)))
        counts["库存单据"] = result.rowcount or 0
    if st_ids:
        result = await session.execute(
            delete(StocktakeLine).where(StocktakeLine.stocktake_id.in_(st_ids))
        )
        counts["盘点明细"] = result.rowcount or 0
        result = await session.execute(
            delete(StocktakeOrder).where(StocktakeOrder.id.in_(st_ids))
        )
        counts["盘点单"] = result.rowcount or 0
    if product_ids:
        for model, key in (
            (StockTxn, "库存流水(物料)"),
            (StockBalance, "库存余额"),
            (Batch, "批次"),
            (SerialNo, "序列号"),
            (InventoryAlert, "库存预警"),
        ):
            result = await session.execute(
                delete(model).where(model.product_id.in_(product_ids))
            )
            counts[key] = result.rowcount or 0
        result = await session.execute(delete(Product).where(Product.id.in_(product_ids)))
        counts["演示物料"] = result.rowcount or 0
    result = await session.execute(
        delete(Location).where(Location.code.like("LOC-DEMO-%"))
    )
    counts["演示库位"] = result.rowcount or 0
    result = await session.execute(
        delete(Warehouse).where(Warehouse.code.like("WH-DEMO-%"))
    )
    counts["演示仓库"] = result.rowcount or 0
    await session.flush()
    return counts


# --------------------------------------------------------------------- 主数据
async def seed_master(session) -> dict[str, Any]:
    unit_ids = {
        row.code: row.id
        for row in (await session.execute(
            select(Unit).where(Unit.tenant_id == TENANT_ID,
                               Unit.code.in_(["PCS", "KG"]))
        )).scalars().all()
    }

    warehouses = {
        row.code: row
        for row in (await session.execute(
            select(Warehouse).where(Warehouse.tenant_id == TENANT_ID)
        )).scalars().all()
    }
    for code, name, wh_type in WAREHOUSES:
        row = Warehouse(
            tenant_id=TENANT_ID, code=code, name=name, type=wh_type,
            status="ACTIVE", created_by=ADMIN_ID,
        )
        session.add(row)
        warehouses[code] = row
    await session.flush()

    # 演示库位：半成品仓 A-01-01、不良品仓 B-01-01
    locations: dict[str, Location] = {}
    for wh_code, loc_code, loc_name in (
        ("WH-DEMO-WIP", "LOC-DEMO-A01", "A 区 01 货位"),
        ("WH-DEMO-DEFECT", "LOC-DEMO-B01", "B 区 01 货位"),
    ):
        wh = warehouses.get(wh_code)
        if wh is None:
            continue
        row = Location(
            tenant_id=TENANT_ID, warehouse_id=wh.id, code=loc_code, name=loc_name,
            status="ACTIVE", created_by=ADMIN_ID,
        )
        session.add(row)
        locations[wh_code] = row

    products: dict[str, Product] = {}
    for code, name, spec, category, unit_code, safety, cost, trace in PRODUCTS:
        row = Product(
            tenant_id=TENANT_ID, code=code, name=name, spec=spec, category=category,
            unit_id=unit_ids.get(unit_code), unit_name=unit_code,
            trace_mode=trace, safety_stock=_q(safety), standard_cost=_q(cost),
            status="ACTIVE", created_by=ADMIN_ID,
        )
        session.add(row)
        products[code] = row
    await session.flush()
    return {"warehouses": warehouses, "products": products, "locations": locations}


# --------------------------------------------------------------------- 单据
async def _make_order(
    svc: StockService,
    *,
    tag: str,
    order_type: str,
    warehouse_id: int,
    lines: list[dict[str, Any]],
    biz_type: str,
    to_warehouse_id: int | None = None,
    confirm: bool = True,
) -> dict[str, Any]:
    """创建单据 → 改写演示单号 → （可选）确认，保证流水 biz_no 与单号一致。"""
    payload: dict[str, Any] = {
        "orderType": order_type,
        "bizType": biz_type,
        "warehouseId": warehouse_id,
        "lines": lines,
        "remark": DEMO_REMARK,
    }
    if to_warehouse_id is not None:
        payload["toWarehouseId"] = to_warehouse_id
    created = await svc.create(payload)
    order_id = created["id"]
    order = await svc.orders.require(order_id)
    order.order_no = tag
    await svc.session.flush()
    if confirm:
        await svc.confirm(order_id)
    return {"id": order_id, "orderNo": tag, "confirmed": confirm}


async def seed_documents(session, master: dict[str, Any]) -> dict[str, int]:
    svc = StockService(session)
    products: dict[str, Product] = master["products"]
    warehouses: dict[str, Warehouse] = master["warehouses"]
    counts: dict[str, int] = {
        "入库单": 0, "出库单": 0, "调拨单": 0, "调整单": 0,
        "作废单": 0, "盘点单": 0, "盘点明细": 0, "库存预警": 0,
    }

    def loc_id(wh_code: str) -> int | None:
        """库位演示数据保留在主数据里，但库存动账**不带库位**，
        以保证同物料/仓库/批次的所有出入库命中同一条结存记录。"""
        return None

    # ---- 入库（8 张，最后一张用于恒等式：100@10）
    for index, (code, wh_code, qty, price, biz_type, confirm) in enumerate(INBOUNDS, start=1):
        product = products[code]
        warehouse = warehouses[wh_code]
        await _make_order(
            svc, tag=f"IN-{TAG}-{index:03d}", order_type="IN",
            warehouse_id=warehouse.id, biz_type=biz_type,
            lines=[{"productId": product.id, "qty": qty, "price": price,
                    "batchNo": _batch_of(code), "locationId": loc_id(wh_code)}],
            confirm=confirm,
        )
        counts["入库单"] += 1

    # ---- 恒等式第二笔：同一物料再入 100@12 → 平均成本 11.00
    ack = products["INV-DEMO-ACK"]
    await _make_order(
        svc, tag=f"IN-{TAG}-101", order_type="IN", warehouse_id=warehouses["WH01"].id,
        biz_type="IN_MANUAL",
        lines=[{"productId": ack.id, "qty": 100, "price": 12.00}],
    )
    counts["入库单"] += 1

    # ---- 出库
    for index, (code, wh_code, qty, price, biz_type, confirm) in enumerate(OUTBOUNDS, start=1):
        product = products[code]
        warehouse = warehouses[wh_code]
        await _make_order(
            svc, tag=f"OUT-{TAG}-{index:03d}", order_type="OUT",
            warehouse_id=warehouse.id, biz_type=biz_type,
            lines=[{"productId": product.id, "qty": qty, "price": price,
                    "batchNo": _batch_of(code)}],
            confirm=confirm,
        )
        counts["出库单"] += 1

    # ---- 调拨
    for index, (code, from_code, to_code, qty, price, confirm) in enumerate(TRANSFERS, start=1):
        product = products[code]
        await _make_order(
            svc, tag=f"TR-{TAG}-{index:03d}", order_type="TRANSFER",
            warehouse_id=warehouses[from_code].id, to_warehouse_id=warehouses[to_code].id,
            biz_type="TRANSFER",
            lines=[{"productId": product.id, "qty": qty, "price": price,
                    "batchNo": _batch_of(code)}],
            confirm=confirm,
        )
        counts["调拨单"] += 1

    # ---- 调整（盘盈走 ADJUST_IN，盘亏走 ADJUST_OUT）
    for index, (code, wh_code, qty, price, direction, confirm) in enumerate(ADJUSTS, start=1):
        product = products[code]
        await _make_order(
            svc, tag=f"ADJ-{TAG}-{index:03d}", order_type="ADJUST",
            warehouse_id=warehouses[wh_code].id,
            biz_type="ADJUST_IN" if direction > 0 else "ADJUST_OUT",
            lines=[{"productId": product.id, "qty": qty, "price": price,
                    "batchNo": _batch_of(code)}],
            confirm=confirm,
        )
        counts["调整单"] += 1

    # ---- 作废样例：一张已确认后作废的入库单（用于验证「作废不残留余额」）
    void_product = products["INV-DEMO-06"]
    voided = await _make_order(
        svc, tag=f"IN-{TAG}-900", order_type="IN",
        warehouse_id=warehouses["WH01"].id, biz_type="OTHER_IN",
        lines=[{"productId": void_product.id, "qty": 50, "price": 6.70}],
    )
    await svc.void(voided["id"], {"reason": "演示：来料退货，单据作废"})
    counts["作废单"] += 1

    # ---- 盘点单（草稿 / 盘点中 / 已完成）
    wip = warehouses["WH-DEMO-WIP"]
    draft = await svc.create_stocktake({"warehouseId": wip.id, "countMode": "FULL"})
    await _rename_stocktake(session, draft["id"], f"ST-{TAG}-001")
    counts["盘点单"] += 1

    counting = await svc.create_stocktake({"warehouseId": warehouses["WH01"].id,
                                           "countMode": "PARTIAL",
                                           "productIds": [products["INV-DEMO-04"].id]})
    await _rename_stocktake(session, counting["id"], f"ST-{TAG}-002")
    detail = await svc.stocktake_detail(counting["id"])
    target = next((line for line in detail["lines"]
                   if line["productId"] == products["INV-DEMO-04"].id), None)
    if target is not None:
        await svc.save_stocktake_counts(counting["id"], {"lines": [
            {"lineId": target["id"], "countQty": float(target["bookQty"]) - 3}
        ]})
    counts["盘点单"] += 1

    done = await svc.create_stocktake({"warehouseId": warehouses["WH01"].id,
                                       "countMode": "BY_PRODUCT",
                                       "productIds": [products["INV-DEMO-05"].id]})
    await _rename_stocktake(session, done["id"], f"ST-{TAG}-003")
    detail = await svc.stocktake_detail(done["id"])
    target = next((line for line in detail["lines"]
                   if line["productId"] == products["INV-DEMO-05"].id), None)
    counts["盘点明细"] = len(detail["lines"])
    book = float(target["bookQty"]) if target else 0.0
    if target is not None and book > 0:
        # 故意制造 > 5% 差异，验证 BR-INV-041 的「差异原因必填」与差异率展示
        await svc.save_stocktake_counts(done["id"], {"lines": [
            {"lineId": target["id"], "countQty": round(book - max(1.0, book * 0.08), 4)}
        ]})
        await svc.finish_stocktake(done["id"], {"reason": "盘点发现渗漏损耗"})
    counts["盘点单"] += 1

    # ---- 预警：保留 1 条待处理、关闭其余，形成处置闭环样例
    await _sync_alerts_sample(session, svc, products)
    counts["库存预警"] = int(len((await session.execute(
        select(InventoryAlert.id).where(
            InventoryAlert.tenant_id == TENANT_ID,
            InventoryAlert.product_id.in_([p.id for p in products.values()]),
        )
    )).scalars().all()))
    return counts


async def _rename_stocktake(session, stocktake_id: int, tag: str) -> None:
    """把系统生成的盘点单号改写为演示单号（便于 --clear-only 精确清理）。"""
    stocktake = await session.get(StocktakeOrder, stocktake_id)
    if stocktake is None:
        return
    stocktake.st_no = tag
    await session.flush()


async def _sync_alerts_sample(session, svc: StockService,
                              products: dict[str, Product]) -> None:
    """保留 1 条 OPEN 预警、关闭 1 条，形成完整处置闭环样例。"""
    rows = list((await session.execute(
        select(InventoryAlert).where(
            InventoryAlert.tenant_id == TENANT_ID,
            InventoryAlert.status == "OPEN",
            InventoryAlert.product_id.in_([p.id for p in products.values()]),
        ).order_by(InventoryAlert.id)
    )).scalars().all())
    for index, alert in enumerate(rows):
        if index == 0:
            continue  # 第一条保留未处理
        alert.status = "CLOSED"
        alert.handled_at = dt.datetime.now()
        alert.handled_by = ADMIN_ID
        alert.note = "演示数据：已下达采购计划，预警关闭"
    await session.flush()


# --------------------------------------------------------------------- 入口
async def run(keep: bool = False, dry_run: bool = False) -> dict[str, int]:
    ctx = RequestContext(tenant_id=TENANT_ID, user_id=ADMIN_ID, is_admin=True,
                         permissions={"*"})
    token = set_ctx(ctx)
    try:
        async with session_scope() as session:
            cleared: dict[str, int] = {}
            if not keep:
                cleared = await clear(session)
            if dry_run:
                await session.rollback()
                return {f"清除·{k}": v for k, v in cleared.items()}
            master = await seed_master(session)
            await session.flush()
            counts = await seed_documents(session, master)
            await session.commit()
            result = {f"清除·{k}": v for k, v in cleared.items()}
            result.update({f"写入·{k}": v for k, v in counts.items()})
            return result
    finally:
        reset_ctx(token)


def main() -> None:
    parser = argparse.ArgumentParser(description="生成库存模块演示数据")
    parser.add_argument("--keep", action="store_true", help="保留上次生成的演示数据")
    parser.add_argument("--clear-only", action="store_true", help="仅清理演示数据")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    args = parser.parse_args()

    if args.clear_only:
        async def _clear() -> dict[str, int]:
            ctx = RequestContext(tenant_id=TENANT_ID, user_id=ADMIN_ID, is_admin=True,
                                 permissions={"*"})
            token = set_ctx(ctx)
            try:
                async with session_scope() as session:
                    counts = await clear(session)
                    await session.commit()
                    return counts
            finally:
                reset_ctx(token)

        result = asyncio.run(_clear())
    else:
        result = asyncio.run(run(keep=args.keep, dry_run=args.dry_run))

    print("=== 库存演示数据 ===")
    for key, value in result.items():
        print(f"{key:<18}{value}")


if __name__ == "__main__":
    main()
