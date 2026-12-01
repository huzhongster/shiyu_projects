"""售后与客诉接口（AS-001~023）：受理、处置、售后工单、费用、改进措施、知识库与统计。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.core.errors import AppError, ErrorCode
from app.services.after_sales_service import AfterSalesService

router = APIRouter(prefix="/after-sales", tags=["售后与客诉"], route_class=EnvelopeRoute)

view = require_any("after_sales:view")
create = require_all("after_sales:create")
handle = require_all("after_sales:handle")
approve = require_all("after_sales:approve")
close = require_all("after_sales:close")
config = require_all("after_sales:config")


def _svc(session: AsyncSession) -> AfterSalesService:
    return AfterSalesService(session)


# ------------------------------------------------------------------ 字典 / 统计
@router.get("/meta", summary="客诉字典")
async def as_meta(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).meta()


@router.get("/stats", summary="客诉统计")
async def as_stats(request: Request, session: AsyncSession = Depends(get_db),
                   ctx=Depends(view)):
    return await _svc(session).stats(dict(request.query_params))


@router.get("/rate", summary="客诉率")
async def as_rate(request: Request, session: AsyncSession = Depends(get_db),
                  ctx=Depends(view)):
    return await _svc(session).rate(dict(request.query_params))


# ------------------------------------------------------------------ 客诉台账
@router.get("/complaints", summary="客诉列表")
async def as_complaint_page(request: Request, session: AsyncSession = Depends(get_db),
                            ctx=Depends(view)):
    return await _svc(session).page(dict(request.query_params))


@router.post("/complaints", summary="登记客诉")
async def as_complaint_create(payload: dict, session: AsyncSession = Depends(get_db),
                              ctx=Depends(create)):
    result = await _svc(session).create(payload)
    await session.commit()
    return result


@router.get("/complaints/{complaint_id}", summary="客诉详情")
async def as_complaint_detail(complaint_id: int, session: AsyncSession = Depends(get_db),
                              ctx=Depends(view)):
    return await _svc(session).detail(complaint_id)


@router.put("/complaints/{complaint_id}", summary="修改客诉")
async def as_complaint_update(complaint_id: int, payload: dict,
                              session: AsyncSession = Depends(get_db),
                              ctx=Depends(handle)):
    result = await _svc(session).update(complaint_id, payload)
    await session.commit()
    return result


@router.post("/complaints/{complaint_id}/escalate", summary="升级客诉")
async def as_complaint_escalate(complaint_id: int, payload: dict | None = None,
                                session: AsyncSession = Depends(get_db),
                                ctx=Depends(handle)):
    result = await _svc(session).escalate(complaint_id, payload or {})
    await session.commit()
    return result


@router.post("/escalate-scan", summary="扫描超时客诉并升级")
async def as_escalate_scan(payload: dict | None = None,
                           session: AsyncSession = Depends(get_db),
                           ctx=Depends(handle)):
    result = await _svc(session).escalate_scan(payload or {})
    await session.commit()
    return result


@router.post("/complaints/{complaint_id}/visit", summary="客户回访与满意度")
async def as_complaint_visit(complaint_id: int, payload: dict,
                             session: AsyncSession = Depends(get_db),
                             ctx=Depends(handle)):
    result = await _svc(session).visit(complaint_id, payload)
    await session.commit()
    return result


@router.post("/complaints/{complaint_id}/responsibility", summary="责任判定")
async def as_complaint_responsibility(complaint_id: int, payload: dict,
                                      session: AsyncSession = Depends(get_db),
                                      ctx=Depends(handle)):
    result = await _svc(session).responsibility(complaint_id, payload)
    await session.commit()
    return result


@router.get("/complaints/{complaint_id}/trace", summary="一键追溯")
async def as_complaint_trace(complaint_id: int, request: Request,
                             session: AsyncSession = Depends(get_db),
                             ctx=Depends(view)):
    return await _svc(session).trace(complaint_id, dict(request.query_params))


@router.get("/complaints/{complaint_id}/impact", summary="同批次影响面")
async def as_complaint_impact(complaint_id: int, session: AsyncSession = Depends(get_db),
                              ctx=Depends(view)):
    return await _svc(session).impact(complaint_id)


@router.get("/complaints/{complaint_id}/ai-suggest", summary="AI 客诉归因建议")
async def as_complaint_ai(complaint_id: int, session: AsyncSession = Depends(get_db),
                          ctx=Depends(view)):
    return await _svc(session).ai_suggest(complaint_id)


@router.post("/complaints/{complaint_id}/merge", summary="合并重复客诉")
async def as_complaint_merge(complaint_id: int, payload: dict,
                             session: AsyncSession = Depends(get_db),
                             ctx=Depends(handle)):
    result = await _svc(session).merge(complaint_id, payload)
    await session.commit()
    return result


# ------------------------------------------------------------------ 改进措施
@router.get("/complaints/{complaint_id}/improvements", summary="改进措施列表")
async def as_improvement_list(complaint_id: int, session: AsyncSession = Depends(get_db),
                              ctx=Depends(view)):
    return await _svc(session).improvements_page(complaint_id)


@router.post("/complaints/{complaint_id}/improvements", summary="新增改进措施")
async def as_improvement_create(complaint_id: int, payload: dict,
                                session: AsyncSession = Depends(get_db),
                                ctx=Depends(handle)):
    result = await _svc(session).improvement_create(complaint_id, payload)
    await session.commit()
    return result


@router.put("/improvements/{improvement_id}", summary="更新改进措施")
async def as_improvement_update(improvement_id: int, payload: dict,
                                session: AsyncSession = Depends(get_db),
                                ctx=Depends(handle)):
    result = await _svc(session).improvement_update(improvement_id, payload)
    await session.commit()
    return result


@router.post("/improvements/{improvement_id}/verify", summary="验证改进措施")
async def as_improvement_verify(improvement_id: int, payload: dict | None = None,
                                session: AsyncSession = Depends(get_db),
                                ctx=Depends(approve)):
    result = await _svc(session).improvement_verify(improvement_id, payload or {})
    await session.commit()
    return result


@router.delete("/improvements/{improvement_id}", summary="删除改进措施")
async def as_improvement_delete(improvement_id: int, session: AsyncSession = Depends(get_db),
                                ctx=Depends(handle)):
    result = await _svc(session).improvement_delete(improvement_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 客诉流转
@router.post("/complaints/{complaint_id}/{event}", summary="客诉流转")
async def as_complaint_do(complaint_id: int, event: str, payload: dict | None = None,
                          session: AsyncSession = Depends(get_db),
                          ctx=Depends(handle)):
    normalized = event.lower()
    if normalized in ("close", "reopen") and not (ctx.is_admin or ctx.has("after_sales:close")):
        raise AppError(ErrorCode.FORBIDDEN_PERMISSION, "无权关闭/重开客诉",
                       detail={"permission": "after_sales:close"})
    result = await _svc(session).do(complaint_id, event, payload or {})
    await session.commit()
    return result


# ------------------------------------------------------------------ 售后工单
@router.get("/orders", summary="售后工单列表")
async def as_order_page(request: Request, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await _svc(session).orders_page(dict(request.query_params))


@router.post("/orders", summary="新建售后工单")
async def as_order_create(payload: dict, session: AsyncSession = Depends(get_db),
                          ctx=Depends(create)):
    result = await _svc(session).order_create(payload)
    await session.commit()
    return result


@router.get("/orders/{order_id}", summary="售后工单详情")
async def as_order_detail(order_id: int, session: AsyncSession = Depends(get_db),
                          ctx=Depends(view)):
    return await _svc(session).order_detail(order_id)


@router.put("/orders/{order_id}", summary="修改售后工单")
async def as_order_update(order_id: int, payload: dict,
                          session: AsyncSession = Depends(get_db),
                          ctx=Depends(handle)):
    result = await _svc(session).order_update(order_id, payload)
    await session.commit()
    return result


@router.post("/orders/{order_id}/approve", summary="审批售后工单")
async def as_order_approve(order_id: int, payload: dict | None = None,
                           session: AsyncSession = Depends(get_db),
                           ctx=Depends(approve)):
    result = await _svc(session).order_do(order_id, "APPROVE", payload or {})
    await session.commit()
    return result


@router.post("/orders/{order_id}/reject", summary="驳回售后工单")
async def as_order_reject(order_id: int, payload: dict | None = None,
                          session: AsyncSession = Depends(get_db),
                          ctx=Depends(approve)):
    result = await _svc(session).order_do(order_id, "REJECT", payload or {})
    await session.commit()
    return result


@router.post("/orders/{order_id}/{event}", summary="售后工单流转")
async def as_order_do(order_id: int, event: str, payload: dict | None = None,
                      session: AsyncSession = Depends(get_db),
                      ctx=Depends(handle)):
    result = await _svc(session).order_do(order_id, event, payload or {})
    await session.commit()
    return result


# ------------------------------------------------------------------ 费用归属
@router.get("/costs", summary="售后费用列表")
async def as_cost_page(request: Request, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await _svc(session).costs_page(dict(request.query_params))


@router.post("/costs", summary="登记售后费用")
async def as_cost_create(payload: dict, session: AsyncSession = Depends(get_db),
                         ctx=Depends(handle)):
    result = await _svc(session).cost_create(payload)
    await session.commit()
    return result


@router.put("/costs/{cost_id}", summary="修改售后费用")
async def as_cost_update(cost_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                         ctx=Depends(handle)):
    result = await _svc(session).cost_update(cost_id, payload)
    await session.commit()
    return result


@router.delete("/costs/{cost_id}", summary="删除售后费用")
async def as_cost_delete(cost_id: int, session: AsyncSession = Depends(get_db),
                         ctx=Depends(handle)):
    result = await _svc(session).cost_delete(cost_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 知识库
@router.get("/knowledge", summary="客诉知识库列表")
async def as_knowledge_page(request: Request, session: AsyncSession = Depends(get_db),
                            ctx=Depends(view)):
    return await _svc(session).knowledge_page(dict(request.query_params))


@router.get("/knowledge/suggest", summary="知识库召回")
async def as_knowledge_suggest(request: Request, session: AsyncSession = Depends(get_db),
                               ctx=Depends(view)):
    result = await _svc(session).knowledge_suggest(dict(request.query_params))
    await session.commit()
    return result


@router.post("/knowledge", summary="新增知识条目")
async def as_knowledge_create(payload: dict, session: AsyncSession = Depends(get_db),
                              ctx=Depends(config)):
    result = await _svc(session).knowledge_create(payload)
    await session.commit()
    return result


@router.put("/knowledge/{knowledge_id}", summary="修改知识条目")
async def as_knowledge_update(knowledge_id: int, payload: dict,
                              session: AsyncSession = Depends(get_db),
                              ctx=Depends(config)):
    result = await _svc(session).knowledge_update(knowledge_id, payload)
    await session.commit()
    return result


@router.delete("/knowledge/{knowledge_id}", summary="删除知识条目")
async def as_knowledge_delete(knowledge_id: int, session: AsyncSession = Depends(get_db),
                              ctx=Depends(config)):
    result = await _svc(session).knowledge_delete(knowledge_id)
    await session.commit()
    return result
