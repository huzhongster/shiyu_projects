"""AI 简报与图表标注接口（P0 / P2）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET  | ``/ai/briefing`` | 今日 AI 生产简报（命中快照时秒回） |
| POST | ``/ai/briefing/refresh`` | 强制重算（忽略 ``fact_hash``） |
| GET  | ``/ai/briefing/availability`` | 简报可用性（不依赖 ``ai:briefing`` 权限） |
| POST | ``/ai/annotations`` | 图表拐点检测 + 确定性归因 |
| POST | ``/ai/ask/suggestions`` 之外的推荐问句见 ``ai_ask`` |

权限沿用 ``ai:ask`` / ``report:view``：会看报表的人本来就该看到简报，
不额外增加一套角色配置（新权限码 ``ai:briefing`` 已种入 ``cli.py``，
后续想收紧只需把这里改成 ``require_any("ai:briefing")``）。
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_ctx, get_db, require_any
from app.api.envelope import EnvelopeRoute
from app.services.ai_briefing_service import AiBriefingService
from app.services.chart_annotation import ChartAnnotationService

router = APIRouter(prefix="/ai", tags=["AI 生产简报"], route_class=EnvelopeRoute)

viewer = require_any("ai:briefing", "ai:ask", "report:view")


@router.get("/briefing", summary="今日 AI 生产简报")
async def briefing(
    refresh: str | None = None,
    session: AsyncSession = Depends(get_db),
    ctx=Depends(viewer),
) -> dict:
    return await AiBriefingService(session).briefing({"refresh": refresh})


@router.post("/briefing/refresh", summary="强制重算今日简报")
async def refresh(
    session: AsyncSession = Depends(get_db),
    ctx=Depends(viewer),
) -> dict:
    return await AiBriefingService(session).briefing({"refresh": 1})


@router.get("/briefing/availability", summary="AI 简报可用性")
async def availability(
    session: AsyncSession = Depends(get_db),
    ctx=Depends(current_ctx),
) -> dict:
    """前端首屏探一次，决定是显示「AI 解读」还是「规则摘要」。

    不依赖 ``ai:briefing``：没权限也要能拿到 ``available=false`` 而不是 403。
    """
    from app.services.ai_config_service import AiConfigService

    config = await AiConfigService(session).resolve()
    permissions = set(getattr(ctx, "permissions", ()) or ())
    allowed = bool(getattr(ctx, "is_admin", False)) or bool(
        permissions & {"ai:briefing", "ai:ask", "report:view"}
    )
    reasons: list[str] = []
    if not config.get("configured"):
        reasons.append("大模型未配置")
    elif not config.get("enabled"):
        reasons.append("大模型已关闭")
    return {
        "available": allowed and not reasons,
        "allowed": allowed,
        "model": config.get("model") or "",
        "provider": config.get("provider") or "",
        "reasons": reasons,
    }


@router.post("/annotations", summary="图表拐点标注与归因")
async def annotations(
    payload: dict = Body(default_factory=dict),
    session: AsyncSession = Depends(get_db),
    ctx=Depends(viewer),
) -> dict:
    return await ChartAnnotationService(session).annotate(payload)
