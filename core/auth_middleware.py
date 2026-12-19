# -*- coding: utf-8 -*-
"""core.auth_middleware —— 默认拒绝的 Cookie 会话 + 设备签名鉴权。

进入业务路由前完成：

1. 生产环境拒绝明文 API（登录凭据永远不会经 HTTP 传输）；
2. 仅显式公开端点放行，其余路径（包括旧 /chat、/download、/skills）都必须登录；
3. 验证 ``__Host-jac_session``、账号会话代次、闲置/绝对过期、设备公钥签名、
   时间戳与一次性序号；
4. 把服务端解析出的用户、会话和设备写入 ``request.state``；
5. 长连接/流式响应定期复核会话，账号被其他设备登录后停止继续输出。
"""
from __future__ import annotations

import logging
import time

from fastapi import Request

from core.api_errors import ErrorCode, ApiError, path_forbidden, unauthorized
from routes.api_v1.envelope import error_response
from services.auth_cookies import clear_session_cookie, set_session_cookie
from core.permissions import enforce_request_permissions
from services.auth_settings import (
    COOKIE_SESSION,
    client_ip,
    get_config,
    request_scheme,
)

logger = logging.getLogger("jac_s800.auth_middleware")

PUBLIC_PATHS = frozenset(
    {
        "/health",
        "/api/v1/ping",
        "/api/v1/auth/captcha",
        "/api/v1/auth/login",
        "/api/v1/auth/register/request",
        "/api/v1/auth/register/verify",
        "/api/v1/auth/password/forgot",
        "/api/v1/auth/password/verify",
        "/api/v1/auth/password/reset",
        "/api/v1/auth/auto-login",
        "/api/v1/auth/logout",
    }
)

_PENDING_ALLOWED = frozenset({"/api/v1/auth/device/activate"})
_PASSWORD_CHANGE_ALLOWED = frozenset({
    "/api/v1/auth/password/change", "/api/v1/auth/me", "/api/v1/auth/password/status",
})


def _is_public(path: str, method: str) -> bool:
    if method.upper() == "OPTIONS":
        return True
    return path in PUBLIC_PATHS


def _raw_target(request: Request) -> tuple[str, str]:
    raw = request.scope.get("raw_path")
    if isinstance(raw, (bytes, bytearray)):
        target = bytes(raw).decode("latin-1")
    else:
        target = str(request.url.path or "/")
    if "?" in target:
        path, _, query = target.partition("?")
    else:
        path, query = target, ""
    raw_query = request.scope.get("query_string")
    if isinstance(raw_query, (bytes, bytearray)) and raw_query:
        query = bytes(raw_query).decode("latin-1")
    return path or "/", query


def _origin_allowed(request: Request, scheme: str) -> bool:
    origin = (request.headers.get("origin") or "").strip()
    if not origin:
        return True
    allowed = set()
    public_origin = str(get_config().get("public_origin") or "").strip().rstrip("/")
    if public_origin:
        allowed.add(public_origin)
    host = request.headers.get("host") or ""
    if host:
        allowed.add(f"{scheme}://{host}")
    cors = request.app.state.cors_origins if hasattr(request.app.state, "cors_origins") else []
    allowed.update(cors or [])
    return origin.rstrip("/") in allowed


def _audit_block(request: Request, reason: str, *, actor: str | None = None) -> None:
    try:
        from core import audit_log

        user = getattr(getattr(request, "state", None), "user", None) or {}
        audit_log.emit(
            "http.blocked", "blocked", actor=actor or user.get("userUid"),
            request_id=getattr(request.state, "trace_id", None),
            route=f"{request.method} {request.url.path}", reason=reason,
        )
    except Exception:  # noqa: BLE001
        pass


def _error(err: ApiError, *, clear_cookie: bool = False):
    resp = error_response(err)
    if clear_cookie:
        clear_session_cookie(resp)
    resp.headers.setdefault("X-Server-Time", str(int(time.time() * 1000)))
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    return resp


