"""请求上下文（ContextVar）。

不通过参数层层传递 tenant/user，遵循 ``docs/00`` §3.1。
"""

from __future__ import annotations

import secrets
from contextvars import ContextVar, Token
from dataclasses import dataclass, field


@dataclass(slots=True)
class RequestContext:
    tenant_id: int | None = None
    user_id: int | None = None
    role_ids: list[int] = field(default_factory=list)
    role_codes: list[str] = field(default_factory=list)
    permissions: set[str] = field(default_factory=set)
    #: {"work_report": {"hidden": ["unitPrice"], "readonly": ["goodQty"]}}
    field_permissions: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    #: {"type": "DEPT_AND_CHILDREN", "deptIds": [12]}
    data_scope: dict | None = None
    employee_id: int | None = None
    dept_id: int | None = None
    device: str = "WEB"
    ip: str | None = None
    user_agent: str | None = None
    trace_id: str = field(default_factory=lambda: secrets.token_hex(16))
    timezone: str = "Asia/Shanghai"
    is_admin: bool = False

    # ---- 权限辅助 ----
    def has(self, *codes: str) -> bool:
        return any(c in self.permissions for c in codes)

    def has_all(self, *codes: str) -> bool:
        return all(c in self.permissions for c in codes)

    def hidden_fields(self, entity: str) -> set[str]:
        spec = self.field_permissions.get(entity) or {}
        return set(spec.get("hidden") or [])

    def readonly_fields(self, entity: str) -> set[str]:
        spec = self.field_permissions.get(entity) or {}
        return set(spec.get("readonly") or [])


_ctx: ContextVar[RequestContext | None] = ContextVar("request_context", default=None)


def get_ctx(required: bool = False) -> RequestContext:
    ctx = _ctx.get()
    if ctx is None:
        if required:
            from app.core.errors import AppError, ErrorCode

            raise AppError(ErrorCode.UNAUTHENTICATED)
        ctx = RequestContext()
        _ctx.set(ctx)
    return ctx


def set_ctx(ctx: RequestContext) -> Token:
    return _ctx.set(ctx)


def reset_ctx(token: Token) -> None:
    _ctx.reset(token)


def trace_id() -> str:
    return get_ctx().trace_id
