"""工程变更接口（RD-017~023）：变更单、明细、影响分析、审批链、执行与核对。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.rd_service import EcnService

router = APIRouter(prefix="/ecn", tags=["工程变更"], route_class=EnvelopeRoute)

view = require_any("ecn:view")
create = require_all("ecn:create")
edit = require_all("ecn:update")
submit = require_all("ecn:submit")
approve = require_all("ecn:approve")
reject = require_all("ecn:reject")
execute = require_all("ecn:execute")
verify = require_all("ecn:verify")
close = require_all("ecn:close")
impact = require_all("ecn:impact")
delete = require_all("ecn:delete")


def _svc(session: AsyncSession) -> EcnService:
    return EcnService(session)


# ------------------------------------------------------------------ 元数据
@router.get("/meta", summary="工程变更字典")
async def ecn_meta(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).meta()


@router.get("/stats", summary="变更单统计")
async def ecn_stats(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).stats(dict(request.query_params))


@router.get("/ledger", summary="变更执行台账")
async def ecn_ledger(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).ledger(dict(request.query_params))


# ------------------------------------------------------------------ 明细行
@router.put("/lines/{line_id}", summary="修改变更明细")
async def ecn_line_update(line_id: int, payload: dict,
                          session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await _svc(session).update_line(line_id, payload)
    await session.commit()
    return result


@router.delete("/lines/{line_id}", summary="删除变更明细")
async def ecn_line_delete(line_id: int, session: AsyncSession = Depends(get_db),
                          ctx=Depends(edit)):
    result = await _svc(session).delete_line(line_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 影响分析
@router.post("/impacts/{impact_id}/handle", summary="标记影响已处理")
async def ecn_impact_handle(impact_id: int, payload: dict | None = None,
                            session: AsyncSession = Depends(get_db),
                            ctx=Depends(impact)):
    result = await _svc(session).handle_impact(impact_id, payload or {})
    await session.commit()
    return result


# ------------------------------------------------------------------ 列表 / 详情
@router.get("", summary="变更单列表")
async def ecn_list(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).page(dict(request.query_params))


@router.post("", summary="新建变更单")
async def ecn_create(payload: dict, session: AsyncSession = Depends(get_db),
                     ctx=Depends(create)):
    result = await _svc(session).create(payload)
    await session.commit()
    return result


@router.get("/{ecn_id}", summary="变更单详情")
async def ecn_detail(ecn_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).detail(ecn_id)


@router.put("/{ecn_id}", summary="修改变更单")
async def ecn_update(ecn_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                     ctx=Depends(edit)):
    result = await _svc(session).update(ecn_id, payload)
    await session.commit()
    return result


@router.delete("/{ecn_id}", summary="删除变更单")
async def ecn_delete(ecn_id: int, session: AsyncSession = Depends(get_db),
                     ctx=Depends(delete)):
    result = await _svc(session).delete(ecn_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 明细
@router.get("/{ecn_id}/lines", summary="变更明细列表")
async def ecn_lines(ecn_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).lines_of(ecn_id)


@router.post("/{ecn_id}/lines", summary="新增变更明细")
async def ecn_line_create(ecn_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                          ctx=Depends(edit)):
    result = await _svc(session).add_line(ecn_id, payload)
    await session.commit()
    return result


# ------------------------------------------------------------------ 审批链
@router.get("/{ecn_id}/approvals", summary="审批节点")
async def ecn_approvals(ecn_id: int, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await _svc(session).approvals_of(ecn_id)


@router.get("/{ecn_id}/impacts", summary="影响分析结果")
async def ecn_impacts(ecn_id: int, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await _svc(session).impacts_of(ecn_id)


@router.post("/{ecn_id}/analyze", summary="执行影响分析")
async def ecn_analyze(ecn_id: int, payload: dict | None = None,
                      session: AsyncSession = Depends(get_db), ctx=Depends(impact)):
    result = await _svc(session).analyze(ecn_id, payload or {})
    await session.commit()
    return result


@router.post("/{ecn_id}/submit", summary="提交审批")
async def ecn_submit(ecn_id: int, payload: dict | None = None,
                     session: AsyncSession = Depends(get_db), ctx=Depends(submit)):
    result = await _svc(session).submit(ecn_id, payload or {})
    await session.commit()
    return result


@router.post("/{ecn_id}/node-approve", summary="通过当前审批节点")
async def ecn_node_approve(ecn_id: int, payload: dict | None = None,
                           session: AsyncSession = Depends(get_db), ctx=Depends(approve)):
    result = await _svc(session).node_approve(ecn_id, payload or {})
    await session.commit()
    return result


@router.post("/{ecn_id}/approve", summary="一次性通过全部节点")
async def ecn_approve(ecn_id: int, payload: dict | None = None,
                      session: AsyncSession = Depends(get_db), ctx=Depends(approve)):
    result = await _svc(session).approve(ecn_id, payload or {})
    await session.commit()
    return result


@router.post("/{ecn_id}/reject", summary="驳回变更单")
async def ecn_reject(ecn_id: int, payload: dict | None = None,
                     session: AsyncSession = Depends(get_db), ctx=Depends(reject)):
    result = await _svc(session).reject(ecn_id, payload or {})
    await session.commit()
    return result


@router.post("/{ecn_id}/withdraw", summary="撤回审批")
async def ecn_withdraw(ecn_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db), ctx=Depends(submit)):
    result = await _svc(session).withdraw(ecn_id, payload or {})
    await session.commit()
    return result


@router.post("/{ecn_id}/cancel", summary="取消变更单")
async def ecn_cancel(ecn_id: int, payload: dict | None = None,
                     session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await _svc(session).cancel(ecn_id, payload or {})
    await session.commit()
    return result


@router.post("/{ecn_id}/execute", summary="执行变更（发布新 BOM/工艺）")
async def ecn_execute(ecn_id: int, payload: dict | None = None,
                      session: AsyncSession = Depends(get_db), ctx=Depends(execute)):
    result = await _svc(session).execute(ecn_id, payload or {})
    await session.commit()
    return result


@router.post("/{ecn_id}/verify", summary="执行后核对")
async def ecn_verify(ecn_id: int, payload: dict | None = None,
                     session: AsyncSession = Depends(get_db), ctx=Depends(verify)):
    result = await _svc(session).verify(ecn_id, payload or {})
    await session.commit()
    return result


@router.post("/{ecn_id}/close", summary="关闭变更单")
async def ecn_close(ecn_id: int, payload: dict | None = None,
                    session: AsyncSession = Depends(get_db), ctx=Depends(close)):
    result = await _svc(session).close(ecn_id, payload or {})
    await session.commit()
    return result
