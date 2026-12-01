"""租户定制健康度接口（F-PLT-007）。

- ``GET  /health``          实时计算（不落库）
- ``POST /health/refresh``  计算并写入当日快照
- ``GET  /health/history``  历史趋势
- ``GET  /health/effort``   实施工时汇总
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.core.context import RequestContext
from app.services.health_service import EXPORT_LIMIT, TIERS, WEIGHTS, HealthService

router = APIRouter(prefix="/health", tags=["定制健康度"], route_class=EnvelopeRoute)

view = require_any("config:view", "system:view")
edit = require_all("config:update")


@router.get("", tags=["定制健康度"], summary="定制健康度（实时）")
async def health_score(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    data = await HealthService(session).compute()
    data["weights"] = [
        {"key": key, "label": label, "weight": weight}
        for key, label, weight in WEIGHTS
    ]
    data["tiers"] = [
        {"code": code, "label": label, "upper": (None if limit == float("inf") else limit)}
        for limit, code, label in TIERS
    ]
    data["exportLimit"] = EXPORT_LIMIT
    return data


@router.post("/refresh", tags=["定制健康度"], summary="刷新当日健康度快照")
async def health_refresh(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(edit),
):
    result = await HealthService(session).refresh()
    await session.commit()
    return result


@router.get("/history", tags=["定制健康度"], summary="健康度趋势")
async def health_history(
    days: int = 30,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    return await HealthService(session).history(days=days)


@router.get("/effort", tags=["定制健康度"], summary="实施工时汇总")
async def health_effort(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    return await HealthService(session).effort_summary()


__all__ = ["router"]
