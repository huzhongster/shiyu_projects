"""销售接口：销售订单、发货、销售退货。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ensure_perms, get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.core.errors import AppError, ErrorCode
from app.services.master_service import PriceListService
from app.services.sales_service import SalesService

router = APIRouter(prefix="/sales", tags=["销售"], route_class=EnvelopeRoute)

view = require_any("sales:view")
create = require_all("sales:create")
edit = require_all("sales:update")
audit = require_all("sales:audit")


@router.get("/orders", summary="销售订单列表")
async def order_list(request: Request, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await SalesService(session).orders.list_page(dict(request.query_params))


@router.get("/orders/{order_id}", summary="销售订单详情")
async def order_detail(order_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await SalesService(session).orders.detail(order_id)


@router.get("/orders/{order_id}/remaining", summary="销售订单可发货明细")
async def order_remaining(order_id: int, session: AsyncSession = Depends(get_db),
                          ctx=Depends(view)):
    return await SalesService(session).orders.remaining_lines(order_id)


@router.post("/orders", summary="新建销售订单")
async def order_create(payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(create)):
    result = await SalesService(session).orders.create(payload)
    await session.commit()
    return result


@router.put("/orders/{order_id}", summary="修改销售订单")
async def order_update(order_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(edit)):
    result = await SalesService(session).orders.update(order_id, payload)
    await session.commit()
    return result


@router.delete("/orders/{order_id}", summary="删除销售订单")
async def order_delete(order_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(require_all("sales:delete"))):
    result = await SalesService(session).orders.delete(order_id)
    await session.commit()
    return result


@router.post("/orders/{order_id}/submit", summary="提交销售订单")
async def order_submit(order_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    force = bool((payload or {}).get("force"))
    if force:
        await ensure_perms(ctx, "sales:credit-override")
    result = await SalesService(session).orders.submit(order_id, force=force)
    await session.commit()
    return result


@router.post("/orders/{order_id}/audit", summary="审核销售订单")
async def order_audit(order_id: int, session: AsyncSession = Depends(get_db),
                      ctx=Depends(audit)):
    result = await SalesService(session).orders.audit(order_id)
    await session.commit()
    return result


@router.post("/orders/{order_id}/close", summary="关闭销售订单")
async def order_close(order_id: int, session: AsyncSession = Depends(get_db),
                      ctx=Depends(edit)):
    result = await SalesService(session).orders.close(order_id)
    await session.commit()
    return result


@router.post("/orders/{order_id}/cancel", summary="取消销售订单")
async def order_cancel(order_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await SalesService(session).orders.cancel(order_id, payload or {})
    await session.commit()
    return result


# ------------------------------------------------------------------ 发货
@router.get("/shipments", summary="发货单列表")
async def shipment_list(request: Request, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await SalesService(session).shipments.list_page(dict(request.query_params))


@router.get("/shipments/{shipment_id}", summary="发货单详情")
async def shipment_detail(shipment_id: int, session: AsyncSession = Depends(get_db),
                          ctx=Depends(view)):
    return await SalesService(session).shipments.detail(shipment_id)


@router.post("/shipments", summary="新建发货单")
async def shipment_create(payload: dict, session: AsyncSession = Depends(get_db),
                          ctx=Depends(require_all("sales:ship"))):
    allow_over_ship = ctx.is_admin or "*" in ctx.permissions or ctx.has("sales:over-ship")
    result = await SalesService(session).shipments.create(
        payload, allow_over_ship=allow_over_ship
    )
    await session.commit()
    return result


@router.post("/shipments/{shipment_id}/audit", summary="审核发货单（出库）")
async def shipment_audit(shipment_id: int, payload: dict | None = None,
                         session: AsyncSession = Depends(get_db),
                         ctx=Depends(audit)):
    result = await SalesService(session).shipments.audit(shipment_id, payload or {})
    await session.commit()
    return result


@router.delete("/shipments/{shipment_id}", summary="删除发货单")
async def shipment_delete(shipment_id: int, session: AsyncSession = Depends(get_db),
                          ctx=Depends(require_all("sales:delete"))):
    result = await SalesService(session).shipments.delete(shipment_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 退货
@router.get("/returns", summary="销售退货单列表")
async def return_list(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await SalesService(session).returns.list_page(dict(request.query_params))


@router.get("/returns/{return_id}", summary="销售退货单详情")
async def return_detail(return_id: int, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await SalesService(session).returns.detail(return_id)


@router.post("/returns", summary="新建销售退货单")
async def return_create(payload: dict, session: AsyncSession = Depends(get_db),
                        ctx=Depends(require_all("sales:return"))):
    result = await SalesService(session).returns.create(payload)
    await session.commit()
    return result


@router.post("/returns/{return_id}/audit", summary="审核销售退货单（入库）")
async def return_audit(return_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(audit)):
    result = await SalesService(session).returns.audit(return_id)
    await session.commit()
    return result


@router.delete("/returns/{return_id}", summary="删除销售退货单")
async def return_delete(return_id: int, session: AsyncSession = Depends(get_db),
                        ctx=Depends(require_all("sales:delete"))):
    result = await SalesService(session).returns.delete(return_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 销售明细
@router.get("/items", summary="销售明细（订单行级）列表")
async def item_list(request: Request, session: AsyncSession = Depends(get_db),
                    ctx=Depends(view)):
    return await SalesService(session).orders.items_page(dict(request.query_params))


@router.post("/items/{so_line_id}/close", summary="关闭销售明细行")
async def item_close(so_line_id: int, session: AsyncSession = Depends(get_db),
                     ctx=Depends(edit)):
    result = await SalesService(session).orders.close_line(so_line_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 信用额度
@router.get("/orders/{order_id}/credit", summary="销售订单信用额度视图")
async def order_credit(order_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await SalesService(session).orders.credit(order_id)


@router.post("/orders/{order_id}/generate-work-orders", summary="按订单生成生产工单")
async def order_generate_work_orders(order_id: int, payload: dict | None = None,
                                     session: AsyncSession = Depends(get_db),
                                     ctx=Depends(create)):
    from app.services.sales_fulfillment_service import SalesFulfillmentService

    orders = SalesService(session).orders
    detail = await orders.detail(order_id)
    line_ids = [int(line["id"]) for line in detail.get("lines", []) if float(line.get("remainQty") or 0) > 0]
    if not line_ids:
        raise AppError(ErrorCode.VALIDATION, "该订单没有需要生产的剩余明细")
    result = await SalesFulfillmentService(session).arrange_batch({"soLineIds": line_ids})
    await session.commit()
    return result


@router.post("/orders/{order_id}/reject", summary="驳回销售订单")
async def order_reject(order_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db), ctx=Depends(audit)):
    result = await SalesService(session).orders.reject(order_id, payload or {})
    await session.commit()
    return result


# ------------------------------------------------------------------ 履约助手
@router.get("/fulfillment", summary="履约助手列表")
async def fulfillment_list(request: Request, session: AsyncSession = Depends(get_db),
                           ctx=Depends(view)):
    from app.services.sales_fulfillment_service import SalesFulfillmentService

    return await SalesFulfillmentService(session).page(dict(request.query_params))


@router.get("/fulfillment/summary", summary="履约风险总览")
async def fulfillment_summary(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    from app.services.sales_fulfillment_service import SalesFulfillmentService

    return await SalesFulfillmentService(session).summary()


@router.post("/fulfillment/arrange-batch", summary="批量安排生产")
async def fulfillment_arrange_batch(payload: dict | None = None,
                                    session: AsyncSession = Depends(get_db),
                                    ctx=Depends(create)):
    from app.services.sales_fulfillment_service import SalesFulfillmentService

    result = await SalesFulfillmentService(session).arrange_batch(payload or {})
    await session.commit()
    return result


@router.get("/fulfillment/{so_line_id}/requirement", summary="需求测算")
async def fulfillment_requirement(so_line_id: int, session: AsyncSession = Depends(get_db),
                                  ctx=Depends(view)):
    from app.services.sales_fulfillment_service import SalesFulfillmentService

    return await SalesFulfillmentService(session).requirement(so_line_id)


@router.post("/fulfillment/{so_line_id}/arrange", summary="安排生产")
async def fulfillment_arrange(so_line_id: int, payload: dict | None = None,
                              session: AsyncSession = Depends(get_db),
                              ctx=Depends(create)):
    from app.services.sales_fulfillment_service import SalesFulfillmentService

    result = await SalesFulfillmentService(session).arrange(so_line_id, payload or {})
    await session.commit()
    return result


@router.get("/fulfillment/{so_line_id}/kitting", summary="齐套计算")
async def fulfillment_kitting(so_line_id: int, session: AsyncSession = Depends(get_db),
                              ctx=Depends(view)):
    from app.services.sales_fulfillment_service import SalesFulfillmentService

    return await SalesFulfillmentService(session).kitting(so_line_id)


# ------------------------------------------------------------------ 发货单可退明细
@router.get("/shipments/{shipment_id}/returnable", summary="发货单可退明细")
async def shipment_returnable(shipment_id: int, session: AsyncSession = Depends(get_db),
                              ctx=Depends(view)):
    return await SalesService(session).returns.returnable_lines(shipment_id)


# ------------------------------------------------------------------ 销售价目表
@router.get("/price-lists/effective", summary="销售价目表列表")
async def price_list_effective(request: Request, session: AsyncSession = Depends(get_db),
                               ctx=Depends(view)):
    params = dict(request.query_params)
    params.setdefault("type", "SALES")
    return await PriceListService(session).list_page(params)


@router.get("/price-lists/{price_list_id}/lines", summary="价目表明细")
async def price_list_lines(price_list_id: int, session: AsyncSession = Depends(get_db),
                           ctx=Depends(view)):
    return await PriceListService(session).detail(price_list_id)
