"""质量接口：不良品记录、返工单、来料/过程检验、批次追溯。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.quality_service import QualityService

router = APIRouter(prefix="/quality", tags=["质量追溯"], route_class=EnvelopeRoute)

view = require_any("quality:view")
create = require_all("quality:create")
handle = require_all("quality:handle")


def _svc(session: AsyncSession) -> QualityService:
    return QualityService(session)


# ------------------------------------------------------------------ 不良品
@router.get("/defects", summary="不良品记录列表")
async def defect_list(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await _svc(session).defect_page(dict(request.query_params))


@router.get("/defects/stats", summary="不良项统计")
async def defect_stats(request: Request, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await _svc(session).defect_stats(dict(request.query_params))


@router.post("/defects", summary="登记不良品")
async def defect_create(payload: dict, session: AsyncSession = Depends(get_db),
                        ctx=Depends(create)):
    result = await _svc(session).create_defect(payload)
    await session.commit()
    return result


# ------------------------------------------------------------------ 元数据
@router.get("/meta", summary="质量模块字典")
async def quality_meta(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).meta()


@router.get("/defects/{defect_id}", summary="不良品详情")
async def defect_detail(defect_id: int, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await _svc(session).defect_detail(defect_id)


@router.put("/defects/{defect_id}", summary="修改不良品记录")
async def defect_update(defect_id: int, payload: dict,
                        session: AsyncSession = Depends(get_db), ctx=Depends(create)):
    result = await _svc(session).update_defect(defect_id, payload)
    await session.commit()
    return result


@router.post("/defects/{defect_id}/void", summary="作废不良品记录")
async def defect_void(defect_id: int, payload: dict | None = None,
                      session: AsyncSession = Depends(get_db),
                      ctx=Depends(require_all("quality:void"))):
    result = await _svc(session).void_defect(defect_id, payload or {})
    await session.commit()
    return result


@router.post("/defects/{defect_id}/handle", summary="处置不良品")
async def defect_handle(defect_id: int, payload: dict,
                        session: AsyncSession = Depends(get_db), ctx=Depends(handle)):
    result = await _svc(session).handle_defect(defect_id, payload)
    await session.commit()
    return result


# ------------------------------------------------------------------ 返工
@router.get("/reworks", summary="返工单列表")
async def rework_list(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await _svc(session).rework_page(dict(request.query_params))


@router.get("/reworks/{rework_id}", summary="返工单详情")
async def rework_detail(rework_id: int, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await _svc(session).rework_detail(rework_id)


@router.post("/reworks/{rework_id}/start", summary="返工开工")
async def rework_start(rework_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(require_all("quality:rework"))):
    result = await _svc(session).start_rework(rework_id)
    await session.commit()
    return result


@router.post("/reworks/{rework_id}/finish", summary="返工完工")
async def rework_finish(rework_id: int, payload: dict,
                        session: AsyncSession = Depends(get_db),
                        ctx=Depends(require_all("quality:rework"))):
    result = await _svc(session).finish_rework(rework_id, payload)
    await session.commit()
    return result


@router.post("/reworks/{rework_id}/scrap", summary="返工报废")
async def rework_scrap(rework_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db),
                       ctx=Depends(require_all("quality:rework"))):
    result = await _svc(session).scrap_rework(rework_id, payload or {})
    await session.commit()
    return result


@router.post("/reworks", summary="创建返工单")
async def rework_create(payload: dict, session: AsyncSession = Depends(get_db),
                        ctx=Depends(require_all("quality:rework"))):
    result = await _svc(session).create_rework(payload)
    await session.commit()
    return result


@router.put("/reworks/{rework_id}", summary="修改返工单")
async def rework_update(rework_id: int, payload: dict,
                        session: AsyncSession = Depends(get_db),
                        ctx=Depends(require_all("quality:rework"))):
    result = await _svc(session).update_rework(rework_id, payload)
    await session.commit()
    return result


@router.post("/reworks/{rework_id}/backfill", summary="返工数据回填报工")
async def rework_backfill(rework_id: int, payload: dict | None = None,
                          session: AsyncSession = Depends(get_db),
                          ctx=Depends(require_all("quality:rework"))):
    result = await _svc(session).backfill_rework(rework_id, payload or {})
    await session.commit()
    return result


# ------------------------------------------------------------------ 检验
@router.get("/inspections", summary="检验单列表")
async def inspection_list(request: Request, session: AsyncSession = Depends(get_db),
                          ctx=Depends(view)):
    return await _svc(session).inspection_page(dict(request.query_params))


@router.post("/inspections", summary="登记检验单")
async def inspection_create(payload: dict, session: AsyncSession = Depends(get_db),
                            ctx=Depends(require_all("quality:inspect"))):
    result = await _svc(session).create_inspection(payload)
    await session.commit()
    return result


@router.get("/inspections/templates", summary="检验模板列表")
async def inspection_templates(request: Request,
                               session: AsyncSession = Depends(get_db),
                               ctx=Depends(view)):
    return await _svc(session).inspection_templates(dict(request.query_params))


@router.get("/inspections/{inspection_id}", summary="检验单详情")
async def inspection_detail(inspection_id: int, session: AsyncSession = Depends(get_db),
                            ctx=Depends(view)):
    return await _svc(session).inspection_detail(inspection_id)


@router.put("/inspections/{inspection_id}", summary="修改检验单")
async def inspection_update(inspection_id: int, payload: dict,
                            session: AsyncSession = Depends(get_db),
                            ctx=Depends(require_all("quality:inspect"))):
    result = await _svc(session).update_inspection(inspection_id, payload)
    await session.commit()
    return result


@router.post("/inspections/{inspection_id}/submit", summary="提交检验单")
async def inspection_submit(inspection_id: int,
                            session: AsyncSession = Depends(get_db),
                            ctx=Depends(require_all("quality:inspect"))):
    result = await _svc(session).submit_inspection(inspection_id)
    await session.commit()
    return result


@router.post("/inspections/{inspection_id}/void", summary="作废检验单")
async def inspection_void(inspection_id: int, payload: dict | None = None,
                          session: AsyncSession = Depends(get_db),
                          ctx=Depends(require_all("quality:void", "quality:inspect"))):
    result = await _svc(session).void_inspection(inspection_id, payload or {})
    await session.commit()
    return result


# ------------------------------------------------------------------ 追溯
@router.get("/trace", summary="批次追溯时间线")
async def trace_timeline(code: str, direction: str = "BACKWARD",
                         nodeTypes: str | None = None,
                         session: AsyncSession = Depends(get_db),
                         ctx=Depends(require_any("quality:trace", "quality:view"))):
    from app.services.trace_service import TraceService

    types = [item for item in (nodeTypes or "").split(",") if item.strip()]
    return await TraceService(session).timeline(
        code, direction=direction.upper(), node_types=types or None
    )


@router.get("/trace/batch/{batch_no}", summary="批次正/反向追溯")
async def trace_batch(batch_no: str, direction: str = "BACKWARD",
                      session: AsyncSession = Depends(get_db),
                      ctx=Depends(require_any("quality:trace", "quality:view"))):
    return await _svc(session).trace_batch(batch_no, direction=direction.upper())


@router.post("/trace/link", summary="建立追溯链路")
async def trace_link(payload: dict, session: AsyncSession = Depends(get_db),
                     ctx=Depends(require_all("quality:trace"))):
    result = await _svc(session).link_trace(payload)
    await session.commit()
    return result


# ================================================================== 抽样方案
sampling_view = require_any("quality:view", "quality:sample")
sampling_edit = require_all("quality:sample")


@router.get("/sampling/aql-table", summary="AQL 字码与样本量表")
async def sampling_aql_table(session: AsyncSession = Depends(get_db),
                             ctx=Depends(sampling_view)):
    from app.services import sampling as aql

    return {
        "levels": [{"value": code, "label": aql.LEVEL_LABELS_FULL.get(code, code)}
                   for code in aql.LEVELS],
        "aqls": list(aql.STD_AQLS),
        "lotRanges": [
            {"low": low, "high": high, "letters": letters}
            for low, high, *letters in aql.LOT_RANGES
        ],
        "sampleSizes": aql.SAMPLE_SIZES,
        "maxAc": aql.MAX_AC,
    }


@router.get("/sampling/plans", summary="抽样方案列表")
async def sampling_plan_list(request: Request, session: AsyncSession = Depends(get_db),
                             ctx=Depends(sampling_view)):
    from app.services.sampling import SamplingService

    return await SamplingService(session).plan_page(dict(request.query_params))


@router.get("/sampling/plans/default", summary="取默认抽样方案")
async def sampling_plan_default(scope: str = "GENERAL", productId: int | None = None,
                                session: AsyncSession = Depends(get_db),
                                ctx=Depends(sampling_view)):
    from app.services.sampling import SamplingService

    plan = await SamplingService(session).default_plan(scope=scope.upper(), product_id=productId)
    return {"plan": plan}


@router.post("/sampling/preview", summary="抽样方案试算")
async def sampling_preview(payload: dict, session: AsyncSession = Depends(get_db),
                           ctx=Depends(sampling_view)):
    from app.services.sampling import SamplingService

    return await SamplingService(session).preview(payload)


@router.post("/sampling/plans", summary="新建抽样方案")
async def sampling_plan_create(payload: dict, session: AsyncSession = Depends(get_db),
                               ctx=Depends(sampling_edit)):
    from app.services.sampling import SamplingService

    result = await SamplingService(session).create_plan(payload)
    await session.commit()
    return result


@router.get("/sampling/plans/{plan_id}", summary="抽样方案详情")
async def sampling_plan_detail(plan_id: int, session: AsyncSession = Depends(get_db),
                               ctx=Depends(sampling_view)):
    from app.services.sampling import SamplingService

    return await SamplingService(session).plan_detail(plan_id)


@router.put("/sampling/plans/{plan_id}", summary="修改抽样方案")
async def sampling_plan_update(plan_id: int, payload: dict,
                               session: AsyncSession = Depends(get_db),
                               ctx=Depends(sampling_edit)):
    from app.services.sampling import SamplingService

    result = await SamplingService(session).update_plan(plan_id, payload)
    await session.commit()
    return result


@router.delete("/sampling/plans/{plan_id}", summary="删除抽样方案")
async def sampling_plan_delete(plan_id: int, session: AsyncSession = Depends(get_db),
                               ctx=Depends(sampling_edit)):
    from app.services.sampling import SamplingService

    result = await SamplingService(session).delete_plan(plan_id)
    await session.commit()
    return result


# ================================================================== 检验单扩展
@router.post("/inspections/from-receipt/{receipt_id}", summary="按采购收货单一键建来料检验")
async def inspection_from_receipt(receipt_id: int, payload: dict | None = None,
                                  session: AsyncSession = Depends(get_db),
                                  ctx=Depends(require_all("quality:inspect"))):
    result = await _svc(session).from_receipt(receipt_id, payload or {})
    await session.commit()
    return result


@router.post("/inspections/from-shipment/{shipment_id}", summary="按发货单一键建出货检验")
async def inspection_from_shipment(shipment_id: int, payload: dict | None = None,
                                   session: AsyncSession = Depends(get_db),
                                   ctx=Depends(require_all("quality:inspect"))):
    result = await _svc(session).from_shipment(shipment_id, payload or {})
    await session.commit()
    return result


@router.post("/inspections/from-work-order/{wo_id}", summary="按工单建完工/首件检验")
async def inspection_from_work_order(wo_id: int, payload: dict | None = None,
                                     session: AsyncSession = Depends(get_db),
                                     ctx=Depends(require_all("quality:inspect"))):
    result = await _svc(session).from_work_order(wo_id, payload or {})
    await session.commit()
    return result


@router.post("/inspections/from-batch/{batch_no}", summary="按批次号建检验单")
async def inspection_from_batch(batch_no: str, payload: dict | None = None,
                                session: AsyncSession = Depends(get_db),
                                ctx=Depends(require_all("quality:inspect"))):
    result = await _svc(session).from_batch(batch_no, payload or {})
    await session.commit()
    return result


@router.post("/inspections/{inspection_id}/judge", summary="判定检验单（AQL）")
async def inspection_judge(inspection_id: int, payload: dict | None = None,
                           session: AsyncSession = Depends(get_db),
                           ctx=Depends(require_all("quality:inspect"))):
    result = await _svc(session).judge_inspection(inspection_id, payload or {})
    await session.commit()
    return result


# ================================================================== 让步接收
concession_view = require_any("quality:view", "quality:concession")
concession_edit = require_all("quality:concession")


def _csc(session: AsyncSession):
    from app.services.concession_service import ConcessionService

    return ConcessionService(session)


@router.get("/concessions/meta", summary="让步接收字典")
async def concession_meta(session: AsyncSession = Depends(get_db),
                          ctx=Depends(concession_view)):
    return await _csc(session).meta()


@router.get("/concessions/stats", summary="让步接收统计")
async def concession_stats(request: Request, session: AsyncSession = Depends(get_db),
                           ctx=Depends(concession_view)):
    return await _csc(session).stats(dict(request.query_params))


@router.get("/concessions", summary="让步接收单列表")
async def concession_list(request: Request, session: AsyncSession = Depends(get_db),
                          ctx=Depends(concession_view)):
    return await _csc(session).page(dict(request.query_params))


@router.post("/concessions", summary="新建让步接收单")
async def concession_create(payload: dict, session: AsyncSession = Depends(get_db),
                            ctx=Depends(concession_edit)):
    result = await _csc(session).create(payload)
    await session.commit()
    return result


@router.get("/inspections/{inspection_id}/concessions", summary="检验单关联的让步单")
async def concession_of_inspection(inspection_id: int,
                                   session: AsyncSession = Depends(get_db),
                                   ctx=Depends(concession_view)):
    return {"list": await _csc(session).of_inspection(inspection_id)}


@router.get("/concessions/{concession_id}", summary="让步接收单详情")
async def concession_detail(concession_id: int, session: AsyncSession = Depends(get_db),
                            ctx=Depends(concession_view)):
    return await _csc(session).detail(concession_id)


@router.put("/concessions/{concession_id}", summary="修改让步接收单")
async def concession_update(concession_id: int, payload: dict,
                            session: AsyncSession = Depends(get_db),
                            ctx=Depends(concession_edit)):
    result = await _csc(session).update(concession_id, payload)
    await session.commit()
    return result


@router.delete("/concessions/{concession_id}", summary="删除让步接收单")
async def concession_delete(concession_id: int, session: AsyncSession = Depends(get_db),
                            ctx=Depends(concession_edit)):
    result = await _csc(session).delete(concession_id)
    await session.commit()
    return result


@router.post("/concessions/{concession_id}/submit", summary="提交让步申请")
async def concession_submit(concession_id: int, payload: dict | None = None,
                            session: AsyncSession = Depends(get_db),
                            ctx=Depends(concession_edit)):
    result = await _csc(session).submit(concession_id, payload or {})
    await session.commit()
    return result


@router.post("/concessions/{concession_id}/tech-approve", summary="技术评审通过")
async def concession_tech_approve(concession_id: int, payload: dict | None = None,
                                  session: AsyncSession = Depends(get_db),
                                  ctx=Depends(concession_edit)):
    result = await _csc(session).tech_approve(concession_id, payload or {})
    await session.commit()
    return result


@router.post("/concessions/{concession_id}/tech-reject", summary="技术评审驳回")
async def concession_tech_reject(concession_id: int, payload: dict | None = None,
                                 session: AsyncSession = Depends(get_db),
                                 ctx=Depends(concession_edit)):
    result = await _csc(session).tech_reject(concession_id, payload or {})
    await session.commit()
    return result


@router.post("/concessions/{concession_id}/customer-approve", summary="客户同意让步")
async def concession_customer_approve(concession_id: int, payload: dict | None = None,
                                      session: AsyncSession = Depends(get_db),
                                      ctx=Depends(concession_edit)):
    result = await _csc(session).customer_approve(concession_id, payload or {})
    await session.commit()
    return result


@router.post("/concessions/{concession_id}/customer-reject", summary="客户拒绝让步")
async def concession_customer_reject(concession_id: int, payload: dict | None = None,
                                     session: AsyncSession = Depends(get_db),
                                     ctx=Depends(concession_edit)):
    result = await _csc(session).customer_reject(concession_id, payload or {})
    await session.commit()
    return result


@router.post("/concessions/{concession_id}/skip-customer", summary="免客户确认")
async def concession_skip_customer(concession_id: int, payload: dict | None = None,
                                   session: AsyncSession = Depends(get_db),
                                   ctx=Depends(concession_edit)):
    result = await _csc(session).skip_customer(concession_id, payload or {})
    await session.commit()
    return result


@router.post("/concessions/{concession_id}/close", summary="关闭让步接收单")
async def concession_close(concession_id: int, payload: dict | None = None,
                           session: AsyncSession = Depends(get_db),
                           ctx=Depends(concession_edit)):
    result = await _csc(session).close(concession_id, payload or {})
    await session.commit()
    return result


@router.post("/concessions/{concession_id}/cancel", summary="取消让步申请")
async def concession_cancel(concession_id: int, payload: dict | None = None,
                            session: AsyncSession = Depends(get_db),
                            ctx=Depends(concession_edit)):
    result = await _csc(session).cancel(concession_id, payload or {})
    await session.commit()
    return result


# ================================================================== 卡点检查
@router.get("/gate/scopes", summary="检验卡点范围")
async def gate_scopes(session: AsyncSession = Depends(get_db), ctx=Depends(sampling_view)):
    from app.services.qc_gate_service import GATE_SCOPES, gate_enabled

    return {
        "enabled": gate_enabled(),
        "list": [{"value": code, "label": label} for code, label in GATE_SCOPES.items()],
    }


@router.post("/gate/check", summary="检验卡点校验（只读）")
async def gate_check(payload: dict, session: AsyncSession = Depends(get_db),
                     ctx=Depends(sampling_view)):
    from app.services.qc_gate_service import override_from
    from app.services.qc_gate_service import check as gate_check_fn

    return await gate_check_fn(
        session,
        scope=str(payload.get("scope") or "IQC").upper(),
        tenant_id=_svc(session).tenant_id,
        product_id=payload.get("productId"),
        batch_no=payload.get("batchNo"),
        wo_id=payload.get("woId"),
        receipt_id=payload.get("receiptId"),
        shipment_id=payload.get("shipmentId"),
        override_reason=override_from(payload),
    )

