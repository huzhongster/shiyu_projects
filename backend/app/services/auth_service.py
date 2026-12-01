"""认证服务：登录、令牌刷新、登出、当前用户、改密。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import select

from app.core.config import settings
from app.core.context import RequestContext, get_ctx
from app.core.errors import AppError, ErrorCode
from app.core.security import (
    check_password_strength,
    create_token,
    decode_token,
    hash_password,
    phone_masked,
    verify_password,
)
from app.infra.db import transactional
from app.infra.redis import get_cache, perm_key, rate_key
from app.models.org import LoginLog, User, UserSession
from app.repositories.master_repo import EmployeeRepo
from app.repositories.system_repo import LoginLogRepo, RoleRepo, SessionRepo, UserRepo
from app.schemas.serializer import fmt_datetime, serialize_row
from app.services.base import BaseService, get, required

PERM_CACHE_TTL = 60


class AuthService(BaseService):
    def __init__(self, session):
        super().__init__(session)
        self.users = UserRepo(session)
        self.roles = RoleRepo(session)
        self.sessions = SessionRepo(session)
        self.employees = EmployeeRepo(session)
        self.login_logs = LoginLogRepo(session)

    # ------------------------------------------------------------------ 内部
    async def _permission_codes(self, user: User, role_ids: list[int]) -> tuple[set[str], dict]:
        """读取角色权限码；顺带汇总字段权限。"""
        cache = get_cache()
        key = perm_key(self.tenant_id, user.id)
        cached = await cache.get(key) if cache else None
        if cached and isinstance(cached, dict):
            return set(cached.get("codes") or []), cached.get("fields") or {}

        rows = await self.roles.permissions(role_ids)
        codes = {f"{row.module}:{row.action}" for row in rows}
        fields: dict[str, dict[str, list[str]]] = {}
        for row in await self.roles.field_permissions(role_ids):
            bucket = fields.setdefault(row.entity, {"hidden": [], "readonly": []})
            if row.access == "hidden":
                bucket["hidden"].append(row.field)
            elif row.access == "readonly":
                bucket["readonly"].append(row.field)
        if cache:
            await cache.set(key, {"codes": sorted(codes), "fields": fields}, ttl=PERM_CACHE_TTL)
        return codes, fields

    async def build_context(self, user: User, *, device: str = "WEB", ip: str | None = None) -> RequestContext:
        role_ids = await self.users.role_ids(user.id)
        role_rows = await self.roles.find_all(limit=None) if role_ids else []
        role_map = {row.id: row for row in role_rows}
        active_roles = [role_map[rid] for rid in role_ids if rid in role_map]
        codes, fields = await self._permission_codes(user, role_ids)
        is_admin = any(getattr(role, "is_admin", 0) for role in active_roles) or user.identity == "ADMIN"
        data_scope = next((role.data_scope for role in active_roles if role.data_scope), None)
        return RequestContext(
            tenant_id=user.tenant_id,
            user_id=user.id,
            role_ids=role_ids,
            role_codes=[role.code for role in active_roles],
            permissions={"*"} if is_admin else codes,
            field_permissions=fields,
            data_scope=data_scope,
            employee_id=user.employee_id,
            dept_id=user.dept_id,
            device=device,
            ip=ip,
            is_admin=is_admin,
        )

    async def _issue_tokens(self, user: User, *, device: str, ip: str | None, ua: str | None) -> dict:
        role_ids = await self.users.role_ids(user.id)
        access, jti, access_ttl = create_token(
            user_id=user.id, tenant_id=user.tenant_id, role_ids=role_ids,
            scope=device, token_type="access",
        )
        refresh, refresh_jti, refresh_ttl = create_token(
            user_id=user.id, tenant_id=user.tenant_id, role_ids=role_ids,
            scope=device, token_type="refresh",
        )
        for token_jti, ttl in ((jti, access_ttl), (refresh_jti, refresh_ttl)):
            self.sessions.add(
                UserSession(
                    tenant_id=user.tenant_id,
                    user_id=user.id,
                    jti=token_jti,
                    device=device,
                    ip=ip,
                    user_agent=(ua or "")[:255] or None,
                    expires_at=dt.datetime.now() + dt.timedelta(seconds=ttl),
                )
            )
        return {
            "accessToken": access,
            "refreshToken": refresh,
            "tokenType": "Bearer",
            "expiresIn": access_ttl,
            "refreshExpiresIn": refresh_ttl,
            "refreshJti": refresh_jti,
        }

    async def _write_login_log(
        self, *, user: User | None, account: str, success: bool, reason: str | None, ip, ua, device, action="LOGIN"
    ) -> None:
        self.login_logs.add(
            LoginLog(
                tenant_id=user.tenant_id if user else self.tenant_id,
                user_id=user.id if user else None,
                account=account[:50],
                action=action,
                success=1 if success else 0,
                reason=reason,
                ip=ip,
                user_agent=(ua or "")[:255] or None,
                device=device,
            )
        )

    async def _check_lock(self, user: User) -> None:
        if user.locked_until and user.locked_until > dt.datetime.now():
            minutes = int((user.locked_until - dt.datetime.now()).total_seconds() // 60) + 1
            raise AppError(
                ErrorCode.ACCOUNT_LOCKED,
                f"账号已锁定，请 {minutes} 分钟后再试",
                detail={"lockedUntil": fmt_datetime(user.locked_until)},
            )

    async def _increase_fail(self, user: User) -> int:
        """失败次数累加，超过阈值锁定账号。"""
        user.failed_count = int(user.failed_count or 0) + 1
        if user.failed_count >= settings.login_fail_limit:
            user.locked_until = dt.datetime.now() + dt.timedelta(minutes=settings.login_lock_minutes)
            user.failed_count = 0
        return user.failed_count

    # ------------------------------------------------------------------ 对外
    @transactional
    async def login(
        self,
        payload: dict,
        *,
        ip: str | None = None,
        user_agent: str | None = None,
        device: str = "WEB",
    ) -> dict:
        """登录入口。

        失败分支需要把「失败次数 / 锁定时间 / 登录日志」落库，而 ``@transactional``
        在异常时会回滚，因此这里显式提交后再抛出，否则锁定策略永远不会生效。
        """
        try:
            return await self._login(payload, ip=ip, user_agent=user_agent,
                                     device=device)
        except AppError:
            await self.session.commit()
            raise

    async def _login(
        self,
        payload: dict,
        *,
        ip: str | None = None,
        user_agent: str | None = None,
        device: str = "WEB",
    ) -> dict:
        account = str(required(payload, "account", "账号")).strip()
        password = str(required(payload, "password", "密码"))
        device = str(get(payload, "device", device) or device).upper()

        cache = get_cache()
        throttle_key = rate_key("login", account)
        if cache:
            attempts = int(await cache.get(throttle_key) or 0)
            if attempts >= settings.login_fail_limit * 3:
                raise AppError(ErrorCode.RATE_LIMITED, "登录尝试过于频繁，请稍后再试")

        user = await self.users.by_login(account)
        if user is None:
            if cache:
                await cache.incr(throttle_key, ttl=settings.login_lock_minutes * 60)
            await self._write_login_log(
                user=None, account=account, success=False, reason="账号不存在", ip=ip, ua=user_agent,
                device=device,
            )
            raise AppError(ErrorCode.LOGIN_FAILED, "账号或密码错误")

        await self._check_lock(user)

        if user.status != "ACTIVE":
            await self._write_login_log(
                user=user, account=account, success=False, reason="账号已停用", ip=ip, ua=user_agent,
                device=device,
            )
            raise AppError(ErrorCode.ACCOUNT_DISABLED, "账号已停用，请联系管理员")

        if not verify_password(password, user.password_hash):
            await self._increase_fail(user)
            await self._write_login_log(
                user=user, account=account, success=False, reason="密码错误", ip=ip, ua=user_agent,
                device=device,
            )
            raise AppError(
                ErrorCode.LOGIN_FAILED,
                "账号或密码错误",
                detail={"remaining": max(settings.login_fail_limit - int(user.failed_count or 0), 0)},
            )

        # 到期判定放在密码校验之后：避免未持有密码的人探测出「该账号存在且已到期」。
        # ``billing_allow_expired_login`` 为真时允许「受限登录」——只放行续费白名单路径
        # （见 ``api/deps.py::current_ctx``），否则直接拒绝。
        from app.services.expiry_service import account_state, expired_detail, is_expired

        expired_login = is_expired(getattr(user, "expire_at", None))
        if expired_login and not settings.billing_allow_expired_login:
            state = account_state(user.expire_at)
            await self._write_login_log(
                user=user, account=account, success=False, reason="账号已到期",
                ip=ip, ua=user_agent, device=device,
            )
            raise AppError(
                ErrorCode.ACCOUNT_EXPIRED,
                f"账号已到期（有效期至 {state['expireAt'][:10]}），请充值续费后继续使用",
                detail=expired_detail(user.expire_at),
            )

        # 登录成功：清零失败计数、作废旧会话（单点登录）
        user.failed_count = 0
        user.locked_until = None
        user.last_login_at = dt.datetime.now()
        user.last_login_ip = ip
        await self.sessions.revoke_user(user.id)

        tokens = await self._issue_tokens(user, device=device, ip=ip, ua=user_agent)
        await self._write_login_log(
            user=user, account=account, success=True,
            reason="账号已到期-受限登录" if expired_login else None,
            ip=ip, ua=user_agent, device=device
        )
        ctx = await self.build_context(user, device=device, ip=ip)
        return {
            **tokens,
            "user": await self._with_tenant(self._user_profile(user, ctx)),
            "permissions": sorted(ctx.permissions),
            "fieldPermissions": ctx.field_permissions,
        }

    @transactional
    async def refresh(self, refresh_token: str, *, ip: str | None = None) -> dict:
        claims = decode_token(refresh_token, expected_type="refresh")
        # 刷新接口无登录态：先按令牌里的租户落地最小上下文，仓储层才能查到人。
        from app.core.context import reset_ctx, set_ctx

        bootstrap = set_ctx(RequestContext(
            tenant_id=int(claims.get("tid") or 0),
            user_id=int(claims.get("sub") or 0),
            device=str(claims.get("scope") or "WEB"),
            ip=ip,
            trace_id=get_ctx().trace_id,
        ))
        try:
            user = await self.users.get_by_id(int(claims["sub"]))
            if user is None or user.status != "ACTIVE":
                raise AppError(ErrorCode.TOKEN_EXPIRED, "登录状态已失效，请重新登录")
            # 到期账号不再续命：受限登录模式下仍允许刷新（否则无法进入续费页），
            # 具体能访问哪些路径由 ``current_ctx`` 的白名单决定。
            from app.services.expiry_service import expired_detail, is_expired

            if is_expired(user.expire_at) and not settings.billing_allow_expired_login:
                raise AppError(
                    ErrorCode.ACCOUNT_EXPIRED,
                    "账号已到期，请充值续费后继续使用",
                    detail=expired_detail(user.expire_at),
                )
            if await self.sessions.is_revoked(str(claims.get("jti"))):
                raise AppError(ErrorCode.SESSION_REVOKED, "登录状态已失效，请重新登录")
            tokens = await self._issue_tokens(
                user, device=str(claims.get("scope") or "WEB"), ip=ip, ua=None
            )
            await self._write_login_log(
                user=user, account=user.account, success=True, reason=None, ip=ip, ua=None,
                device=str(claims.get("scope") or "WEB"), action="REFRESH",
            )
            return tokens
        finally:
            reset_ctx(bootstrap)

    @transactional
    async def logout(self, *, jti: str | None = None) -> dict:
        ctx = get_ctx()
        if ctx.user_id:
            await self.sessions.revoke_user(ctx.user_id, except_jti=None)
            await self._write_login_log(
                user=None, account="", success=True, reason="用户登出", ip=ctx.ip, ua=ctx.user_agent,
                device=ctx.device, action="LOGOUT",
            )
        if jti:
            stmt = select(UserSession).where(
                UserSession.tenant_id == self.tenant_id, UserSession.jti == jti
            )
            session = (await self.session.execute(stmt.limit(1))).scalars().first()
            if session is not None:
                session.revoked_at = dt.datetime.now()
        return {"success": True}

    async def me(self) -> dict:
        ctx = self.ctx
        user = await self.users.require(ctx.user_id or 0)
        employee = await self.employees.get_by_id(user.employee_id) if user.employee_id else None
        profile = await self._with_tenant(self._user_profile(user, ctx))
        if employee is not None:
            profile["employee"] = {
                "id": employee.id,
                "employeeNo": employee.employee_no,
                "name": employee.name,
                "deptId": employee.dept_id,
                "payType": getattr(employee, "pay_type", None),
            }
        roles = await self.roles.find_all() if ctx.role_ids else []
        profile["roles"] = [
            {"id": role.id, "code": role.code, "name": role.name} for role in roles if role.id in ctx.role_ids
        ]
        profile["permissions"] = sorted(ctx.permissions)
        profile["fieldPermissions"] = ctx.field_permissions
        return profile

    # -------------------------------------------------------------- 工牌绑定
    async def binding(self) -> dict:
        """当前账号的工牌绑定情况（工人端首页/报工依赖它解析「我是谁」）。"""
        user = await self.users.require(self.user_id or 0)
        employee = (
            await self.employees.get_by_id(user.employee_id) if user.employee_id else None
        )
        return {"bound": employee is not None, "employee": self._employee_brief(employee)}

    @transactional
    async def bind_employee(
        self, *, employee_id: int | None = None, employee_no: str | None = None
    ) -> dict:
        """把当前账号绑定到一名员工（扫工牌 / 手工选人）。

        工人端的「我的任务」「我的工资」「报工」全部按 ``user.employee_id`` 取数，
        因此绑定是进入车间场景的前置动作。规则：
        - 只能绑定本租户内、状态为 ACTIVE 的员工；
        - 一名员工只能被一个账号绑定（共用账号的 PDA 换了人要先解绑）。
        """
        user = await self.users.require(self.user_id or 0)
        employee = None
        if employee_id:
            employee = await self.employees.get_by_id(int(employee_id))
        elif employee_no:
            employee = await self.employees.by_no(str(employee_no).strip())
        else:
            raise AppError(
                ErrorCode.MISSING_PARAM,
                "请扫工牌或选择你要绑定的员工",
                detail={"field": "employeeNo"},
            )
        if employee is None:
            raise AppError(
                ErrorCode.NOT_FOUND,
                "工牌无效：找不到对应员工",
                detail={"employeeNo": employee_no, "employeeId": employee_id},
            )
        if (employee.status or "ACTIVE") != "ACTIVE":
            raise AppError(ErrorCode.INVALID_STATE, "该员工已离职，无法绑定工牌")

        stmt = self.users.query().where(
            User.employee_id == employee.id, User.id != user.id
        )
        conflict = (await self.session.execute(stmt.limit(1))).scalars().first()
        if conflict is not None:
            raise AppError(
                ErrorCode.INVALID_STATE,
                f"工牌 {employee.employee_no} 已被账号 {conflict.account} 绑定",
                detail={"employeeNo": employee.employee_no},
            )

        user.employee_id = employee.id
        user.dept_id = employee.dept_id or user.dept_id
        await self.session.flush()
        return {
            "success": True,
            "employee": self._employee_brief(employee),
        }

    @transactional
    async def unbind_employee(self) -> dict:
        """解绑工牌：共用设备换人时使用。"""
        user = await self.users.require(self.user_id or 0)
        user.employee_id = None
        user.dept_id = None
        await self.session.flush()
        return {"success": True, "bound": False}

    @staticmethod
    def _employee_brief(employee) -> dict | None:
        if employee is None:
            return None
        return {
            "id": employee.id,
            "employeeNo": employee.employee_no,
            "name": employee.name,
            "deptId": employee.dept_id,
            "payType": getattr(employee, "pay_type", None),
        }

    @transactional
    async def change_password(self, payload: dict) -> dict:
        ctx = self.ctx
        user = await self.users.require(ctx.user_id or 0)
        old = str(required(payload, "oldPassword", "原密码"))
        new = str(required(payload, "newPassword", "新密码"))
        if not verify_password(old, user.password_hash):
            raise AppError(ErrorCode.VALIDATION, "原密码不正确")
        if old == new:
            raise AppError(ErrorCode.VALIDATION, "新密码不能与原密码相同")
        problems = check_password_strength(new)
        if problems:
            raise AppError(ErrorCode.VALIDATION, problems[0])
        user.password_hash = hash_password(new)
        user.pwd_updated_at = dt.datetime.now()
        await self.sessions.revoke_user(user.id)
        await self.users.update_versioned(user, {}, expected_version=user.version, allow_empty=True)
        return {"success": True}

    @transactional
    async def reset_password(self, user_id: int, new_password: str) -> dict:
        user = await self.users.require(user_id)
        problems = check_password_strength(new_password)
        if problems:
            raise AppError(ErrorCode.VALIDATION, problems[0])
        user.password_hash = hash_password(new_password)
        user.pwd_updated_at = dt.datetime.now()
        user.failed_count = 0
        user.locked_until = None
        await self.sessions.revoke_user(user.id)
        await self.users.update_versioned(user, {}, expected_version=user.version, allow_empty=True)
        return {"success": True, "userId": user.id}

    @transactional
    async def unlock(self, user_id: int) -> dict:
        user = await self.users.require(user_id)
        user.failed_count = 0
        user.locked_until = None
        await self.users.update_versioned(user, {}, expected_version=user.version, allow_empty=True)
        return {"success": True}

    # ------------------------------------------------------------------ 序列化
    def _user_profile(self, user: User, ctx: RequestContext) -> dict:
        from app.services.expiry_service import account_state

        data = serialize_row(user)
        data.pop("passwordHash", None)
        data.update(
            {
                "phoneMasked": phone_masked(user.phone),
                "isAdmin": ctx.is_admin,
                "roleIds": ctx.role_ids,
                "roleCodes": list(ctx.role_codes),
                "dataScope": ctx.data_scope,
                "accountState": account_state(getattr(user, "expire_at", None)),
            }
        )
        return data

    async def _with_tenant(self, profile: dict) -> dict:
        """补上 ``tenantCode`` / ``tenantName``。

        前端侧栏要显示**当前工厂**的名字。自助开户之后同一个前端服务多个工厂，
        而 ``GET /tenant`` 需要 ``system:*`` 权限，车间工人拉不到——于是他们只能
        看到内置的演示品牌名。把工厂名塞进登录态/`/auth/me`，任何角色都能拿到。
        """
        from app.models.tenant import Tenant

        tenant_id = int(profile.get("tenantId") or self.tenant_id or 0)
        if not tenant_id:
            return profile
        row = (
            await self.session.execute(
                select(Tenant.code, Tenant.name).where(Tenant.id == tenant_id).limit(1)
            )
        ).first()
        if row is not None:
            profile["tenantCode"] = row[0]
            profile["tenantName"] = row[1]
        return profile


__all__ = ["AuthService"]
