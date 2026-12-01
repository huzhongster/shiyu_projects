"""库存域仓储：库存单据、流水、结存、批次、序列号、盘点、预警。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from typing import Any, Mapping

from sqlalchemy import func, or_, select

from app.core.config import settings
from app.models.master import Location, Product, Warehouse
from app.models.stock import (
    Batch,
    InventoryAlert,
    SerialNo,
    StockAllocation,
    StockBalance,
    StockOrder,
    StockOrderLine,
    StockTxn,
    StocktakeLine,
    StocktakeOrder,
)
from app.repositories.base import BaseRepository
from app.repositories.query import PageResult, SearchSpec, count_of, pagination


class StockOrderRepo(BaseRepository):
    model = StockOrder
    entity = "库存单据"
    spec = SearchSpec(
        model=StockOrder,
        filters={
            "id": "id",
            "ids": "id",
            "orderNo": "order_no",
            "orderType": "order_type",
            "bizType": "biz_type",
            "status": "status",
            "warehouseId": "warehouse_id",
            "toWarehouseId": "to_warehouse_id",
            "partnerId": "partner_id",
            "woId": "wo_id",
            "srcDocType": "src_doc_type",
            "srcDocId": "src_doc_id",
            "createdAt": "created_at",
        },
        sorts={"createdAt": "created_at", "orderNo": "order_no", "totalQty": "total_qty"},
        keyword_columns=("order_no", "partner_name", "src_doc_no"),
        default_sort=("-created_at",),
        date_columns=("created_at",),
    )

    async def lines(self, order_id: int) -> list[StockOrderLine]:
        stmt = (
            select(StockOrderLine)
            .where(
                StockOrderLine.tenant_id == self.tenant_id,
                StockOrderLine.order_id == order_id,
                StockOrderLine.is_deleted == 0,
            )
            .order_by(StockOrderLine.seq.asc(), StockOrderLine.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class StockOrderLineRepo(BaseRepository):
    model = StockOrderLine
    entity = "库存单行"
    spec = SearchSpec(
        model=StockOrderLine,
        filters={"orderId": "order_id", "productId": "product_id", "batchNo": "batch_no"},
        default_sort=("seq", "id"),
    )


class StockTxnRepo(BaseRepository):
    model = StockTxn
    entity = "库存流水"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=StockTxn,
        filters={
            "id": "id",
            "productId": "product_id",
            "warehouseId": "warehouse_id",
            "locationId": "location_id",
            "batchNo": "batch_no",
            "direction": "direction",
            "bizType": "biz_type",
            "bizId": "biz_id",
            "bizNo": "biz_no",
            "occurredAt": "occurred_at",
        },
        sorts={"occurredAt": "occurred_at", "qty": "qty"},
        keyword_columns=("txn_no", "biz_no", "product_code", "product_name"),
        default_sort=("-occurred_at", "-id"),
        date_columns=("occurred_at",),
    )

    async def by_biz(self, biz_type: str, biz_id: int) -> list[StockTxn]:
        stmt = select(StockTxn).where(
            StockTxn.tenant_id == self.tenant_id,
            StockTxn.biz_type == biz_type,
            StockTxn.biz_id == biz_id,
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def paginate_with_warehouse(self, params: Mapping[str, Any]) -> PageResult:
        """流水分页（联仓库/库位补齐名称；``direction`` 支持 ``IN``/``OUT`` 语义）。"""
        page, page_size = pagination(params)
        stmt = (
            select(StockTxn, Warehouse.name.label("w_name"), Location.code.label("loc_code"))
            .outerjoin(Warehouse, Warehouse.id == StockTxn.warehouse_id)
            .outerjoin(Location, Location.id == StockTxn.location_id)
            .where(StockTxn.tenant_id == self.tenant_id)
        )
        for key, column, cast in (
            ("productId", StockTxn.product_id, int),
            ("warehouseId", StockTxn.warehouse_id, int),
            ("batchNo", StockTxn.batch_no, str),
            ("bizType", StockTxn.biz_type, str),
            ("bizId", StockTxn.biz_id, int),
            ("bizNo", StockTxn.biz_no, str),
        ):
            value = params.get(key)
            if value is None or value == "":
                continue
            stmt = stmt.where(column == (value.strip() if cast is str else cast(value)))

        direction = str(params.get("direction") or "").strip().upper()
        if direction in ("IN", "1", "+1"):
            stmt = stmt.where(StockTxn.direction > 0)
        elif direction in ("OUT", "-1"):
            stmt = stmt.where(StockTxn.direction < 0)
        else:
            raw = params.get("direction")
            if raw not in (None, ""):
                stmt = stmt.where(StockTxn.direction == int(raw))

        keyword = params.get("keyword") or params.get("productKeyword")
        if isinstance(keyword, str) and keyword.strip():
            like = f"%{keyword.strip()}%"
            stmt = stmt.where(
                or_(StockTxn.txn_no.like(like), StockTxn.biz_no.like(like),
                    StockTxn.product_code.like(like), StockTxn.product_name.like(like))
            )
        for bound, column, op in (
            ("occurredAtStart", StockTxn.occurred_at, "ge"),
            ("occurredAtEnd", StockTxn.occurred_at, "lt"),
        ):
            value = params.get(bound)
            if isinstance(value, str) and value:
                try:
                    moment = dt.datetime.fromisoformat(value)
                except ValueError:
                    continue
                stmt = stmt.where(column >= moment if op == "ge" else column < moment)

        total = await count_of(self.session, stmt)
        reverse = str(params.get("sort") or "-occurredAt").startswith("-")
        stmt = stmt.order_by(
            StockTxn.occurred_at.desc() if reverse else StockTxn.occurred_at.asc(),
            StockTxn.id.desc() if reverse else StockTxn.id.asc(),
        )
        rows = (
            await self.session.execute(stmt.offset((page - 1) * page_size).limit(page_size))
        ).all()
        return PageResult(items=list(rows), total=total, page=page, page_size=page_size)


class StockBalanceRepo(BaseRepository):
    model = StockBalance
    entity = "库存结存"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=StockBalance,
        filters={
            "id": "id",
            "productId": "product_id",
            "warehouseId": "warehouse_id",
            "locationId": "location_id",
            "batchNo": "batch_no",
        },
        sorts={"qty": "qty", "avgCost": "avg_cost", "updatedAt": "updated_at"},
        default_sort=("-updated_at",),
    )

    async def lock_row(
        self, product_id: int, warehouse_id: int, location_id: int | None, batch_no: str | None
    ) -> StockBalance | None:
        """加行锁读取结存（MySQL 生效，SQLite 退化为普通读取）。

        结存主键维度统一用 ``location_id=0`` / ``batch_no=''`` 表示“无库位/无批次”，
        与列默认值保持一致，避免 NULL 与默认值混用导致查不到行。
        """
        loc = int(location_id or 0)
        batch = batch_no or ""
        stmt = select(StockBalance).where(
            StockBalance.tenant_id == self.tenant_id,
            StockBalance.product_id == product_id,
            StockBalance.warehouse_id == warehouse_id,
            StockBalance.location_id == loc,
            StockBalance.batch_no == batch,
        )
        if not settings.is_sqlite:
            stmt = stmt.with_for_update()
        return (await self.session.execute(stmt.limit(1))).scalars().first()

    async def total_qty(self, product_id: int, warehouse_id: int | None = None) -> float:
        stmt = select(func.coalesce(func.sum(StockBalance.qty), 0)).where(
            StockBalance.tenant_id == self.tenant_id, StockBalance.product_id == product_id
        )
        if warehouse_id:
            stmt = stmt.where(StockBalance.warehouse_id == warehouse_id)
        return float((await self.session.execute(stmt)).scalar() or 0)

    async def total_available(self, product_id: int, warehouse_id: int | None = None) -> float:
        """可用量 = Σ(qty − locked_qty)，口径与 `/stock/balances` 一致。"""
        stmt = select(
            func.coalesce(func.sum(StockBalance.qty - StockBalance.locked_qty), 0)
        ).where(
            StockBalance.tenant_id == self.tenant_id, StockBalance.product_id == product_id
        )
        if warehouse_id:
            stmt = stmt.where(StockBalance.warehouse_id == warehouse_id)
        return float((await self.session.execute(stmt)).scalar() or 0)

    async def list_for_product(self, product_id: int) -> list[StockBalance]:
        stmt = select(StockBalance).where(
            StockBalance.tenant_id == self.tenant_id, StockBalance.product_id == product_id
        )
        return list((await self.session.execute(stmt)).scalars().all())

    # ------------------------------------------------------------------ 联表分页
    async def paginate_with_product(self, params: Mapping[str, Any]) -> PageResult:
        """结存分页（联 ``product`` / ``warehouse`` / ``location`` 补齐展示字段）。

        支持筛选项：``productId`` / ``warehouseId`` / ``locationId`` / ``batchNo`` /
        ``category`` / ``keyword``（产品编号、名称、规格）/ ``includeZero``（默认 True）/
        ``belowSafety``。返回的行是 ``Row``：首列 ``StockBalance``，其余为别名列。
        """
        page, page_size = pagination(params)
        stmt = (
            select(
                StockBalance,
                Product.code.label("p_code"),
                Product.name.label("p_name"),
                Product.spec.label("p_spec"),
                Product.category.label("p_category"),
                Product.unit_name.label("p_unit"),
                Product.safety_stock.label("p_safety"),
                Warehouse.code.label("w_code"),
                Warehouse.name.label("w_name"),
                Location.code.label("loc_code"),
                Location.name.label("loc_name"),
            )
            .join(Product, Product.id == StockBalance.product_id)
            .outerjoin(Warehouse, Warehouse.id == StockBalance.warehouse_id)
            .outerjoin(Location, Location.id == StockBalance.location_id)
            .where(StockBalance.tenant_id == self.tenant_id)
        )

        for key, column, cast in (
            ("productId", StockBalance.product_id, int),
            ("warehouseId", StockBalance.warehouse_id, int),
            ("locationId", StockBalance.location_id, int),
            ("category", Product.category, str),
            ("batchNo", StockBalance.batch_no, str),
        ):
            value = params.get(key)
            if value is None or value == "":
                continue
            stmt = stmt.where(column == (value.strip() if cast is str else cast(value)))

        keyword = params.get("keyword") or params.get("productKeyword") or params.get("q")
        if isinstance(keyword, str) and keyword.strip():
            like = f"%{keyword.strip()}%"
            stmt = stmt.where(
                or_(Product.code.like(like), Product.name.like(like), Product.spec.like(like))
            )
        if not truthy(params.get("includeZero"), default=True):
            stmt = stmt.where(StockBalance.qty > 0)
        if truthy(params.get("belowSafety"), default=False):
            stmt = stmt.where(StockBalance.qty < Product.safety_stock)

        total = await count_of(self.session, stmt)
        sort_field, _, sort_dir = str(params.get("sort") or "").partition(":")
        order_map = {
            "qty": StockBalance.qty,
            "avgCost": StockBalance.avg_cost,
            "amount": StockBalance.qty * StockBalance.avg_cost,
            "updatedAt": StockBalance.updated_at,
            "productCode": Product.code,
            "warehouseId": StockBalance.warehouse_id,
        }
        column = order_map.get(sort_field, StockBalance.updated_at)
        descending = (sort_dir or "desc").lower() != "asc"
        stmt = stmt.order_by(column.desc() if descending else column.asc(), StockBalance.id.asc())
        rows = (
            await self.session.execute(stmt.offset((page - 1) * page_size).limit(page_size))
        ).all()
        return PageResult(items=list(rows), total=total, page=page, page_size=page_size)


class BatchRepo(BaseRepository):
    model = Batch
    entity = "批次"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=Batch,
        filters={"id": "id", "batchNo": "batch_no", "productId": "product_id", "woId": "wo_id",
                 "status": "status"},
        sorts={"producedAt": "produced_at", "batchNo": "batch_no"},
        keyword_columns=("batch_no",),
        default_sort=("-id",),
        date_columns=("produced_at", "expire_at"),
    )

    async def by_no(self, batch_no: str) -> Batch | None:
        return await self.find_one(batch_no=batch_no)


class SerialNoRepo(BaseRepository):
    model = SerialNo
    entity = "序列号"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=SerialNo,
        filters={"id": "id", "serialNo": "serial_no", "productId": "product_id", "batchNo": "batch_no",
                 "woId": "wo_id", "warehouseId": "warehouse_id", "status": "status"},
        sorts={"createdAt": "created_at"},
        keyword_columns=("serial_no",),
        default_sort=("-id",),
    )

    async def by_no(self, serial_no: str) -> SerialNo | None:
        return await self.find_one(serial_no=serial_no)


class StockAllocationRepo(BaseRepository):
    model = StockAllocation
    entity = "库存占用"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=StockAllocation,
        filters={"id": "id", "productId": "product_id", "warehouseId": "warehouse_id",
                 "bizType": "biz_type", "bizId": "biz_id", "status": "status"},
        default_sort=("-id",),
    )


class StocktakeOrderRepo(BaseRepository):
    model = StocktakeOrder
    entity = "盘点单"
    spec = SearchSpec(
        model=StocktakeOrder,
        filters={"id": "id", "stNo": "st_no", "warehouseId": "warehouse_id", "status": "status",
                 "countMode": "count_mode"},
        sorts={"createdAt": "created_at", "stNo": "st_no"},
        keyword_columns=("st_no",),
        default_sort=("-created_at",),
    )

    async def lines(self, stocktake_id: int) -> list[StocktakeLine]:
        stmt = (
            select(StocktakeLine)
            .where(
                StocktakeLine.tenant_id == self.tenant_id,
                StocktakeLine.stocktake_id == stocktake_id,
                StocktakeLine.is_deleted == 0,
            )
            .order_by(StocktakeLine.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class StocktakeLineRepo(BaseRepository):
    model = StocktakeLine
    entity = "盘点行"
    spec = SearchSpec(
        model=StocktakeLine,
        filters={"stocktakeId": "stocktake_id", "productId": "product_id"},
        default_sort=("id",),
    )


class InventoryAlertRepo(BaseRepository):
    model = InventoryAlert
    entity = "库存预警"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=InventoryAlert,
        filters={"id": "id", "productId": "product_id", "warehouseId": "warehouse_id",
                 "alertType": "alert_type", "level": "level", "status": "status"},
        sorts={"createdAt": "created_at", "level": "level"},
        default_sort=("-created_at",),
    )

    async def paginate_with_product(self, params: Mapping[str, Any]) -> PageResult:
        """预警分页（联产品/仓库补齐名称与规格）。"""
        page, page_size = pagination(params)
        stmt = (
            select(
                InventoryAlert,
                Product.code.label("p_code"),
                Product.name.label("p_name"),
                Product.spec.label("p_spec"),
                Product.unit_name.label("p_unit"),
                Warehouse.name.label("w_name"),
            )
            .join(Product, Product.id == InventoryAlert.product_id)
            .outerjoin(Warehouse, Warehouse.id == InventoryAlert.warehouse_id)
            .where(InventoryAlert.tenant_id == self.tenant_id)
        )
        for key, column, cast in (
            ("id", InventoryAlert.id, int),
            ("productId", InventoryAlert.product_id, int),
            ("warehouseId", InventoryAlert.warehouse_id, int),
            ("alertType", InventoryAlert.alert_type, str),
            ("level", InventoryAlert.level, str),
            ("status", InventoryAlert.status, str),
        ):
            value = params.get(key)
            if value is None or value == "":
                continue
            stmt = stmt.where(column == (value.strip() if cast is str else cast(value)))

        keyword = params.get("keyword") or params.get("productKeyword")
        if isinstance(keyword, str) and keyword.strip():
            like = f"%{keyword.strip()}%"
            stmt = stmt.where(or_(Product.code.like(like), Product.name.like(like)))
        if truthy(params.get("onlyOpen"), default=False):
            stmt = stmt.where(InventoryAlert.status == "OPEN")

        total = await count_of(self.session, stmt)
        stmt = stmt.order_by(InventoryAlert.created_at.desc(), InventoryAlert.id.asc())
        rows = (
            await self.session.execute(stmt.offset((page - 1) * page_size).limit(page_size))
        ).all()
        return PageResult(items=list(rows), total=total, page=page, page_size=page_size)

    async def open_alert(self, product_id: int, warehouse_id: int | None) -> InventoryAlert | None:
        stmt = select(InventoryAlert).where(
            InventoryAlert.tenant_id == self.tenant_id,
            InventoryAlert.product_id == product_id,
            InventoryAlert.status == "OPEN",
        )
        if warehouse_id:
            stmt = stmt.where(InventoryAlert.warehouse_id == warehouse_id)
        return (await self.session.execute(stmt.limit(1))).scalars().first()


def quantize(value: float | Decimal, scale: str = "0.0001") -> Decimal:
    return Decimal(str(value)).quantize(Decimal(scale))


_TRUTHY = {"1", "true", "yes", "on", "y"}


def truthy(value: Any, *, default: bool = False) -> bool:
    """查询参数布尔解析（``1/true/yes/on`` 为真，``0/false/no/off`` 为假）。"""
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in _TRUTHY


__all__ = [
    "StockOrderRepo",
    "StockOrderLineRepo",
    "StockTxnRepo",
    "StockBalanceRepo",
    "BatchRepo",
    "SerialNoRepo",
    "StockAllocationRepo",
    "StocktakeOrderRepo",
    "StocktakeLineRepo",
    "InventoryAlertRepo",
]
