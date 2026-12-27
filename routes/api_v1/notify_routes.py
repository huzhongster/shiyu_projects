# -*- coding: utf-8 -*-
"""routes.api_v1.notify_routes —— 邮件 / 短信 / Webhook 通知能力的运维与测试端点。

本模块**只做能力暴露与联调**，不改动任何既有业务流程：告警、整改超期、巡检等
业务后续若需要发通知，直接 ``from services.notify_service import send_alert``。

端点：

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET  | ``/notify/channels`` | 脱敏后的渠道配置状态 | ops:read / ops:execute / account:manage |
| POST | ``/notify/test``     | 向指定/全部渠道发测试消息（绕过节流） | ops:execute / account:manage |
| POST | ``/notify/email``    | 直接发送一封邮件 | ops:execute / account:manage |
| POST | ``/notify/sms``      | 直接发送一条/一批短信 | ops:execute / account:manage |
| POST | ``/notify/alert``    | 按级别路由发送告警（走节流） | ops:execute / account:manage |
| POST | ``/notify/reload``   | 清配置缓存 + 重建短信客户端 | account:manage |
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from core import audit_log
from core.api_errors import bad_param, notify_unavailable
from core.permissions import require_permission
from routes.api_v1.envelope import Timer, new_trace_id, ok
from services import mailer, notify_service, sms
from services.notify_common import mask_email, mask_phone, valid_email, valid_phone
from services.notify_settings import resolve_sms_channel_settings

router = APIRouter(prefix="/notify", tags=["v1 · notify"])

#: 单次请求允许的最大收件人数（防止误触发批量外发）
_MAX_RECIPIENTS = 200


def _actor_uid(request: Request) -> str:
    user = getattr(request.state, "user", None) or {}
    return str(user.get("userUid") or user.get("id") or "")


def _emit(request: Request, *, channel: str, success: bool, result: str,
          count: int | None = None) -> None:
    """审计只记录渠道与成败，不记录收件人与正文内容。"""
    details: dict[str, Any] = {"channel": channel, "success": bool(success), "result": result}
    if count is not None:
        details["count"] = int(count)
    try:
        audit_log.emit(
            "notify.send", "success" if success else "failure",
            actor=_actor_uid(request),
            request_id=getattr(request.state, "trace_id", None),
            route=f"{request.method} {request.url.path}",
            details=details,
        )
    except Exception:  # noqa: BLE001 - 审计失败不影响发送结果
        pass


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = [item.strip() for item in value.replace(";", ",").split(",")]
    else:
        items = [str(item or "").strip() for item in value]
    out: list[str] = []
    for item in items:
        if item and item not in out:
            out.append(item)
    return out


def _check_emails(value: Any) -> list[str]:
    items = _as_list(value)
    if len(items) > _MAX_RECIPIENTS:
        raise bad_param(f"单次最多 {_MAX_RECIPIENTS} 个收件邮箱")
    invalid = [item for item in items if not valid_email(item)]
    if invalid:
        raise bad_param(
            f"邮箱格式不正确：{', '.join(mask_email(v) for v in invalid[:5])}",
            hint="邮箱形如 name@example.com",
        )
    return items


def _check_phones(value: Any) -> list[str]:
    items = _as_list(value)
    if len(items) > _MAX_RECIPIENTS:
        raise bad_param(f"单次最多 {_MAX_RECIPIENTS} 个收件手机号")
    invalid = [item for item in items if not valid_phone(item)]
    if invalid:
        raise bad_param(
            f"手机号格式不正确：{', '.join(mask_phone(v) for v in invalid[:5])}",
            hint="11 位中国大陆手机号",
        )
    return items


# ============================================================
# 请求体
# ============================================================
class TestBody(BaseModel):
    channels: list[str] | None = Field(None, description="缺省全部渠道：email/sms/webhook")
    groups: list[str] | None = Field(None, description="收件人分组，缺省 notify_config.recipients 全部分组")
    emails: list[str] | None = Field(None, description="显式收件邮箱（覆盖分组）")
    phones: list[str] | None = Field(None, description="显式收件手机号（覆盖分组）")


class EmailBody(BaseModel):
    to: list[str] | str = Field(..., description="收件人邮箱，支持数组或逗号分隔字符串")
    subject: str = Field(..., min_length=1, max_length=200)
    body: str = Field(..., max_length=20000, description="纯文本正文")
    html: str | None = Field(None, max_length=50000, description="可选 HTML 正文")
    cc: list[str] | str | None = None
    bcc: list[str] | str | None = None


class SmsBody(BaseModel):
    phones: list[str] | str = Field(..., description="收件手机号，支持数组或逗号分隔字符串")
    code: str | None = Field(None, max_length=20, description="验证码类模板参数值（等价 template_params[param_key]）")
    template_params: dict[str, str] | None = Field(None, description="模板参数键值对，如 {\"code\":\"123456\"}")
    template_code: str | None = Field(None, max_length=64, description="覆盖配置里的模板 CODE")
    sign_name: str | None = Field(None, max_length=64, description="覆盖配置里的短信签名")


class AlertBody(BaseModel):
    level: str = Field("warning", description="warning / major / severe / critical")
    title: str = Field(..., min_length=1, max_length=200)
    message: str = Field("", max_length=5000)
    dedup_key: str | None = Field(None, max_length=200, description="节流去重键，缺省 title")
    channels: list[str] | None = Field(None, description="覆盖级别路由的渠道列表")
    groups: list[str] | None = Field(None, description="覆盖级别路由的收件人分组")
    throttle_seconds: int | None = Field(None, ge=0, le=7 * 24 * 3600)
    params: dict[str, str] | None = Field(None, description="短信模板参数（与 level/title/message 合并）")


# ============================================================
# 端点
# ============================================================
@router.get("/channels", summary="通知渠道配置状态（脱敏，不含任何密钥）")
def notify_channels(request: Request):
    require_permission(request, "ops:read", "ops:execute", "account:manage")
    with Timer() as t:
        data = notify_service.channel_status()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/test", summary="发送测试消息（验证邮件/短信/Webhook 连通性，绕过节流）")
def notify_test(request: Request, body: TestBody):
    require_permission(request, "ops:execute", "account:manage")
    emails = _check_emails(body.emails) if body.emails else None
    phones = _check_phones(body.phones) if body.phones else None
    with Timer() as t:
        results = notify_service.test_channels(
            body.channels, groups=body.groups, emails=emails, phones=phones,
        )
    success = any(bool(r.get("success")) for r in results.values())
    _emit(request, channel=",".join(results.keys()) or "none", success=success,
          result="tested", count=len(results))
    return ok({"results": results, "success": success}, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/email", summary="发送一封邮件（纯文本 + 可选 HTML）")
def notify_email(request: Request, body: EmailBody):
    require_permission(request, "ops:execute", "account:manage")
    to_list = _check_emails(body.to)
    if not to_list:
        raise bad_param("至少需要一个收件人邮箱")
    cc_list = _check_emails(body.cc) if body.cc else None
    bcc_list = _check_emails(body.bcc) if body.bcc else None
    with Timer() as t:
        result = mailer.send_email(
            to_list, body.subject, body.body,
            html=body.html, cc=cc_list, bcc=bcc_list,
        )
    if not result.get("success"):
        _emit(request, channel="email", success=False, result="failed", count=len(to_list))
        raise notify_unavailable(
            f"邮件发送失败：{result.get('error') or '未知错误'}",
            detail={"channel": "email"},
        )
    _emit(request, channel="email", success=True, result="sent", count=result.get("recipients"))
    return ok(result, message=result.get("message") or "", query_ms=t.ms, trace_id=new_trace_id())


@router.post("/sms", summary="发送短信（单个或批量手机号，模板参数）")
def notify_sms(request: Request, body: SmsBody):
    require_permission(request, "ops:execute", "account:manage")
    phone_list = _check_phones(body.phones)
    if not phone_list:
        raise bad_param("至少需要一个手机号")

    params: dict[str, str] = {str(k): str(v) for k, v in (body.template_params or {}).items()}
    if body.code is not None and str(body.code).strip() != "":
        channel_cfg = resolve_sms_channel_settings()
        key = (channel_cfg.get("template_params") or ["code"])[0]
        params.setdefault(str(key), str(body.code))

    with Timer() as t:
        result = sms.send_sms_batch(
            phone_list,
            params or None,
            template_code=body.template_code,
            sign_name=body.sign_name,
        )
    sent = int(result.get("sent") or 0)
    if sent <= 0:
        _emit(request, channel="sms", success=False, result="failed", count=len(phone_list))
        raise notify_unavailable(
            f"短信发送失败：{result.get('error') or '未知错误'}",
            detail={"channel": "sms"},
        )
    _emit(request, channel="sms", success=True, result="sent", count=sent)
    return ok(result, message=f"短信已提交 {sent}/{len(phone_list)}", query_ms=t.ms,
              trace_id=new_trace_id())


@router.post("/alert", summary="按级别路由发送告警通知（邮件/短信/Webhook，含节流去重）")
def notify_alert(request: Request, body: AlertBody):
    require_permission(request, "ops:execute", "account:manage")
    event: dict[str, Any] = {
        "level": body.level,
        "title": body.title,
        "message": body.message,
        "dedup_key": body.dedup_key or body.title,
        "channels": body.channels,
        "groups": body.groups,
        "throttle_seconds": body.throttle_seconds,
    }
    for key, value in (body.params or {}).items():
        event[str(key)] = value
    with Timer() as t:
        result = notify_service.send_alert(event)
    _emit(
        request,
        channel=",".join((result.get("channels") or {}).keys()) or "none",
        success=bool(result.get("sent")),
        result="throttled" if result.get("throttled") else ("sent" if result.get("sent") else "not_sent"),
        count=len(result.get("channels") or {}),
    )
    return ok(result, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/reload", summary="重新加载通知配置并重建短信客户端（仅系统管理员）")
def notify_reload(request: Request):
    require_permission(request, "account:manage")
    with Timer() as t:
        data = notify_service.reload_config()
    _emit(request, channel="config", success=True, result="reloaded")
    return ok(data, message="通知配置已重新加载", query_ms=t.ms, trace_id=new_trace_id())
