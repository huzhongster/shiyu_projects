"""组织与权限：部门、用户、班组、角色、会话、审计日志。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import JSON, BigInteger, DateTime, Integer, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, Base, TimestampMixin
from app.models.ext import CustomFieldMixin


class Dept(AuditModel):
    __tablename__ = "dept"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    parent_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    code: Mapped[str | None] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    level: Mapped[int] = mapped_column(Integer, default=1)
    level_path: Mapped[str | None] = mapped_column(String(255), index=True)  # "/1/5/12/"
    leader_user_id: Mapped[int | None] = mapped_column(BigInteger)
    sort_no: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class Team(AuditModel):
    __tablename__ = "team"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str | None] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    dept_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    leader_employee_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class User(CustomFieldMixin, AuditModel):
    __tablename__ = "sys_user"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    account: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(20), index=True)
    email: Mapped[str | None] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(100), nullable=False)
    identity: Mapped[str] = mapped_column(String(20), default="EMPLOYEE")  # ADMIN / MANAGER / EMPLOYEE
    employee_no: Mapped[str | None] = mapped_column(String(32), index=True)
    employee_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    dept_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    team_id: Mapped[int | None] = mapped_column(BigInteger)
    login_scope: Mapped[str | None] = mapped_column(String(100), default="WEB")
    default_device: Mapped[str | None] = mapped_column(String(20), default="WEB")
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[dt.datetime | None] = mapped_column(DateTime)
    last_login_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    last_login_ip: Mapped[str | None] = mapped_column(String(64))
    pwd_updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    # 账号有效期：``NULL`` = 永久有效；到期后登录被拒、存量会话下一次请求即失效。
    expire_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    expire_set_by: Mapped[int | None] = mapped_column(BigInteger)
    expire_set_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class UserRole(Base, TimestampMixin):
    __tablename__ = "user_role"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    role_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)


class Role(AuditModel):
    __tablename__ = "role"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    is_builtin: Mapped[int] = mapped_column(SmallInteger, default=0)
    is_admin: Mapped[int] = mapped_column(SmallInteger, default=0)
    default_device: Mapped[str] = mapped_column(String(20), default="WEB")
    data_scope: Mapped[dict | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    sort_no: Mapped[int] = mapped_column(Integer, default=0)


class RolePermission(Base, TimestampMixin):
    __tablename__ = "role_permission"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    role_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    module: Mapped[str] = mapped_column(String(64), nullable=False)   # work_order
    action: Mapped[str] = mapped_column(String(32), nullable=False)   # create
    scope: Mapped[dict | None] = mapped_column(JSON)                  # {"type": "DEPT_AND_CHILDREN"}


class RoleField(Base, TimestampMixin):
    __tablename__ = "role_field"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    role_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    entity: Mapped[str] = mapped_column(String(64), nullable=False)
    field: Mapped[str] = mapped_column(String(64), nullable=False)
    access: Mapped[str] = mapped_column(String(16), default="hidden")  # hidden / readonly


class UserSession(Base, TimestampMixin):
    __tablename__ = "user_session"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    jti: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    device: Mapped[str] = mapped_column(String(20), default="WEB")
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    refreshed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class LoginLog(Base, TimestampMixin):
    __tablename__ = "login_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    user_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    account: Mapped[str | None] = mapped_column(String(50))
    action: Mapped[str] = mapped_column(String(20), default="LOGIN")  # LOGIN / LOGOUT / REFRESH
    success: Mapped[int] = mapped_column(SmallInteger, default=1)
    reason: Mapped[str | None] = mapped_column(String(200))
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    device: Mapped[str | None] = mapped_column(String(20))


class AuditLog(Base, TimestampMixin):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    user_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    user_name: Mapped[str | None] = mapped_column(String(50))
    module: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    entity: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    summary: Mapped[str | None] = mapped_column(String(255))
    payload: Mapped[dict | None] = mapped_column(JSON)
    ip: Mapped[str | None] = mapped_column(String(64))
    trace_id: Mapped[str | None] = mapped_column(String(64), index=True)
    result: Mapped[str] = mapped_column(String(16), default="SUCCESS")
