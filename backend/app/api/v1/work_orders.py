"""生产工单接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.work_order_service import WorkOrderService

router = APIRouter(prefix="/work-orders", tags=["生产工单"], route_class=EnvelopeRoute)

view = require_any("work_order:view")
edit = require_all("work_order:update")
create = require_all("work_order:create")


@router.get("", summary="工单列表")
async def list_orders(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await WorkOrderService(session).list_page(dict(request.query_params))


@router.get("/{wo_id}", summary="工单详情")
async def detail(wo_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await WorkOrderService(session).detail(wo_id)


@router.get("/{wo_id}/tasks", summary="工单下的任务")
async def tasks(wo_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await WorkOrderService(session).tasks_of(wo_id)


@router.get("/{wo_id}/progress", summary="工单进度")
async def progress(wo_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await WorkOrderService(session).progress(wo_id)


@router.get("/{wo_id}/materials", summary="工单物料领退摘要")
async def materials(wo_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await WorkOrderService(session).materials_summary(wo_id)


@router.post("", summary="新建工单")
async def create_order(payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(create)):
    result = await WorkOrderService(session).create(payload)
    await session.commit()
    return result


@router.put("/{wo_id}", summary="修改工单")
async def update_order(wo_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(edit)):
    result = await WorkOrderService(session).update(wo_id, payload)
    await session.commit()
    return result


@router.delete("/{wo_id}", summary="删除工单")
async def delete_order(wo_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(require_all("work_order:delete"))):
    result = await WorkOrderService(session).delete(wo_id)
    await session.commit()
    return result


@router.post("/{wo_id}/start", summary="下达/开工")
async def start(wo_id: int, payload: dict | None = None,
                session: AsyncSession = Depends(get_db),
                ctx=Depends(require_all("work_order:start"))):
    result = await WorkOrderService(session).start(wo_id, payload or {})
    await session.commit()
    return result


# ---------------------------------------------------------------- 状态机补齐（MF-005）
@router.post("/{wo_id}/plan", summary="排产（待生产 → 已排产）")
async def plan(wo_id: int, payload: dict | None = None,
               session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await WorkOrderService(session).plan(wo_id, payload or {})
    await session.commit()
    return result


@router.post("/{wo_id}/unplan", summary="撤销排产（已排产 → 待生产）")
async def unplan(wo_id: int, payload: dict | None = None,
                 session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await WorkOrderService(session).unplan(wo_id, payload or {})
    await session.commit()
    return result


@router.post("/{wo_id}/dispatch", summary="派工（已排产 → 已派工）")
async def dispatch_work_order(wo_id: int, payload: dict | None = None,
                              session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await WorkOrderService(session).dispatch(wo_id, payload or {})
    await session.commit()
    return result


@router.post("/{wo_id}/undispatch", summary="取消派工（已派工 → 已排产）")
async def undispatch_work_order(wo_id: int, payload: dict | None = None,
                                session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await WorkOrderService(session).undispatch(wo_id, payload or {})
    await session.commit()
    return result


@router.post("/{wo_id}/pause", summary="暂停生产")
async def pause(wo_id: int, payload: dict | None = None,
                session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await WorkOrderService(session).pause(wo_id, payload or {})
    await session.commit()
    return result


@router.post("/{wo_id}/resume", summary="恢复生产")
async def resume(wo_id: int, payload: dict | None = None,
                 session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await WorkOrderService(session).resume(wo_id, payload or {})
    await session.commit()
    return result


@router.post("/{wo_id}/stock-in", summary="完工入库（已完工 → 已入库）")
async def stock_in(wo_id: int, payload: dict | None = None,
                   session: AsyncSession = Depends(get_db),
                   ctx=Depends(require_all("work_order:finish"))):
    result = await WorkOrderService(session).stock_in(wo_id, payload or {})
    await session.commit()
    return result


@router.post("/{wo_id}/withdraw-stock-in", summary="撤回完工入库（已入库 → 已完工）")
async def withdraw_stock_in(wo_id: int, payload: dict | None = None,
                            session: AsyncSession = Depends(get_db),
                            ctx=Depends(require_all("work_order:finish"))):
    result = await WorkOrderService(session).withdraw_stock_in(wo_id, payload or {})
    await session.commit()
    return result


@router.get("/{wo_id}/receipts", summary="完工入库单")
async def receipts(wo_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    service = WorkOrderService(session)
    await service.orders.require(wo_id, message="工单不存在")
    return {
        "list": await service.receipt_orders(wo_id),
        "receivedQty": float(await service.received_qty(wo_id)),
    }


@router.post("/{wo_id}/withdraw", summary="撤回开工")
async def withdraw(wo_id: int, payload: dict | None = None,
                   session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await WorkOrderService(session).withdraw(wo_id, payload or {})
    await session.commit()
    return result


@router.post("/{wo_id}/finish", summary="工单完工")
async def finish(wo_id: int, payload: dict | None = None,
                 session: AsyncSession = Depends(get_db),
                 ctx=Depends(require_all("work_order:finish"))):
    result = await WorkOrderService(session).finish(wo_id, payload or {})
    await session.commit()
    return result


@router.post("/{wo_id}/cancel", summary="取消工单")
async def cancel(wo_id: int, payload: dict | None = None,
                 session: AsyncSession = Depends(get_db),
                 ctx=Depends(require_all("work_order:cancel"))):
    result = await WorkOrderService(session).cancel(wo_id, payload or {})
    await session.commit()
    return result


@router.post("/{wo_id}/urgent", summary="设置/取消加急")
async def urgent(wo_id: int, payload: dict | None = None,
                 session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    urgent_flag = bool((payload or {}).get("urgent", True))
    result = await WorkOrderService(session).set_urgent(wo_id, urgent_flag)
    await session.commit()
    return result


@router.post("/{wo_id}/copy", summary="复制工单")
async def copy_order(wo_id: int, payload: dict | None = None,
                     session: AsyncSession = Depends(get_db), ctx=Depends(create)):
    result = await WorkOrderService(session).copy(wo_id, payload or {})
    await session.commit()
    return result


@router.post("/{wo_id}/split", summary="拆分工单")
async def split(wo_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                ctx=Depends(edit)):
    result = await WorkOrderService(session).split(wo_id, payload)
    await session.commit()
    return result


@router.post("/merge", summary="合并工单")
async def merge(payload: dict, session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await WorkOrderService(session).merge(payload)
    await session.commit()
    return result


@router.post("/batch", summary="批量操作")
async def batch(payload: dict, session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await WorkOrderService(session).batch(payload)
    await session.commit()
    return result


@router.get("/{wo_id}/qr-payload", summary="工单二维码内容")
async def qr_payload(wo_id: int, session: AsyncSession = Depends(get_db),
                     ctx=Depends(require_any("work_order:view", "work_order:print"))):
    return await WorkOrderService(session).qr_payload(wo_id)


@router.get("/{wo_id}/flow-card", summary="流转卡数据")
async def flow_card(wo_id: int, session: AsyncSession = Depends(get_db),
                    ctx=Depends(require_any("work_order:view", "work_order:print"))):
    return await WorkOrderService(session).flow_card(wo_id)


@router.get("/{wo_id}/delay-impact", summary="延期影响分析")
async def delay_impact(wo_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await WorkOrderService(session).delay_impact(wo_id)


@router.post("/{wo_id}/issue-material", summary="工单领料")
async def issue_material(wo_id: int, payload: dict,
                         session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await WorkOrderService(session).issue_material(wo_id, payload)
    await session.commit()
    return result


@router.post("/{wo_id}/return-material", summary="工单退料")
async def return_material(wo_id: int, payload: dict,
                          session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await WorkOrderService(session).return_material(wo_id, payload)
    await session.commit()
    return result
