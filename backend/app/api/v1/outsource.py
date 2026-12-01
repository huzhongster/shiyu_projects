"""委外（外协）单接口。

路由前缀 ``/outsource-orders``，权限沿用工单体系：
``work_order:view`` 只读，``work_order:create`` 新建，``work_order:update`` 发外/回厂/关闭。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.outsource_service import OutsourceService

router = APIRouter(prefix="/outsource-orders", tags=["委外单"], route_class=EnvelopeRoute)

view = require_any("work_order:view")
edit = require_all("work_order:update")
create = require_all("work_order:create")


@router.get("", summary="委外单列表")
async def list_orders(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await OutsourceService(session).list_page(dict(request.query_params))


@router.get("/{oid}", summary="委外单详情")
async def detail(oid: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await OutsourceService(session).detail(oid)


@router.post("", summary="新建委外单")
async def create_order(payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(create)):
    result = await OutsourceService(session).create(payload)
    await session.commit()
    return result


@router.put("/{oid}", summary="修改委外单")
async def update_order(oid: int, payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(edit)):
    result = await OutsourceService(session).update(oid, payload)
    await session.commit()
    return result


@router.post("/{oid}/send", summary="发外")
async def send(oid: int, payload: dict | None = None, session: AsyncSession = Depends(get_db),
               ctx=Depends(edit)):
    result = await OutsourceService(session).send(oid, payload or {})
    await session.commit()
    return result


@router.post("/{oid}/receive", summary="回厂")
async def receive(oid: int, payload: dict, session: AsyncSession = Depends(get_db),
                  ctx=Depends(edit)):
    result = await OutsourceService(session).receive(oid, payload)
    await session.commit()
    return result


@router.post("/{oid}/cancel", summary="取消委外单")
async def cancel(oid: int, payload: dict | None = None, session: AsyncSession = Depends(get_db),
                 ctx=Depends(edit)):
    result = await OutsourceService(session).cancel(oid, payload or {})
    await session.commit()
    return result


@router.post("/{oid}/close", summary="关闭委外单")
async def close(oid: int, session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await OutsourceService(session).close(oid)
    await session.commit()
    return result


@router.delete("/{oid}", summary="删除委外单")
async def delete_order(oid: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(require_all("work_order:delete"))):
    result = await OutsourceService(session).delete(oid)
    await session.commit()
    return result
