"""认证服务：注册、登录、刷新、登出。

业务规则集中在这里，不依赖任何 HTTP 类型，便于单测。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import (
    EmailAlreadyRegisteredError,
    InvalidCredentialsError,
    InvalidTokenError,
    UnauthorizedError,
)
from app.core.logging import get_logger
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.models import User
from app.repositories import RefreshTokenRepository, UserRepository
from app.schemas import TokenPair, UserPublic

logger = get_logger("skillhub.auth")


class AuthService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.users = UserRepository(db)
        self.tokens = RefreshTokenRepository(db)

    # ── 注册 ────────────────────────────────────────────────────────────
    def register(self, *, email: str, password: str, display_name: str) -> tuple[User, TokenPair]:
        if self.users.get_by_email(email):
            raise EmailAlreadyRegisteredError()

        try:
            user = self.users.create(
                email=email,
                display_name=display_name,
                password_hash=hash_password(password),
            )
            # 唯一索引是最后一道防线：并发注册时兜住
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise EmailAlreadyRegisteredError() from exc

        self.db.refresh(user)
        logger.info("用户注册成功", extra={"extra_fields": {"user_id": user.id}})
        tokens = self._issue_tokens(user, user_agent=None, client_ip=None)
        self.db.commit()
        return user, tokens

    # ── 登录 ────────────────────────────────────────────────────────────
    def login(
        self, *, email: str, password: str, user_agent: str | None, client_ip: str | None
    ) -> tuple[User, TokenPair]:
        user = self.users.get_by_email(email)
        # 统一错误消息，避免暴露"邮箱是否存在"
        if user is None or not verify_password(password, user.password_hash):
            logger.warning(
                "登录失败", extra={"extra_fields": {"email_domain": email.split("@")[-1]}}
            )
            raise InvalidCredentialsError()
        if not user.is_active:
            raise UnauthorizedError("账号已被停用，请联系管理员")

        self.users.touch_login(user)
        self.tokens.purge_expired(user.id)
        tokens = self._issue_tokens(user, user_agent=user_agent, client_ip=client_ip)
        self.db.commit()
        logger.info("登录成功", extra={"extra_fields": {"user_id": user.id}})
        return user, tokens

    # ── 刷新（带轮换：旧令牌立即作废） ──────────────────────────────────
    def refresh(
        self, *, raw_refresh_token: str, user_agent: str | None, client_ip: str | None
    ) -> tuple[User, TokenPair]:
        token_hash = hash_refresh_token(raw_refresh_token)
        stored = self.tokens.get_by_hash(token_hash)
        if stored is None or not stored.is_usable:
            raise InvalidTokenError("刷新令牌无效或已失效，请重新登录")

        user = self.users.get(stored.user_id)
        if user is None or not user.is_active:
            raise InvalidTokenError("账号不可用，请重新登录")

        # 轮换：撤销旧的，签发新的
        self.tokens.revoke(stored)
        tokens = self._issue_tokens(user, user_agent=user_agent, client_ip=client_ip)
        self.db.commit()
        return user, tokens

    # ── 登出 ────────────────────────────────────────────────────────────
    def logout(self, *, raw_refresh_token: str | None, user_id: int | None) -> int:
        revoked = 0
        if raw_refresh_token:
            stored = self.tokens.get_by_hash(hash_refresh_token(raw_refresh_token))
            if stored and stored.revoked_at is None:
                self.tokens.revoke(stored)
                revoked += 1
        if user_id is not None:
            revoked += self.tokens.revoke_all_for_user(user_id)
        self.db.commit()
        return revoked

    # ── 内部 ────────────────────────────────────────────────────────────
    def _issue_tokens(
        self, user: User, *, user_agent: str | None, client_ip: str | None
    ) -> TokenPair:
        access, expires_in = create_access_token(
            user_id=user.id, email=user.email, role=user.role
        )
        raw_refresh, refresh_hash = generate_refresh_token()
        ttl_days = settings.refresh_token_ttl_days
        self.tokens.create(
            user_id=user.id,
            token_hash=refresh_hash,
            expires_at=datetime.now(timezone.utc) + timedelta(days=ttl_days),
            user_agent=user_agent,
            client_ip=client_ip,
        )
        return TokenPair(
            access_token=access,
            expires_in=expires_in,
            refresh_token=raw_refresh,
            refresh_expires_in=ttl_days * 86400,
        )

    @staticmethod
    def to_public(user: User) -> UserPublic:
        return UserPublic.model_validate(user)