def _wrap_streaming(response, auth):
    """对 SSE / 下载流定期复核会话，避免被踢设备继续接收数据。"""
    original = getattr(response, "body_iterator", None)
    if original is None:
        return

    async def guarded():
        last_check = time.monotonic()
        try:
            async for chunk in original:
                now = time.monotonic()
                if now - last_check >= 5.0:
                    from services import auth as auth_service

                    try:
                        alive = auth_service.session_still_valid(auth.session_id, auth.epoch)
                    except Exception:  # noqa: BLE001 - 数据库短暂故障时宁可终止流
                        alive = False
                    if not alive:
                        break
                    last_check = now
                yield chunk
        finally:
            close = getattr(original, "aclose", None)
            if close:
                try:
                    await close()
                except Exception:  # noqa: BLE001
                    pass

    response.body_iterator = guarded()


async def auth_middleware(request: Request, call_next):
    from services import auth as auth_service

    path, query = _raw_target(request)
    method = request.method.upper()
    scheme = request_scheme(request)
    cfg = get_config()
    secure_request = scheme == "https"

    # 监控探针保留明文可用；认证 API 与业务 API 一律不得在 HTTP 上传输凭据。
    if bool(cfg.get("require_https", True)) and not secure_request and path != "/health":
        _audit_block(request, "https_required")
        resp = _error(ApiError(
            ErrorCode.PATH_FORBIDDEN,
            "必须通过 HTTPS 访问",
            hint="请使用 https:// 地址；HTTP API 不会接收登录凭据",
            detail={"reason": "https_required"},
        ))
        return resp

    if not _is_public(path, method):
        if method not in ("GET", "HEAD", "OPTIONS") and not _origin_allowed(request, scheme):
            _audit_block(request, "origin_denied")
            return _error(path_forbidden("请求来源不被允许", detail={"reason": "origin"}))

        raw_session = request.cookies.get(COOKIE_SESSION) or ""
        if not raw_session:
            _audit_block(request, "missing_session")
            return _error(unauthorized("请先登录", detail={"reason": "missing"}))

        try:
            ctx = auth_service.authenticate_request(
                raw_session, method=method, path=path, query=query,
                headers=request.headers, scheme=scheme, ip=client_ip(request),
            )
        except ApiError as exc:
            clear = exc.code == ErrorCode.UNAUTHORIZED
            resp = _error(exc, clear_cookie=clear)
            if secure_request:
                resp.headers["Strict-Transport-Security"] = "max-age=31536000"
            return resp
        except Exception:  # noqa: BLE001
            logger.exception("鉴权失败 | path=%s", path)
            return _error(ApiError(
                ErrorCode.STORE_UNAVAILABLE, "认证服务暂不可用，请稍后重试"
            ))

        if ctx.pending and path not in _PENDING_ALLOWED:
            _audit_block(request, "activation_required", actor=ctx.user.get("userUid"))
            return _error(path_forbidden("请先完成设备验证",
                                         detail={"reason": "activation_required"}))
        if (not ctx.pending and ctx.password_change_required
                and path not in _PASSWORD_CHANGE_ALLOWED):
            _audit_block(request, "password_change_required", actor=ctx.user.get("userUid"))
            return _error(path_forbidden(
                "当前密码需要修改后才能继续访问",
                detail={"reason": ctx.password_change_reason or "password_change_required"},
            ))
        request.state.user = ctx.user
        request.state.user_id = ctx.user_id
        request.state.session_id = ctx.session_id
        request.state.auth = ctx
        request.state.auth_epoch = ctx.epoch
        try:
            enforce_request_permissions(request, method, path)
        except ApiError as exc:
            return _error(exc)

        response = await call_next(request)
        if ctx.rotated_session:
            set_session_cookie(response, ctx.rotated_session)
        _wrap_streaming(response, ctx)
    else:
        if method not in ("GET", "HEAD", "OPTIONS") and not _origin_allowed(request, scheme):
            _audit_block(request, "origin_denied")
            return _error(path_forbidden("请求来源不被允许", detail={"reason": "origin"}))
        response = await call_next(request)

    if response.status_code == 401 and request.cookies.get(COOKIE_SESSION):
        clear_session_cookie(response)
    if secure_request:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    response.headers.setdefault("X-Server-Time", str(int(time.time() * 1000)))
    if path.startswith("/api/v1/auth/"):
        response.headers.setdefault("Cache-Control", "no-store")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response
