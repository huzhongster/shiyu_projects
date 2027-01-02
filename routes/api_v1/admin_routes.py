# -*- coding: utf-8 -*-
"""routes.api_v1.admin_routes —— 系统管理员账号生命周期管理。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from core import audit_log
from core.api_errors import not_found, store_unavailable
from core.permissions import require_permission
from dao import base as db
from routes.api_v1.envelope import Timer, new_trace_id, ok
from services import accounts, notifications, resource_control

router = APIRouter(prefix="/admin", tags=["v1 · admin"])


def _actor(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None) or {}
    return {
        "id": int(getattr(request.state, "user_id", 0) or 0),
        "username": user.get("username") or "",
        "display_name": user.get("displayName") or "",
        "role": user.get("role") or "",
        "user_uid": user.get("userUid") or user.get("id") or "",
    }


class UserCreateBody(BaseModel):
    username: str = Field(..., max_length=64)
    displayName: str | None = Field(None, max_length=64)
    role: str = Field(..., max_length=32)
    accountExpiresAt: str = Field(..., description="账号有效期（ISO 日期/时间）")
    email: str | None = Field(None, max_length=128)
    phone: str | None = Field(None, max_length=32)
    feishuOpenId: str | None = Field(None, max_length=64)
    deptName: str | None = Field(None, max_length=64)
    birthday: str | None = None


class UserUpdateBody(BaseModel):
    username: str | None = Field(None, max_length=64)
    displayName: str | None = Field(None, max_length=64)
    role: str | None = Field(None, max_length=32)
    accountExpiresAt: str | None = None
    email: str | None = Field(None, max_length=128)
    phone: str | None = Field(None, max_length=32)
    feishuOpenId: str | None = Field(None, max_length=64)
    deptName: str | None = Field(None, max_length=64)
    birthday: str | None = None
    status: int | None = None


class ApproveBody(BaseModel):
    role: str = Field(..., max_length=32)
    accountExpiresAt: str = Field(..., description="账号有效期（ISO 日期/时间）")


class ResetPasswordBody(BaseModel):
    adminPassword: str = Field(..., max_length=128)
    reason: str = Field(..., min_length=1, max_length=255)


class SetPasswordBody(BaseModel):
    newPassword: str = Field(..., min_length=1, max_length=128)
    confirmPassword: str | None = Field(None, max_length=128)
    adminPassword: str = Field(..., max_length=128)
    reason: str = Field(..., min_length=1, max_length=255)
    forceChange: bool = False


class DeleteAccountBody(BaseModel):
    adminPassword: str = Field(..., max_length=128)
    reason: str = Field(..., min_length=1, max_length=255)


class ResourceQuotaBody(BaseModel):
    minConcurrentRequests: int | None = None
    maxConcurrentRequests: int | None = None
    minRequestsPerMinute: int | None = None
    maxRequestsPerMinute: int | None = None
    minUploadBytesPerDay: int | None = None
    maxUploadBytesPerDay: int | None = None
    maxSessions: int | None = None
    maxRequestBodyBytes: int | None = None


@router.get("/users", summary="账号列表（仅系统管理员）")
def list_users(
    request: Request,
    keyword: str | None = Query(None),
    role: str | None = Query(None),
    status: int | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    require_permission(request, "account:manage")
    with Timer() as t:
        data = accounts.list_users(keyword=keyword, role=role, status=status,
                                   page=page, page_size=page_size)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/users", summary="创建账号（必须设置账号有效期）")
def create_user(body: UserCreateBody, request: Request):
    require_permission(request, "account:manage")
    with Timer() as t:
        data = accounts.create_account(
            username=body.username, display_name=body.displayName or "", role=body.role,
            account_expires_at=body.accountExpiresAt, email=body.email, phone=body.phone,
            birthday=body.birthday, actor=_actor(request),
            dept_name=body.deptName, feishu_open_id=body.feishuOpenId,
        )
    return ok(data, message="账号已创建，首次登录必须修改密码", query_ms=t.ms,
              trace_id=new_trace_id())


@router.get("/users/{user_uid}", summary="账号详情")
def get_user(user_uid: str, request: Request):
    require_permission(request, "account:manage")
    with Timer() as t:
        data = accounts.get_account(user_uid)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/users/{user_uid}/notify-test", summary="向账号可用渠道发送测试通知")
def test_user_notification(user_uid: str, request: Request):
    require_permission(request, "account:manage", "warning:config")
    from services import warning_notify  # noqa: PLC0415

    with Timer() as t:
        data = warning_notify.send_test_notification(user_uid, _actor(request))
    return ok(data, message="测试通知已加入发送队列", query_ms=t.ms, trace_id=new_trace_id())


@router.patch("/users/{user_uid}", summary="修改角色、有效期、联系方式或状态")
def update_user(user_uid: str, body: UserUpdateBody, request: Request):
    require_permission(request, "account:manage")
    payload = body.model_dump(exclude_unset=True)
    with Timer() as t:
        data = accounts.update_account(user_uid, payload, actor=_actor(request))
    return ok(data, message="账号已更新", query_ms=t.ms, trace_id=new_trace_id())


@router.post("/users/{user_uid}/approve", summary="审批通过并设置角色和账号有效期")
def approve_user(user_uid: str, body: ApproveBody, request: Request):
    require_permission(request, "account:manage")
    payload = {"status": 1, "role": body.role, "accountExpiresAt": body.accountExpiresAt}
    with Timer() as t:
        data = accounts.update_account(user_uid, payload, actor=_actor(request))
    return ok(data, message="账号已审批启用", query_ms=t.ms, trace_id=new_trace_id())


@router.post("/users/{user_uid}/unlock", summary="解除登录失败锁定")
def unlock_user(user_uid: str, request: Request):
    require_permission(request, "account:manage")
    with Timer() as t:
        data = accounts.unlock_account(user_uid, actor=_actor(request))
    return ok(data, message="账号已解锁", query_ms=t.ms, trace_id=new_trace_id())


@router.post("/users/{user_uid}/reset-password", summary="生成临时密码并通过绑定联系方式发送")
def reset_user_password(user_uid: str, body: ResetPasswordBody, request: Request):
    require_permission(request, "password:admin_reset")
    with Timer() as t:
        try:
            data = accounts.admin_reset_password(
                user_uid, admin_password=body.adminPassword, reason=body.reason,
                actor=_actor(request),
            )
        except notifications.NotificationError as exc:
            raise store_unavailable(
                "通知通道不可用，临时密码未发送", detail={"reason": str(exc)},
            ) from exc
    return ok(data, message="临时密码已发送，用户首次登录必须修改", query_ms=t.ms,
              trace_id=new_trace_id())


@router.post("/users/{user_uid}/set-password", summary="管理员直接设置用户新密码（不依赖通知通道）")
def set_user_password(user_uid: str, body: SetPasswordBody, request: Request):
    require_permission(request, "password:admin_reset")
    with Timer() as t:
        data = accounts.admin_set_password(
            user_uid, new_password=body.newPassword, confirm_password=body.confirmPassword,
            admin_password=body.adminPassword, reason=body.reason,
            force_change=bool(body.forceChange), actor=_actor(request),
        )
    return ok(data, message="密码已设置，用户需使用新密码重新登录", query_ms=t.ms,
              trace_id=new_trace_id())


@router.delete("/users/{user_uid}", summary="删除账号并级联清理其登录凭据与配额（保留审计日志）")
def delete_user(user_uid: str, body: DeleteAccountBody, request: Request):
    require_permission(request, "account:manage")
    with Timer() as t:
        data = accounts.delete_account(
            user_uid, admin_password=body.adminPassword, reason=body.reason,
            actor=_actor(request),
        )
    return ok(data, message="账号已删除", query_ms=t.ms, trace_id=new_trace_id())


@router.get("/audit", summary="认证与账号安全审计（兼容入口，仅日志管理员）")
def auth_audit(request: Request, limit: int = Query(100, ge=1, le=500)):
    from core import audit_log
    require_permission(request, "logs:read")
    data = audit_log.query(page=1, page_size=min(int(limit), 500))
    audit_log.emit(
        "logs.viewed", "success",
        actor=str((getattr(request.state, "user", None) or {}).get("userUid") or ""),
        route="GET /api/v1/admin/audit", details={"count": len(data.get("items") or [])},
    )
    return ok({"items": data["items"], "total": data["total"]}, trace_id=new_trace_id())


@router.get("/resource-quotas", summary="账号资源配额与当前限制（仅系统管理员）")
def list_resource_quotas(
    request: Request,
    keyword: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    require_permission(request, "account:manage")
    with Timer() as t:
        data = resource_control.list_quotas(
            keyword=keyword or "", page=page, page_size=page_size,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.put("/resource-quotas/{user_uid}", summary="分配账号最小/最大资源限额")
def update_resource_quota(user_uid: str, body: ResourceQuotaBody, request: Request):
    require_permission(request, "account:manage")
    row = db.query_one("SELECT id FROM jac_user WHERE user_uid=%s", (user_uid,))
    if not row:
        raise not_found("账号不存在")
    uid = int(row["id"])
    payload = body.model_dump(exclude_unset=True)
    current = resource_control.effective_policy(uid)
    validated = resource_control.validate_policy_payload(payload, current)
    actor = _actor(request)
    saved = resource_control.save_policy(
        uid, validated, actor_uid=str(actor.get("user_uid") or ""),
    )
    changed = sorted(payload.keys())
    try:
        audit_log.emit(
            "admin.resource_quota_updated", "success",
            actor=actor.get("user_uid"), target=user_uid,
            request_id=getattr(request.state, "trace_id", None),
            route=f"{request.method} {request.url.path}",
            details={"resource": "quota", "changed": changed},
        )
    except Exception:  # noqa: BLE001
        pass
    data = {
        "userUid": user_uid,
        "quota": resource_control.policy_to_api(saved),
        "changed": changed,
    }
    return ok(data, message="资源配额已更新", trace_id=new_trace_id())


@router.get("/resource-status", summary="会话与请求并发资源运行状态")
def resource_status(request: Request):
    require_permission(request, "account:manage")
    with Timer() as t:
        data = resource_control.resource_status()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())
