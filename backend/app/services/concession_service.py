"""让步接收（QM-021）：不合格批次在技术 + 客户两段确认后放行。

状态机（``state_machines.CONCESSION``）：

    DRAFT --SUBMIT--> PENDING_TECH --APPROVE--> PENDING_CUSTOMER --APPROVE--> APPROVED
                            |                        |
                            +--SKIP--> APPROVED <---+--SKIP--+
                            |                        |
                       REJECT -> TECH_REJECTED   REJECT -> CUSTOMER_REJECTED
    APPROVED --CLOSE--> CLOSED        DRAFT/PENDING_* --CANCEL--> CANCELLED

放行动作（``approve`` 落 APPROVED 时统一执行）：

1. 批次 ``qc_status`` 置 ``CONCESSION``，并清掉 QC 锁定（``lock_source == "QC"``）；
2. 来源检验单 ``judgement_source`` 置 ``CONCESSION``，写明 ``concession_id``；
3. 写 ``released_qty`` / ``released_at``，便于台账统计「让步放行了多少」。

当 ``settings.concession_require_customer`` 为 ``False``，或来源为内部返工
（``REWORK``）且偏离程度为 ``MINOR`` 时，技术确认后直接 ``SKIP`` 到 APPROVED。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping

from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.quality import ConcessionOrder, Inspection
from app.models.stock import Batch
from app.repositories.qc_repo import ConcessionRepo
from app.repositories.trade_repo import InspectionRepo
from app.schemas.serializer import page_payload, serialize_row
from app.services.base import BaseService, dec, get, q2, q4, required
from app.services.numbering import NumberService
from app.services.state_machines import allowed_events, transit

STATUS_LABELS = {
    "DRAFT": "草稿",
    "PENDING_TECH": "待技术确认",
    "TECH_REJECTED": "技术驳回",
    "PENDING_CUSTOMER": "待客户确认",
    "CUSTOMER_REJECTED": "客户驳回",
    "APPROVED": "已放行",
    "REJECTED": "已驳回",
    "CLOSED": "已关闭",
    "CANCELLED": "已取消",
}
SOURCE_LABELS = {
    "IQC": "来料检验",
    "FQC": "完工检验",
    "OQC": "出货检验",
    "REWORK": "返工后复检",
    "CUSTOMER": "客户投诉",
}
SEVERITY_LABELS = {"MINOR": "轻微", "MAJOR": "严重", "CRITICAL": "致命"}
SEVERITY_TONES = {"MINOR": "info", "MAJOR": "warning", "CRITICAL": "danger"}
#: 可编辑状态
EDITABLE_STATUSES = ("DRAFT", "TECH_REJECTED", "CUSTOMER_REJECTED")


class ConcessionService(BaseService):
    """让步接收单全流程。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.concessions = ConcessionRepo(session)
        self.inspections = InspectionRepo(session)
        self.numbering = NumberService(session)

    # ================================================================ 元数据
    async def meta(self) -> dict:
        return {
            "status": STATUS_LABELS,
            "source": SOURCE_LABELS,
            "severity": SEVERITY_LABELS,
            "severityTones": SEVERITY_TONES,
            "requireCustomer": settings.concession_require_customer,
        }

    # ================================================================ 查询
    async def page(self, params: Mapping[str, Any]) -> dict:
        result = await self.concessions.paginate(params, scope=self.data_scope())
        items = []
        for row in result.items:
            data = serialize_row(row)
            data["statusLabel"] = STATUS_LABELS.get(data.get("status") or "")
            data["sourceLabel"] = SOURCE_LABELS.get(data.get("source") or "")
            data["severityLabel"] = SEVERITY_LABELS.get(data.get("severity") or "")
            data["allowedEvents"] = allowed_events("CONCESSION", data.get("status") or "")
            items.append(data)
        return page_payload(items, result.total, result.page, result.page_size)

    async def detail(self, concession_id: int) -> dict:
        row = await self.concessions.require(concession_id, message="让步接收单不存在")
        data = serialize_row(row)
        data["statusLabel"] = STATUS_LABELS.get(data.get("status") or "")
        data["sourceLabel"] = SOURCE_LABELS.get(data.get("source") or "")
        data["severityLabel"] = SEVERITY_LABELS.get(data.get("severity") or "")
        data["allowedEvents"] = allowed_events("CONCESSION", data.get("status") or "")
        data["requireCustomer"] = settings.concession_require_customer
        return data

    async def stats(self, params: Mapping[str, Any] | None = None) -> dict:
        rows = await self.concessions.find_all(limit=2000)
        buckets: dict[str, int] = {}
        released_qty = 0.0
        discount = 0.0
        for row in rows:
            buckets[row.status] = buckets.get(row.status, 0) + 1
            if row.status in ("APPROVED", "CLOSED"):
                released_qty += float(dec(row.released_qty or row.qty))
                discount += float(dec(row.discount_amount))
        return {
            "total": len(rows),
            "buckets": [
                {"code": code, "label": label, "count": buckets.get(code, 0)}
                for code, label in STATUS_LABELS.items()
            ],
            "pendingTech": buckets.get("PENDING_TECH", 0),
            "pendingCustomer": buckets.get("PENDING_CUSTOMER", 0),
            "approved": buckets.get("APPROVED", 0) + buckets.get("CLOSED", 0),
            "releasedQty": str(q4(released_qty)),
            "discountAmount": str(q2(discount)),
            "requireCustomer": settings.concession_require_customer,
        }

    async def of_inspection(self, inspection_id: int) -> list[dict]:
        rows = await self.concessions.find_all(inspection_id=inspection_id, limit=50)
        return [serialize_row(row) for row in rows]

    # ================================================================ 写入
    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        qty = q4(required(payload, "qty", "让步数量"))
        if dec(qty) <= 0:
            raise AppError(ErrorCode.QTY_RULE, "让步数量必须大于 0")
        inspection: Inspection | None = None
        inspection_id = get(payload, "inspectionId")
        if inspection_id:
            inspection = await self.inspections.require(inspection_id, message="检验单不存在")
        row = ConcessionOrder(
            tenant_id=self.tenant_id,
            concession_no=await self.numbering.generate("concession"),
            source=str(get(payload, "source") or ("IQC" if inspection is None else inspection.type)).upper(),
            inspection_id=inspection.id if inspection else None,
            ins_no=inspection.ins_no if inspection else get(payload, "insNo"),
            receipt_id=get(payload, "receiptId") or (inspection.receipt_id if inspection else None),
            wo_id=get(payload, "woId") or (inspection.wo_id if inspection else None),
            wo_no=get(payload, "woNo") or (inspection.wo_no if inspection else None),
            shipment_id=get(payload, "shipmentId"),
            shipment_no=get(payload, "shipmentNo"),
            product_id=get(payload, "productId") or (inspection.product_id if inspection else None),
            product_code=get(payload, "productCode"),
            product_name=get(payload, "productName") or (inspection.product_name if inspection else None),
            batch_no=get(payload, "batchNo") or (inspection.batch_no if inspection else None),
            qty=qty,
            defect_desc=get(payload, "defectDesc")
            or (inspection.disposition_note if inspection else None),
            severity=str(get(payload, "severity") or "MINOR").upper(),
            discount_amount=q2(get(payload, "discountAmount") or 0),
            status="DRAFT",
            customer_contact=get(payload, "customerContact"),
            valid_until=self._as_datetime(get(payload, "validUntil")),
            created_by=self.user_id,
        )
        if row.severity not in SEVERITY_LABELS:
            raise AppError(ErrorCode.ENUM_INVALID, "偏离程度不合法", detail={"field": "severity"})
        self.session.add(row)
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def update(self, concession_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.concessions.require(concession_id, message="让步接收单不存在")
        if row.status not in EDITABLE_STATUSES:
            raise AppError(
                ErrorCode.INVALID_STATE,
                f"当前状态（{STATUS_LABELS.get(row.status, row.status)}）不可修改",
            )
        for field, column in (
            ("defectDesc", "defect_desc"),
            ("customerContact", "customer_contact"),
            ("batchNo", "batch_no"),
        ):
            value = get(payload, field)
            if value is not None:
                setattr(row, column, value)
        for field, column in (("qty", "qty"), ("discountAmount", "discount_amount")):
            value = get(payload, field)
            if value not in (None, ""):
                setattr(row, column, q4(value) if field == "qty" else q2(value))
        if get(payload, "severity") is not None:
            severity = str(get(payload, "severity")).upper()
            if severity not in SEVERITY_LABELS:
                raise AppError(ErrorCode.ENUM_INVALID, "偏离程度不合法", detail={"field": "severity"})
            row.severity = severity
        if get(payload, "validUntil") is not None:
            row.valid_until = self._as_datetime(get(payload, "validUntil"))
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def delete(self, concession_id: int) -> dict:
        row = await self.concessions.require(concession_id, message="让步接收单不存在")
        if row.status not in ("DRAFT", "CANCELLED"):
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿或已取消的让步单可以删除")
        await self.concessions.soft_delete(row)
        return {"success": True, "id": concession_id}

    # ================================================================ 流程
    @transactional
    async def submit(self, concession_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        row = await self.concessions.require(concession_id, message="让步接收单不存在")
        transit("CONCESSION", row.status, "SUBMIT")
        row.status = "PENDING_TECH"
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def tech_approve(self, concession_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        row = await self.concessions.require(concession_id, message="让步接收单不存在")
        transit("CONCESSION", row.status, "APPROVE")
        comment = str(get(payload, "comment") or get(payload, "techComment") or "").strip()
        if not comment:
            raise AppError(ErrorCode.MISSING_PARAM, "请填写技术评估意见", detail={"field": "comment"})
        row.tech_comment = comment
        row.tech_user_id = self.user_id
        row.tech_user_name = get(payload, "techUserName") or await self._user_name()
        row.tech_at = dt.datetime.now()
        if get(payload, "discountAmount") not in (None, ""):
            row.discount_amount = q2(get(payload, "discountAmount"))
        if get(payload, "validUntil") is not None:
            row.valid_until = self._as_datetime(get(payload, "validUntil"))
        elif row.valid_until is None:
            row.valid_until = dt.datetime.now() + dt.timedelta(days=30)

        skip_customer = get(payload, "skipCustomer")
        if skip_customer is None:
            skip_customer = (not settings.concession_require_customer) or (
                row.source == "REWORK" and row.severity == "MINOR"
            )
        if skip_customer:
            row.status = "APPROVED"
            await self._on_approved(row)
        else:
            row.status = "PENDING_CUSTOMER"
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def tech_reject(self, concession_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        row = await self.concessions.require(concession_id, message="让步接收单不存在")
        transit("CONCESSION", row.status, "REJECT")
        row.tech_comment = str(get(payload, "comment") or get(payload, "reason") or "技术不予让步")
        row.tech_user_id = self.user_id
        row.tech_user_name = get(payload, "techUserName") or await self._user_name()
        row.tech_at = dt.datetime.now()
        row.status = "TECH_REJECTED"
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def customer_approve(self, concession_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        row = await self.concessions.require(concession_id, message="让步接收单不存在")
        transit("CONCESSION", row.status, "APPROVE")
        row.customer_comment = str(get(payload, "comment") or get(payload, "customerComment") or "客户同意让步接收")
        row.customer_contact = get(payload, "customerContact") or row.customer_contact
        row.customer_evidence = get(payload, "evidence") or row.customer_evidence or []
        row.customer_at = dt.datetime.now()
        row.status = "APPROVED"
        await self._on_approved(row)
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def customer_reject(self, concession_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        row = await self.concessions.require(concession_id, message="让步接收单不存在")
        transit("CONCESSION", row.status, "REJECT")
        row.customer_comment = str(get(payload, "comment") or get(payload, "reason") or "客户不接受让步")
        row.customer_contact = get(payload, "customerContact") or row.customer_contact
        row.customer_evidence = get(payload, "evidence") or row.customer_evidence or []
        row.customer_at = dt.datetime.now()
        row.status = "CUSTOMER_REJECTED"
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def skip_customer(self, concession_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """跳过客户确认（内部变更/内部质量问题）。"""
        payload = payload or {}
        row = await self.concessions.require(concession_id, message="让步接收单不存在")
        transit("CONCESSION", row.status, "SKIP")
        row.customer_comment = str(get(payload, "comment") or "内部评估通过，无需客户确认")
        row.customer_at = dt.datetime.now()
        row.status = "APPROVED"
        await self._on_approved(row)
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def cancel(self, concession_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        row = await self.concessions.require(concession_id, message="让步接收单不存在")
        transit("CONCESSION", row.status, "CANCEL")
        row.status = "CANCELLED"
        row.tech_comment = row.tech_comment or str(get(payload, "reason") or "")
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def close(self, concession_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        row = await self.concessions.require(concession_id, message="让步接收单不存在")
        transit("CONCESSION", row.status, "CLOSE")
        row.status = "CLOSED"
        row.closed_at = dt.datetime.now()
        await self.session.flush()
        return serialize_row(row)

    # ================================================================ 放行副作用
    async def _on_approved(self, row: ConcessionOrder) -> None:
        """放行：解批次 QC 锁、回写检验单、记录实际放行量。"""
        now = dt.datetime.now()
        row.approved_at = now
        row.approved_by = self.user_id
        row.released_at = now
        row.released_qty = row.qty
        if row.valid_until is None:
            row.valid_until = now + dt.timedelta(days=30)

        if row.batch_no:
            stmt = select(Batch).where(
                Batch.tenant_id == self.tenant_id,
                Batch.batch_no == row.batch_no,
            )
            if row.product_id:
                stmt = stmt.where(Batch.product_id == row.product_id)
            for batch in (await self.session.execute(stmt)).scalars().all():
                batch.qc_status = "CONCESSION"
                if batch.lock_source in ("QC", "CONCESSION"):
                    batch.lock_reason = None
                    batch.locked_at = None
                    batch.locked_by = None
                    batch.lock_source = None
                if batch.status == "LOCKED":
                    batch.status = "ACTIVE"

        if row.inspection_id:
            inspection = await self.inspections.get_by_id(row.inspection_id)
            if inspection is not None:
                inspection.judgement_source = "CONCESSION"
                inspection.concession_id = row.id
                inspection.result = "CONCESSION"
                inspection.disposal = inspection.disposal or "ACCEPT"

    # ================================================================ 工具
    async def _user_name(self) -> str | None:
        """当前操作人姓名（技术确认人留痕用）。"""
        if not self.user_id:
            return None
        from app.models.org import User

        stmt = select(User).where(
            User.tenant_id == self.tenant_id, User.id == self.user_id
        )
        user = (await self.session.execute(stmt)).scalars().first()
        return user.name if user is not None else None

    @staticmethod
    def _as_datetime(value: Any) -> dt.datetime | None:
        if value in (None, ""):
            return None
        if isinstance(value, dt.datetime):
            return value
        if isinstance(value, dt.date):
            return dt.datetime.combine(value, dt.time())
        text = str(value).strip().replace("T", " ")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                return dt.datetime.strptime(text[:19], fmt)
            except ValueError:
                continue
        raise AppError(ErrorCode.VALIDATION, f"日期格式不正确：{value}")


__all__ = [
    "ConcessionService",
    "STATUS_LABELS",
    "SOURCE_LABELS",
    "SEVERITY_LABELS",
    "SEVERITY_TONES",
    "EDITABLE_STATUSES",
]
