"""认证服务：双令牌签发、轮换与吊销。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.i18n import tmsg
from app.core.errors import UnauthorizedError, ValidationError
from app.i18n import Translator
from app.repositories.repositories import (
    AuditRepository, RefreshTokenRepository, UserRepository,
)
from app.services.security import (
    create_access_token, create_refresh_token, decode_token, verify_password,
)


class AuthService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.tr = Translator(db)
        self.users = UserRepository(db)
        self.tokens = RefreshTokenRepository(db)
        self.audit = AuditRepository(db)

    def login(self, *, username: str, password: str, user_agent: str | None = None) -> dict:
        if not username or not password:
            raise ValidationError(tmsg("error.auth.emptyCredentials"))

        user = self.users.by_username(username.strip())
        # 统一失败口径，避免用户名枚举
        if user is None or not user.is_active or not verify_password(password, user.password_hash):
            self.audit.log(actor=username, action="login_failed", target=username)
            self.db.commit()
            raise UnauthorizedError(tmsg("error.auth.invalidCredentials"))

        access = create_access_token(
            user_id=user.id, username=user.username, role_code=user.role_code
        )
        refresh, expires_at = create_refresh_token(
            user_id=user.id, username=user.username, role_code=user.role_code
        )
        self.tokens.issue(
            user_id=user.id, token=refresh, expires_at=expires_at, user_agent=user_agent
        )
        self.users.touch_login(user)
        self.audit.log(actor=user.username, action="login_success", target=user.username)
        return self._token_payload(user, access, refresh)

    def refresh(self, *, refresh_token: str, user_agent: str | None = None) -> dict:
        payload = decode_token(refresh_token, expected_type="refresh")
        row = self.tokens.active_by_token(refresh_token)
        if row is None:
            raise UnauthorizedError(tmsg("error.auth.refreshExpired"))

        user = self.users.by_id(int(payload.get("sub", 0)))
        if user is None or not user.is_active:
            raise UnauthorizedError(tmsg("error.userInactive"))

        # 轮换：旧令牌立即吊销，签发新的一对
        new_access = create_access_token(
            user_id=user.id, username=user.username, role_code=user.role_code
        )
        new_refresh, expires_at = create_refresh_token(
            user_id=user.id, username=user.username, role_code=user.role_code
        )
        self.tokens.revoke(row, replaced_by="rotated")
        self.tokens.issue(
            user_id=user.id, token=new_refresh, expires_at=expires_at, user_agent=user_agent
        )
        return self._token_payload(user, new_access, new_refresh)

    def logout(self, *, refresh_token: str | None, username: str) -> int:
        revoked = 0
        if refresh_token:
            row = self.tokens.active_by_token(refresh_token)
            if row:
                self.tokens.revoke(row)
                revoked = 1
        else:
            user = self.users.by_username(username)
            if user:
                revoked = self.tokens.revoke_all_for_user(user.id)
        self.audit.log(actor=username, action="logout", detail=f"revoked={revoked}")
        return revoked

    def _token_payload(self, user, access: str, refresh: str) -> dict:
        settings = get_settings()
        return {
            "access_token": access,
            "refresh_token": refresh,
            "token_type": "bearer",
            "expires_in": settings.access_token_ttl_minutes * 60,
            "user": {
                "id": user.id,
                "username": user.username,
                "display_name": self.tr.field(
                    "user", user.id, "display_name", user.display_name
                ),
                "role_code": user.role_code,
                "member_code": user.member_code,
            },
        }
