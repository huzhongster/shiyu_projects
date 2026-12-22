"""认证端点。"""
from __future__ import annotations

from fastapi import APIRouter, Body, Request, Response

from app.api.deps import CurrentUser, DbSession
from app.core.config import settings
from app.core.errors import UnauthorizedError
from app.core.ratelimit import limiter
from app.schemas import (
    AuthResponse,
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    UserPublic,
)
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])

_REFRESH_COOKIE = "skillhub_rt"
_COOKIE_PATH = "/api/v1/auth"


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _set_refresh_cookie(response: Response, raw_token: str, max_age: int) -> None:
    """刷新令牌同时下发到 HttpOnly Cookie，前端 JS 读不到，降低 XSS 影响面。"""
    response.set_cookie(
        key=_REFRESH_COOKIE,
        value=raw_token,
        max_age=max_age,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        path=_COOKIE_PATH,
    )


@router.post("/register", response_model=AuthResponse, status_code=201)
def register(payload: RegisterRequest, request: Request, response: Response, db: DbSession) -> AuthResponse:
    ip = _client_ip(request)
    limiter.check(f"register:{ip}", settings.rate_limit_login_per_minute)

    service = AuthService(db)
    user, tokens = service.register(
        email=payload.email, password=payload.password, display_name=payload.display_name
    )
    _set_refresh_cookie(response, tokens.refresh_token, tokens.refresh_expires_in)
    return AuthResponse(user=AuthService.to_public(user), tokens=tokens)


@router.post("/login", response_model=AuthResponse)
def login(payload: LoginRequest, request: Request, response: Response, db: DbSession) -> AuthResponse:
    ip = _client_ip(request)
    limiter.check(f"login:{ip}", settings.rate_limit_login_per_minute)

    service = AuthService(db)
    user, tokens = service.login(
        email=payload.email,
        password=payload.password,
        user_agent=request.headers.get("user-agent"),
        client_ip=ip,
    )
    _set_refresh_cookie(response, tokens.refresh_token, tokens.refresh_expires_in)
    return AuthResponse(user=AuthService.to_public(user), tokens=tokens)


@router.post("/refresh", response_model=AuthResponse)
def refresh(
    request: Request,
    response: Response,
    db: DbSession,
    payload: RefreshRequest | None = Body(default=None),
) -> AuthResponse:
    """刷新访问令牌。

    body 里的 refresh_token 可选：优先用 body（原生/移动端），
    缺失时回落到 HttpOnly Cookie（浏览器）。两者都没有才判失败。
    """
    ip = _client_ip(request)
    limiter.check(f"refresh:{ip}", settings.rate_limit_login_per_minute * 6)

    raw = (payload.refresh_token if payload else None) or request.cookies.get(_REFRESH_COOKIE) or ""
    if not raw:
        raise UnauthorizedError("缺少刷新令牌，请重新登录")
    service = AuthService(db)
    user, tokens = service.refresh(
        raw_refresh_token=raw,
        user_agent=request.headers.get("user-agent"),
        client_ip=ip,
    )
    _set_refresh_cookie(response, tokens.refresh_token, tokens.refresh_expires_in)
    return AuthResponse(user=AuthService.to_public(user), tokens=tokens)


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    db: DbSession,
    payload: RefreshRequest | None = Body(default=None),
) -> Response:
    """登出：撤销该 refresh token 及其同用户所有活跃令牌。body 可选。"""
    raw = (payload.refresh_token if payload else None) or request.cookies.get(_REFRESH_COOKIE)
    AuthService(db).logout(raw_refresh_token=raw, user_id=None)
    response.delete_cookie(_REFRESH_COOKIE, path=_COOKIE_PATH)
    return Response(status_code=204)


@router.get("/me", response_model=UserPublic)
def me(user: CurrentUser) -> UserPublic:
    return UserPublic.model_validate(user)
