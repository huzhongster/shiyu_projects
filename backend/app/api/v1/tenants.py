"""租户开户（自助注册工厂）。

这是「从 0 到 1」的起点：一个还没登录的人，凭一个工厂名称就能开出一个完整
可用的租户，随后立刻拿到令牌进入初始化向导。

设计要点
--------
- **匿名端点**：不加 ``current_ctx``，否则就永远开不出第一个租户；
- **控制器层开关**：``APP_REGISTER_MODE != OPEN`` 时返回 ``40303``，但服务函数
  保持公开 —— ``app.cli seed`` 等特权脚本不受该开关影响（本项目踩过把 gate 写进
  service 导致内部工具被一起锁死的坑）；
- **一次事务**：``register_tenant`` 只 flush，成功才 commit，失败整段回滚，
  绝不留半成品租户；
- **令牌即刻可用**：开户成功后签发 access/refresh，省掉「注册完还要再登录一次」。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, device_of, get_db
from app.api.envelope import EnvelopeRoute
from app.core.config import settings
from app.core.context import RequestContext, reset_ctx, set_ctx
from app.core.errors import AppError, ErrorCode
from app.services.auth_service import AuthService
from app.services.onboarding_service import OnboardingService

router = APIRouter(prefix="/tenants", tags=["租户开户"], route_class=EnvelopeRoute)


async def _issue_session(
    session: AsyncSession,
    request: Request,
    *,
    tenant_id: int,
    timezone: str | None = None,
    account: str,
    password: str,
) -> dict:
    """用刚建好的账号走一次标准登录流程，返回与 ``/auth/login`` 同构的载荷。"""
    token = set_ctx(
        RequestContext(
            tenant_id=tenant_id,
            device=device_of(request),
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
            trace_id=getattr(request.state, "trace_id", None) or "register",
            timezone=timezone or "Asia/Shanghai",
        )
    )
    try:
        return await AuthService(session).login(
            {"account": account, "password": password},
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
            device=device_of(request),
        )
    finally:
        reset_ctx(token)


@router.post("/register", summary="自助开户（创建工厂并登录）")
async def register_tenant(payload: dict, request: Request,
                          session: AsyncSession = Depends(get_db)):
    if not settings.register_open:
        raise AppError(
            ErrorCode.FEATURE_DISABLED,
            "当前环境未开放自助开户，请联系管理员开通",
            detail={"registerMode": settings.register_mode},
        )

    result = await OnboardingService(session).register_tenant(
        payload, ip=client_ip(request)
    )
    tenant = result["tenant"]
    admin = result["admin"]
    password = str(payload.get("password") or "")

    session_payload = await _issue_session(
        session,
        request,
        tenant_id=tenant["id"],
        account=admin["account"],
        password=password,
    )
    await session.commit()

    return {
        **session_payload,
        "tenant": tenant,
        "registered": {
            "admin": admin,
            "seeded": result["seeded"],
        },
    }


@router.get("/probe", summary="探测开户可用性（注册页展示用）")
async def probe():
    """供注册页在渲染前判断「这个环境到底能不能自助开户」。"""
    return {
        "registerMode": settings.register_mode,
        "open": settings.register_open,
        "trialDays": settings.register_trial_days,
        # 注册页据此决定是否展示「请输入工厂编码」，默认留空由服务端生成
        "tenantCodeEditable": True,
    }
