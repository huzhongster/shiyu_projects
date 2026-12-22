"""认证依赖与 RBAC 权限矩阵。"""
from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ForbiddenError, UnauthorizedError
from app.i18n import tmsg
from app.db.models import User
from app.db.session import get_db
from app.services.security import decode_token

bearer = HTTPBearer(auto_error=False)

# 角色 → 可执行动作。PM 拥有全部写权限；职能 Leader 只能改自己口径的任务。
ROLE_PERMISSIONS: dict[str, set[str]] = {
    "ADMIN": {"*"},
    # PM 拥有全部写权限，且是唯一可执行「新增 / 删除」这类破坏性操作的角色。
    "PM": {
        "project:write", "task:write", "task:write:any", "task:evidence:any",
        "task:create", "task:delete",
        "deliverable:write", "deliverable:create", "deliverable:delete",
        "gate:decision:any", "gate:finalize", "gate:action:write",
        "meeting:write", "meeting:create", "meeting:delete",
        "invitation:send",
        "launch:write", "launch:create", "launch:delete",
        "milestone:write",
        # 告警：PM 可人工确认 / 忽略，并可手动触发扫描
        "alert:ack", "alert:scan",
    },
    # 以下角色可编辑自己口径内的既有数据，但不能新增 / 删除。
    "PSL": {"task:write", "deliverable:write", "invitation:send", "milestone:write", "alert:ack"},
    "PDL": {"task:write", "task:evidence:any", "deliverable:write", "invitation:send", "alert:ack"},
    "PML": {"task:write", "task:evidence:any", "deliverable:write", "invitation:send", "launch:write", "alert:ack"},
    "PPL": {"task:write", "task:evidence:any", "deliverable:write", "invitation:send", "launch:write", "alert:ack"},
    "PQL": {"task:write", "task:evidence:any", "deliverable:write", "invitation:send", "launch:write", "alert:ack"},
    "PMC": {"gate:decision:own", "invitation:send", "alert:ack"},
    "CUSTOMER": {"gate:decision:own"},
}


def permissions_for(role_code: str) -> set[str]:
    return ROLE_PERMISSIONS.get(role_code, set())


def has_permission(role_code: str, action: str) -> bool:
    perms = permissions_for(role_code)
    return "*" in perms or action in perms


def get_current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    if creds is None or not creds.credentials:
        raise UnauthorizedError(tmsg("error.missingToken"))
    payload = decode_token(creds.credentials, expected_type="access")
    user_id = int(payload.get("sub", 0))
    user = db.scalar(select(User).where(User.id == user_id))
    if user is None or not user.is_active:
        raise UnauthorizedError(tmsg("error.userInactive"))
    request.state.user = user
    return user


def require_permission(action: str) -> Callable[[User], User]:
    def _dep(user: User = Depends(get_current_user)) -> User:
        if not has_permission(user.role_code, action):
            raise ForbiddenError(
                tmsg("error.permission", role=user.role_code, action=action),
                details={"required": action, "role": user.role_code},
            )
        return user

    return _dep
