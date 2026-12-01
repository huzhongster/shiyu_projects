"""开放接口（无需登录）：健康检查、版本信息与能力声明。

对外开放的业务接口（如第三方订单推送）应在此模块内以独立前缀
``/open/v1`` 暴露，并通过 API Key 头 ``X-Api-Key`` 校验，见
``docs/02`` §6。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.envelope import EnvelopeRoute
from app.core.config import settings

router = APIRouter(prefix="/open", tags=["开放接口"], route_class=EnvelopeRoute)


@router.get("/health", summary="健康检查")
async def health():
    return {"status": "ok", "app": settings.app_name, "env": settings.env}


@router.get("/ping", summary="连通性探测")
async def ping():
    return {"pong": True}


@router.get("/version", summary="版本信息")
async def version():
    return {
        "app": settings.app_name,
        "env": settings.env,
        "apiPrefix": settings.api_prefix,
        "debug": settings.debug,
    }
