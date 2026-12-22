"""认证依赖：从 Authorization 头解析当前用户。

前端把访问令牌放在内存里，通过 `Authorization: Bearer <token>` 传；
绝不放 localStorage，也不放 URL 查询参数。
"""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.security import decode_access_token
from app.models import User


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def get_current_user_optional(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    authorization: Annotated[str | None, Header()] = None,
) -> User | None:
    """可选认证：公开端点也想知道"是不是我装的"，但不强制登录。"""
    token = _extract_bearer(authorization)
    if not token:
        return None
    try:
        payload = decode_access_token(token)
    except Exception:
        # 可选场景下令牌坏了就当匿名处理，不打断浏览
        return None

    user = db.get(User, int(payload["sub"]))
    if user is None or not user.is_active:
        return None
    request.state.user_id = user.id
    return user


def get_current_user(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    authorization: Annotated[str | None, Header()] = None,
) -> User:
    """强制认证：缺失或失效一律 401。"""
    token = _extract_bearer(authorization)
    if not token:
        raise UnauthorizedError("请先登录")
    payload = decode_access_token(token)
    user = db.get(User, int(payload["sub"]))
    if user is None or not user.is_active:
        raise UnauthorizedError("账号不可用，请重新登录")
    request.state.user_id = user.id
    return user


def require_admin(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    if user.role != "admin":
        raise ForbiddenError("该操作需要管理员权限")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_current_user_optional)]
AdminUser = Annotated[User, Depends(require_admin)]
DbSession = Annotated[Session, Depends(get_db)]
