"""在线续费接口（F-PLT-4xx）。

分三组：

- **用户自助** ``/billing/...``：查套餐、预览、下单、支付、取消、查我的订单；
- **管理员** ``/billing/admin/...``：订单总览、套餐维护、退款；
- **渠道回调** ``POST /billing/callback/{channel}``：**无鉴权**，只靠签名与唯一索引
  保证安全，因此既不挂 ``current_ctx``，也不返回任何租户敏感数据。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.crud_router import build_crud_router
from app.api.deps import current_ctx, get_db, require_all
from app.api.envelope import EnvelopeRoute
from app.core.context import RequestContext
from app.services.billing_service import ExpiryNoticeService, OrderService, PlanService
from app.services.expiry_service import account_state, expired_detail

router = APIRouter(prefix="/billing", tags=["续费"], route_class=EnvelopeRoute)

admin_view = require_all("system:view")
admin_edit = require_all("system:user:edit")


# ------------------------------------------------------------------ 我的账号
@router.get("/account", tags=["续费"], summary="我的账号有效期状态")
async def my_account(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(current_ctx),
):
    from app.repositories.system_repo import UserRepo

    user = await UserRepo(session).require(ctx.user_id or 0, message="用户不存在")
    state = account_state(user.expire_at)
    state["account"] = user.account
    state["name"] = user.name
    state["canUseBusiness"] = state["state"] != "EXPIRED"
    return state


# ------------------------------------------------------------------ 套餐与订单（用户）
@router.get("/plans", tags=["续费"], summary="在售套餐")
async def plans(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(current_ctx),
):
    items = await PlanService(session).on_sale()
    try:
        from app.repositories.system_repo import UserRepo

        user = await UserRepo(session).get_by_id(ctx.user_id or 0)
        current = user.expire_at if user else None
    except Exception:  # pragma: no cover - 仅演示环境兜底
        current = None
    return {
        "items": items,
        "accountState": account_state(current),
    }


@router.post("/preview", tags=["续费"], summary="续费预览（金额与到期日）")
async def preview(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(current_ctx),
):
    return await OrderService(session).preview(
        (payload or {}).get("planId"), user_id=(payload or {}).get("userId") or ctx.user_id
    )


@router.post("/orders", tags=["续费"], summary="创建续费订单")
async def create_order(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(current_ctx),
):
    data = await OrderService(session).create(
        (payload or {}).get("planId"),
        client_uuid=(payload or {}).get("clientUuid"),
    )
    await session.commit()
    return data


@router.get("/orders", tags=["续费"], summary="我的续费订单")
async def my_orders(
    request: Request,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(current_ctx),
):
    params = {key: value for key, value in request.query_params.items() if value != ""}
    return await OrderService(session).list_page(params, mine=True)


@router.get("/orders/{order_no}", tags=["续费"], summary="订单详情")
async def order_detail(
    order_no: str,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(current_ctx),
):
    return await OrderService(session).detail(order_no)


@router.post("/orders/{order_no}/pay", tags=["续费"], summary="发起支付")
async def pay_order(
    order_no: str,
    payload: dict | None = None,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(current_ctx),
):
    data = await OrderService(session).pay(order_no, channel=(payload or {}).get("channel"))
    await session.commit()
    return data


@router.post("/orders/{order_no}/mock-pay", tags=["续费"], summary="模拟支付成功（演示）")
async def mock_pay(
    order_no: str,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(current_ctx),
):
    data = await OrderService(session).mock_notify(order_no)
    await session.commit()
    return data


@router.post("/orders/{order_no}/cancel", tags=["续费"], summary="取消订单")
async def cancel_order(
    order_no: str,
    payload: dict | None = None,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(current_ctx),
):
    data = await OrderService(session).cancel(order_no, reason=(payload or {}).get("reason"))
    await session.commit()
    return data


# ------------------------------------------------------------------ 渠道回调
@router.post(
    "/callback/{channel}",
    tags=["续费"],
    summary="支付渠道异步回调（无鉴权，靠签名）",
    include_in_schema=False,
)
async def pay_callback(
    channel: str,
    payload: dict,
    session: AsyncSession = Depends(get_db),
):
    data = await OrderService(session).handle_callback(channel, payload or {})
    await session.commit()
    return {"code": "SUCCESS", "alreadyPaid": data.get("alreadyPaid", False)}


# ------------------------------------------------------------------ 管理端
@router.get("/admin/orders", tags=["续费-管理"], summary="续费订单列表")
async def admin_orders(
    request: Request,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(admin_view),
):
    params = {key: value for key, value in request.query_params.items() if value != ""}
    return await OrderService(session).list_page(params)


@router.post("/admin/orders/{order_no}/refund", tags=["续费-管理"], summary="订单退款")
async def admin_refund(
    order_no: str,
    payload: dict | None = None,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(admin_edit),
):
    data = await OrderService(session).refund(order_no, reason=(payload or {}).get("reason"))
    await session.commit()
    return data


@router.post("/admin/close-expired", tags=["续费-管理"], summary="关闭超时未支付订单")
async def admin_close_expired(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(admin_edit),
):
    data = await OrderService(session).close_expired()
    await session.commit()
    return data


@router.post("/admin/notices/run", tags=["续费-管理"], summary="立即执行到期预警扫描")
async def admin_run_notices(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(admin_edit),
):
    data = await ExpiryNoticeService(session).run(tenant_id=ctx.tenant_id)
    await session.commit()
    return data


@router.get("/admin/notices", tags=["续费-管理"], summary="到期预警发送记录")
async def admin_notices(
    request: Request,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(admin_view),
):
    params = {key: value for key, value in request.query_params.items() if value != ""}
    return await ExpiryNoticeService(session).list_page(params)


@router.get("/admin/expired-detail", tags=["续费-管理"], summary="到期提示文案（自检用）")
async def admin_expired_detail(
    expireAt: str | None = None,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(admin_view),
):
    from app.services.expiry_service import parse_expire

    return expired_detail(parse_expire(expireAt))


# 套餐维护走通用 CRUD 工厂
def _plan_extra(api: APIRouter) -> None:
    @api.get("/on-sale", summary="在售套餐（管理端）")
    async def on_sale(
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(admin_view),
    ):
        return {"items": await PlanService(session).on_sale()}


router.include_router(build_crud_router(
    service_cls=PlanService, prefix="/admin/plans", tags=["续费-管理"],
    perm="system", summary_name="套餐", extra=_plan_extra,
))

__all__ = ["router"]
