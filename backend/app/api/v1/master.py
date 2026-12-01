"""基础资料接口：单位、产品、BOM、工序、工艺路线、客户、供应商、员工等。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.crud_router import build_crud_router
from app.api.deps import current_ctx, get_db, require_any
from app.api.envelope import EnvelopeRoute
from app.core.context import RequestContext
from app.services.master_service import (
    BomService,
    CustomerService,
    DefectItemService,
    DeviceService,
    EmployeeService,
    LocationService,
    MasterDataService,
    PaySchemeService,
    PriceConfigService,
    PriceListService,
    ProcessService,
    ProductService,
    ProductUnitService,
    RouteService,
    SopDocService,
    SupplierService,
    UnitService,
    WarehouseService,
)

router = APIRouter(route_class=EnvelopeRoute)

RESOURCES = [
    ("/units", UnitService, "单位"),
    ("/boms", BomService, "BOM"),
    ("/processes", ProcessService, "工序"),
    ("/routes", RouteService, "工艺路线"),
    ("/defect-items", DefectItemService, "不良项"),
    ("/warehouses", WarehouseService, "仓库"),
    ("/locations", LocationService, "库位"),
    ("/customers", CustomerService, "客户"),
    ("/suppliers", SupplierService, "供应商"),
    ("/employees", EmployeeService, "员工"),
    ("/pay-schemes", PaySchemeService, "计件方案"),
    ("/price-configs", PriceConfigService, "计价配置"),
    ("/price-lists", PriceListService, "价目表"),
    ("/sop-docs", SopDocService, "SOP 文档"),
    ("/devices", DeviceService, "设备"),
]

def _pay_scheme_extra(api: APIRouter) -> None:
    @api.get("/{scheme_id}/simulate", summary="计价方案试算")
    async def simulate(
        scheme_id: int,
        request: Request,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(require_any("master:view")),
    ):
        return await PaySchemeService(session).simulate(
            scheme_id, dict(request.query_params)
        )


def _product_extra(api: APIRouter) -> None:
    @api.get("/by-code/{code}", summary="按编码查产品")
    async def by_code(
        code: str,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(require_any("master:view")),
    ):
        return await MasterDataService(session).product_by_code(code)

    @api.get("/{product_id}/units", summary="产品单位换算表")
    async def product_units(
        product_id: int,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(require_any("master:view")),
    ):
        return await ProductUnitService(session).list_for_product(product_id)

    @api.put("/{product_id}/units", summary="保存产品单位换算表")
    async def save_product_units(
        product_id: int,
        payload: dict,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(require_any("master:update")),
    ):
        rows = payload.get("rows") or payload.get("units") or []
        result = await ProductUnitService(session).replace_for_product(product_id, rows)
        await session.commit()
        return result


def _unit_extra(api: APIRouter) -> None:
    @api.get("/{unit_id}/usage", summary="单位引用情况")
    async def unit_usage(
        unit_id: int,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(require_any("master:view")),
    ):
        return await UnitService(session).usage(unit_id)


router.include_router(build_crud_router(
    service_cls=ProductService, prefix="/products", tags=["基础资料-产品"],
    perm="master", summary_name="产品", extra=_product_extra,
))

def _device_extra(api: APIRouter) -> None:
    """设备执行层：台账、稼动率、保养、点检、日报。"""

    def ops(session: AsyncSession):
        from app.services.device_service import DeviceOpsService

        return DeviceOpsService(session)

    maintain = require_any("device:maintain", "master:update")
    report = require_any("device:report", "device:maintain", "master:update")

    @api.get("/meta", summary="设备字典")
    async def device_meta(session: AsyncSession = Depends(get_db),
                          ctx: RequestContext = Depends(require_any("master:view"))):
        return ops(session).meta()

    @api.get("/ledger", summary="设备台账")
    async def device_ledger(request: Request, session: AsyncSession = Depends(get_db),
                            ctx: RequestContext = Depends(require_any("master:view"))):
        return await ops(session).ledger(dict(request.query_params))

    @api.get("/maintenance/due", summary="保养到期提醒")
    async def maintenance_due(days: int = 7, limit: int = 100,
                              session: AsyncSession = Depends(get_db),
                              ctx: RequestContext = Depends(require_any("master:view"))):
        return await ops(session).maintenance_due(days=days, limit=limit)

    @api.get("/{device_id}/utilization", summary="设备稼动率")
    async def device_utilization(device_id: int, days: int = 7,
                                 session: AsyncSession = Depends(get_db),
                                 ctx: RequestContext = Depends(require_any("master:view"))):
        return await ops(session).utilization(device_id, days=days)

    @api.get("/{device_id}/overview", summary="设备详情（含稼动率趋势）")
    async def device_overview(device_id: int, days: int = 7,
                              session: AsyncSession = Depends(get_db),
                              ctx: RequestContext = Depends(require_any("master:view"))):
        return await ops(session).detail(device_id, days=days)

    @api.post("/{device_id}/maintain", summary="登记保养")
    async def device_maintain(device_id: int, payload: dict,
                              session: AsyncSession = Depends(get_db),
                              ctx: RequestContext = Depends(maintain)):
        result = await ops(session).maintain(device_id, payload)
        await session.commit()
        return result

    @api.post("/{device_id}/spot-check", summary="设备点检")
    async def device_spot_check(device_id: int, payload: dict,
                                session: AsyncSession = Depends(get_db),
                                ctx: RequestContext = Depends(report)):
        result = await ops(session).spot_check(device_id, payload)
        await session.commit()
        return result

    @api.get("/{device_id}/checks", summary="点检记录")
    async def device_checks(device_id: int, limit: int = 50,
                            session: AsyncSession = Depends(get_db),
                            ctx: RequestContext = Depends(require_any("master:view"))):
        return await ops(session).check_history(device_id, limit=limit)

    @api.post("/{device_id}/daily-report", summary="设备日报")
    async def device_daily_report(device_id: int, payload: dict,
                                  session: AsyncSession = Depends(get_db),
                                  ctx: RequestContext = Depends(report)):
        result = await ops(session).daily_report(device_id, payload)
        await session.commit()
        return result


def _sop_extra(api: APIRouter) -> None:
    def svc(session: AsyncSession):
        from app.services.sop_service import SopService

        return SopService(session)

    @api.get("/resolve", summary="定位生效 SOP")
    async def sop_resolve(processId: int | None = None, productId: int | None = None,
                          session: AsyncSession = Depends(get_db),
                          ctx: RequestContext = Depends(require_any("master:view"))):
        return await svc(session).resolve(process_id=processId, product_id=productId)

    @api.get("/{doc_id}/versions", summary="SOP 版本链")
    async def sop_versions(doc_id: int, session: AsyncSession = Depends(get_db),
                           ctx: RequestContext = Depends(require_any("master:view"))):
        return await svc(session).versions(doc_id)

    @api.post("/{doc_id}/versions", summary="发布 SOP 新版本")
    async def sop_new_version(doc_id: int, payload: dict,
                              session: AsyncSession = Depends(get_db),
                              ctx: RequestContext = Depends(
                                  require_any("master:update", "quality:sop"))):
        result = await svc(session).create_version(doc_id, payload)
        await session.commit()
        return result


_EXTRAS = {
    "/units": _unit_extra,
    "/pay-schemes": _pay_scheme_extra,
    "/devices": _device_extra,
    "/sop-docs": _sop_extra,
}

for prefix, service_cls, label in RESOURCES:
    router.include_router(build_crud_router(
        service_cls=service_cls, prefix=prefix, tags=[f"基础资料-{label}"],
        perm="master", summary_name=label, extra=_EXTRAS.get(prefix),
    ))


# ------------------------------------------------------------------ 聚合查询
@router.get("/options/{entity}", tags=["基础资料-选项"], summary="通用下拉选项")
async def options(
    entity: str,
    keyword: str | None = None,
    limit: int = 50,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(require_any("master:view")),
):
    return await MasterDataService(session).options(entity, keyword, limit)
