"""认证路由：登录 / 刷新 / 登出 / 当前用户。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, permissions_for
from app.db.models import User
from app.db.session import get_db
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=10)


class LogoutRequest(BaseModel):
    refresh_token: str | None = None


class UserOut(BaseModel):
    id: int
    username: str
    display_name: str
    role_code: str
    member_code: str | None = None
    permissions: list[str] = []


@router.post("/login")
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    svc = AuthService(db)
    result = svc.login(
        username=payload.username,
        password=payload.password,
        user_agent=request.headers.get("User-Agent"),
    )
    db.commit()
    return result


@router.post("/refresh")
def refresh(payload: RefreshRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    svc = AuthService(db)
    result = svc.refresh(
        refresh_token=payload.refresh_token,
        user_agent=request.headers.get("User-Agent"),
    )
    db.commit()
    return result


@router.post("/logout")
def logout(
    payload: LogoutRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    svc = AuthService(db)
    revoked = svc.logout(refresh_token=payload.refresh_token, username=user.username)
    db.commit()
    from app.i18n import tmsg
    return {"revoked": revoked, "message": tmsg("auth.loggedOut")}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> UserOut:
    from app.i18n import Translator

    tr = Translator(db)
    return UserOut(
        id=user.id,
        username=user.username,
        display_name=tr.field("user", user.id, "display_name", user.display_name),
        role_code=user.role_code,
        member_code=user.member_code,
        permissions=sorted(permissions_for(user.role_code)),
    )
