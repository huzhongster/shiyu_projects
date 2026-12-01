"""开放平台业务接口（IF-09~IF-20）：挂在 ``/open/v1``，独立于站内 ``/api/v1``。

鉴权：``Bearer`` 令牌（``POST /auth/token`` 换取）或 HMAC 头签名，
见 ``OpenPlatformService.authenticate``。每个接口再声明所需 ``scope``。

写接口幂等（IF-16）：请求体必须带 ``externalId``，命中直接返回首次结果。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, open_app_of, require_scope
from app.api.envelope import EnvelopeRoute
from app.core.errors import AppError, ErrorCode
from app.services.finance_service import FinanceInvoiceService
from app.services.master_service import MasterDataService, ProductService
from app.services.open_platform_service import OpenPlatformService
from app.services.purchase_service import PurchaseOrderService
from app.services.quality_service import QualityService
from app.services.sales_service import SalesOrderService
from app.services.stock_service import StockService
from app.services.trace_service import TraceService
from app.services.work_order_service import WorkOrderService
from app.services.work_report_service import WorkReportService

router = APIRouter(prefix="/open/v1", tags=["开放平台"], route_class=EnvelopeRoute)


# --------------------------------------------------------------------- auth
@router.post("/auth/token", summary="获取访问令牌（appKey + appSecret）")
async def auth_token(payload: dict, request: Request,
                     session: AsyncSession = Depends(get_db)):
    service = OpenPlatformService(session)
    result = await service.issue_token(payload)
    await session.commit()
    return result


@router.get("/meta", summary="能力声明（scopes / 事件 / 签名说明）")
async def meta(ctx=Depends(require_scope())):
    return OpenPlatformService.meta()


# --------------------------------------------------------------- products
@router.get("/materials", summary="产品（物料）列表")
async def materials(request: Request, session: AsyncSession = Depends(get_db),
                    ctx=Depends(require_scope("product:read", "*"))):
    result = await ProductService(session).list_page(dict(request.query_params))
    return result


@router.get("/materials/{code}", summary="按编码查询产品")
async def material_by_code(code: str, session: AsyncSession = Depends(get_db),
                           ctx=Depends(require_scope("product:read", "*"))):
    return await MasterDataService(session).product_by_code(code)


@router.get("/boms/{material_code}", summary="按物料编码查询默认 BOM")
async def bom_of(material_code: str, session: AsyncSession = Depends(get_db),
                 ctx=Depends(require_scope("product:read", "*"))):
    from app.repositories.master_repo import BomRepo, ProductRepo
    from app.schemas.serializer import serialize_list, serialize_row

    product_repo = ProductRepo(session)
    product = await product_repo.by_code(material_code)
    if product is None:
        raise AppError(ErrorCode.NOT_FOUND, "物料不存在",
                       detail={"materialCode": material_code})
    bom_repo = BomRepo(session)
    bom = await bom_repo.default_for(product.id)
    if bom is None:
        raise AppError(ErrorCode.NOT_FOUND, "该物料没有默认 BOM",
                       detail={"materialCode": material_code})
    data = serialize_row(bom)
    lines = serialize_list(await bom_repo.lines(bom.id))
    child_ids = [line.get("materialId") for line in lines if line.get("materialId")]
    children: dict = {}
    if child_ids:
        from sqlalchemy import select

        from app.models.master import Product as ProductModel

        stmt = select(ProductModel).where(
            ProductModel.tenant_id == product.tenant_id,
            ProductModel.id.in_([int(v) for v in child_ids]),
        )
        children = {row.id: row for row in (await session.execute(stmt)).scalars().all()}
    for line in lines:
        child = children.get(line.get("materialId"))
        if child is not None:
            line["materialName"] = child.name
            line["materialSpec"] = child.spec
            line["unitName"] = child.unit_name
    data["lines"] = lines
    return data


# -------------------------------------------------------------- inventory
@router.get("/inventory", summary="库存结存查询")
async def inventory(request: Request, session: AsyncSession = Depends(get_db),
                    ctx=Depends(require_scope("inventory:read", "*"))):
    return await StockService(session).balance_page(dict(request.query_params))


@router.get("/inventory/batches/{batch_no}", summary="按批次号查询库存")
async def inventory_batch(batch_no: str, session: AsyncSession = Depends(get_db),
                          ctx=Depends(require_scope("inventory:read", "*"))):
    return await TraceService(session).timeline(batch_no)


# ------------------------------------------------------------ sales orders
@router.get("/sales-orders", summary="销售订单列表")
async def sales_orders(request: Request, session: AsyncSession = Depends(get_db),
                       ctx=Depends(require_scope("order:read", "*"))):
    return await SalesOrderService(session).list_page(dict(request.query_params))


@router.get("/sales-orders/{so_no}", summary="按订单号查询销售订单")
async def sales_order_by_no(so_no: str, session: AsyncSession = Depends(get_db),
                            ctx=Depends(require_scope("order:read", "*"))):
    from app.repositories.trade_repo import SalesOrderRepo

    order = await SalesOrderRepo(session).find_one(so_no=so_no)
    if order is None:
        raise AppError(ErrorCode.NOT_FOUND, "销售订单不存在", detail={"soNo": so_no})
    return await SalesOrderService(session).detail(order.id)


@router.post("/sales-orders", summary="创建销售订单（幂等）")
async def create_sales_order(payload: dict, request: Request,
                             session: AsyncSession = Depends(get_db),
                             ctx=Depends(require_scope("order:write", "*"))):
    open_service = OpenPlatformService(session)
    cached = await open_service.cached_response(payload.get("externalId"),
                                                _app_id(request))
    if cached is not None:
        return cached
    open_service.require_external_id(payload)
    result = await SalesOrderService(session).create(payload)
    await open_service.remember_response(
        payload["externalId"], _app_id(request),
        method="POST", path="/open/v1/sales-orders",
        status_code=200, response={"soNo": result.get("soNo"), "id": result.get("id")},
    )
    await session.commit()
    return result


# ------------------------------------------------------------ work orders
@router.get("/work-orders", summary="生产工单列表")
async def work_orders(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(require_scope("workorder:read", "*"))):
    return await WorkOrderService(session).list_page(dict(request.query_params))


@router.post("/work-orders", summary="创建生产工单（幂等）")
async def create_work_order(payload: dict, request: Request,
                            session: AsyncSession = Depends(get_db),
                            ctx=Depends(require_scope("workorder:write", "*"))):
    open_service = OpenPlatformService(session)
    cached = await open_service.cached_response(payload.get("externalId"),
                                                _app_id(request))
    if cached is not None:
        return cached
    open_service.require_external_id(payload)
    result = await WorkOrderService(session).create(payload)
    await open_service.remember_response(
        payload["externalId"], _app_id(request),
        method="POST", path="/open/v1/work-orders",
        status_code=200, response={"woNo": result.get("woNo"), "id": result.get("id")},
    )
    await session.commit()
    return result


@router.get("/work-orders/{wo_no}", summary="按工单号查询工单")
async def work_order_by_no(wo_no: str, session: AsyncSession = Depends(get_db),
                           ctx=Depends(require_scope("workorder:read", "*"))):
    from app.repositories.production_repo import WorkOrderRepo

    wo = await WorkOrderRepo(session).by_no(wo_no)
    if wo is None:
        raise AppError(ErrorCode.NOT_FOUND, "工单不存在", detail={"woNo": wo_no})
    return await WorkOrderService(session).detail(wo.id)


@router.get("/work-orders/{wo_no}/progress", summary="工单进度")
async def work_order_progress(wo_no: str, session: AsyncSession = Depends(get_db),
                              ctx=Depends(require_scope("workorder:read", "*"))):
    from app.repositories.production_repo import WorkOrderRepo

    wo = await WorkOrderRepo(session).by_no(wo_no)
    if wo is None:
        raise AppError(ErrorCode.NOT_FOUND, "工单不存在", detail={"woNo": wo_no})
    data = await WorkOrderService(session).progress(wo.id)
    data.setdefault("woNo", wo.wo_no)
    return data


# ------------------------------------------------------------- work report
@router.post("/reports/production", summary="生产报工回传（幂等）")
async def create_report(payload: dict, request: Request,
                        session: AsyncSession = Depends(get_db),
                        ctx=Depends(require_scope("report:write", "*"))):
    open_service = OpenPlatformService(session)
    cached = await open_service.cached_response(payload.get("externalId"),
                                                _app_id(request))
    if cached is not None:
        return cached
    open_service.require_external_id(payload)
    report_payload = dict(payload)
    report_payload.setdefault("clientUuid", payload.get("externalId"))
    result = await WorkReportService(session).create(report_payload)
    await open_service.remember_response(
        payload["externalId"], _app_id(request),
        method="POST", path="/open/v1/reports/production",
        status_code=200,
        response={"reportNo": result.get("reportNo"), "id": result.get("id")},
    )
    await session.commit()
    return result


# -------------------------------------------------------------- quality
@router.post("/quality/inspections", summary="质检结果回传（幂等）")
async def create_inspection(payload: dict, request: Request,
                            session: AsyncSession = Depends(get_db),
                            ctx=Depends(require_scope("quality:write", "*"))):
    open_service = OpenPlatformService(session)
    cached = await open_service.cached_response(payload.get("externalId"),
                                                _app_id(request))
    if cached is not None:
        return cached
    open_service.require_external_id(payload)
    result = await QualityService(session).create_inspection(payload)
    await open_service.remember_response(
        payload["externalId"], _app_id(request),
        method="POST", path="/open/v1/quality/inspections",
        status_code=200,
        response={"insNo": result.get("insNo"), "id": result.get("id")},
    )
    await session.commit()
    return result


# ------------------------------------------------------------------ trace
@router.get("/trace/{batch_no}", summary="批次追溯（正向/反向）")
async def trace(batch_no: str, request: Request,
                session: AsyncSession = Depends(get_db),
                ctx=Depends(require_scope("trace:read", "*"))):
    direction = request.query_params.get("direction") or "BACKWARD"
    return await TraceService(session).timeline(batch_no, direction=direction)


# --------------------------------------------------------------- purchase
@router.post("/purchase-orders", summary="创建采购订单（幂等）")
async def create_purchase_order(payload: dict, request: Request,
                                session: AsyncSession = Depends(get_db),
                                ctx=Depends(require_scope("purchase:write", "*"))):
    open_service = OpenPlatformService(session)
    cached = await open_service.cached_response(payload.get("externalId"),
                                                _app_id(request))
    if cached is not None:
        return cached
    open_service.require_external_id(payload)
    result = await PurchaseOrderService(session).create(payload)
    await open_service.remember_response(
        payload["externalId"], _app_id(request),
        method="POST", path="/open/v1/purchase-orders",
        status_code=200, response={"poNo": result.get("poNo"), "id": result.get("id")},
    )
    await session.commit()
    return result


# ------------------------------------------------------------- receivable
@router.get("/receivables", summary="应收账款查询")
async def receivables(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(require_scope("finance:read", "*"))):
    return await FinanceInvoiceService(session, direction="AR").page(
        dict(request.query_params)
    )


def _app_id(request: Request) -> int | None:
    app = open_app_of(request)
    return getattr(app, "id", None)


__all__ = ["router"]
