"""报价链接口（SM-005~014 / AI-023~028）。

路由约定：**静态路径必须写在 ``/{quote_id}`` 之前**，否则 ``/stats``、
``/expire-scan`` 会被当成主键解析而报 422。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ensure_perms, get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.ai_quote_service import AiQuoteService
from app.services.pricing_service import PricingService
from app.services.quotation_service import QuotationService, status_label

router = APIRouter(prefix="/sales/quotations", tags=["报价"], route_class=EnvelopeRoute)

view = require_any("sales:view", "sales:quote")
quote = require_all("sales:quote")
approve = require_all("sales:quote-approve")
adjust = require_all("sales:quote-adjust")
convert = require_all("sales:quote-convert")


# ============================================================ 静态路径（必须前置）
@router.get("", summary="报价单列表")
async def quote_list(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await QuotationService(session).list_page(dict(request.query_params))


@router.get("/stats", summary="报价 KPI")
async def quote_stats(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await QuotationService(session).stats(dict(request.query_params))


@router.post("/preview", summary="报价试算（不落库）")
async def quote_preview(payload: dict, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await QuotationService(session).quote_preview(payload)


@router.post("/expire-scan", summary="批量标记过期报价")
async def quote_expire_scan(payload: dict | None = None, session: AsyncSession = Depends(get_db),
                            ctx=Depends(quote)):
    result = await QuotationService(session).expire_scan(payload)
    await session.commit()
    return result


@router.get("/price-history", summary="历史成交价")
async def price_history(request: Request, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    params = dict(request.query_params)
    product_id = int(params.get("productId") or 0)
    customer_id = params.get("customerId")
    limit = int(params.get("limit") or 10)
    return await PricingService(session).history_prices(
        product_id,
        customer_id=int(customer_id) if customer_id else None,
        limit=limit,
    )


@router.post("/price-lookup", summary="按价目表取价")
async def price_lookup(payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await PricingService(session).resolve_price(
        product_id=int(payload.get("productId") or 0),
        customer_id=int(payload["customerId"]) if payload.get("customerId") else None,
        qty=payload.get("qty", 1),
        price_list_id=int(payload["priceListId"]) if payload.get("priceListId") else None,
        currency=payload.get("currency"),
    )


@router.post("/ai/explain", summary="AI 报价解释")
async def ai_explain(payload: dict, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    result = await AiQuoteService(session).explain(payload)
    await session.commit()
    return result


@router.post("/ai/parse-inquiry", summary="AI 询价单识别")
async def ai_parse_inquiry(payload: dict, session: AsyncSession = Depends(get_db),
                           ctx=Depends(quote)):
    return await AiQuoteService(session).parse_inquiry(payload)


@router.get("/ai/similar-products", summary="相似产品推荐")
async def ai_similar_products(request: Request, session: AsyncSession = Depends(get_db),
                              ctx=Depends(view)):
    params = dict(request.query_params)
    payload = {
        "keyword": params.get("keyword") or params.get("q"),
        "productId": params.get("productId"),
        "category": params.get("category"),
        "customerId": params.get("customerId"),
        "limit": params.get("limit"),
    }
    return await AiQuoteService(session).similar_products(payload)


# ============================================================ 单据
@router.get("/{quote_id}", summary="报价单详情")
async def quote_detail(quote_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await QuotationService(session).detail(quote_id)


@router.post("", summary="新建报价单")
async def quote_create(payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(quote)):
    result = await QuotationService(session).create(payload)
    await session.commit()
    return result


@router.put("/{quote_id}", summary="修改报价单")
async def quote_update(quote_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(quote)):
    result = await QuotationService(session).update(quote_id, payload)
    await session.commit()
    return result


@router.delete("/{quote_id}", summary="删除报价单")
async def quote_delete(quote_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(quote)):
    result = await QuotationService(session).delete(quote_id)
    await session.commit()
    return result


@router.post("/{quote_id}/recalculate", summary="重算报价成本")
async def quote_recalculate(quote_id: int, payload: dict | None = None,
                            session: AsyncSession = Depends(get_db), ctx=Depends(quote)):
    result = await QuotationService(session).recalculate(quote_id, payload)
    await session.commit()
    return result


@router.get("/{quote_id}/advice", summary="报价价格建议")
async def quote_advice(quote_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await QuotationService(session).price_advice(quote_id)


@router.post("/{quote_id}/submit", summary="提交报价单")
async def quote_submit(quote_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db), ctx=Depends(quote)):
    force = bool((payload or {}).get("force"))
    if force:
        await ensure_perms(ctx, "sales:quote-approve")
    result = await QuotationService(session).submit(quote_id, payload)
    await session.commit()
    return result


@router.post("/{quote_id}/audit", summary="审核报价单")
async def quote_audit(quote_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(approve)):
    result = await QuotationService(session).audit(quote_id)
    await session.commit()
    return result


@router.post("/{quote_id}/reject", summary="驳回报价单")
async def quote_reject(quote_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db), ctx=Depends(approve)):
    result = await QuotationService(session).reject(quote_id, payload or {})
    await session.commit()
    return result


@router.post("/{quote_id}/cancel", summary="取消报价单")
async def quote_cancel(quote_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db), ctx=Depends(quote)):
    result = await QuotationService(session).cancel(quote_id, payload or {})
    await session.commit()
    return result


@router.post("/{quote_id}/expire", summary="标记报价过期")
async def quote_expire(quote_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(quote)):
    result = await QuotationService(session).expire(quote_id)
    await session.commit()
    return result


@router.post("/{quote_id}/adjust-price", summary="报价调价")
async def quote_adjust_price(quote_id: int, payload: dict,
                             session: AsyncSession = Depends(get_db), ctx=Depends(adjust)):
    result = await QuotationService(session).adjust_price(quote_id, payload)
    await session.commit()
    return result


@router.get("/{quote_id}/versions", summary="报价版本链")
async def quote_versions(quote_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await QuotationService(session).versions(quote_id)


@router.post("/{quote_id}/new-version", summary="生成新版本报价")
async def quote_new_version(quote_id: int, payload: dict | None = None,
                            session: AsyncSession = Depends(get_db), ctx=Depends(quote)):
    result = await QuotationService(session).new_version(quote_id, payload)
    await session.commit()
    return result


@router.post("/{quote_id}/mark-final", summary="标记为终版")
async def quote_mark_final(quote_id: int, session: AsyncSession = Depends(get_db),
                           ctx=Depends(quote)):
    result = await QuotationService(session).mark_final(quote_id)
    await session.commit()
    return result


@router.post("/{quote_id}/convert", summary="报价转销售订单")
async def quote_convert(quote_id: int, payload: dict | None = None,
                        session: AsyncSession = Depends(get_db), ctx=Depends(convert)):
    result = await QuotationService(session).convert_to_order(quote_id, payload or {})
    await session.commit()
    return result


@router.get("/{quote_id}/print", summary="报价单打印数据")
async def quote_print(quote_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    data = await QuotationService(session).detail(quote_id)
    return {
        "header": {
            "quoteNo": data.get("quoteNo"),
            "inquiryNo": data.get("inquiryNo"),
            "customerName": data.get("customerName"),
            "statusLabel": status_label(data.get("status")),
            "validFrom": data.get("validFrom"),
            "validUntil": data.get("validUntil"),
            "currency": data.get("currency"),
            "taxRate": data.get("taxRate"),
            "versionNo": data.get("versionNo"),
            "applicantName": data.get("applicantName"),
            "auditedAt": data.get("auditedAt"),
            "note": data.get("note"),
        },
        "lines": [
            {
                "seq": line.get("seq"),
                "productCode": line.get("productCode"),
                "productName": line.get("productName"),
                "spec": line.get("spec"),
                "qty": line.get("qty"),
                "unitName": line.get("unitName"),
                "price": line.get("price"),
                "amount": line.get("amount"),
                "remark": line.get("remark"),
            }
            for line in (data.get("lines") or [])
        ],
        "totals": {
            "totalQty": data.get("totalQty"),
            "totalAmount": data.get("totalAmount"),
            "amountExTax": data.get("amountExTax"),
            "taxAmount": data.get("taxAmount"),
        },
        "footer": {"note": data.get("note")},
    }


__all__ = ["router"]
