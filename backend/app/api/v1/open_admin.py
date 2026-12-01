"""开放平台管理接口（SYS-13）：应用、Webhook 端点、投递记录与重放。

全部要求站内登录 + ``open_api`` 模块权限，与业务模块的权限模型一致。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.open_platform_service import OpenPlatformService
from app.services.webhook_service import WebhookService

router = APIRouter(prefix="/system/open-api", tags=["系统-开放平台"],
                   route_class=EnvelopeRoute)

view = require_any("open_api:view")
manage = require_all("open_api:create", "open_api:update")
remove = require_all("open_api:delete")
op_perm = require_any("open_api:test", "open_api:replay", "open_api:update")


# --------------------------------------------------------------------- meta
@router.get("/meta", summary="能力声明（范围/事件/签名说明）")
async def meta(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    data = OpenPlatformService.meta()
    data["webhook"] = WebhookService.meta()
    return data


@router.get("/stats", summary="Webhook 投递统计")
async def stats(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await WebhookService(session).stats()


# ---------------------------------------------------------------------- apps
@router.get("/apps", summary="应用列表")
async def apps(request: Request, session: AsyncSession = Depends(get_db),
               ctx=Depends(view)):
    return await OpenPlatformService(session).apps_page(dict(request.query_params))


@router.get("/apps/{app_id}", summary="应用详情")
async def app_detail(app_id: int, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await OpenPlatformService(session).app_detail(app_id)


@router.post("/apps", summary="新建应用（明文密钥仅返回一次）")
async def create_app(payload: dict, session: AsyncSession = Depends(get_db),
                     ctx=Depends(manage)):
    result = await OpenPlatformService(session).create_app(payload)
    await session.commit()
    return result


@router.put("/apps/{app_id}", summary="修改应用（rotateSecret=true 轮换密钥）")
async def update_app(app_id: int, payload: dict,
                     session: AsyncSession = Depends(get_db),
                     ctx=Depends(manage)):
    result = await OpenPlatformService(session).update_app(app_id, payload)
    await session.commit()
    return result


@router.post("/apps/{app_id}/rotate-secret", summary="轮换密钥（旧令牌立即失效）")
async def rotate_secret(app_id: int, session: AsyncSession = Depends(get_db),
                        ctx=Depends(manage)):
    result = await OpenPlatformService(session).rotate_secret(app_id)
    await session.commit()
    return result


@router.delete("/apps/{app_id}", summary="删除应用")
async def delete_app(app_id: int, session: AsyncSession = Depends(get_db),
                     ctx=Depends(remove)):
    await OpenPlatformService(session).delete_app(app_id)
    await session.commit()


# ------------------------------------------------------------------ webhooks
@router.get("/webhooks", summary="Webhook 端点列表")
async def endpoints(request: Request, session: AsyncSession = Depends(get_db),
                    ctx=Depends(view)):
    return await WebhookService(session).endpoints_page(dict(request.query_params))


@router.get("/webhooks/{endpoint_id}", summary="Webhook 端点详情")
async def endpoint_detail(endpoint_id: int, session: AsyncSession = Depends(get_db),
                          ctx=Depends(view)):
    return await WebhookService(session).endpoint_detail(endpoint_id)


@router.post("/webhooks", summary="新建 Webhook 端点")
async def create_endpoint(payload: dict, session: AsyncSession = Depends(get_db),
                          ctx=Depends(manage)):
    result = await WebhookService(session).create_endpoint(payload)
    await session.commit()
    return result


@router.put("/webhooks/{endpoint_id}", summary="修改 Webhook 端点")
async def update_endpoint(endpoint_id: int, payload: dict,
                          session: AsyncSession = Depends(get_db),
                          ctx=Depends(manage)):
    result = await WebhookService(session).update_endpoint(endpoint_id, payload)
    await session.commit()
    return result


@router.delete("/webhooks/{endpoint_id}", summary="删除 Webhook 端点")
async def delete_endpoint(endpoint_id: int, session: AsyncSession = Depends(get_db),
                          ctx=Depends(remove)):
    await WebhookService(session).delete_endpoint(endpoint_id)
    await session.commit()


@router.post("/webhooks/{endpoint_id}/test", summary="测试发送（ping 事件）")
async def test_send(endpoint_id: int, session: AsyncSession = Depends(get_db),
                    ctx=Depends(op_perm)):
    result = await WebhookService(session).test_send(endpoint_id)
    await session.commit()
    return result


# ---------------------------------------------------------------- deliveries
@router.get("/deliveries", summary="投递记录列表")
async def deliveries(request: Request, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await WebhookService(session).deliveries_page(dict(request.query_params))


@router.post("/deliveries/{delivery_id}/replay", summary="人工重放")
async def replay(delivery_id: int, session: AsyncSession = Depends(get_db),
                 ctx=Depends(op_perm)):
    result = await WebhookService(session).resend(delivery_id)
    await session.commit()
    return result


@router.post("/deliveries/retry-dead", summary="死信重新排队")
async def retry_dead(session: AsyncSession = Depends(get_db), ctx=Depends(op_perm)):
    result = await WebhookService(session).retry_dead()
    await session.commit()
    return result


@router.post("/deliveries/dispatch", summary="手动触发一次待投递扫描")
async def dispatch(payload: dict | None = None,
                   session: AsyncSession = Depends(get_db),
                   ctx=Depends(op_perm)):
    limit = int((payload or {}).get("limit") or 50)
    result = await WebhookService(session).dispatch_pending(limit=limit)
    await session.commit()
    return result


__all__ = ["router"]
