"""报废单接口（MF-032 / QM-020）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.scrap_service import ScrapService

router = APIRouter(prefix="/scrap-orders", tags=["报废单"], route_class=EnvelopeRoute)

view = require_any("quality:view")
create = require_all("quality:create")
handle = require_all("quality:handle")


def _svc(session: AsyncSession) -> ScrapService:
    return ScrapService(session)


@router.get("/meta", summary="报废单字典与号码规则")
async def meta(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).meta()


@router.get("/stats", summary="报废单汇总")
async def stats(request: Request, session: AsyncSession = Depends(get_db),
                ctx=Depends(view)):
    return await _svc(session).stats(dict(request.query_params))


@router.get("", summary="报废单列表")
async def list_scraps(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await _svc(session).page(dict(request.query_params))


@router.get("/{scrap_id}", summary="报废单详情")
async def detail(scrap_id: int, session: AsyncSession = Depends(get_db),
                 ctx=Depends(view)):
    return await _svc(session).detail(scrap_id)


@router.post("", summary="新建报废单")
async def create_scrap(payload: dict, session: AsyncSession = Depends(get_db),
                       ctx=Depends(create)):
    result = await _svc(session).create(payload)
    await session.commit()
    return result


@router.put("/{scrap_id}", summary="修改报废单")
async def update_scrap(scrap_id: int, payload: dict,
                       session: AsyncSession = Depends(get_db), ctx=Depends(create)):
    result = await _svc(session).update(scrap_id, payload)
    await session.commit()
    return result


@router.delete("/{scrap_id}", summary="删除报废单")
async def delete_scrap(scrap_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(create)):
    result = await _svc(session).delete(scrap_id)
    await session.commit()
    return result


@router.post("/{scrap_id}/submit", summary="提交审批")
async def submit(scrap_id: int, payload: dict | None = None,
                 session: AsyncSession = Depends(get_db), ctx=Depends(create)):
    result = await _svc(session).submit(scrap_id)
    await session.commit()
    return result


@router.post("/{scrap_id}/withdraw", summary="撤回审批")
async def withdraw(scrap_id: int, payload: dict | None = None,
                   session: AsyncSession = Depends(get_db), ctx=Depends(create)):
    result = await _svc(session).withdraw(scrap_id)
    await session.commit()
    return result


@router.post("/{scrap_id}/approve", summary="审批通过")
async def approve(scrap_id: int, payload: dict | None = None,
                  session: AsyncSession = Depends(get_db), ctx=Depends(handle)):
    result = await _svc(session).approve(scrap_id, payload or {})
    await session.commit()
    return result


@router.post("/{scrap_id}/reject", summary="驳回")
async def reject(scrap_id: int, payload: dict | None = None,
                 session: AsyncSession = Depends(get_db), ctx=Depends(handle)):
    result = await _svc(session).reject(scrap_id, payload or {})
    await session.commit()
    return result


@router.post("/{scrap_id}/execute", summary="执行报废出库")
async def execute(scrap_id: int, payload: dict | None = None,
                  session: AsyncSession = Depends(get_db), ctx=Depends(handle)):
    result = await _svc(session).execute(scrap_id, payload or {})
    await session.commit()
    return result


@router.post("/{scrap_id}/cancel", summary="撤销报废单")
async def cancel(scrap_id: int, payload: dict | None = None,
                 session: AsyncSession = Depends(get_db), ctx=Depends(create)):
    result = await _svc(session).cancel(scrap_id, payload or {})
    await session.commit()
    return result
