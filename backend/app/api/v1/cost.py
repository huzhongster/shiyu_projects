"""订单成本与毛利接口（FN-016~023）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.cost_service import CostService

router = APIRouter(prefix="/cost", tags=["成本核算"], route_class=EnvelopeRoute)

view = require_any("cost:view")
collect = require_all("cost:collect")
allocate = require_all("cost:allocate")
snapshot = require_all("cost:snapshot")


def _svc(session: AsyncSession) -> CostService:
    return CostService(session)


@router.get("/meta", summary="成本字典")
async def meta(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return _svc(session).meta()


# --------------------------------------------------------------------------- 订单毛利
@router.get("/orders", summary="订单毛利列表")
async def list_orders(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await _svc(session).page(dict(request.query_params))


@router.get("/orders/loss", summary="亏损订单识别")
async def list_loss_orders(request: Request, session: AsyncSession = Depends(get_db),
                           ctx=Depends(view)):
    return await _svc(session).loss_orders(dict(request.query_params))


@router.get("/orders/{so_id}", summary="订单成本明细")
async def order_cost(so_id: int, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await _svc(session).order_cost(so_id)


@router.get("/orders/{so_id}/drill", summary="成本下钻（订单→工单→领料/报工）")
async def order_drill(so_id: int, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await _svc(session).drill(so_id)


@router.post("/orders/{so_id}/collect", summary="重算成本归集")
async def order_collect(so_id: int, session: AsyncSession = Depends(get_db),
                        ctx=Depends(collect)):
    result = await _svc(session).collect(so_id)
    await session.commit()
    return result


# --------------------------------------------------------------------------- 快照
@router.get("/snapshots", summary="成本快照列表")
async def list_snapshots(request: Request, session: AsyncSession = Depends(get_db),
                         ctx=Depends(view)):
    return await _svc(session).snapshot_page(dict(request.query_params))


@router.get("/snapshots/{snapshot_id}", summary="成本快照详情")
async def snapshot_detail(snapshot_id: int, session: AsyncSession = Depends(get_db),
                          ctx=Depends(view)):
    return await _svc(session).snapshot_detail(snapshot_id)


@router.post("/orders/{so_id}/snapshot", summary="冻结成本快照")
async def create_snapshot(so_id: int, payload: dict | None = None,
                          session: AsyncSession = Depends(get_db),
                          ctx=Depends(snapshot)):
    result = await _svc(session).snapshot(so_id, payload or {})
    await session.commit()
    return result


# --------------------------------------------------------------------------- 归集明细
@router.get("/collects", summary="成本归集明细")
async def list_collects(request: Request, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await _svc(session).collect_page(dict(request.query_params))


# --------------------------------------------------------------------------- 费用分摊规则
@router.get("/rules", summary="制造费用分摊规则")
async def list_rules(request: Request, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await _svc(session).rule_page(dict(request.query_params))


@router.post("/rules", summary="新增/修改分摊规则")
async def save_rule(payload: dict, session: AsyncSession = Depends(get_db),
                    ctx=Depends(allocate)):
    result = await _svc(session).save_rule(payload)
    await session.commit()
    return result


@router.delete("/rules/{rule_id}", summary="删除分摊规则")
async def delete_rule(rule_id: int, session: AsyncSession = Depends(get_db),
                      ctx=Depends(allocate)):
    result = await _svc(session).delete_rule(rule_id)
    await session.commit()
    return result
