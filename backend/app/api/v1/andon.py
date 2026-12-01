"""安灯异常接口（MF-055~059）：上报、响应处置、SLA 升级、看板与统计。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.andon_service import AndonService

router = APIRouter(prefix="/andon", tags=["安灯异常"], route_class=EnvelopeRoute)

view = require_any("andon:view")
create = require_all("andon:create")
handle = require_all("andon:handle")
close = require_all("andon:close")
config = require_all("andon:config")


def _svc(session: AsyncSession) -> AndonService:
    return AndonService(session)


# ------------------------------------------------------------------ 元数据 / 看板
@router.get("/meta", summary="安灯字典")
async def andon_meta(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).meta()


@router.get("/stats", summary="安灯统计")
async def andon_stats(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await _svc(session).stats(dict(request.query_params))


@router.get("/board", summary="安灯看板")
async def andon_board(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).board()


# ------------------------------------------------------------------ SLA 规则
@router.get("/sla-rules", summary="SLA 规则列表")
async def andon_sla_list(request: Request, session: AsyncSession = Depends(get_db),
                         ctx=Depends(view)):
    return await _svc(session).sla_page(dict(request.query_params))


@router.post("/sla-rules", summary="新建 SLA 规则")
async def andon_sla_create(payload: dict, session: AsyncSession = Depends(get_db),
                           ctx=Depends(config)):
    result = await _svc(session).sla_create(payload)
    await session.commit()
    return result


@router.put("/sla-rules/{rule_id}", summary="修改 SLA 规则")
async def andon_sla_update(rule_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                           ctx=Depends(config)):
    result = await _svc(session).sla_update(rule_id, payload)
    await session.commit()
    return result


@router.delete("/sla-rules/{rule_id}", summary="删除 SLA 规则")
async def andon_sla_delete(rule_id: int, session: AsyncSession = Depends(get_db),
                           ctx=Depends(config)):
    result = await _svc(session).sla_delete(rule_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 异常责任人规则（5M1E）
@router.get("/assign-rules", summary="异常责任人分派规则")
async def andon_assign_rule_list(request: Request, session: AsyncSession = Depends(get_db),
                                 ctx=Depends(view)):
    from app.services.anomaly_service import AnomalyAssignService

    return await AnomalyAssignService(session).rule_list()


@router.get("/assign-rules/meta", summary="异常责任人规则字典")
async def andon_assign_rule_meta(session: AsyncSession = Depends(get_db),
                                 ctx=Depends(view)):
    from app.services.anomaly_service import ASSIGNEE_SOURCES
    from app.services import anomaly_taxonomy as tax

    return {
        "category": [{"value": "*", "label": "全部类别"}]
        + [{"value": key, "label": label} for key, label in tax.CATEGORY_5M1E.items()],
        "source": [{"value": key, "label": label}
                   for key, label in ASSIGNEE_SOURCES.items()],
        "callType": [{"value": key, "label": label}
                     for key, label in tax.CALL_TYPE_LABELS.items()],
        "note": "规则按优先级升序匹配；都匹配不到时回落到角色成员，再回落到升级角色。",
    }


@router.post("/assign-rules", summary="新建异常责任人规则")
async def andon_assign_rule_create(payload: dict, session: AsyncSession = Depends(get_db),
                                   ctx=Depends(config)):
    from app.services.anomaly_service import AnomalyAssignService

    result = await AnomalyAssignService(session).rule_save(None, payload)
    await session.commit()
    return result


@router.put("/assign-rules/{rule_id}", summary="修改异常责任人规则")
async def andon_assign_rule_update(rule_id: int, payload: dict,
                                   session: AsyncSession = Depends(get_db),
                                   ctx=Depends(config)):
    from app.services.anomaly_service import AnomalyAssignService

    result = await AnomalyAssignService(session).rule_save(rule_id, payload)
    await session.commit()
    return result


@router.delete("/assign-rules/{rule_id}", summary="删除异常责任人规则")
async def andon_assign_rule_delete(rule_id: int, session: AsyncSession = Depends(get_db),
                                   ctx=Depends(config)):
    from app.services.anomaly_service import AnomalyAssignService

    result = await AnomalyAssignService(session).rule_delete(rule_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 升级扫描
@router.post("/escalate-scan", summary="扫描超时安灯并升级")
async def andon_escalate_scan(session: AsyncSession = Depends(get_db), ctx=Depends(handle)):
    result = await _svc(session).escalate_scan()
    await session.commit()
    return result


# ------------------------------------------------------------------ 处理流水
@router.get("/actions", summary="安灯处理流水")
async def andon_actions(request: Request, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await _svc(session).action_page(dict(request.query_params))


# ------------------------------------------------------------------ 列表 / 详情
@router.get("", summary="安灯异常列表")
async def andon_list(request: Request, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await _svc(session).page(dict(request.query_params))


@router.post("", summary="上报安灯异常")
async def andon_create(payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(create)):
    result = await _svc(session).create(payload)
    await session.commit()
    return result


@router.get("/{call_id}", summary="安灯异常详情")
async def andon_detail(call_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await _svc(session).detail(call_id)


# ------------------------------------------------------------------ 流转动作
@router.post("/{call_id}/ack", summary="响应安灯")
async def andon_ack(call_id: int, payload: dict | None = None,
                    session: AsyncSession = Depends(get_db), ctx=Depends(handle)):
    result = await _svc(session).do(call_id, "ACK", payload)
    await session.commit()
    return result


@router.post("/{call_id}/handle", summary="开始处理")
async def andon_handle(call_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db), ctx=Depends(handle)):
    result = await _svc(session).do(call_id, "HANDLE", payload)
    await session.commit()
    return result


@router.post("/{call_id}/transfer", summary="转派处理人")
async def andon_transfer(call_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                         ctx=Depends(handle)):
    result = await _svc(session).do(call_id, "TRANSFER", payload)
    await session.commit()
    return result


@router.post("/{call_id}/resolve", summary="标记解决")
async def andon_resolve(call_id: int, payload: dict | None = None,
                        session: AsyncSession = Depends(get_db), ctx=Depends(handle)):
    result = await _svc(session).do(call_id, "RESOLVE", payload)
    await session.commit()
    return result


@router.post("/{call_id}/close", summary="关闭安灯")
async def andon_close(call_id: int, payload: dict | None = None,
                      session: AsyncSession = Depends(get_db), ctx=Depends(close)):
    result = await _svc(session).do(call_id, "CLOSE", payload)
    await session.commit()
    return result


@router.post("/{call_id}/cancel", summary="取消安灯")
async def andon_cancel(call_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(close)):
    result = await _svc(session).do(call_id, "CANCEL", payload)
    await session.commit()
    return result


@router.post("/{call_id}/reopen", summary="重新打开")
async def andon_reopen(call_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db), ctx=Depends(handle)):
    result = await _svc(session).do(call_id, "REOPEN", payload)
    await session.commit()
    return result


@router.post("/{call_id}/escalate", summary="升级安灯")
async def andon_escalate(call_id: int, payload: dict | None = None,
                         session: AsyncSession = Depends(get_db), ctx=Depends(handle)):
    result = await _svc(session).escalate(call_id, payload)
    await session.commit()
    return result
