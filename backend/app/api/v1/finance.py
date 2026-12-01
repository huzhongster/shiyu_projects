"""应收应付、收付款核销、对账单接口（FN-007~015）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.finance_service import (
    FinanceDocService,
    FinanceInvoiceService,
    FinanceOverviewService,
    StatementService,
)

router = APIRouter(prefix="/finance", tags=["应收应付"], route_class=EnvelopeRoute)

view = require_any("finance:view")
create = require_all("finance:create")
update = require_all("finance:update")
remove = require_all("finance:delete")
settle = require_all("finance:settle")
confirm = require_all("finance:confirm")
approve = require_all("finance:approve")
bad_debt = require_all("finance:bad-debt")


def _direction(request: Request, default: str = "AR") -> str:
    value = str(request.query_params.get("direction") or default).upper()
    return value


def _invoices(session: AsyncSession, direction: str) -> FinanceInvoiceService:
    return FinanceInvoiceService(session, direction)


def _docs(session: AsyncSession, direction: str) -> FinanceDocService:
    return FinanceDocService(session, direction)


def _statements(session: AsyncSession, direction: str) -> StatementService:
    return StatementService(session, direction)


# --------------------------------------------------------------------------- 元数据 / 总览
@router.get("/meta", summary="应收应付字典")
async def meta(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    direction = _direction(request)
    payload = _invoices(session, direction).meta()
    payload["statement"] = _statements(session, direction).meta()
    payload["settlement"] = _docs(
        session, "RECEIPT" if direction == "AR" else "PAYMENT"
    ).meta()
    return payload


@router.get("/overview", summary="财务总览（应收应付/超期/TOP 客户）")
async def overview(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await FinanceOverviewService(session).overview(dict(request.query_params))


# --------------------------------------------------------------------------- 应收 / 应付
@router.get("/invoices", summary="应收/应付列表")
async def list_invoices(
    request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)
):
    direction = _direction(request)
    return await _invoices(session, direction).page(dict(request.query_params))


@router.get("/invoices/stats", summary="应收/应付统计")
async def invoice_stats(
    request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)
):
    direction = _direction(request)
    return await _invoices(session, direction).stats(dict(request.query_params))


@router.get("/aging", summary="账龄分析")
async def aging(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    direction = _direction(request)
    return await _invoices(session, direction).aging(dict(request.query_params))


@router.get("/overdue", summary="超期提醒")
async def overdue(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    direction = _direction(request)
    return await _invoices(session, direction).overdue(dict(request.query_params))


@router.get("/invoices/{invoice_id}", summary="应收/应付详情")
async def invoice_detail(
    invoice_id: int, request: Request, session: AsyncSession = Depends(get_db),
    ctx=Depends(view),
):
    return await _invoices(session, _direction(request)).detail(invoice_id)


@router.post("/invoices", summary="手工登记应收/应付")
async def create_invoice(
    payload: dict, request: Request, session: AsyncSession = Depends(get_db),
    ctx=Depends(create),
):
    result = await _invoices(session, _direction(request)).create(payload)
    await session.commit()
    return result


@router.put("/invoices/{invoice_id}", summary="修改手工应收/应付")
async def update_invoice(
    invoice_id: int, payload: dict, request: Request,
    session: AsyncSession = Depends(get_db), ctx=Depends(update),
):
    result = await _invoices(session, _direction(request)).update(invoice_id, payload)
    await session.commit()
    return result


@router.delete("/invoices/{invoice_id}", summary="删除手工应收/应付")
async def delete_invoice(
    invoice_id: int, request: Request, session: AsyncSession = Depends(get_db),
    ctx=Depends(remove),
):
    result = await _invoices(session, _direction(request)).delete(invoice_id)
    await session.commit()
    return result


@router.post("/invoices/{invoice_id}/adjust", summary="手工调整金额")
async def adjust_invoice(
    invoice_id: int, payload: dict, request: Request,
    session: AsyncSession = Depends(get_db), ctx=Depends(update),
):
    result = await _invoices(session, _direction(request)).adjust(invoice_id, payload)
    await session.commit()
    return result


@router.post("/invoices/{invoice_id}/cancel", summary="作废应收/应付")
async def cancel_invoice(
    invoice_id: int, request: Request, payload: dict | None = None,
    session: AsyncSession = Depends(get_db), ctx=Depends(remove),
):
    result = await _invoices(session, _direction(request)).cancel(invoice_id, payload or {})
    await session.commit()
    return result


@router.post("/invoices/{invoice_id}/bad-debt", summary="提交坏账审批")
async def submit_bad_debt(
    invoice_id: int, payload: dict, request: Request,
    session: AsyncSession = Depends(get_db), ctx=Depends(bad_debt),
):
    result = await _invoices(session, _direction(request)).bad_debt_submit(invoice_id, payload)
    await session.commit()
    return result


@router.post("/invoices/{invoice_id}/bad-debt/withdraw", summary="撤回坏账审批")
async def withdraw_bad_debt(
    invoice_id: int, request: Request, payload: dict | None = None,
    session: AsyncSession = Depends(get_db), ctx=Depends(bad_debt),
):
    result = await _invoices(session, _direction(request)).bad_debt_withdraw(invoice_id)
    await session.commit()
    return result


@router.post("/invoices/{invoice_id}/bad-debt/approve", summary="坏账审批通过")
async def approve_bad_debt(
    invoice_id: int, request: Request, payload: dict | None = None,
    session: AsyncSession = Depends(get_db), ctx=Depends(approve),
):
    result = await _invoices(session, _direction(request)).bad_debt_approve(invoice_id)
    await session.commit()
    return result


@router.post("/invoices/{invoice_id}/bad-debt/reject", summary="坏账审批驳回")
async def reject_bad_debt(
    invoice_id: int, payload: dict, request: Request,
    session: AsyncSession = Depends(get_db), ctx=Depends(approve),
):
    result = await _invoices(session, _direction(request)).bad_debt_reject(invoice_id, payload)
    await session.commit()
    return result


# --------------------------------------------------------------------------- 收款 / 付款
@router.get("/settlements", summary="收款/付款单列表")
async def list_settlements(
    request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)
):
    direction = _direction(request, "RECEIPT")
    return await _docs(session, direction).page(dict(request.query_params))


@router.get("/settlements/stats", summary="收款/付款统计")
async def settlement_stats(
    request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)
):
    direction = _direction(request, "RECEIPT")
    return await _docs(session, direction).stats(dict(request.query_params))


@router.get("/prepayments", summary="预收/预付余额")
async def prepayments(
    request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)
):
    direction = _direction(request, "RECEIPT")
    return await _docs(session, direction).prepayments(dict(request.query_params))


@router.get("/settlements/{doc_id}", summary="收款/付款单详情")
async def settlement_detail(
    doc_id: int, request: Request, session: AsyncSession = Depends(get_db),
    ctx=Depends(view),
):
    return await _docs(session, _direction(request, "RECEIPT")).detail(doc_id)


@router.post("/settlements", summary="新建收款/付款单")
async def create_settlement(
    payload: dict, request: Request, session: AsyncSession = Depends(get_db),
    ctx=Depends(create),
):
    result = await _docs(session, _direction(request, "RECEIPT")).create(payload)
    await session.commit()
    return result


@router.put("/settlements/{doc_id}", summary="修改收款/付款单")
async def update_settlement(
    doc_id: int, payload: dict, request: Request,
    session: AsyncSession = Depends(get_db), ctx=Depends(update),
):
    result = await _docs(session, _direction(request, "RECEIPT")).update(doc_id, payload)
    await session.commit()
    return result


@router.delete("/settlements/{doc_id}", summary="删除收款/付款单")
async def delete_settlement(
    doc_id: int, request: Request, session: AsyncSession = Depends(get_db),
    ctx=Depends(remove),
):
    result = await _docs(session, _direction(request, "RECEIPT")).delete(doc_id)
    await session.commit()
    return result


@router.post("/settlements/{doc_id}/confirm", summary="收付款单生效（执行核销）")
async def confirm_settlement(
    doc_id: int, request: Request, payload: dict | None = None,
    session: AsyncSession = Depends(get_db), ctx=Depends(settle),
):
    result = await _docs(session, _direction(request, "RECEIPT")).confirm(doc_id)
    await session.commit()
    return result


@router.post("/settlements/{doc_id}/apply", summary="用预收/预付余额继续核销")
async def apply_settlement(
    doc_id: int, payload: dict, request: Request,
    session: AsyncSession = Depends(get_db), ctx=Depends(settle),
):
    result = await _docs(session, _direction(request, "RECEIPT")).apply(doc_id, payload)
    await session.commit()
    return result


@router.post("/settlements/{doc_id}/cancel", summary="作废收付款单（反核销）")
async def cancel_settlement(
    doc_id: int, request: Request, payload: dict | None = None,
    session: AsyncSession = Depends(get_db), ctx=Depends(confirm),
):
    result = await _docs(session, _direction(request, "RECEIPT")).cancel(doc_id, payload or {})
    await session.commit()
    return result


# --------------------------------------------------------------------------- 对账单
@router.get("/statements", summary="对账单列表")
async def list_statements(
    request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)
):
    direction = _direction(request)
    return await _statements(session, direction).page(dict(request.query_params))


@router.get("/statements/{statement_id}", summary="对账单详情")
async def statement_detail(
    statement_id: int, request: Request, session: AsyncSession = Depends(get_db),
    ctx=Depends(view),
):
    return await _statements(session, _direction(request)).detail(statement_id)


@router.get("/statements/{statement_id}/print", summary="对账单打印/导出数据")
async def statement_print(
    statement_id: int, request: Request, session: AsyncSession = Depends(get_db),
    ctx=Depends(view),
):
    return await _statements(session, _direction(request)).print_payload(statement_id)


@router.post("/statements", summary="生成对账单")
async def create_statement(
    payload: dict, request: Request, session: AsyncSession = Depends(get_db),
    ctx=Depends(create),
):
    result = await _statements(session, _direction(request)).create(payload)
    await session.commit()
    return result


@router.post("/statements/{statement_id}/issue", summary="发出对账单")
async def issue_statement(
    statement_id: int, request: Request, payload: dict | None = None,
    session: AsyncSession = Depends(get_db), ctx=Depends(update),
):
    result = await _statements(session, _direction(request)).issue(statement_id)
    await session.commit()
    return result


@router.post("/statements/{statement_id}/confirm", summary="对账单确认")
async def confirm_statement(
    statement_id: int, request: Request, payload: dict | None = None,
    session: AsyncSession = Depends(get_db), ctx=Depends(confirm),
):
    result = await _statements(session, _direction(request)).confirm(
        statement_id, payload or {}
    )
    await session.commit()
    return result


@router.post("/statements/{statement_id}/dispute", summary="对账单提出异议")
async def dispute_statement(
    statement_id: int, payload: dict, request: Request,
    session: AsyncSession = Depends(get_db), ctx=Depends(confirm),
):
    result = await _statements(session, _direction(request)).dispute(statement_id, payload)
    await session.commit()
    return result


@router.post("/statements/{statement_id}/cancel", summary="作废对账单")
async def cancel_statement(
    statement_id: int, request: Request, payload: dict | None = None,
    session: AsyncSession = Depends(get_db), ctx=Depends(remove),
):
    result = await _statements(session, _direction(request)).cancel(statement_id)
    await session.commit()
    return result


@router.delete("/statements/{statement_id}", summary="删除对账单草稿")
async def delete_statement(
    statement_id: int, request: Request, session: AsyncSession = Depends(get_db),
    ctx=Depends(remove),
):
    result = await _statements(session, _direction(request)).delete(statement_id)
    await session.commit()
    return result
