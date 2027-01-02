# -*- coding: utf-8 -*-
"""core.permissions —— 集中角色权限矩阵（服务端为最终授权边界）。"""
from __future__ import annotations

from typing import Any, Mapping

from core.api_errors import role_denied

ROLES = ("sysadmin", "ops", "auditor", "quality", "process", "engineer", "supplier")
PRIVILEGED_ROLES = frozenset({"sysadmin", "ops", "auditor"})

#: 角色 → 权限点。坚持职责分离：
#: - sysadmin 只管账号/安全/审计，不默认拥有业务写、运维执行和数据导出；
#: - ops 只执行运维任务，不能创建账号、改角色、重置密码或导出数据；
#: - 业务角色可读写业务并按授权导出；supplier 仅供应商只读范围。
ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "sysadmin": frozenset({
        "account:manage", "password:admin_reset",
        "business:read", "rectify:write", "vision:write", "data:sensitive",
    }),
    "ops": frozenset({"ops:execute", "ops:read", "business:read"}),
    "auditor": frozenset({"logs:read", "logs:verify"}),
    "quality": frozenset({"business:read", "business:write", "rectify:write",
                          "vision:write", "data:export", "ops:execute",
                          "warning:confirm", "warning:dispatch", "warning:close",
                          "warning:reopen", "warning:silence", "warning:config"}),
    "process": frozenset({"business:read", "business:write", "rectify:write",
                          "vision:write", "data:export", "ops:execute",
                          "warning:confirm", "warning:dispatch", "warning:close"}),
    "engineer": frozenset({"business:read", "business:write", "rectify:write",
                           "vision:write", "data:export", "ops:execute",
                           "warning:confirm", "warning:close"}),
    "supplier": frozenset({"supplier:read", "business:read"}),
}


def normalize_role(role: Any) -> str:
    value = str(role or "").strip().lower()
    if value == "admin":  # 旧角色兼容
        return "sysadmin"
    return value if value in ROLES else "supplier"


def is_privileged_role(role: Any) -> bool:
    return normalize_role(role) in PRIVILEGED_ROLES


def permissions_for(role: Any) -> list[str]:
    return sorted(ROLE_PERMISSIONS.get(normalize_role(role), frozenset()))


def user_permissions(user: Mapping[str, Any] | None) -> set[str]:
    if not isinstance(user, Mapping):
        return set()
    return set(ROLE_PERMISSIONS.get(normalize_role(user.get("role")), frozenset()))


def has_permission(user: Mapping[str, Any] | None, permission: str) -> bool:
    return permission in user_permissions(user)


def _audit_denied(request: Any, permissions: tuple[str, ...] | list[str], reason: str) -> None:
    try:
        from core import audit_log

        user = getattr(getattr(request, "state", None), "user", None) or {}
        audit_log.emit(
            "authz.denied", "blocked",
            actor=user.get("userUid") or user.get("id"),
            route=str(getattr(getattr(request, "url", None), "path", "") or ""),
            reason=reason, details={"permission": ",".join(list(permissions))[:120]},
        )
    except Exception:  # noqa: BLE001
        pass


def require_permission(request: Any, *permissions: str) -> None:
    user = getattr(getattr(request, "state", None), "user", None)
    if not isinstance(user, Mapping):
        raise role_denied("缺少登录用户")
    have = user_permissions(user)
    if not any(p in have for p in permissions):
        _audit_denied(request, permissions, "permission_denied")
        raise role_denied(
            "当前账号缺少所需权限",
            detail={"required": list(permissions), "role": normalize_role(user.get("role"))},
        )


# ============================================================
# 路径级敏感操作兜底（在鉴权中间件调用，防止新路由忘加依赖）
# ============================================================
import re as _re

_EXPORT_PATTERNS = (
    _re.compile(r"^/api/v1/reports/[^/]+/download$"),
    _re.compile(r"^/api/v1/files/[^/]+$"),
    _re.compile(r"^/api/v1/attachments/[^/]+/content$"),
    _re.compile(r"^/api/v1/conversations/[^/]+/export$"),
    _re.compile(r"^/api/v1/vision/tasks/[^/]+/export$"),
)
_KB_DOWNLOAD = _re.compile(r"^/api/v1/kb/documents/[^/]+/download$")
_OPS_PATTERNS = (
    _re.compile(r"^/api/v1/supplier/(?:recompute|spc/recompute|t1/recompute)$"),
    _re.compile(r"^/api/v1/supplier/alerts/[^/]+/dispatch$"),
    _re.compile(r"^/api/v1/inspect/plans(?:/[^/]+(?:/run)?)?$"),
    _re.compile(r"^/api/v1/inspect/run-all$"),
    _re.compile(r"^/api/v1/inspect/alarms/[^/]+/(?:ack|mute|close|dispatch)$"),
    _re.compile(r"^/api/v1/evidence/retry$"),
    _re.compile(r"^/api/v1/datahub/import$"),
    _re.compile(r"^/api/v1/alarm/[^/]+/(?:ack|dispatch)$"),
)
_BUSINESS_WRITE_PREFIXES = (
    "/api/v1/rectify", "/api/v1/attachments", "/api/v1/conversations",
    "/api/v1/fmea", "/api/v1/kb",
)


def enforce_request_permissions(request: Any, method: str, path: str) -> None:
    """按路径/方法执行服务端权限兜底；权限不足抛 403。"""
    user = getattr(getattr(request, "state", None), "user", None)
    have = user_permissions(user)
    method = str(method or "").upper()

    def need(*perms: str) -> None:
        if not any(p in have for p in perms):
            _audit_denied(request, perms, "permission_denied")
            raise role_denied(
                "当前账号缺少所需权限",
                detail={"required": list(perms), "path": path,
                        "role": normalize_role((user or {}).get("role"))},
            )

    if path.startswith("/api/v1/audit/"):
        need("logs:verify" if path.endswith("/verify") else "logs:read")
        return
    if path.startswith("/api/v1/admin/"):
        if path.endswith("/reset-password") or path.endswith("/set-password"):
            need("password:admin_reset")
        elif path == "/api/v1/admin/audit":
            need("logs:read")
        else:
            need("account:manage")
        return
    if path.startswith("/api/v1/notify"):
        if method == "GET":
            need("ops:read", "ops:execute", "account:manage")
        elif path.rstrip("/").endswith("/reload"):
            need("account:manage")
        else:
            need("ops:execute", "account:manage")
        return
    if any(rx.match(path) for rx in _EXPORT_PATTERNS):
        need("data:export")
        return
    if _KB_DOWNLOAD.match(path):
        need("data:export", "supplier:read")
        return
    if method in ("POST", "PATCH", "PUT") and any(rx.match(path) for rx in _OPS_PATTERNS):
        need("ops:execute")
        return
    if path.startswith("/api/v1/warning"):
        # 具体动作（确认/派单/闭环/回撤/静默 + 负责人校验）由路由与服务逐项校验；
        # 这里做路径级兜底，防止新增路由漏加依赖后被无权限账号调用。
        if method in ("POST", "PATCH", "PUT", "DELETE"):
            need("warning:confirm", "warning:dispatch", "warning:close",
                 "warning:reopen", "warning:silence")
        return
    if method in ("POST", "PATCH", "PUT", "DELETE") and path.startswith("/api/v1/rectify"):
        need("business:write", "rectify:write")
        return
    if method in ("POST", "PATCH", "PUT", "DELETE") and path.startswith("/api/v1/vision"):
        need("vision:write")
        return
    if method in ("POST", "PATCH", "PUT", "DELETE") and path.startswith(_BUSINESS_WRITE_PREFIXES):
        need("business:write")
