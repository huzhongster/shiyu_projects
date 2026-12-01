"""应收应付服务（FN-007~015）。

对外三个服务：

* :class:`FinanceInvoiceService` —— 应收/应付凭证（含账龄、超期、坏账审批）；
* :class:`FinanceDocService` —— 收款单/付款单与核销（含预收预付）；
* :class:`StatementService` —— 对账单生成与确认。

关键规则
--------
* BR-FN-001 出库生成应收、入库生成应付，来源单据唯一（重复审核不重复记账）；
* BR-FN-002 退货生成**负数**凭证，不删原凭证（账龄/对账单可追溯）；
* BR-FN-003 核销只能核到未结清凭证上，单笔核销额不得超过凭证余额，也不得超过
  收付款单可用余额；
* BR-FN-004 凭证余额 = ``amount - settled_amount``；余额为 0 → ``SETTLED``，
  部分核销 → ``PARTIAL``；
* BR-FN-005 坏账需两人复核：申请人提交，另一人审批（自制自批拦截）；
* BR-FN-006 账龄按到期日（无到期日退化为单据日期）分 0-30 / 31-60 / 61-90 / 90+ 四档。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import func, select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.finance import (
    FinanceAllocation,
    FinanceDoc,
    FinanceInvoice,
    StatementDoc,
    StatementLine,
)
from app.repositories.finance_repo import (
    FinanceAllocationRepo,
    FinanceDocRepo,
    FinanceInvoiceRepo,
    StatementDocRepo,
    StatementLineRepo,
)
from app.repositories.master_repo import CustomerRepo, SupplierRepo
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import ZERO, BaseService, dec, get, q2, required
from app.services.numbering import NumberService
from app.services.state_machines import transit

DIRECTIONS = {"AR": "应收", "AP": "应付"}
STATUS_LABELS = {
    "OPEN": "未收清",
    "PARTIAL": "部分结算",
    "SETTLED": "已结清",
    "BAD_DEBT": "坏账",
    "CANCELLED": "已作废",
}
AP_STATUS_LABELS = {
    "OPEN": "未付清",
    "PARTIAL": "部分结算",
    "SETTLED": "已付清",
    "BAD_DEBT": "坏账",
    "CANCELLED": "已作废",
}
SOURCE_LABELS = {
    "SHIPMENT": "销售出库",
    "SALES_RETURN": "销售退货",
    "PURCHASE_RECEIPT": "采购入库",
    "PURCHASE_RETURN": "采购退货",
    "MANUAL": "手工录入",
}
METHOD_LABELS = {
    "CASH": "现金",
    "BANK": "银行转账",
    "ALIPAY": "支付宝",
    "WECHAT": "微信",
    "BILL": "承兑汇票",
    "OTHER": "其他",
}
DOC_STATUS_LABELS = {"DRAFT": "草稿", "CONFIRMED": "已生效", "CANCELLED": "已作废"}
STATEMENT_STATUS_LABELS = {
    "DRAFT": "草稿",
    "SENT": "已发出",
    "CONFIRMED": "已确认",
    "DISPUTED": "有异议",
    "CANCELLED": "已作废",
}
BAD_DEBT_LABELS = {"NONE": "正常", "PENDING": "待审批", "APPROVED": "已确认", "REJECTED": "已驳回"}

#: 账龄分档（FN-011）：(key, 中文, 下限天数, 上限天数)
AGING_BUCKETS: tuple[tuple[str, str, int, int | None], ...] = (
    ("b0_30", "0-30 天", 0, 30),
    ("b31_60", "31-60 天", 31, 60),
    ("b61_90", "61-90 天", 61, 90),
    ("b90p", "90 天以上", 91, None),
)

#: 超期提醒金额分级（FN-012）：余额达到阈值即升级
LEVEL_THRESHOLDS: tuple[tuple[str, str, Decimal], ...] = (
    ("HIGH", "高", Decimal("50000")),
    ("MEDIUM", "中", Decimal("10000")),
    ("LOW", "低", Decimal("0")),
)


def _today() -> dt.date:
    return dt.date.today()


def _as_date(value: Any, label: str = "日期") -> dt.date | None:
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION, f"{label}格式不正确：{value}") from exc


def _balance(row: FinanceInvoice) -> Decimal:
    return q2(dec(row.amount) - dec(row.settled_amount))


def _aging_days(row: FinanceInvoice) -> int:
    base = row.due_date or row.doc_date or _today()
    return (_today() - base).days


def _aging_key(days: int) -> str:
    if days <= 30:
        return "b0_30"
    if days <= 60:
        return "b31_60"
    if days <= 90:
        return "b61_90"
    return "b90p"


def level_of(amount: Decimal) -> tuple[str, str]:
    value = dec(amount)
    for key, label, threshold in LEVEL_THRESHOLDS:
        if value >= threshold:
            return key, label
    return "LOW", "低"


class FinanceInvoiceService(BaseService):
    """应收/应付凭证。``direction`` 由调用方固定（AR / AP）。"""

    def __init__(self, session, direction: str = "AR") -> None:
        super().__init__(session)
        self.direction = "AP" if str(direction).upper() == "AP" else "AR"
        self.invoices = FinanceInvoiceRepo(session)
        self.allocations = FinanceAllocationRepo(session)
        self.customers = CustomerRepo(session)
        self.suppliers = SupplierRepo(session)
        self.numbering = NumberService(session)

    # ------------------------------------------------------------------ 元数据
    def meta(self) -> dict:
        is_ar = self.direction == "AR"
        return {
            "direction": self.direction,
            "directionLabel": DIRECTIONS[self.direction],
            "statuses": [
                {"value": key, "label": value}
                for key, value in (STATUS_LABELS if is_ar else AP_STATUS_LABELS).items()
            ],
            "sources": [{"value": k, "label": v} for k, v in SOURCE_LABELS.items()],
            "badDebtStatuses": [{"value": k, "label": v} for k, v in BAD_DEBT_LABELS.items()],
            "agingBuckets": [
                {"key": key, "label": label} for key, label, _, _ in AGING_BUCKETS
            ],
            "levels": [{"value": k, "label": v} for k, v, _ in LEVEL_THRESHOLDS],
        }

    # ------------------------------------------------------------------ 列表
    def _decorate(self, row: FinanceInvoice) -> dict:
        data = serialize_row(row)
        labels = STATUS_LABELS if row.direction == "AR" else AP_STATUS_LABELS
        data["statusLabel"] = labels.get(row.status, row.status)
        data["sourceLabel"] = SOURCE_LABELS.get(row.source_type or "", row.source_type)
        data["badDebtStatusLabel"] = BAD_DEBT_LABELS.get(
            row.bad_debt_status or "NONE", row.bad_debt_status
        )
        data["balance"] = str(_balance(row))
        days = _aging_days(row)
        data["agingDays"] = days
        data["agingBucket"] = _aging_key(days)
        overdue = row.status in ("OPEN", "PARTIAL") and _balance(row) > ZERO and days > 0
        data["isOverdue"] = overdue
        data["overdueDays"] = days if overdue else 0
        level, level_label = level_of(_balance(row))
        data["level"] = level if overdue else None
        data["levelLabel"] = level_label if overdue else None
        status = row.status or ""
        allowed: list[str] = []
        if status not in ("CANCELLED",):
            if row.source_type == "MANUAL":
                allowed.append("EDIT")
            if _balance(row) != ZERO:
                allowed.append("ADJUST")
            if dec(row.settled_amount) == ZERO:
                allowed.append("CANCEL")
        if bad := row.bad_debt_status or "NONE":
            if bad == "NONE" and row.status in ("OPEN", "PARTIAL"):
                allowed.append("BAD_DEBT_SUBMIT")
            elif bad == "PENDING":
                allowed.extend(["BAD_DEBT_APPROVE", "BAD_DEBT_REJECT", "BAD_DEBT_WITHDRAW"])
            elif bad == "REJECTED":
                allowed.append("BAD_DEBT_SUBMIT")
        data["allowedEvents"] = allowed
        return data

    async def page(self, params: Mapping[str, Any]) -> dict:
        query = dict(params)
        query["direction"] = self.direction
        result = await self.invoices.paginate(query, scope=self.data_scope())
        items = [self._decorate(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    async def stats(self, params: Mapping[str, Any]) -> dict:
        """列表页顶部指标 + 账龄桶（对当前筛选条件全量统计，不受分页影响）。"""
        query = dict(params)
        query["direction"] = self.direction
        stmt = self.invoices.build_search_stmt(query, scope=self.data_scope())
        rows = list((await self.session.execute(stmt)).scalars().all())
        total_amount = sum((dec(row.amount) for row in rows), ZERO)
        settled = sum((dec(row.settled_amount) for row in rows), ZERO)
        buckets = {key: ZERO for key, _, _, _ in AGING_BUCKETS}
        overdue_amount = ZERO
        overdue_count = 0
        bad_debt_amount = ZERO
        for row in rows:
            if row.status == "BAD_DEBT":
                bad_debt_amount += _balance(row)
                continue
            if row.status not in ("OPEN", "PARTIAL"):
                continue
            balance = _balance(row)
            if balance <= ZERO:
                continue
            buckets[_aging_key(_aging_days(row))] += balance
            if _aging_days(row) > 0:
                overdue_amount += balance
                overdue_count += 1
        return {
            "direction": self.direction,
            "count": len(rows),
            "totalAmount": str(q2(total_amount)),
            "settledAmount": str(q2(settled)),
            "balance": str(q2(total_amount - settled)),
            "overdueCount": overdue_count,
            "overdueAmount": str(q2(overdue_amount)),
            "badDebtAmount": str(q2(bad_debt_amount)),
            "buckets": [
                {"key": key, "label": label, "amount": str(q2(buckets[key]))}
                for key, label, _, _ in AGING_BUCKETS
            ],
        }

    # ------------------------------------------------------------------ 详情
    async def detail(self, invoice_id: int) -> dict:
        row = await self.invoices.require(invoice_id, message="应收应付单不存在")
        if row.direction != self.direction:
            raise AppError(ErrorCode.VALIDATION, "单据方向不匹配")
        data = self._decorate(row)
        allocations = await self.allocations.find_all(invoice_id=row.id)
        data["allocations"] = serialize_list(allocations)
        docs = await self._docs_of(allocations)
        for item, doc in zip(data["allocations"], docs):
            item["docNo"] = doc.doc_no if doc else None
            item["docDate"] = doc.doc_date.isoformat() if doc and doc.doc_date else None
            item["method"] = doc.method if doc else None
            item["methodLabel"] = METHOD_LABELS.get(doc.method or "", doc.method) if doc else None
        return data

    async def _docs_of(self, allocations: Sequence[Any]) -> list[FinanceDoc | None]:
        ids = [int(item.doc_id) for item in allocations if item.doc_id]
        if not ids:
            return [None] * len(allocations)
        stmt = select(FinanceDoc).where(
            FinanceDoc.tenant_id == self.tenant_id, FinanceDoc.id.in_(ids)
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        index = {int(row.id): row for row in rows}
        return [index.get(int(item.doc_id)) for item in allocations]

    # ------------------------------------------------------------------ 写入
    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        """手工应收/应付（FN-007「支持手工调整」的入口之一）。"""
        amount = q2(dec(get(payload, "amount")))
        if amount <= ZERO:
            raise AppError(ErrorCode.QTY_RULE, "金额必须大于 0", detail={"field": "amount"})
        partner_id = get(payload, "partnerId")
        partner_name = get(payload, "partnerName")
        if partner_id:
            partner_name = await self._partner_name(int(partner_id)) or partner_name
        doc_date = _as_date(get(payload, "docDate"), "单据日期") or _today()
        credit_days = int(dec(get(payload, "creditDays", 0)))
        due_date = _as_date(get(payload, "dueDate"), "到期日") or (
            doc_date + dt.timedelta(days=credit_days) if credit_days else doc_date
        )
        row = self.invoices.new(
            doc_no=await self._next_no(),
            direction=self.direction,
            partner_type="CUSTOMER" if self.direction == "AR" else "SUPPLIER",
            partner_id=int(partner_id) if partner_id else None,
            partner_name=partner_name,
            source_type=str(get(payload, "sourceType") or "MANUAL").upper(),
            order_type=get(payload, "orderType"),
            order_id=int(get(payload, "orderId")) if get(payload, "orderId") else None,
            order_no=get(payload, "orderNo"),
            doc_date=doc_date,
            due_date=due_date,
            credit_days=credit_days,
            amount=amount,
            settled_amount=ZERO,
            status="OPEN",
            bad_debt_status="NONE",
            is_auto=0,
            remark=get(payload, "remark"),
        )
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def update(self, invoice_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self._require_open(invoice_id)
        if row.source_type != "MANUAL":
            raise AppError(
                ErrorCode.INVALID_STATE,
                "来源单据生成的凭证不可修改，请使用「手工调整」",
                detail={"sourceType": row.source_type},
            )
        for key, attr in (
            ("partnerId", "partner_id"),
            ("partnerName", "partner_name"),
            ("orderNo", "order_no"),
            ("remark", "remark"),
            ("creditDays", "credit_days"),
        ):
            if (value := get(payload, key)) is not None:
                setattr(row, attr, value if attr != "credit_days" else int(dec(value)))
        if (doc_date := _as_date(get(payload, "docDate"), "单据日期")) is not None:
            row.doc_date = doc_date
        if (due_date := _as_date(get(payload, "dueDate"), "到期日")) is not None:
            row.due_date = due_date
        amount = get(payload, "amount")
        if amount is not None:
            new_amount = q2(dec(amount))
            if new_amount <= ZERO:
                raise AppError(ErrorCode.QTY_RULE, "金额必须大于 0", detail={"field": "amount"})
            if new_amount < dec(row.settled_amount):
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    "金额不能小于已核销金额",
                    detail={"settledAmount": str(q2(row.settled_amount))},
                )
            row.amount = new_amount
        await self._recalc(row)
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def adjust(self, invoice_id: int, payload: Mapping[str, Any]) -> dict:
        """手工调整金额（FN-007）：必须填原因，全程留痕。"""
        row = await self._require_open(invoice_id)
        reason = get(payload, "reason")
        if not reason:
            raise AppError(
                ErrorCode.MISSING_PARAM,
                "手工调整必须填写原因",
                detail={"field": "reason"},
                errors=[{"field": "reason", "message": "手工调整必须填写原因"}],
            )
        before = q2(row.amount)
        if (target := get(payload, "amount")) is not None:
            after = q2(dec(target))
        elif (delta := get(payload, "delta")) is not None:
            after = q2(before + dec(delta))
        else:
            raise AppError(ErrorCode.MISSING_PARAM, "请提供调整后金额或调整差额")
        if after <= ZERO:
            raise AppError(ErrorCode.QTY_RULE, "调整后金额必须大于 0")
        if after < q2(row.settled_amount):
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                "调整后金额不能小于已核销金额",
                detail={"settledAmount": str(q2(row.settled_amount))},
            )
        if after == before:
            raise AppError(ErrorCode.RULE_VIOLATION, "调整后金额与当前金额相同")
        log = list(row.adjust_log or [])
        log.append(
            {
                "at": dt.datetime.now().isoformat(timespec="seconds"),
                "by": self.user_id,
                "from": str(before),
                "to": str(after),
                "reason": str(reason)[:200],
            }
        )
        row.adjust_log = log
        row.amount = after
        await self._recalc(row)
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def cancel(self, invoice_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        row = await self._require_open(invoice_id)
        if dec(row.settled_amount) != ZERO:
            raise AppError(
                ErrorCode.INVALID_STATE,
                "已发生核销的凭证不能作废，请先反核销",
                detail={"settledAmount": str(q2(row.settled_amount))},
            )
        row.status = "CANCELLED"
        reason = get(payload, "reason")
        if reason:
            row.remark = str(reason)[:500]
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def delete(self, invoice_id: int) -> dict:
        row = await self._require_open(invoice_id)
        if row.source_type != "MANUAL":
            raise AppError(ErrorCode.INVALID_STATE, "来源单据生成的凭证不可删除，请作废")
        if dec(row.settled_amount) != ZERO:
            raise AppError(ErrorCode.INVALID_STATE, "已核销的凭证不可删除")
        await self.invoices.soft_delete(row)
        return {"success": True, "id": invoice_id}

    # ------------------------------------------------------------------ 坏账
    @transactional
    async def bad_debt_submit(self, invoice_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self._require_open(invoice_id)
        reason = required(payload, "reason", "坏账原因")
        amount = get(payload, "amount")
        row.bad_debt_status = transit("bad_debt", row.bad_debt_status or "NONE", "SUBMIT")
        row.bad_debt_reason = str(reason)[:255]
        row.bad_debt_amount = q2(dec(amount)) if amount is not None else _balance(row)
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def bad_debt_withdraw(self, invoice_id: int) -> dict:
        row = await self._require_open(invoice_id)
        row.bad_debt_status = transit("bad_debt", row.bad_debt_status or "NONE", "WITHDRAW")
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def bad_debt_approve(self, invoice_id: int) -> dict:
        row = await self._require_open(invoice_id)
        if row.created_by and self.user_id and int(row.created_by) == int(self.user_id):
            raise AppError(
                ErrorCode.FORBIDDEN_PERMISSION,
                "坏账审批人不能是申请人（自制自批）",
                detail={"invoiceId": row.id},
            )
        row.bad_debt_status = transit("bad_debt", row.bad_debt_status or "NONE", "APPROVE")
        row.bad_debt_at = dt.datetime.now()
        row.bad_debt_by = self.user_id
        row.status = "BAD_DEBT"
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def bad_debt_reject(self, invoice_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self._require_open(invoice_id)
        row.bad_debt_status = transit("bad_debt", row.bad_debt_status or "NONE", "REJECT")
        reason = get(payload, "reason")
        if reason:
            row.bad_debt_reason = str(reason)[:255]
        await self.session.flush()
        return await self.detail(row.id)

    # ------------------------------------------------------------------ 账龄 / 超期
    async def aging(self, params: Mapping[str, Any]) -> dict:
        """账龄分析（FN-011）：按对手方输出四档余额 + 合计。"""
        rows = await self.invoices.find_all(direction=self.direction)
        partners: dict[int, dict] = {}
        totals = {key: ZERO for key, _, _, _ in AGING_BUCKETS}
        for row in rows:
            if row.status not in ("OPEN", "PARTIAL"):
                continue
            balance = _balance(row)
            if balance <= ZERO:
                continue
            key = _aging_key(_aging_days(row))
            totals[key] += balance
            bucket = partners.setdefault(
                int(row.partner_id or 0),
                {
                    "partnerId": row.partner_id,
                    "partnerName": row.partner_name,
                    **{k: ZERO for k, _, _, _ in AGING_BUCKETS},
                    "total": ZERO,
                    "count": 0,
                },
            )
            bucket[key] += balance
            bucket["total"] += balance
            bucket["count"] += 1
        items = []
        for bucket in partners.values():
            items.append(
                {
                    "partnerId": bucket["partnerId"],
                    "partnerName": bucket["partnerName"],
                    "count": bucket["count"],
                    **{key: str(q2(bucket[key])) for key, _, _, _ in AGING_BUCKETS},
                    "total": str(q2(bucket["total"])),
                }
            )
        items.sort(key=lambda item: float(item["total"]), reverse=True)
        summary = [
            {"key": key, "label": label, "amount": str(q2(totals[key]))}
            for key, label, _, _ in AGING_BUCKETS
        ]
        return {
            "direction": self.direction,
            "asOf": _today().isoformat(),
            "buckets": summary,
            "total": str(q2(sum(totals.values(), ZERO))),
            "partners": items,
        }

    async def overdue(self, params: Mapping[str, Any]) -> dict:
        """超期提醒（FN-012）：按金额分级，供首页/看板提醒。"""
        rows = await self.invoices.find_all(direction=self.direction)
        items: list[dict] = []
        for row in rows:
            if row.status not in ("OPEN", "PARTIAL"):
                continue
            balance = _balance(row)
            days = _aging_days(row)
            if balance <= ZERO or days <= 0:
                continue
            level, level_label = level_of(balance)
            data = self._decorate(row)
            data["level"] = level
            data["levelLabel"] = level_label
            items.append(data)
        level_filter = str(get(params, "level") or "").upper()
        if level_filter:
            items = [item for item in items if item["level"] == level_filter]
        items.sort(key=lambda item: (item["overdueDays"], float(item["balance"])), reverse=True)
        by_level = {key: {"count": 0, "amount": ZERO} for key, _, _ in LEVEL_THRESHOLDS}
        for item in items:
            slot = by_level[item["level"]]
            slot["count"] += 1
            slot["amount"] += dec(item["balance"])
        return {
            "direction": self.direction,
            "asOf": _today().isoformat(),
            "count": len(items),
            "amount": str(q2(sum((dec(item["balance"]) for item in items), ZERO))),
            "levels": [
                {
                    "value": key,
                    "label": label,
                    "threshold": str(threshold),
                    "count": by_level[key]["count"],
                    "amount": str(q2(by_level[key]["amount"])),
                }
                for key, label, threshold in LEVEL_THRESHOLDS
            ],
            "list": items,
        }

    # ------------------------------------------------------------------ 内部
    async def _require_open(self, invoice_id: int) -> FinanceInvoice:
        row = await self.invoices.require(invoice_id, message="应收应付单不存在", for_update=True)
        if row.direction != self.direction:
            raise AppError(ErrorCode.VALIDATION, "单据方向不匹配")
        if row.status == "CANCELLED":
            raise AppError(ErrorCode.INVALID_STATE, "已作废的单据不可操作")
        return row

    async def _recalc(self, row: FinanceInvoice) -> None:
        if row.status == "CANCELLED":
            return
        balance = _balance(row)
        if balance <= ZERO:
            row.status = "SETTLED"
        elif dec(row.settled_amount) > ZERO:
            row.status = "PARTIAL"
        else:
            row.status = "OPEN"

    async def _partner_name(self, partner_id: int) -> str | None:
        try:
            if self.direction == "AR":
                row = await self.customers.require(partner_id, message="客户不存在")
            else:
                row = await self.suppliers.require(partner_id, message="供应商不存在")
        except AppError:
            return None
        return getattr(row, "name", None)

    async def _next_no(self) -> str:
        rule = "receivable" if self.direction == "AR" else "payable"
        return await self.numbering.generate(rule)

    #: 供其他服务调用的记账入口（出库 → 应收 / 入库 → 应付 / 退货冲减）
    async def record(
        self,
        *,
        partner_id: int | None,
        partner_name: str | None,
        source_type: str,
        source_id: int | None,
        source_no: str | None,
        amount: Decimal,
        doc_date: dt.date | None = None,
        credit_days: int = 0,
        order_type: str | None = None,
        order_id: int | None = None,
        order_no: str | None = None,
        remark: str | None = None,
        dedupe: bool = True,
    ) -> FinanceInvoice:
        """按来源单据生成凭证（幂等：同来源同方向只记一次）。"""
        if dedupe and source_id is not None:
            exists = await self.invoices.find_one(
                direction=self.direction, source_type=source_type, source_id=source_id
            )
            if exists is not None:
                return exists
        day = doc_date or _today()
        due = day + dt.timedelta(days=credit_days) if credit_days else day
        row = self.invoices.new(
            doc_no=await self._next_no(),
            direction=self.direction,
            partner_type="CUSTOMER" if self.direction == "AR" else "SUPPLIER",
            partner_id=partner_id,
            partner_name=partner_name,
            source_type=source_type,
            source_id=source_id,
            source_no=source_no,
            order_type=order_type,
            order_id=order_id,
            order_no=order_no,
            doc_date=day,
            due_date=due,
            credit_days=credit_days,
            amount=q2(amount),
            settled_amount=ZERO,
            status="OPEN",
            bad_debt_status="NONE",
            is_auto=1,
            remark=remark,
        )
        await self.session.flush()
        return row


class FinanceDocService(BaseService):
    """收款单 / 付款单 + 核销（FN-009 / FN-010 / FN-014）。"""

    def __init__(self, session, direction: str = "RECEIPT") -> None:
        super().__init__(session)
        self.direction = "PAYMENT" if str(direction).upper() == "PAYMENT" else "RECEIPT"
        self.docs = FinanceDocRepo(session)
        self.allocations = FinanceAllocationRepo(session)
        self.numbering = NumberService(session)

    @property
    def invoice_direction(self) -> str:
        return "AR" if self.direction == "RECEIPT" else "AP"

    def meta(self) -> dict:
        return {
            "direction": self.direction,
            "directionLabel": "收款单" if self.direction == "RECEIPT" else "付款单",
            "invoiceDirection": self.invoice_direction,
            "methods": [{"value": k, "label": v} for k, v in METHOD_LABELS.items()],
            "statuses": [{"value": k, "label": v} for k, v in DOC_STATUS_LABELS.items()],
        }

    def _decorate(self, row: FinanceDoc) -> dict:
        data = serialize_row(row)
        data["statusLabel"] = DOC_STATUS_LABELS.get(row.status, row.status)
        data["methodLabel"] = METHOD_LABELS.get(row.method or "", row.method)
        data["directionLabel"] = "收款单" if row.direction == "RECEIPT" else "付款单"
        data["balance"] = str(q2(dec(row.amount) - dec(row.allocated_amount)))
        allowed: list[str] = []
        if row.status == "DRAFT":
            allowed.extend(["EDIT", "CONFIRM", "DELETE", "CANCEL"])
        elif row.status == "CONFIRMED":
            allowed.extend(["CANCEL", "APPLY"])
        data["allowedEvents"] = allowed
        return data

    async def page(self, params: Mapping[str, Any]) -> dict:
        query = dict(params)
        query["direction"] = self.direction
        result = await self.docs.paginate(query, scope=self.data_scope())
        items = [self._decorate(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    async def stats(self, params: Mapping[str, Any]) -> dict:
        rows = await self.docs.find_all(direction=self.direction)
        total = sum((dec(row.amount) for row in rows if row.status != "CANCELLED"), ZERO)
        allocated = sum(
            (dec(row.allocated_amount) for row in rows if row.status != "CANCELLED"), ZERO
        )
        prepay = sum(
            (
                dec(row.amount) - dec(row.allocated_amount)
                for row in rows
                if row.status == "CONFIRMED"
            ),
            ZERO,
        )
        return {
            "direction": self.direction,
            "count": len(rows),
            "totalAmount": str(q2(total)),
            "allocatedAmount": str(q2(allocated)),
            "prepayBalance": str(q2(prepay)),
            "confirmedCount": len([row for row in rows if row.status == "CONFIRMED"]),
        }

    async def detail(self, doc_id: int) -> dict:
        row = await self.docs.require(doc_id, message="收付款单不存在")
        if row.direction != self.direction:
            raise AppError(ErrorCode.VALIDATION, "单据方向不匹配")
        data = self._decorate(row)
        allocations = await self.docs.allocations(row.id)
        invoice_repo = FinanceInvoiceRepo(self.session)
        items = []
        for alloc in allocations:
            item = serialize_row(alloc)
            invoice = await invoice_repo.get_by_id(int(alloc.invoice_id))
            if invoice is not None:
                item["invoiceNo"] = invoice.doc_no
                item["sourceNo"] = invoice.source_no
                item["invoiceAmount"] = str(q2(invoice.amount))
                item["invoiceStatus"] = invoice.status
                item["invoiceBalance"] = str(_balance(invoice))
                item["dueDate"] = invoice.due_date.isoformat() if invoice.due_date else None
            items.append(item)
        data["allocations"] = items
        return data

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        amount = q2(dec(get(payload, "amount")))
        if amount <= ZERO:
            raise AppError(ErrorCode.QTY_RULE, "金额必须大于 0", detail={"field": "amount"})
        lines = await self._parse_allocations(payload, limit=amount)
        partner_id = get(payload, "partnerId")
        partner_name = get(payload, "partnerName")
        if partner_id and not partner_name:
            partner_name = await self._partner_name(int(partner_id))
        row = self.docs.new(
            doc_no=await self.numbering.generate(
                "finance_receipt" if self.direction == "RECEIPT" else "finance_payment"
            ),
            direction=self.direction,
            partner_type="CUSTOMER" if self.invoice_direction == "AR" else "SUPPLIER",
            partner_id=int(partner_id) if partner_id else None,
            partner_name=partner_name,
            doc_date=_as_date(get(payload, "docDate"), "收款日期") or _today(),
            amount=amount,
            allocated_amount=ZERO,
            method=str(get(payload, "method") or "BANK").upper(),
            bank_ref=get(payload, "bankRef"),
            status="DRAFT",
            is_prepay=1 if not lines else 0,
            remark=get(payload, "remark"),
        )
        await self.session.flush()
        await self._write_allocations(row, lines)
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def update(self, doc_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self._require_draft(doc_id)
        for key, attr in (
            ("partnerId", "partner_id"),
            ("partnerName", "partner_name"),
            ("bankRef", "bank_ref"),
            ("remark", "remark"),
        ):
            if (value := get(payload, key)) is not None:
                setattr(row, attr, value)
        if (method := get(payload, "method")) is not None:
            row.method = str(method).upper()
        if (doc_date := _as_date(get(payload, "docDate"), "日期")) is not None:
            row.doc_date = doc_date
        if (amount := get(payload, "amount")) is not None:
            row.amount = q2(dec(amount))
            if row.amount <= ZERO:
                raise AppError(ErrorCode.QTY_RULE, "金额必须大于 0")
        if get(payload, "allocations") is not None:
            lines = await self._parse_allocations(payload, limit=q2(row.amount))
            await self._clear_allocations(row)
            await self._write_allocations(row, lines)
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def delete(self, doc_id: int) -> dict:
        row = await self._require_draft(doc_id)
        await self._clear_allocations(row)
        await self.docs.soft_delete(row)
        return {"success": True, "id": doc_id}

    @transactional
    async def confirm(self, doc_id: int) -> dict:
        row = await self._require_draft(doc_id)
        allocations = await self.docs.allocations(row.id)
        if not allocations:
            # 纯预收/预付：允许直接生效，余额待后续核销（FN-014）
            row.status = transit("finance_doc", row.status, "CONFIRM")
            row.confirmed_at = dt.datetime.now()
            row.confirmed_by = self.user_id
            row.is_prepay = 1
            await self.session.flush()
            return await self.detail(row.id)
        invoice_repo = FinanceInvoiceRepo(self.session)
        total = ZERO
        for alloc in allocations:
            invoice = await invoice_repo.require(
                int(alloc.invoice_id), message="应收应付单不存在", for_update=True
            )
            amount = q2(alloc.amount)
            if invoice.direction != self.invoice_direction:
                raise AppError(ErrorCode.VALIDATION, "核销单据方向不匹配")
            if invoice.status in ("CANCELLED", "BAD_DEBT"):
                raise AppError(
                    ErrorCode.INVALID_STATE,
                    "凭证已作废或已确认坏账，不能核销",
                    detail={"invoiceNo": invoice.doc_no, "status": invoice.status},
                )
            if amount > _balance(invoice):
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    "核销金额超过凭证余额",
                    detail={
                        "invoiceNo": invoice.doc_no,
                        "amount": str(amount),
                        "balance": str(_balance(invoice)),
                    },
                )
            invoice.settled_amount = q2(dec(invoice.settled_amount) + amount)
            if dec(invoice.settled_amount) >= q2(invoice.amount):
                invoice.status = "SETTLED"
            else:
                invoice.status = "PARTIAL"
            alloc.allocated_at = dt.datetime.now()
            total += amount
        row.status = transit("finance_doc", row.status, "CONFIRM")
        row.confirmed_at = dt.datetime.now()
        row.confirmed_by = self.user_id
        row.allocated_amount = q2(total)
        row.is_prepay = 1 if q2(row.amount) > q2(total) else 0
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def cancel(self, doc_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        row = await self.docs.require(doc_id, message="收付款单不存在", for_update=True)
        if row.status == "CANCELLED":
            raise AppError(ErrorCode.INVALID_STATE, "单据已作废")
        if row.status == "CONFIRMED":
            invoice_repo = FinanceInvoiceRepo(self.session)
            for alloc in await self.docs.allocations(row.id):
                invoice = await invoice_repo.get_by_id(int(alloc.invoice_id), for_update=True)
                if invoice is None:
                    continue
                invoice.settled_amount = q2(
                    max(dec(invoice.settled_amount) - q2(alloc.amount), ZERO)
                )
                if dec(invoice.settled_amount) <= ZERO:
                    invoice.status = "OPEN"
                elif dec(invoice.settled_amount) >= q2(invoice.amount):
                    invoice.status = "SETTLED"
                else:
                    invoice.status = "PARTIAL"
            row.allocated_amount = ZERO
        row.status = "CANCELLED"
        reason = get(payload, "reason")
        if reason:
            row.remark = str(reason)[:500]
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def apply(self, doc_id: int, payload: Mapping[str, Any]) -> dict:
        """用预收/预付余额继续核销（FN-014）。"""
        row = await self.docs.require(doc_id, message="收付款单不存在", for_update=True)
        if row.status != "CONFIRMED":
            raise AppError(ErrorCode.INVALID_STATE, "只有已生效的收付款单可以继续核销")
        available = q2(dec(row.amount) - dec(row.allocated_amount))
        if available <= ZERO:
            raise AppError(ErrorCode.RULE_VIOLATION, "该单据没有可核销余额")
        lines = await self._parse_allocations(payload, limit=available)
        if not lines:
            raise AppError(ErrorCode.MISSING_PARAM, "请选择要核销的应收/应付单")
        invoice_repo = FinanceInvoiceRepo(self.session)
        total = ZERO
        for item in lines:
            invoice = await invoice_repo.require(
                int(item["invoiceId"]), message="应收应付单不存在", for_update=True
            )
            amount = q2(dec(item["amount"]))
            if amount > _balance(invoice):
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    "核销金额超过凭证余额",
                    detail={"invoiceNo": invoice.doc_no, "balance": str(_balance(invoice))},
                )
            invoice.settled_amount = q2(dec(invoice.settled_amount) + amount)
            invoice.status = (
                "SETTLED" if dec(invoice.settled_amount) >= q2(invoice.amount) else "PARTIAL"
            )
            alloc = self.allocations.new(
                doc_id=row.id,
                doc_no=row.doc_no,
                invoice_id=invoice.id,
                invoice_no=invoice.doc_no,
                direction=self.invoice_direction,
                amount=amount,
                allocated_at=dt.datetime.now(),
            )
            await self.session.flush()
            total += amount
        row.allocated_amount = q2(dec(row.allocated_amount) + total)
        row.is_prepay = 0 if q2(row.allocated_amount) >= q2(row.amount) else 1
        await self.session.flush()
        return await self.detail(row.id)

    async def prepayments(self, params: Mapping[str, Any] | None = None) -> dict:
        """预收/预付余额列表（FN-014）。"""
        rows = await self.docs.find_all(direction=self.direction)
        items = []
        for row in rows:
            if row.status != "CONFIRMED":
                continue
            balance = q2(dec(row.amount) - dec(row.allocated_amount))
            if balance <= ZERO:
                continue
            data = self._decorate(row)
            data["balance"] = str(balance)
            items.append(data)
        partner_id = get(params, "partnerId") if params else None
        if partner_id:
            items = [item for item in items if str(item.get("partnerId")) == str(partner_id)]
        return {
            "direction": self.direction,
            "count": len(items),
            "balance": str(q2(sum((dec(item["balance"]) for item in items), ZERO))),
            "list": items,
        }

    # ------------------------------------------------------------------ 内部
    async def _require_draft(self, doc_id: int) -> FinanceDoc:
        row = await self.docs.require(doc_id, message="收付款单不存在", for_update=True)
        if row.direction != self.direction:
            raise AppError(ErrorCode.VALIDATION, "单据方向不匹配")
        if row.status != "DRAFT":
            raise AppError(
                ErrorCode.INVALID_STATE,
                "只有草稿状态可以修改",
                detail={"status": row.status},
            )
        return row

    async def _partner_name(self, partner_id: int) -> str | None:
        if self.invoice_direction == "AR":
            row = await CustomerRepo(self.session).get_by_id(partner_id)
        else:
            row = await SupplierRepo(self.session).get_by_id(partner_id)
        return getattr(row, "name", None) if row else None

    async def _parse_allocations(
        self, payload: Mapping[str, Any], *, limit: Decimal
    ) -> list[dict]:
        raw = get(payload, "allocations") or []
        if isinstance(raw, Mapping) or raw in ("", None):
            raw = []
        lines: list[dict] = []
        total = ZERO
        invoice_repo = FinanceInvoiceRepo(self.session)
        for index, item in enumerate(raw, start=1):
            invoice_id = get(item, "invoiceId") or get(item, "id")
            if not invoice_id:
                raise AppError(ErrorCode.MISSING_PARAM, f"第 {index} 行缺少应收应付单")
            amount = q2(dec(get(item, "amount")))
            if amount <= ZERO:
                raise AppError(ErrorCode.QTY_RULE, f"第 {index} 行核销金额必须大于 0")
            invoice = await invoice_repo.get_by_id(int(invoice_id))
            if invoice is None:
                raise AppError(ErrorCode.NOT_FOUND, f"第 {index} 行应收应付单不存在")
            if invoice.direction != self.invoice_direction:
                raise AppError(ErrorCode.VALIDATION, f"第 {index} 行单据方向不匹配")
            if invoice.status in ("CANCELLED", "BAD_DEBT"):
                raise AppError(
                    ErrorCode.INVALID_STATE, f"第 {index} 行凭证已作废或已确认坏账"
                )
            total += amount
            lines.append({"invoiceId": int(invoice_id), "amount": amount, "invoice": invoice})
        if total > q2(limit):
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                "核销金额合计超过收款/付款金额",
                detail={"total": str(q2(total)), "limit": str(q2(limit))},
            )
        return lines

    async def _write_allocations(self, row: FinanceDoc, lines: Iterable[dict]) -> None:
        total = ZERO
        for item in lines:
            invoice = item["invoice"]
            self.allocations.new(
                doc_id=row.id,
                doc_no=row.doc_no,
                invoice_id=invoice.id,
                invoice_no=invoice.doc_no,
                direction=self.invoice_direction,
                amount=q2(item["amount"]),
            )
            total += q2(item["amount"])
        row.allocated_amount = q2(total)
        row.is_prepay = 1 if not total else 0

    async def _clear_allocations(self, row: FinanceDoc) -> None:
        for alloc in await self.docs.allocations(row.id):
            await self.allocations.soft_delete(alloc)
        row.allocated_amount = ZERO


class StatementService(BaseService):
    """对账单（FN-013）。"""

    def __init__(self, session, direction: str = "AR") -> None:
        super().__init__(session)
        self.direction = "AP" if str(direction).upper() == "AP" else "AR"
        self.statements = StatementDocRepo(session)
        self.lines = StatementLineRepo(session)
        self.invoices = FinanceInvoiceRepo(session)
        self.numbering = NumberService(session)

    def meta(self) -> dict:
        return {
            "direction": self.direction,
            "directionLabel": DIRECTIONS[self.direction],
            "statuses": [{"value": k, "label": v} for k, v in STATEMENT_STATUS_LABELS.items()],
        }

    def _decorate(self, row: StatementDoc) -> dict:
        data = serialize_row(row)
        data["statusLabel"] = STATEMENT_STATUS_LABELS.get(row.status, row.status)
        data["directionLabel"] = DIRECTIONS.get(row.direction, row.direction)
        allowed: list[str] = []
        if row.status == "DRAFT":
            allowed.extend(["EDIT", "ISSUE", "ACK", "DELETE", "CANCEL"])
        elif row.status == "SENT":
            allowed.extend(["ACK", "DISPUTE", "CANCEL", "PRINT"])
        elif row.status == "DISPUTED":
            allowed.extend(["ISSUE", "CANCEL"])
        elif row.status == "CONFIRMED":
            allowed.append("PRINT")
        data["allowedEvents"] = allowed
        return data

    async def page(self, params: Mapping[str, Any]) -> dict:
        query = dict(params)
        query["direction"] = self.direction
        result = await self.statements.paginate(query, scope=self.data_scope())
        items = [self._decorate(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    async def detail(self, statement_id: int) -> dict:
        row = await self.statements.require(statement_id, message="对账单不存在")
        data = self._decorate(row)
        lines = await self.statements.lines(row.id)
        data["lines"] = serialize_list(lines)
        if not data["lines"] and row.snapshot:
            data["lines"] = list(row.snapshot)
        data["partnerTitle"] = f"{row.partner_name or ''} 对账单"
        return data

    async def print_payload(self, statement_id: int) -> dict:
        """导出用数据（浏览器打印 → PDF，FN-013 的「导出 PDF」）。"""
        data = await self.detail(statement_id)
        data["printable"] = True
        data["generatedAt"] = dt.datetime.now().isoformat(timespec="seconds")
        return data

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        partner_id = get(payload, "partnerId")
        if not partner_id:
            raise AppError(
                ErrorCode.MISSING_PARAM,
                "请选择客户/供应商",
                detail={"field": "partnerId"},
                errors=[{"field": "partnerId", "message": "请选择客户/供应商"}],
            )
        start = _as_date(get(payload, "periodStart"), "起始日期")
        end = _as_date(get(payload, "periodEnd"), "结束日期")
        if end is None:
            end = _today()
        if start is None:
            start = end.replace(day=1)
        if start > end:
            raise AppError(ErrorCode.VALIDATION, "起始日期不能晚于结束日期")
        partner_name = get(payload, "partnerName") or await self._partner_name(int(partner_id))
        rows = await self.invoices.find_all(direction=self.direction, partner_id=int(partner_id))
        opening = ZERO
        period_amount = ZERO
        period_settled = ZERO
        lines: list[dict] = []
        for row in rows:
            if row.status == "CANCELLED":
                continue
            balance = _balance(row)
            doc_date = row.doc_date or _today()
            if doc_date < start:
                opening += balance
                continue
            if doc_date > end:
                continue
            period_amount += dec(row.amount)
            period_settled += dec(row.settled_amount)
            lines.append(
                {
                    "seq": len(lines) + 1,
                    "invoiceId": row.id,
                    "invoiceNo": row.doc_no,
                    "sourceType": row.source_type,
                    "sourceNo": row.source_no,
                    "docDate": doc_date.isoformat(),
                    "dueDate": row.due_date.isoformat() if row.due_date else None,
                    "amount": str(q2(row.amount)),
                    "settledAmount": str(q2(row.settled_amount)),
                    "balance": str(balance),
                    "remark": row.remark,
                }
            )
        closing = q2(opening + period_amount - period_settled)
        statement = self.statements.new(
            statement_no=await self.numbering.generate("statement"),
            direction=self.direction,
            partner_type="CUSTOMER" if self.direction == "AR" else "SUPPLIER",
            partner_id=int(partner_id),
            partner_name=partner_name,
            period_start=start,
            period_end=end,
            opening_balance=q2(opening),
            period_amount=q2(period_amount),
            period_settled=q2(period_settled),
            closing_balance=closing,
            invoice_count=len(lines),
            status="DRAFT",
            snapshot=lines,
            remark=get(payload, "remark"),
        )
        await self.session.flush()
        for item in lines:
            self.lines.new(
                statement_id=statement.id,
                seq=item["seq"],
                invoice_id=item["invoiceId"],
                invoice_no=item["invoiceNo"],
                source_type=item["sourceType"],
                source_no=item["sourceNo"],
                doc_date=dt.date.fromisoformat(item["docDate"]),
                due_date=dt.date.fromisoformat(item["dueDate"]) if item["dueDate"] else None,
                amount=dec(item["amount"]),
                settled_amount=dec(item["settledAmount"]),
                balance=dec(item["balance"]),
            )
        await self.session.flush()
        return await self.detail(statement.id)

    @transactional
    async def issue(self, statement_id: int) -> dict:
        row = await self.statements.require(statement_id, message="对账单不存在", for_update=True)
        row.status = transit("statement", row.status, "ISSUE")
        row.sent_at = dt.datetime.now()
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def confirm(self, statement_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        row = await self.statements.require(statement_id, message="对账单不存在", for_update=True)
        row.status = transit("statement", row.status, "ACK")
        row.confirmed_at = dt.datetime.now()
        row.confirmed_by = self.user_id
        note = get(payload, "note")
        if note:
            row.confirm_note = str(note)[:255]
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def dispute(self, statement_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.statements.require(statement_id, message="对账单不存在", for_update=True)
        row.status = transit("statement", row.status, "DISPUTE")
        note = get(payload, "note") or get(payload, "reason")
        if note:
            row.confirm_note = str(note)[:255]
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def cancel(self, statement_id: int) -> dict:
        row = await self.statements.require(statement_id, message="对账单不存在", for_update=True)
        row.status = transit("statement", row.status, "CANCEL")
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def delete(self, statement_id: int) -> dict:
        row = await self.statements.require(statement_id, message="对账单不存在")
        if row.status != "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿状态可以删除")
        for line in await self.statements.lines(row.id):
            await self.lines.soft_delete(line)
        await self.statements.soft_delete(row)
        return {"success": True, "id": statement_id}

    async def _partner_name(self, partner_id: int) -> str | None:
        if self.direction == "AR":
            row = await CustomerRepo(self.session).get_by_id(partner_id)
        else:
            row = await SupplierRepo(self.session).get_by_id(partner_id)
        return getattr(row, "name", None) if row else None


class FinanceOverviewService(BaseService):
    """财务总览（应收应付合计/超期/账龄），供首页与老板驾驶舱复用。"""

    async def overview(self, params: Mapping[str, Any] | None = None) -> dict:
        ar = await FinanceInvoiceService(self.session, "AR").stats({})
        ap = await FinanceInvoiceService(self.session, "AP").stats({})
        ar_overdue = await FinanceInvoiceService(self.session, "AR").overdue({})
        ap_overdue = await FinanceInvoiceService(self.session, "AP").overdue({})
        top: list[dict] = []
        rows = await FinanceInvoiceRepo(self.session).find_all(direction="AR")
        buckets: dict[int, dict] = {}
        for row in rows:
            if row.status not in ("OPEN", "PARTIAL"):
                continue
            balance = _balance(row)
            if balance <= ZERO:
                continue
            slot = buckets.setdefault(
                int(row.partner_id or 0),
                {"partnerId": row.partner_id, "partnerName": row.partner_name, "amount": ZERO},
            )
            slot["amount"] += balance
        for slot in sorted(buckets.values(), key=lambda s: s["amount"], reverse=True)[:5]:
            top.append(
                {
                    "partnerId": slot["partnerId"],
                    "partnerName": slot["partnerName"],
                    "amount": str(q2(slot["amount"])),
                }
            )
        return {
            "receivable": ar,
            "payable": ap,
            "receivableOverdue": {
                "count": ar_overdue["count"],
                "amount": ar_overdue["amount"],
                "levels": ar_overdue["levels"],
            },
            "payableOverdue": {
                "count": ap_overdue["count"],
                "amount": ap_overdue["amount"],
                "levels": ap_overdue["levels"],
            },
            "topReceivables": top,
        }


__all__ = [
    "AGING_BUCKETS",
    "LEVEL_THRESHOLDS",
    "STATUS_LABELS",
    "AP_STATUS_LABELS",
    "SOURCE_LABELS",
    "METHOD_LABELS",
    "DOC_STATUS_LABELS",
    "STATEMENT_STATUS_LABELS",
    "BAD_DEBT_LABELS",
    "FinanceInvoiceService",
    "FinanceDocService",
    "StatementService",
    "FinanceOverviewService",
    "level_of",
]
