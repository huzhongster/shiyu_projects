# -*- coding: utf-8 -*-
"""routes.api_v1.auth_routes —— 登录、设备会话、改密与自助找回。"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from core.api_errors import ApiError, bad_param, store_unavailable, unauthorized
from routes.api_v1.envelope import Timer, new_trace_id, ok
from services import accounts, auth as auth_service
from services import notifications
from services.auth_cookies import (
    clear_auth_cookies,
    clear_session_cookie,
    remember_cookie_name,
    session_cookie_name,
    set_remember_cookie,
    set_session_cookie,
)
from services.auth_settings import client_ip, request_scheme

logger = logging.getLogger("jac_s800.routes.auth")

router = APIRouter(prefix="/auth", tags=["v1 · auth"])


class RegisterRequestBody(BaseModel):
    username: str = Field(..., max_length=64)
    password: str = Field(..., max_length=128)
    confirmPassword: str | None = None
    displayName: str | None = None
    email: str | None = Field(None, max_length=128)
    phone: str | None = Field(None, max_length=32)
    captchaId: str = Field(..., max_length=64)
    captchaCode: str = Field(..., max_length=16)


class RegisterVerifyBody(BaseModel):
    otpId: str = Field(..., max_length=64)
    code: str = Field(..., max_length=16)


class LoginBody(BaseModel):
    username: str = Field(..., max_length=64)
    password: str = Field(..., max_length=128)
    captchaId: str = Field(..., max_length=64)
    captchaCode: str = Field(..., max_length=16)
    deviceId: str | None = Field(None, description="浏览器生成的不透明设备标识（HTTPS 必填）")
    publicKey: dict[str, Any] | None = Field(None, description="WebCrypto ECDSA P-256 公钥 JWK（HTTPS 必填）")
    remember: bool = False


class PasswordChangeBody(BaseModel):
    currentPassword: str = Field(..., max_length=128)
    newPassword: str = Field(..., max_length=128)
    confirmPassword: str | None = None


class ForgotPasswordBody(BaseModel):
    username: str = Field(..., max_length=64)


class ResetCodeBody(BaseModel):
    otpId: str = Field(..., max_length=64)
    code: str = Field(..., max_length=16)


class PasswordResetBody(BaseModel):
    resetToken: str = Field(..., max_length=256)
    newPassword: str = Field(..., max_length=128)
    confirmPassword: str | None = None


def _client_meta(request: Request) -> tuple[str, str, str]:
    return client_ip(request), request.headers.get("user-agent") or "", request_scheme(request)


def _store_error(exc: Exception, action: str) -> ApiError:
    if isinstance(exc, ApiError):
        return exc
    if isinstance(exc, notifications.NotificationError):
        return store_unavailable(str(exc) or "通知通道不可用", detail={"op": action})
    logger.exception("[auth.%s] 处理异常", action)
    return store_unavailable("认证服务暂不可用，请稍后重试", detail={"op": action})


@router.get("/captcha", summary="获取一次性图形验证码（PNG，数字字母交替）")
def get_captcha(request: Request) -> dict[str, Any]:
    with Timer() as t:
        try:
            data = auth_service.get_captcha(ip=client_ip(request))
        except Exception as exc:  # noqa: BLE001
            raise _store_error(exc, "captcha") from exc
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/register/request", summary="提交注册申请并发送邮箱/短信验证码")
def register_request(body: RegisterRequestBody, request: Request) -> dict[str, Any]:
    if body.confirmPassword is not None and body.confirmPassword != body.password:
        raise bad_param("两次输入的密码不一致")
    ip, _, _ = _client_meta(request)
    with Timer() as t:
        try:
            data = accounts.request_registration(
                username=body.username, password=body.password,
                display_name=body.displayName or "", email=body.email or "",
                phone=body.phone or "", ip=ip,
                captcha_id=body.captchaId, captcha_code=body.captchaCode,
            )
        except Exception as exc:  # noqa: BLE001
            raise _store_error(exc, "register_request") from exc
    return ok(data, message="验证码已发送，请完成验证", query_ms=t.ms,
              trace_id=new_trace_id())


@router.post("/register/verify", summary="验证联系方式并提交待审批账号")
def register_verify(body: RegisterVerifyBody) -> dict[str, Any]:
    with Timer() as t:
        try:
            data = accounts.verify_registration(body.otpId, body.code)
        except Exception as exc:  # noqa: BLE001
            raise _store_error(exc, "register_verify") from exc
    return ok(data, message="注册申请已提交，等待管理员审批", query_ms=t.ms,
              trace_id=new_trace_id())


@router.post("/login", summary="用户名密码登录（需验证码，返回待激活 Cookie 会话）")
def login(body: LoginBody, request: Request, response: Response) -> dict[str, Any]:
    ip, ua, scheme = _client_meta(request)
    with Timer() as t:
        try:
            data = auth_service.login(
                body.username, body.password,
                captcha_id=body.captchaId, captcha_code=body.captchaCode,
                device_id=body.deviceId or "", public_key=body.publicKey,
                remember=bool(body.remember), ip=ip, user_agent=ua, scheme=scheme,
            )
        except Exception as exc:  # noqa: BLE001
            raise _store_error(exc, "login") from exc
    session_cookie = data.pop("sessionCookie", "")
    remember_cookie = data.pop("rememberToken", "")
    if session_cookie:
        set_session_cookie(response, session_cookie, scheme)
    if remember_cookie:
        set_remember_cookie(response, remember_cookie, scheme)
    message = "凭据校验通过，请完成设备验证" if data.get("activationRequired") else "登录成功"
    return ok(data, message=message, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/device/activate", summary="验证设备私钥持有权并激活会话")
def activate_device(request: Request, response: Response) -> dict[str, Any]:
    ctx = getattr(request.state, "auth", None)
    if not ctx:
        raise unauthorized("请先登录")
    ip, _, scheme = _client_meta(request)
    with Timer() as t:
        try:
            data = auth_service.activate_device(
                ctx.session_id, device_id=ctx.device_id, scheme=scheme, ip=ip,
            )
        except Exception as exc:  # noqa: BLE001
            raise _store_error(exc, "activate") from exc
    session_cookie = data.pop("sessionCookie", "")
    remember_cookie = data.pop("rememberToken", "")
    if session_cookie:
        set_session_cookie(response, session_cookie, scheme)
    if remember_cookie:
        set_remember_cookie(response, remember_cookie, scheme)
    return ok(data, message="设备验证通过", query_ms=t.ms, trace_id=new_trace_id())


@router.post("/auto-login", summary="使用轮换令牌与设备私钥自动登录")
def auto_login(request: Request, response: Response) -> dict[str, Any]:
    raw = request.scope.get("raw_path")
    target = bytes(raw).decode("latin-1") if isinstance(raw, (bytes, bytearray)) else request.url.path
    path, _, query = target.partition("?")
    raw_query = request.scope.get("query_string")
    if isinstance(raw_query, (bytes, bytearray)) and raw_query:
        query = bytes(raw_query).decode("latin-1")
    ip, _, scheme = _client_meta(request)
    raw_remember = request.cookies.get(remember_cookie_name(scheme)) or ""
    with Timer() as t:
        try:
            data = auth_service.auto_login(
                raw_remember, method=request.method, path=path or "/", query=query,
                headers=request.headers, ip=ip, scheme=scheme,
            )
        except Exception as exc:  # noqa: BLE001
            raise _store_error(exc, "auto_login") from exc
    set_session_cookie(response, data.get("sessionCookie") or "", scheme)
    set_remember_cookie(response, data.get("rememberCookie") or "", scheme)
    payload = {k: v for k, v in data.items() if k not in ("sessionCookie", "rememberCookie")}
    return ok(payload, message="自动登录成功", query_ms=t.ms, trace_id=new_trace_id())


@router.post("/logout", summary="退出登录：默认删除会话与自动登录令牌")
def logout(
    request: Request,
    response: Response,
    keep_remember: int = Query(0, ge=0, le=1, description="1 = 只结束当前会话，保留 30 天自动登录令牌"),
) -> dict[str, Any]:
    scheme = request_scheme(request)
    raw_session = request.cookies.get(session_cookie_name(scheme)) or ""
    raw_remember = request.cookies.get(remember_cookie_name(scheme)) or ""
    with Timer() as t:
        try:
            removed = auth_service.logout(
                raw_session, raw_remember, ip=client_ip(request),
                keep_remember=bool(keep_remember),
            )
        except Exception as exc:  # noqa: BLE001
            raise _store_error(exc, "logout") from exc
    if keep_remember:
        clear_session_cookie(response, scheme)
    else:
        clear_auth_cookies(response)
        # 完整退出时清理浏览器侧缓存/Cookie/存储；keep_remember=1 只结束
        # 当前会话，不能清 Cookie，否则保留的自动登录令牌会一起失效。
        response.headers["Clear-Site-Data"] = '"cache", "cookies", "storage"'
    return ok({"revoked": bool(removed)}, message="已退出登录", query_ms=t.ms,
              trace_id=new_trace_id())


@router.get("/me", summary="获取当前登录用户、权限和密码状态")
def me(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None)
    if not user:
        raise unauthorized("缺少有效的会话")
    with Timer() as t:
        try:
            fresh = auth_service.get_user(int(getattr(request.state, "user_id", 0))) or user
        except Exception as exc:  # noqa: BLE001
            raise _store_error(exc, "me") from exc
    return ok({"user": fresh, "sessionPolicy": auth_service.session_policy()},
              query_ms=t.ms, trace_id=new_trace_id())


@router.get("/password/status", summary="当前账号密码状态")
def password_status(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None) or {}
    return ok({
        "mustChangePassword": bool(user.get("mustChangePassword")),
        "passwordChangeRequired": bool(user.get("passwordChangeRequired")),
        "passwordChangeReason": user.get("passwordChangeReason"),
        "passwordExpiresAt": user.get("passwordExpiresAt"),
    }, trace_id=new_trace_id())


@router.post("/password/change", summary="校验原密码后修改密码并吊销全部会话")
def change_password(body: PasswordChangeBody, request: Request, response: Response) -> dict[str, Any]:
    with Timer() as t:
        try:
            data = accounts.change_password(
                int(getattr(request.state, "user_id", 0)),
                body.currentPassword, body.newPassword,
                confirm_password=body.confirmPassword,
            )
        except Exception as exc:  # noqa: BLE001
            raise _store_error(exc, "password_change") from exc
    clear_auth_cookies(response)
    return ok(data, message="密码已修改，请重新登录", query_ms=t.ms,
              trace_id=new_trace_id())


@router.post("/password/forgot", summary="发送密码找回验证码（不泄露账号是否存在）")
def forgot_password(body: ForgotPasswordBody, request: Request) -> dict[str, Any]:
    with Timer() as t:
        try:
            data = accounts.request_password_reset(body.username, ip=client_ip(request))
        except Exception as exc:  # noqa: BLE001
            raise _store_error(exc, "password_forgot") from exc
    return ok(data, message=data.get("message") or "如果账号存在，验证码将发送到绑定联系方式",
              query_ms=t.ms, trace_id=new_trace_id())


@router.post("/password/verify", summary="验证找回验证码并签发一次性重置令牌")
def verify_password_code(body: ResetCodeBody) -> dict[str, Any]:
    with Timer() as t:
        try:
            data = accounts.verify_reset_code(body.otpId, body.code)
        except Exception as exc:  # noqa: BLE001
            raise _store_error(exc, "password_verify") from exc
    return ok(data, message="验证码校验通过", query_ms=t.ms, trace_id=new_trace_id())


@router.post("/password/reset", summary="使用一次性令牌设置新密码")
def reset_password(body: PasswordResetBody, response: Response) -> dict[str, Any]:
    with Timer() as t:
        try:
            data = accounts.reset_password(
                body.resetToken, body.newPassword, confirm_password=body.confirmPassword,
            )
        except Exception as exc:  # noqa: BLE001
            raise _store_error(exc, "password_reset") from exc
    clear_auth_cookies(response)
    return ok(data, message="密码已重置，请使用新密码登录", query_ms=t.ms,
              trace_id=new_trace_id())
