"""系统与组织仓储：用户、角色、部门、班组、会话、日志。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import select

from app.models.org import (
    AuditLog,
    Dept,
    LoginLog,
    Role,
    RoleField,
    RolePermission,
    Team,
    User,
    UserRole,
    UserSession,
)
from app.models.base import now
from app.models.tenant import Tenant
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


class UserRepo(BaseRepository):
    model = User
    entity = "用户"
    spec = SearchSpec(
        model=User,
        filters={
            "id": "id",
            "ids": "id",
            "account": "account",
            "name": "name",
            "phone": "phone",
            "keyword": "account",
            "status": "status",
            "deptId": "dept_id",
            "teamId": "team_id",
            "identity": "identity",
            "employeeNo": "employee_no",
        },
        sorts={
            "createdAt": "created_at",
            "account": "account",
            "name": "name",
            "lastLoginAt": "last_login_at",
            "status": "status",
        },
        keyword_columns=("account", "name", "phone", "employee_no"),
        default_sort=("-created_at",),
    )

    async def by_account(self, account: str) -> User | None:
        return await self.find_one(account=account)

    async def by_login(self, identifier: str) -> User | None:
        stmt = select(User).where(
            User.tenant_id == self.tenant_id,
            User.is_deleted == 0,
            (User.account == identifier) | (User.phone == identifier) | (User.employee_no == identifier),
        )
        return (await self.session.execute(stmt.limit(1))).scalars().first()

    async def role_ids(self, user_id: int) -> list[int]:
        stmt = select(UserRole.role_id).where(
            UserRole.tenant_id == self.tenant_id, UserRole.user_id == user_id
        )
        return [row[0] for row in (await self.session.execute(stmt)).all()]

    async def user_ids_by_role(self, role_id: int) -> list[int]:
        stmt = select(UserRole.user_id).where(
            UserRole.tenant_id == self.tenant_id, UserRole.role_id == role_id
        )
        return [row[0] for row in (await self.session.execute(stmt)).all()]
    # ------------------------------------------------------------ 有效期检索
    def build_search_stmt(self, params, **kwargs):
        """在通用检索之上叠加 ``expireState`` 过滤（账号有效期视图）。

        取值与 ``expiry_service.account_state`` 的四个状态一一对应：

        - ``EXPIRED``：已过期（``expire_at`` 早于此刻）；
        - ``SOON``：即将到期（此刻 ~ 预警窗口内，窗口取 ``billing_notice_days``
          的最大值，默认 7 天）；
        - ``NORMAL``：正常（超出预警窗口）；
        - ``NONE``：永久有效（``expire_at IS NULL``）。

        其余请求不受影响：没传 ``expireState`` 就不追加任何条件。
        """
        stmt = super().build_search_stmt(params, **kwargs)
        state = str(params.get("expireState") or "").strip().upper()
        if not state:
            return stmt
        moment = now()
        if state == "EXPIRED":
            return stmt.where(User.expire_at.is_not(None), User.expire_at < moment)
        if state == "SOON":
            horizon = moment + dt.timedelta(days=_notice_window_days())
            return stmt.where(
                User.expire_at.is_not(None),
                User.expire_at >= moment,
                User.expire_at <= horizon,
            )
        if state == "NORMAL":
            horizon = moment + dt.timedelta(days=_notice_window_days())
            return stmt.where(User.expire_at > horizon)
        if state == "NONE":
            return stmt.where(User.expire_at.is_(None))
        return stmt


def _notice_window_days() -> int:
    """取 ``APP_BILLING_NOTICE_DAYS`` 里的最大天数，解析失败回落 7 天。"""
    from app.core.config import get_settings

    raw = getattr(get_settings(), "billing_notice_days", "7,3,1") or ""
    days: list[int] = []
    for item in str(raw).split(","):
        try:
            days.append(int(item.strip()))
        except (TypeError, ValueError):
            continue
    return max(days) if days else 7

class RoleRepo(BaseRepository):
    model = Role
    entity = "角色"
    spec = SearchSpec(
        model=Role,
        filters={"id": "id", "code": "code", "name": "name", "status": "status", "isBuiltin": "is_builtin"},
        sorts={"createdAt": "created_at", "code": "code", "sortNo": "sort_no"},
        keyword_columns=("code", "name"),
        default_sort=("sort_no", "id"),
    )

    async def permissions(self, role_ids: list[int]) -> list[RolePermission]:
        if not role_ids:
            return []
        stmt = select(RolePermission).where(
            RolePermission.tenant_id == self.tenant_id, RolePermission.role_id.in_(role_ids)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def field_permissions(self, role_ids: list[int]) -> list[RoleField]:
        if not role_ids:
            return []
        stmt = select(RoleField).where(
            RoleField.tenant_id == self.tenant_id, RoleField.role_id.in_(role_ids)
        )
        return list((await self.session.execute(stmt)).scalars().all())


class DeptRepo(BaseRepository):
    model = Dept
    entity = "部门"
    spec = SearchSpec(
        model=Dept,
        filters={
            "id": "id",
            "parentId": "parent_id",
            "name": "name",
            "status": "status",
            "levelPath": "level_path",
        },
        sorts={"sortNo": "sort_no", "createdAt": "created_at"},
        keyword_columns=("name", "code"),
        default_sort=("sort_no", "id"),
    )

    async def children(self, parent_id: int | None) -> list[Dept]:
        stmt = self.query().where(Dept.parent_id == parent_id).order_by(Dept.sort_no.asc(), Dept.id.asc())
        return list((await self.session.execute(stmt)).scalars().all())

    async def subtree_ids(self, dept_id: int) -> list[int]:
        dept = await self.get_by_id(dept_id)
        if dept is None:
            return []
        prefix = dept.level_path or f"/{dept.id}/"
        stmt = self.query().where(Dept.level_path.like(f"{prefix}%"))
        ids = [row[0] for row in (await self.session.execute(stmt.with_only_columns(Dept.id))).all()]
        if dept_id not in ids:
            ids.append(dept_id)
        return ids


class TeamRepo(BaseRepository):
    model = Team
    entity = "班组"
    spec = SearchSpec(
        model=Team,
        filters={"id": "id", "name": "name", "deptId": "dept_id", "status": "status"},
        sorts={"createdAt": "created_at", "name": "name"},
        keyword_columns=("name", "code"),
        default_sort=("id",),
    )


class SessionRepo(BaseRepository):
    model = UserSession
    entity = "会话"
    spec = SearchSpec(
        model=UserSession,
        filters={"userId": "user_id", "device": "device"},
        sorts={"createdAt": "created_at"},
        default_sort=("-id",),
    )

    async def revoke_user(self, user_id: int, *, except_jti: str | None = None) -> int:
        stmt = select(UserSession).where(
            UserSession.tenant_id == self.tenant_id,
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
        )
        sessions = list((await self.session.execute(stmt)).scalars().all())
        count = 0
        for session in sessions:
            if except_jti and session.jti == except_jti:
                continue
            session.revoked_at = now()
            count += 1
        return count

    async def is_revoked(self, jti: str) -> bool:
        stmt = select(UserSession).where(
            UserSession.tenant_id == self.tenant_id, UserSession.jti == jti
        )
        session = (await self.session.execute(stmt.limit(1))).scalars().first()
        return bool(session and session.revoked_at is not None)


class LoginLogRepo(BaseRepository):
    model = LoginLog
    entity = "登录日志"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=LoginLog,
        filters={"userId": "user_id", "account": "account", "success": "success", "action": "action"},
        sorts={"createdAt": "created_at"},
        keyword_columns=("account",),
        default_sort=("-created_at",),
    )


class AuditLogRepo(BaseRepository):
    model = AuditLog
    entity = "操作日志"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=AuditLog,
        filters={
            "userId": "user_id",
            "module": "module",
            "action": "action",
            "entity": "entity",
            "entityId": "entity_id",
            "traceId": "trace_id",
            "result": "result",
        },
        sorts={"createdAt": "created_at"},
        keyword_columns=("summary", "user_name"),
        default_sort=("-created_at",),
    )


class TenantRepo(BaseRepository):
    """租户（工厂）仓储。登录时按租户编码定位租户。"""

    model = Tenant
    entity = "租户"
    soft_delete_enabled = False

    async def by_code(self, code: str) -> Tenant | None:
        stmt = select(Tenant).where(Tenant.code == code, Tenant.status == "ACTIVE")
        return (await self.session.execute(stmt.limit(1))).scalars().first()
