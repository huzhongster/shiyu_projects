"""接口层公共依赖：数据库会话、请求上下文、权限校验。"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable, Sequence
from typing import Any

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.context import RequestContext, get_ctx, reset_ctx, set_ctx
from app.core.errors import AppError, ErrorCode
from app.core.security import decode_token
from app.infra.db import get_session
from app.repositories.system_repo import SessionRepo, UserRepo
from app.services.auth_service import AuthService

settings = get_settings()

#: 账号到期后仍可访问的路径（相对 ``settings.api_prefix``）。
#: 目的：让用户能登录、看提醒、并完成在线续费，其余业务一律 40201。
EXPIRED_ALLOWED_PATHS: tuple[str, ...] = (
    "/billing",
    "/auth",
    "/tenants",
    "/notifications",
    "/meta",
    "/health",
)


def _expired_path_allowed(request: Request) -> bool:
    path = request.url.path
    prefix = settings.api_prefix
    if prefix and path.startswith(prefix):
        path = path[len(prefix):]
    return any(path == item or path.startswith(item + "/") for item in EXPIRED_ALLOWED_PATHS)



def client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization") or ""
    scheme, _, token = header.partition(" ")
    if scheme.lower() not in ("bearer", "token") or not token:
        return None
    return token.strip()


def device_of(request: Request) -> str:
    return (request.headers.get("x-device") or request.headers.get("x-client") or "WEB").upper()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async for session in get_session():
        yield session


async def current_ctx(
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> AsyncGenerator[RequestContext, None]:
    """解析 Bearer 令牌并构建请求上下文（含权限与数据范围）。"""
    existing = get_ctx()
    if existing.user_id:
        yield existing
        return

    token = bearer_token(request)
    if not token:
        raise AppError(ErrorCode.UNAUTHENTICATED)

    claims = decode_token(token, expected_type="access")
    user_id = int(claims.get("sub") or 0)
    tenant_id = int(claims.get("tid") or 0)
    if not user_id or not tenant_id:
        raise AppError(ErrorCode.TOKEN_INVALID)

    # 先落地"最小上下文"：仓储层按 tenant_id 过滤，必须先于查库设置。
    bootstrap = set_ctx(RequestContext(
        tenant_id=tenant_id,
        user_id=user_id,
        device=device_of(request),
        ip=client_ip(request),
        trace_id=getattr(request.state, "trace_id", "anonymous"),
    ))
    user = await UserRepo(session).get_by_id(user_id)
    if user is None or user.status != "ACTIVE":
        reset_ctx(bootstrap)
        raise AppError(ErrorCode.TOKEN_EXPIRED, "登录状态已失效，请重新登录")

    # 账号到期：存量会话在下一次请求时立即失效（每天查库，故无需主动吊销）。
    # 受限登录模式下仅放行续费白名单，让用户能自己把自己救回来。
    from app.services.expiry_service import expired_detail, is_expired

    if is_expired(getattr(user, "expire_at", None)):
        if not settings.billing_allow_expired_login or not _expired_path_allowed(request):
            reset_ctx(bootstrap)
            raise AppError(
                ErrorCode.ACCOUNT_EXPIRED,
                "账号已到期，请充值续费后继续使用",
                detail=expired_detail(user.expire_at),
            )

    # 会话被注销 / 改密 / 重新登录后，旧的访问令牌立即失效。
    if await SessionRepo(session).is_revoked(str(claims.get("jti") or "")):
        reset_ctx(bootstrap)
        raise AppError(ErrorCode.SESSION_REVOKED, "登录状态已失效，请重新登录")

    service = AuthService(session)
    ctx = await service.build_context(user, device=device_of(request), ip=client_ip(request))
    ctx.user_agent = request.headers.get("user-agent")
    ctx.trace_id = getattr(request.state, "trace_id", ctx.trace_id)
    reset_ctx(bootstrap)
    token_handle = set_ctx(ctx)
    request.state.ctx = ctx
    try:
        yield ctx
    finally:
        reset_ctx(token_handle)


def require_perm(*codes: str, mode: str = "any") -> Callable[..., Any]:
    """权限校验依赖。``mode`` 为 ``any``（默认）或 ``all``。"""

    async def _checker(ctx: RequestContext = Depends(current_ctx)) -> RequestContext:
        if not codes:
            return ctx
        if ctx.is_admin or "*" in ctx.permissions:
            return ctx
        if mode == "all":
            allowed = ctx.has_all(*codes)
        else:
            allowed = ctx.has(*codes)
        if not allowed:
            raise AppError(
                ErrorCode.FORBIDDEN_PERMISSION, "无操作权限",
                detail={"required": list(codes), "mode": mode},
            )
        return ctx

    return _checker


def require_any(*codes: str) -> Callable[..., Any]:
    return require_perm(*codes, mode="any")


def require_all(*codes: str) -> Callable[..., Any]:
    return require_perm(*codes, mode="all")


async def open_ctx(
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> AsyncGenerator[RequestContext, None]:
    """开放平台请求上下文（IF-09~IF-22）。

    与站内 ``current_ctx`` 的差别：没有站内登录用户，权限集合来自应用的
    ``scopes``，因此每个开放接口都必须再显式声明 ``require_scope``。
    鉴权支持 ``Bearer <token>`` 与 HMAC 头签名两种模式，见
    ``OpenPlatformService.authenticate``。
    """
    from app.services.open_platform_service import OpenPlatformService

    existing = get_ctx()
    if existing.device == "API" and existing.tenant_id:
        yield existing
        return

    # 先把"最小上下文"落下去：仓储层按 tenant_id 过滤，鉴权过程中就要读库。
    bootstrap = set_ctx(RequestContext(
        device="API",
        ip=client_ip(request),
        trace_id=getattr(request.state, "trace_id", "open-api"),
    ))
    service = OpenPlatformService(session)
    try:
        app_row = await service.authenticate(request)
        ctx = RequestContext(
            tenant_id=app_row.tenant_id,
            # 开放调用没有站内身份，用 0 明确区分"机器身份"
            user_id=0,
            device="API",
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
            permissions=set(service.scopes_of(app_row)),
            trace_id=getattr(request.state, "trace_id", "open-api"),
            is_admin=False,
        )
        request.state.open_app = app_row
        request.state.ctx = ctx
        handle = set_ctx(ctx)
        log_row = None
        try:
            log_row = await service.audit(request, app_row)
            yield ctx
        except AppError as exc:
            # 失败也要留痕（错误码写入 ``api_log.error_code``）
            await service.finish_audit(log_row, request, error_code=int(exc.code))
            raise
        else:
            await service.finish_audit(log_row, request)
            # 随机串/审计日志需要跨请求可见：读接口没有显式 commit，统一在此提交
            await session.commit()
        finally:
            reset_ctx(handle)
    finally:
        reset_ctx(bootstrap)


def require_scope(*scopes: str, mode: str = "any") -> Callable[..., Any]:
    """开放平台授权范围校验（``scope`` 形如 ``product:read``）。"""

    async def _checker(ctx: RequestContext = Depends(open_ctx)) -> RequestContext:
        if not scopes or "*" in ctx.permissions:
            return ctx
        allowed = ctx.has_all(*scopes) if mode == "all" else ctx.has(*scopes)
        if not allowed:
            raise AppError(
                ErrorCode.FORBIDDEN_PERMISSION, "应用未被授权访问该接口",
                detail={"required": list(scopes), "mode": mode},
            )
        return ctx

    return _checker


def open_app_of(request: Request) -> Any:
    """取当前开放平台应用（未鉴权时返回 ``None``）。"""
    return getattr(request.state, "open_app", None)


async def ensure_perms(ctx: RequestContext, *codes: str) -> None:
    """在控制器内部做二次校验（如批量操作逐行判断）。"""
    if not codes or ctx.is_admin or "*" in ctx.permissions:
        return
    if not ctx.has(*codes):
        raise AppError(
            ErrorCode.FORBIDDEN_PERMISSION, "无操作权限", detail={"required": list(codes)}
        )


def ids_of(payload: dict, *keys: str) -> list[int]:
    """从批量请求体里取出 id 列表。"""
    for key in keys:
        value = payload.get(key)
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            return [int(item) for item in value]
    return []


__all__ = [
    "get_db",
    "current_ctx",
    "require_perm",
    "require_any",
    "require_all",
    "ensure_perms",
    "client_ip",
    "device_of",
    "bearer_token",
    "ids_of",
]
