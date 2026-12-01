"""购销与质量域仓储：采购、销售、质量追溯。"""

from __future__ import annotations

from sqlalchemy import select

from app.models.purchase import (
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReceipt,
    PurchaseReceiptLine,
    PurchaseReturn,
    PurchaseReturnLine,
)
from app.models.quality import (
    DefectRecord,
    Inspection,
    InspectionTemplate,
    ReworkOrder,
    ReworkProcess,
    ScrapOrder,
    TraceLink,
)
from app.models.sales import (
    SalesOrder,
    SalesOrderLine,
    SalesReturn,
    SalesReturnLine,
    Shipment,
    ShipmentLine,
)
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec

_DOC_SORTS = {"createdAt": "created_at", "status": "status"}
_DOC_DATE_COLUMNS = ("created_at", "order_date", "expect_date", "delivery_date")


class PurchaseOrderRepo(BaseRepository):
    model = PurchaseOrder
    entity = "采购订单"
    spec = SearchSpec(
        model=PurchaseOrder,
        filters={
            "id": "id",
            "poNo": "po_no",
            "supplierId": "supplier_id",
            "status": "status",
            "orderDate": "order_date",
            "expectDate": "expect_date",
            "warehouseId": "warehouse_id",
            "buyerId": "buyer_id",
            "createdAt": "created_at",
        },
        sorts={**_DOC_SORTS, "poNo": "po_no", "orderDate": "order_date"},
        keyword_columns=("po_no", "supplier_name"),
        default_sort=("-created_at",),
        date_columns=_DOC_DATE_COLUMNS,
    )

    async def lines(self, order_id: int) -> list[PurchaseOrderLine]:
        stmt = (
            select(PurchaseOrderLine)
            .where(
                PurchaseOrderLine.tenant_id == self.tenant_id,
                PurchaseOrderLine.order_id == order_id,
                PurchaseOrderLine.is_deleted == 0,
            )
            .order_by(PurchaseOrderLine.seq.asc(), PurchaseOrderLine.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class PurchaseOrderLineRepo(BaseRepository):
    model = PurchaseOrderLine
    entity = "采购订单行"
    spec = SearchSpec(
        model=PurchaseOrderLine,
        filters={"orderId": "order_id", "productId": "product_id"},
        default_sort=("seq", "id"),
    )


class PurchaseReceiptRepo(BaseRepository):
    model = PurchaseReceipt
    entity = "采购收货单"
    spec = SearchSpec(
        model=PurchaseReceipt,
        filters={
            "id": "id",
            "receiptNo": "receipt_no",
            "poId": "po_id",
            "supplierId": "supplier_id",
            "status": "status",
            "warehouseId": "warehouse_id",
            "receiptDate": "receipt_date",
            "createdAt": "created_at",
        },
        sorts={**_DOC_SORTS, "receiptNo": "receipt_no", "receiptDate": "receipt_date"},
        keyword_columns=("receipt_no", "po_no", "supplier_name"),
        default_sort=("-created_at",),
        date_columns=_DOC_DATE_COLUMNS,
    )

    async def lines(self, receipt_id: int) -> list[PurchaseReceiptLine]:
        stmt = (
            select(PurchaseReceiptLine)
            .where(
                PurchaseReceiptLine.tenant_id == self.tenant_id,
                PurchaseReceiptLine.receipt_id == receipt_id,
                PurchaseReceiptLine.is_deleted == 0,
            )
            .order_by(PurchaseReceiptLine.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class PurchaseReceiptLineRepo(BaseRepository):
    model = PurchaseReceiptLine
    entity = "采购收货行"
    spec = SearchSpec(
        model=PurchaseReceiptLine,
        filters={"receiptId": "receipt_id", "poLineId": "po_line_id", "productId": "product_id"},
        default_sort=("id",),
    )


class PurchaseReturnRepo(BaseRepository):
    model = PurchaseReturn
    entity = "采购退货单"
    spec = SearchSpec(
        model=PurchaseReturn,
        filters={"id": "id", "returnNo": "return_no", "supplierId": "supplier_id", "status": "status",
                 "warehouseId": "warehouse_id", "returnDate": "return_date", "createdAt": "created_at",
                 "receiptId": "receipt_id", "poId": "po_id"},
        sorts={**_DOC_SORTS, "returnNo": "return_no"},
        keyword_columns=("return_no", "supplier_name"),
        default_sort=("-created_at",),
        date_columns=_DOC_DATE_COLUMNS,
    )

    async def lines(self, return_id: int) -> list[PurchaseReturnLine]:
        stmt = (
            select(PurchaseReturnLine)
            .where(
                PurchaseReturnLine.tenant_id == self.tenant_id,
                PurchaseReturnLine.return_id == return_id,
                PurchaseReturnLine.is_deleted == 0,
            )
            .order_by(PurchaseReturnLine.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class SalesOrderRepo(BaseRepository):
    model = SalesOrder
    entity = "销售订单"
    spec = SearchSpec(
        model=SalesOrder,
        filters={
            "id": "id",
            "soNo": "so_no",
            "customerId": "customer_id",
            "status": "status",
            "orderDate": "order_date",
            "deliveryDate": "delivery_date",
            "warehouseId": "warehouse_id",
            "salesmanId": "salesman_id",
            "createdAt": "created_at",
        },
        sorts={**_DOC_SORTS, "soNo": "so_no", "orderDate": "order_date", "deliveryDate": "delivery_date"},
        keyword_columns=("so_no", "customer_name"),
        default_sort=("-created_at",),
        date_columns=_DOC_DATE_COLUMNS,
    )

    async def lines(self, order_id: int) -> list[SalesOrderLine]:
        stmt = (
            select(SalesOrderLine)
            .where(
                SalesOrderLine.tenant_id == self.tenant_id,
                SalesOrderLine.order_id == order_id,
                SalesOrderLine.is_deleted == 0,
            )
            .order_by(SalesOrderLine.seq.asc(), SalesOrderLine.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class SalesOrderLineRepo(BaseRepository):
    model = SalesOrderLine
    entity = "销售订单行"
    spec = SearchSpec(
        model=SalesOrderLine,
        filters={"orderId": "order_id", "productId": "product_id", "status": "status"},
        default_sort=("seq", "id"),
    )


class ShipmentRepo(BaseRepository):
    model = Shipment
    entity = "发货单"
    spec = SearchSpec(
        model=Shipment,
        filters={"id": "id", "shipmentNo": "shipment_no", "soId": "so_id", "customerId": "customer_id",
                 "status": "status", "warehouseId": "warehouse_id", "shipmentDate": "shipment_date",
                 "createdAt": "created_at"},
        sorts={**_DOC_SORTS, "shipmentNo": "shipment_no", "shipmentDate": "shipment_date"},
        keyword_columns=("shipment_no", "so_no", "customer_name", "logistics_no"),
        default_sort=("-created_at",),
        date_columns=_DOC_DATE_COLUMNS,
    )

    async def lines(self, shipment_id: int) -> list[ShipmentLine]:
        stmt = (
            select(ShipmentLine)
            .where(
                ShipmentLine.tenant_id == self.tenant_id,
                ShipmentLine.shipment_id == shipment_id,
                ShipmentLine.is_deleted == 0,
            )
            .order_by(ShipmentLine.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class SalesReturnRepo(BaseRepository):
    model = SalesReturn
    entity = "销售退货单"
    spec = SearchSpec(
        model=SalesReturn,
        filters={"id": "id", "returnNo": "return_no", "customerId": "customer_id", "status": "status",
                 "warehouseId": "warehouse_id", "returnDate": "return_date", "createdAt": "created_at"},
        sorts={**_DOC_SORTS, "returnNo": "return_no"},
        keyword_columns=("return_no", "customer_name"),
        default_sort=("-created_at",),
        date_columns=_DOC_DATE_COLUMNS,
    )

    async def lines(self, return_id: int) -> list[SalesReturnLine]:
        stmt = (
            select(SalesReturnLine)
            .where(
                SalesReturnLine.tenant_id == self.tenant_id,
                SalesReturnLine.return_id == return_id,
                SalesReturnLine.is_deleted == 0,
            )
            .order_by(SalesReturnLine.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class DefectRecordRepo(BaseRepository):
    model = DefectRecord
    entity = "不良记录"
    spec = SearchSpec(
        model=DefectRecord,
        filters={
            "id": "id",
            "woId": "wo_id",
            "woNo": "wo_no",
            "taskId": "task_id",
            "reportId": "report_id",
            "processId": "process_id",
            "productId": "product_id",
            "defectItemId": "defect_item_id",
            "responsibility": "responsibility",
            "status": "status",
            "handling": "handling",
            "source": "source",
            "finderId": "finder_id",
        },
        sorts={"createdAt": "created_at", "qty": "qty", "occurredAt": "occurred_at"},
        keyword_columns=("wo_no", "defect_item_name", "product_name", "process_name"),
        default_sort=("-created_at",),
        date_columns=("occurred_at", "created_at"),
    )


class ReworkOrderRepo(BaseRepository):
    model = ReworkOrder
    entity = "返工单"
    spec = SearchSpec(
        model=ReworkOrder,
        filters={"id": "id", "rwNo": "rw_no", "woId": "wo_id", "woNo": "wo_no",
                 "taskId": "task_id", "productId": "product_id",
                 "status": "status", "assigneeEmployeeId": "assignee_employee_id",
                 "backfilled": "backfilled", "defectRecordId": "defect_record_id"},
        sorts={"createdAt": "created_at", "rwNo": "rw_no", "planFinishAt": "plan_finish_at"},
        keyword_columns=("rw_no", "reason", "product_name", "defect_item_name"),
        default_sort=("-created_at",),
        date_columns=("created_at", "plan_finish_at", "finished_at"),
    )


class ReworkProcessRepo(BaseRepository):
    model = ReworkProcess
    entity = "返工工序"
    spec = SearchSpec(
        model=ReworkProcess,
        filters={"id": "id", "reworkId": "rework_id", "processId": "process_id",
                 "status": "status"},
        sorts={"seq": "seq"},
        default_sort=("seq", "id"),
    )

    async def of_rework(self, rework_id: int) -> list[ReworkProcess]:
        stmt = (
            select(ReworkProcess)
            .where(
                ReworkProcess.tenant_id == self.tenant_id,
                ReworkProcess.rework_id == rework_id,
                ReworkProcess.is_deleted == 0,
            )
            .order_by(ReworkProcess.seq.asc(), ReworkProcess.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class InspectionRepo(BaseRepository):
    model = Inspection
    entity = "检验单"
    spec = SearchSpec(
        model=Inspection,
        filters={"id": "id", "insNo": "ins_no", "type": "type", "woId": "wo_id",
                 "taskId": "task_id", "productId": "product_id", "batchNo": "batch_no",
                 "result": "result", "status": "status", "disposal": "disposal",
                 "inspectorId": "inspector_id", "receiptId": "receipt_id",
                 "shipmentId": "shipment_id", "gateScope": "gate_scope",
                 "judgementSource": "judgement_source"},
        sorts={"createdAt": "created_at", "inspectedAt": "inspected_at", "insNo": "ins_no"},
        keyword_columns=("ins_no", "batch_no", "product_name", "wo_no"),
        default_sort=("-created_at",),
        date_columns=("inspected_at", "created_at"),
    )


class InspectionTemplateRepo(BaseRepository):
    model = InspectionTemplate
    entity = "检验模板"
    spec = SearchSpec(
        model=InspectionTemplate,
        filters={"id": "id", "code": "code", "name": "name", "type": "type",
                 "productId": "product_id", "processId": "process_id", "status": "status"},
        sorts={"createdAt": "created_at", "code": "code"},
        keyword_columns=("code", "name"),
        default_sort=("id",),
    )


class TraceLinkRepo(BaseRepository):
    model = TraceLink
    entity = "追溯关系"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=TraceLink,
        filters={"productId": "product_id", "batchNo": "batch_no", "srcType": "src_type",
                 "srcId": "src_id", "dstType": "dst_type", "dstId": "dst_id"},
        default_sort=("-id",),
    )

    async def forward(self, batch_no: str) -> list[TraceLink]:
        stmt = select(TraceLink).where(
            TraceLink.tenant_id == self.tenant_id,
            TraceLink.batch_no == batch_no,
            TraceLink.is_reverse == 0,
        )
        return list((await self.session.execute(stmt)).scalars().all())


class ScrapOrderRepo(BaseRepository):
    """独立报废单（MF-032 / QM-020）。"""

    model = ScrapOrder
    entity = "报废单"
    spec = SearchSpec(
        model=ScrapOrder,
        filters={"id": "id", "scrapNo": "scrap_no", "woId": "wo_id", "woNo": "wo_no",
                 "taskId": "task_id", "productId": "product_id", "batchNo": "batch_no",
                 "processId": "process_id", "status": "status",
                 "responsibility": "responsibility", "warehouseId": "warehouse_id"},
        sorts={"createdAt": "created_at", "scrapNo": "scrap_no", "amount": "amount",
               "qty": "qty", "approvedAt": "approved_at"},
        keyword_columns=("scrap_no", "wo_no", "product_name", "product_code",
                         "batch_no", "process_name", "reason"),
        default_sort=("-id",),
        date_columns=("created_at", "approved_at", "executed_at"),
    )

    async def amount_between(self, start, end) -> tuple[float, float]:
        """(数量合计, 金额合计)：只统计已批准/已出库，供质量成本报表取数。"""
        from sqlalchemy import func

        stmt = select(
            func.coalesce(func.sum(ScrapOrder.qty), 0),
            func.coalesce(func.sum(ScrapOrder.amount), 0),
        ).where(
            ScrapOrder.tenant_id == self.tenant_id,
            ScrapOrder.is_deleted == 0,
            ScrapOrder.status.in_(("APPROVED", "EXECUTED")),
            ScrapOrder.created_at >= start,
            ScrapOrder.created_at < end,
        )
        row = (await self.session.execute(stmt)).first()
        return float(row[0] or 0), float(row[1] or 0)
