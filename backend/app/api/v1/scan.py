"""PDA 扫码接口（KIO-03）：内容解析 → 业务对象 + 动作。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_ctx, get_db
from app.api.envelope import EnvelopeRoute
from app.services.scan_service import ScanService

router = APIRouter(prefix="/scan", tags=["移动-PDA"],
                   route_class=EnvelopeRoute)


@router.post("/resolve", summary="解析扫码内容")
async def resolve(payload: dict, session: AsyncSession = Depends(get_db),
                  ctx=Depends(current_ctx)):
    # 任意登录用户（含 PDA 端）均可解析；数据范围由后续动作接口约束。
    return await ScanService(session).resolve(payload.get("content") or "")


__all__ = ["router"]
