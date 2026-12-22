"""ORM 模型。

五张表：
  users               用户账号
  refresh_tokens      刷新令牌（只存摘要，可撤销/轮换）
  skills              技能目录（从 skills/ 目录扫描导入）
  installations       用户-技能安装关系（唯一约束保证幂等）
  app_settings        运行时可覆盖的配置（生效目录等），优先于 .env
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="user")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    installations: Mapped[list["Installation"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def initials(self) -> str:
        src = (self.display_name or self.email or "?").strip()
        return src[:2].upper()


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    user_agent: Mapped[str | None] = mapped_column(String(255))
    client_ip: Mapped[str | None] = mapped_column(String(64))

    user: Mapped[User] = relationship(back_populates="refresh_tokens")

    @property
    def is_usable(self) -> bool:
        if self.revoked_at is not None:
            return False
        expires = self.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return expires > utcnow()


class Skill(Base):
    __tablename__ = "skills"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    category_label: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    priority: Mapped[str] = mapped_column(String(4), nullable=False, default="P3", index=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    scene: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    capability: Mapped[str] = mapped_column(Text, nullable=False, default="")
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    acceptance: Mapped[str] = mapped_column(Text, nullable=False, default="")
    default_table: Mapped[str] = mapped_column(String(120), nullable=False, default="")

    metric_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    root_cause_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    data_sources: Mapped[str] = mapped_column(String(120), nullable=False, default="csv")

    source_path: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    installations: Mapped[list["Installation"]] = relationship(
        back_populates="skill", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def datasource_list(self) -> list[str]:
        return [s.strip() for s in (self.data_sources or "").split(",") if s.strip()]


class Installation(Base):
    __tablename__ = "installations"
    __table_args__ = (
        UniqueConstraint("user_id", "skill_id", name="uq_installation_user_skill"),
        Index("ix_installations_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    skill_id: Mapped[int] = mapped_column(
        ForeignKey("skills.id", ondelete="CASCADE"), nullable=False, index=True
    )
    installed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )

    user: Mapped[User] = relationship(back_populates="installations")
    skill: Mapped[Skill] = relationship(back_populates="installations")


class AppSetting(Base):
    """运行时配置覆盖项。

    只存字符串键值；缺失的键一律回落到 Settings 里的 .env 默认值，
    因此这张表为空时系统行为与未引入它时完全一致。
    """

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
