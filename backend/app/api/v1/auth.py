"""认证与账号接口：登录、刷新、登出、当前用户、改密。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, current_ctx, device_of, get_db, require_all
from app.api.envelope import EnvelopeRoute
from app.core.config import settings
from app.core.context import RequestContext, reset_ctx, set_ctx
from app.core.errors import AppError, ErrorCode
from app.repositories.system_repo import TenantRepo
from app.services.auth_service import AuthService
from app.services.onboarding_service import OnboardingService

router = APIRouter(prefix="/auth", tags=["认证"], route_class=EnvelopeRoute)


@router.post("/login", summary="账号密码登录")
async def login(payload: dict, request: Request, session: AsyncSession = Depends(get_db)):
    tenant_code = str(payload.get("tenantCode") or "F001")
    tenant = await TenantRepo(session).by_code(tenant_code)
    if tenant is None:
        # 两种原因在接口层无法区分：租户号写错 / 库未初始化（没种子数据）或租户被停用
        raise AppError(
            ErrorCode.NOT_FOUND,
            "工厂不存在或已停用",
            detail={
                "tenantCode": tenant_code,
                "hint": "请确认租户号（演示环境为 F001），以及数据库是否已初始化"
                        "（alembic upgrade head + 种子数据）",
            },
        )

    token = set_ctx(RequestContext(
        tenant_id=tenant.id,
        device=device_of(request),
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
        trace_id=getattr(request.state, "trace_id", None) or "login",
        timezone=tenant.timezone or "Asia/Shanghai",
    ))
    try:
        service = AuthService(session)
        result = await service.login(
            payload,
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
            device=device_of(request),
        )
        await session.commit()
        return result
    finally:
        reset_ctx(token)


@router.post("/register", summary="员工自助注册（加入已有工厂）")
async def register(payload: dict, request: Request, session: AsyncSession = Depends(get_db)):
    """给「已经有工厂、但没有账号」的员工自己开一个号。

    与 ``/tenants/register`` 的分工：
    - ``/tenants/register``：连工厂都没有 → 建租户 + 首个管理员；
    - ``/auth/register``：工厂已在，只建一个人。

    两者共用 ``OnboardingService``，因此建号后的角色、部门、到期时间口径一致。
    """
    if not settings.register_open:
        raise AppError(
            ErrorCode.FEATURE_DISABLED,
            "当前环境未开放自助注册，请联系管理员开号",
            detail={"registerMode": settings.register_mode},
        )

    tenant_code = str(payload.get("tenantCode") or "F001")
    tenant = await TenantRepo(session).by_code(tenant_code)
    if tenant is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "工厂不存在或已停用",
            detail={"tenantCode": tenant_code, "hint": "请向管理员确认工厂编码"},
        )

    token = set_ctx(RequestContext(
        tenant_id=tenant.id,
        device=device_of(request),
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
        trace_id=getattr(request.state, "trace_id", None) or "register",
        timezone=tenant.timezone or "Asia/Shanghai",
    ))
    try:
        result = await OnboardingService(session).register_user(
            payload, ip=client_ip(request)
        )
        await session.commit()
        return {**result, "tenantCode": tenant.code}
    finally:
        reset_ctx(token)


@router.post("/refresh", summary="刷新访问令牌")
async def refresh(payload: dict, request: Request, session: AsyncSession = Depends(get_db)):
    refresh_token = str(payload.get("refreshToken") or "")
    if not refresh_token:
        raise AppError(ErrorCode.MISSING_PARAM, "refreshToken 不能为空", detail={"field": "refreshToken"})
    service = AuthService(session)
    result = await service.refresh(refresh_token, ip=client_ip(request))
    await session.commit()
    return result


@router.post("/logout", summary="退出登录")
async def logout(payload: dict | None = None, session: AsyncSession = Depends(get_db),
                 ctx: RequestContext = Depends(current_ctx)):
    jti = (payload or {}).get("jti")
    service = AuthService(session)
    result = await service.logout(jti=jti)
    await session.commit()
    return result


@router.get("/me", summary="当前登录用户信息")
async def me(session: AsyncSession = Depends(get_db), ctx: RequestContext = Depends(current_ctx)):
    return await AuthService(session).me()


@router.post("/password/change", summary="修改本人口令")
async def change_password(payload: dict, session: AsyncSession = Depends(get_db),
                          ctx: RequestContext = Depends(current_ctx)):
    result = await AuthService(session).change_password(payload)
    await session.commit()
    return result


@router.post("/password/reset", summary="管理员重置口令")
async def reset_password(payload: dict, session: AsyncSession = Depends(get_db),
                         ctx: RequestContext = Depends(require_all("system:user:edit"))):
    user_id = int(payload.get("userId") or 0)
    password = str(payload.get("newPassword") or "")
    if not user_id or not password:
        raise AppError(ErrorCode.MISSING_PARAM, "userId 与 newPassword 必填")
    result = await AuthService(session).reset_password(user_id, password)
    await session.commit()
    return result


@router.post("/unlock", summary="解锁账号")
async def unlock(payload: dict, session: AsyncSession = Depends(get_db),
                 ctx: RequestContext = Depends(require_all("system:user:edit"))):
    result = await AuthService(session).unlock(int(payload.get("userId") or 0))
    await session.commit()
    return result
