"""采购接口：采购订单、采购入库、采购退货。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.purchase_insight_service import PurchaseInsightService
from app.services.purchase_service import PurchaseService

router = APIRouter(prefix="/purchase", tags=["采购"], route_class=EnvelopeRoute)

view = require_any("purchase:view")
create = require_all("purchase:create")
edit = require_all("purchase:update")
audit = require_all("purchase:audit")


@router.get("/orders", summary="采购订单列表")
async def order_list(request: Request, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await PurchaseService(session).orders.list_page(dict(request.query_params))


@router.get("/orders/{order_id}", summary="采购订单详情")
async def order_detail(order_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await PurchaseService(session).orders.detail(order_id)


@router.get("/orders/{order_id}/remaining", summary="采购订单可入库明细")
async def order_remaining(order_id: int, session: AsyncSession = Depends(get_db),
                          ctx=Depends(view)):
    return await PurchaseService(session).orders.remaining_lines(order_id)


@router.post("/orders", summary="新建采购订单")
async def order_create(payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(create)):
    result = await PurchaseService(session).orders.create(payload)
    await session.commit()
    return result


@router.put("/orders/{order_id}", summary="修改采购订单")
async def order_update(order_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(edit)):
    result = await PurchaseService(session).orders.update(order_id, payload)
    await session.commit()
    return result


@router.delete("/orders/{order_id}", summary="删除采购订单")
async def order_delete(order_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(require_all("purchase:delete"))):
    result = await PurchaseService(session).orders.delete(order_id)
    await session.commit()
    return result


@router.post("/orders/{order_id}/submit", summary="提交采购订单")
async def order_submit(order_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(edit)):
    result = await PurchaseService(session).orders.submit(order_id)
    await session.commit()
    return result


@router.post("/orders/{order_id}/audit", summary="审核采购订单")
async def order_audit(order_id: int, session: AsyncSession = Depends(get_db),
                      ctx=Depends(audit)):
    result = await PurchaseService(session).orders.audit(order_id)
    await session.commit()
    return result


@router.post("/orders/{order_id}/close", summary="关闭采购订单")
async def order_close(order_id: int, session: AsyncSession = Depends(get_db),
                      ctx=Depends(edit)):
    result = await PurchaseService(session).orders.close(order_id)
    await session.commit()
    return result


@router.post("/orders/{order_id}/cancel", summary="取消采购订单")
async def order_cancel(order_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await PurchaseService(session).orders.cancel(order_id, payload or {})
    await session.commit()
    return result


# ------------------------------------------------------------------ 入库
@router.get("/receipts", summary="采购入库单列表")
async def receipt_list(request: Request, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await PurchaseService(session).receipts.list_page(dict(request.query_params))


@router.get("/receipts/{receipt_id}", summary="采购入库单详情")
async def receipt_detail(receipt_id: int, session: AsyncSession = Depends(get_db),
                         ctx=Depends(view)):
    return await PurchaseService(session).receipts.detail(receipt_id)


@router.get("/receipts/{receipt_id}/returnable", summary="入库单可退货明细")
async def receipt_returnable(receipt_id: int, session: AsyncSession = Depends(get_db),
                             ctx=Depends(view)):
    return await PurchaseService(session).receipts.returnable(receipt_id)


@router.post("/receipts", summary="新建采购入库单")
async def receipt_create(payload: dict, session: AsyncSession = Depends(get_db),
                         ctx=Depends(require_all("purchase:receive"))):
    result = await PurchaseService(session).receipts.create(payload)
    await session.commit()
    return result


@router.post("/receipts/{receipt_id}/audit", summary="审核采购入库单")
async def receipt_audit(receipt_id: int, payload: dict | None = None,
                        session: AsyncSession = Depends(get_db),
                        ctx=Depends(audit)):
    result = await PurchaseService(session).receipts.audit(receipt_id, payload or {})
    await session.commit()
    return result


@router.delete("/receipts/{receipt_id}", summary="删除采购入库单")
async def receipt_delete(receipt_id: int, session: AsyncSession = Depends(get_db),
                         ctx=Depends(require_all("purchase:delete"))):
    result = await PurchaseService(session).receipts.delete(receipt_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 退货
@router.get("/returns", summary="采购退货单列表")
async def return_list(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await PurchaseService(session).returns.list_page(dict(request.query_params))


@router.get("/returns/{return_id}", summary="采购退货单详情")
async def return_detail(return_id: int, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await PurchaseService(session).returns.detail(return_id)


@router.post("/returns", summary="新建采购退货单")
async def return_create(payload: dict, session: AsyncSession = Depends(get_db),
                        ctx=Depends(require_all("purchase:return"))):
    result = await PurchaseService(session).returns.create(payload)
    await session.commit()
    return result


@router.post("/returns/{return_id}/audit", summary="审核采购退货单")
async def return_audit(return_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(audit)):
    result = await PurchaseService(session).returns.audit(return_id)
    await session.commit()
    return result


@router.delete("/returns/{return_id}", summary="删除采购退货单")
async def return_delete(return_id: int, session: AsyncSession = Depends(get_db),
                        ctx=Depends(require_all("purchase:delete"))):
    result = await PurchaseService(session).returns.delete(return_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 采购明细
@router.get("/items", summary="采购明细列表")
async def item_list(request: Request, session: AsyncSession = Depends(get_db),
                    ctx=Depends(view)):
    return await PurchaseInsightService(session).items.page(dict(request.query_params))


@router.get("/items/summary", summary="采购明细汇总")
async def item_summary(request: Request, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await PurchaseInsightService(session).items.summary(dict(request.query_params))


@router.post("/items/{po_line_id}/close", summary="关闭采购明细剩余数量")
async def item_close(po_line_id: int, payload: dict | None = None,
                     session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await PurchaseInsightService(session).items.close_line(po_line_id, payload or {})
    await session.commit()
    return result


# ------------------------------------------------------------------ 智能补货
@router.get("/replenishment", summary="智能补货建议列表")
async def replenishment_list(request: Request, session: AsyncSession = Depends(get_db),
                             ctx=Depends(view)):
    return await PurchaseInsightService(session).replenishment.page(
        dict(request.query_params)
    )


@router.get("/replenishment/summary", summary="智能补货汇总")
async def replenishment_summary(request: Request, session: AsyncSession = Depends(get_db),
                                ctx=Depends(view)):
    return await PurchaseInsightService(session).replenishment.summary(
        dict(request.query_params)
    )


@router.post("/replenishment/generate", summary="按建议生成采购订单草稿")
async def replenishment_generate(payload: dict, session: AsyncSession = Depends(get_db),
                                 ctx=Depends(create)):
    result = await PurchaseInsightService(session).replenishment.generate(payload)
    await session.commit()
    return result


# ------------------------------------------------------------------ 履约跟踪
@router.get("/fulfillment", summary="采购履约跟踪列表")
async def fulfillment_list(request: Request, session: AsyncSession = Depends(get_db),
                           ctx=Depends(view)):
    return await PurchaseInsightService(session).fulfillment.page(
        dict(request.query_params)
    )


@router.get("/fulfillment/summary", summary="采购履约跟踪汇总")
async def fulfillment_summary(request: Request, session: AsyncSession = Depends(get_db),
                              ctx=Depends(view)):
    return await PurchaseInsightService(session).fulfillment.summary(
        dict(request.query_params)
    )
