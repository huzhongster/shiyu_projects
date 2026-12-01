"""库存接口：出入库、调拨、盘点、批次与库存追溯。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.batch_service import BatchService
from app.services.inventory_analysis_service import InventoryAnalysisService
from app.services.stock_service import StockService

router = APIRouter(prefix="/stock", tags=["库存"], route_class=EnvelopeRoute)

view = require_any("stock:view")
write = require_all("stock:create")
confirm = require_all("stock:confirm")


def _svc(session: AsyncSession) -> StockService:
    return StockService(session)


def _batch_svc(session: AsyncSession) -> BatchService:
    return BatchService(session)


def _analysis_svc(session: AsyncSession) -> InventoryAnalysisService:
    return InventoryAnalysisService(session)


@router.get("/orders", summary="出入库单列表")
async def list_orders(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await _svc(session).list_page(dict(request.query_params))


@router.get("/orders/{order_id}", summary="出入库单详情")
async def order_detail(order_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await _svc(session).detail(order_id)


@router.post("/orders", summary="新建出入库单")
async def create_order(request: Request, payload: dict,
                       session: AsyncSession = Depends(get_db), ctx=Depends(write)):
    auto_confirm = str(request.query_params.get("confirm") or "").lower() in ("1", "true", "yes")
    result = await _svc(session).create(payload, confirm=auto_confirm)
    await session.commit()
    return result


@router.put("/orders/{order_id}", summary="修改草稿出入库单")
async def update_order(order_id: int, payload: dict,
                       session: AsyncSession = Depends(get_db), ctx=Depends(write)):
    result = await _svc(session).update_draft(order_id, payload)
    await session.commit()
    return result


@router.delete("/orders/{order_id}", summary="删除草稿出入库单")
async def delete_order(order_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(write)):
    result = await _svc(session).delete_draft(order_id)
    await session.commit()
    return result


@router.post("/orders/{order_id}/confirm", summary="确认出入库")
async def confirm_order(order_id: int, session: AsyncSession = Depends(get_db),
                        ctx=Depends(confirm)):
    result = await _svc(session).confirm(order_id)
    await session.commit()
    return result


@router.post("/orders/{order_id}/void", summary="作废出入库单")
async def void_order(order_id: int, payload: dict | None = None,
                     session: AsyncSession = Depends(get_db),
                     ctx=Depends(require_all("stock:void"))):
    result = await _svc(session).void(order_id, payload or {})
    await session.commit()
    return result


@router.get("/balances", summary="库存余额")
async def balances(request: Request, session: AsyncSession = Depends(get_db),
                   ctx=Depends(view)):
    return await _svc(session).balance_page(dict(request.query_params))


@router.get("/balances/product/{product_id}", summary="某物料的库存分布")
async def balances_of_product(product_id: int, session: AsyncSession = Depends(get_db),
                              ctx=Depends(view)):
    return await _svc(session).balances_of_product(product_id)


@router.get("/transactions", summary="库存流水")
async def transactions(request: Request, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await _svc(session).txn_page(dict(request.query_params))


@router.get("/transactions/identity", summary="库存账实恒等式校验")
async def txn_identity(request: Request, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await _svc(session).txn_identity(dict(request.query_params))


@router.get("/overview", summary="库存总览 KPI")
async def overview(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).overview(dict(request.query_params))


@router.get("/summary", summary="库存汇总")
async def summary(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).summary(dict(request.query_params))


@router.get("/alerts", summary="库存预警")
async def alerts(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).alerts_page(dict(request.query_params))


@router.post("/alerts/handle-batch", summary="批量处理预警")
async def handle_alerts_batch(payload: dict | None = None,
                              session: AsyncSession = Depends(get_db), ctx=Depends(write)):
    result = await _svc(session).handle_alerts_batch(payload or {})
    await session.commit()
    return result


@router.post("/alerts/{alert_id}/handle", summary="处理预警")
async def handle_alert(alert_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db), ctx=Depends(write)):
    result = await _svc(session).handle_alert(alert_id, payload or {})
    await session.commit()
    return result


@router.get("/kitting/{wo_id}", summary="工单齐套检查")
async def kitting(wo_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).kitting(wo_id)


@router.post("/kitting", summary="齐套计算")
async def kitting_calc(payload: dict | None = None, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await _svc(session).kitting_calc(payload or {})


@router.get("/trace", summary="库存追溯")
async def trace(productId: int | None = None, batchNo: str | None = None,
                serialNo: str | None = None, direction: str = "BACKWARD",
                product_id: int | None = None, session: AsyncSession = Depends(get_db),
                ctx=Depends(require_any("stock:view", "quality:trace"))):
    # 查询参数兼容 camelCase（契约）与 snake_case（内部调用）
    resolved = productId if productId is not None else product_id
    if resolved is None:
        from app.core.errors import AppError, ErrorCode

        raise AppError(ErrorCode.MISSING_PARAM, "缺少必填参数", detail={"field": "productId"})
    return await _svc(session).trace(
        product_id=int(resolved), batch_no=batchNo, serial_no=serialNo, direction=direction
    )


# ------------------------------------------------------------------ 盘点
@router.get("/stocktakes", summary="盘点单列表")
async def stocktake_page(request: Request, session: AsyncSession = Depends(get_db),
                         ctx=Depends(view)):
    return await _svc(session).stocktake_page(dict(request.query_params))


@router.post("/stocktakes", summary="新建盘点单")
async def create_stocktake(payload: dict, session: AsyncSession = Depends(get_db),
                           ctx=Depends(require_all("stock:stocktake"))):
    result = await _svc(session).create_stocktake(payload)
    await session.commit()
    return result


@router.get("/stocktakes/{stocktake_id}", summary="盘点单详情")
async def stocktake_detail(stocktake_id: int, session: AsyncSession = Depends(get_db),
                           ctx=Depends(view)):
    return await _svc(session).stocktake_detail(stocktake_id)


@router.put("/stocktakes/{stocktake_id}/counts", summary="录入盘点数量")
async def save_counts(stocktake_id: int, payload: dict,
                      session: AsyncSession = Depends(get_db),
                      ctx=Depends(require_all("stock:stocktake"))):
    result = await _svc(session).save_stocktake_counts(stocktake_id, payload)
    await session.commit()
    return result


@router.post("/stocktakes/{stocktake_id}/finish", summary="完成盘点并生成调整")
async def finish_stocktake(stocktake_id: int, payload: dict | None = None,
                           session: AsyncSession = Depends(get_db),
                           ctx=Depends(require_all("stock:stocktake"))):
    result = await _svc(session).finish_stocktake(stocktake_id, payload or {})
    await session.commit()
    return result


@router.post("/stocktakes/{stocktake_id}/cancel", summary="取消盘点单")
async def cancel_stocktake(stocktake_id: int, payload: dict | None = None,
                           session: AsyncSession = Depends(get_db),
                           ctx=Depends(require_all("stock:stocktake"))):
    result = await _svc(session).cancel_stocktake(stocktake_id, payload or {})
    await session.commit()
    return result


# ------------------------------------------------------------------ 批次
@router.get("/batches", summary="批次台账（含效期分级与锁定状态）")
async def batches(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _batch_svc(session).batch_page(dict(request.query_params))


@router.post("/batches/recommend", summary="智能选批试算（FEFO/FIFO）")
async def recommend_batches(payload: dict, session: AsyncSession = Depends(get_db),
                            ctx=Depends(view)):
    return await _batch_svc(session).recommend(payload)


@router.post("/batches/lock", summary="锁定批次")
async def lock_batches(payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(write)):
    result = await _batch_svc(session).lock(payload)
    await session.commit()
    return result


@router.post("/batches/unlock", summary="解锁批次")
async def unlock_batches(payload: dict, session: AsyncSession = Depends(get_db),
                         ctx=Depends(write)):
    result = await _batch_svc(session).unlock(payload)
    await session.commit()
    return result


@router.post("/batches/expiry/scan", summary="效期扫描并按配置自动锁定")
async def scan_expiry(payload: dict | None = None, session: AsyncSession = Depends(get_db),
                      ctx=Depends(write)):
    result = await _batch_svc(session).expiry_scan(payload or {})
    await session.commit()
    return result


@router.post("/batches/confirm", summary="批次信息确认")
async def batch_confirm(payload: dict, session: AsyncSession = Depends(get_db),
                        ctx=Depends(write)):
    result = await _svc(session).batch_confirm(payload)
    await session.commit()
    return result


@router.get("/expiry", summary="效期清单（已过期 / 7 天内 / 15 天内 / 临期 / 正常）")
async def expiry(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _batch_svc(session).expiry_page(dict(request.query_params))


@router.post("/orders/{order_id}/auto-pick", summary="按策略为草稿单据自动选批")
async def auto_pick(order_id: int, payload: dict | None = None,
                    session: AsyncSession = Depends(get_db), ctx=Depends(write)):
    result = await _batch_svc(session).auto_pick(order_id, payload or {})
    await session.commit()
    return result


# ------------------------------------------------------------------ 库存分析
@router.get("/aging", summary="库存账龄分析")
async def aging(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _analysis_svc(session).aging(dict(request.query_params))


@router.get("/slow-moving", summary="呆滞库存")
async def slow_moving(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await _analysis_svc(session).slow_moving(dict(request.query_params))


@router.get("/option-types", summary="出入库类型字典")
async def option_types(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).option_types()
