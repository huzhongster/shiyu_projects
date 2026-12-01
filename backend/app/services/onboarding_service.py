"""租户开户与账号注册编排。

背景
----
在自助开户落地之前，"造一个能登录的租户"只有 :mod:`app.cli` 一条路径
（``python -m app.cli seed --tenant-code F002``）。接口层完全没有注册能力，
于是「从 0 到 1」的业务链在测试与演示里都是断的。

本模块把 CLII 里散落的 ``_ensure_*`` 收敛成**只 flush、不 commit** 的幂等写入器，
供三个调用方共用同一份实现：

1. :mod:`app.cli` 的 ``cmd_seed``（改为委托，行为与历史完全一致）；
2. ``POST /api/v1/tenants/register``（自助开户，一次事务建出完整租户）；
3. ``POST /api/v1/auth/register``（既有租户内自助注册普通员工账号）。

约定
----
- 事务边界放在 **端点**，服务内只 ``flush()``（对齐 ``BaseService`` 的约定）；
- 写 ``tenant`` 相关表时 ``RequestContext`` 必须先落下 ``tenant_id``，
  否则仓储层 ``new()`` 会把行写到租户 1 上；
- 开户失败必须整段回滚，**不允许留下半成品租户**。
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

import app.models  # noqa: F401  注册全部表
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import check_password_strength, hash_password
from app.infra.redis import get_cache, rate_key
from app.models.master import Customer, Supplier, Unit, Warehouse
from app.models.org import Dept, Role, RolePermission, Team, User, UserRole
from app.models.system import (
    IpRule,
    NotificationChannel,
    NotificationRule,
    NotificationSetting,
)
from app.models.tenant import Subscription, Tenant, TenantFeature
from app.services.base import BaseService, get, required
from app.services.tenant_specs import (
    DEPT_SPECS,
    FEATURE_SPECS,
    NOTIFY_SPECS,
    ROLE_PERMISSIONS,
    ROLE_SPECS,
    TEAM_SPECS,
    TENANT_PROFILE,
    TRIAL_PLAN_CODE,
)

#: 注册模式（放在控制器层判断，服务函数保持可被特权脚本调用）
REGISTER_MODE_OPEN = "OPEN"
REGISTER_MODE_CLOSED = "CLOSED"

#: 自助注册允许使用的角色白名单：只允许普通岗位，禁止自助拿到管理员
SELF_SERVICE_ROLE = "R3"

#: 租户编码生成的重试次数
_TENANT_CODE_RETRY = 50


def _now() -> dt.datetime:
    return dt.datetime.now().replace(microsecond=0)


async def _scalar(session: AsyncSession, stmt) -> Any:
    return (await session.execute(stmt.limit(1))).scalars().first()


# --------------------------------------------------------------------- 幂等写入器
async def ensure_tenant(
    session: AsyncSession,
    code: str,
    name: str | None = None,
    industry: str | None = None,
    *,
    contact_name: str | None = None,
    contact_phone: str | None = None,
) -> Tenant:
    """按编码取租户，缺失则创建。名称/行业只在显式传入时覆盖。"""
    profile = TENANT_PROFILE.get(code, {})
    final_name = name or profile.get("name") or f"{code}工厂"
    final_industry = industry or profile.get("industry") or "金属加工"
    tenant = await _scalar(session, select(Tenant).where(Tenant.code == code))
    if tenant is None:
        tenant = Tenant(
            code=code,
            name=final_name,
            industry=final_industry,
            contact_name=contact_name or profile.get("contact_name", "张厂长"),
            contact_phone=contact_phone or profile.get("contact_phone", "13800000000"),
        )
        session.add(tenant)
        await session.flush()
        return tenant
    if name and tenant.name != name:
        tenant.name = name
    if industry and tenant.industry != industry:
        tenant.industry = industry
    await session.flush()
    return tenant


async def ensure_dept(
    session: AsyncSession,
    tenant_id: int,
    code: str,
    name: str,
    parent_id: int | None = None,
) -> Dept:
    dept = await _scalar(
        session,
        select(Dept).where(Dept.tenant_id == tenant_id, Dept.code == code),
    )
    if dept is None:
        dept = Dept(
            tenant_id=tenant_id,
            code=code,
            name=name,
            parent_id=parent_id,
            level=2 if parent_id else 1,
            sort_no=1,
        )
        session.add(dept)
        await session.flush()
        dept.level_path = f"/{parent_id}/{dept.id}/" if parent_id else f"/{dept.id}/"
    return dept


async def ensure_role(
    session: AsyncSession,
    tenant_id: int,
    code: str,
    name: str,
    is_admin: bool,
) -> Role:
    role = await _scalar(
        session,
        select(Role).where(Role.tenant_id == tenant_id, Role.code == code),
    )
    if role is None:
        role = Role(
            tenant_id=tenant_id,
            code=code,
            name=name,
            is_builtin=1,
            is_admin=1 if is_admin else 0,
            data_scope={"type": "ALL"} if is_admin else {"type": "SELF"},
            sort_no=int(code[1:]) if code[1:].isdigit() else 99,
        )
        session.add(role)
        await session.flush()
    return role


async def grant(
    session: AsyncSession,
    tenant_id: int,
    role: Role,
    spec: dict[str, str],
) -> int:
    """整角色重授权限：先清空再按 ``module: "a,b,c"`` 写入。

    ``module`` 必须存在于 :data:`PERMISSION_CATALOG`，否则该条被跳过（历史行为）：
    写进一个不存在的模块名不会报错，但会让「权限树上有、接口上无」这类脏数据
    一直沉在库里，很难被发现。
    """
    from app.services.system_service import PERMISSION_CATALOG

    await session.execute(
        delete(RolePermission).where(
            RolePermission.tenant_id == tenant_id,
            RolePermission.role_id == role.id,
        )
    )
    count = 0
    for module, actions in spec.items():
        if module not in PERMISSION_CATALOG:
            continue
        for action in [a.strip() for a in actions.split(",") if a.strip()]:
            session.add(
                RolePermission(
                    tenant_id=tenant_id,
                    role_id=role.id,
                    module=module,
                    action=action,
                )
            )
            count += 1
    await session.flush()
    return count


async def ensure_user(
    session: AsyncSession,
    tenant_id: int,
    account: str,
    name: str,
    role: Role,
    *,
    identity: str = "EMPLOYEE",
    password: str = "Aa123456",
    employee_no: str | None = None,
    employee_id: int | None = None,
    dept_id: int | None = None,
    team_id: int | None = None,
    expire_at: dt.datetime | None = None,
) -> User:
    user = await _scalar(
        session,
        select(User).where(User.tenant_id == tenant_id, User.account == account),
    )
    if user is None:
        user = User(
            tenant_id=tenant_id,
            account=account,
            name=name,
            password_hash=hash_password(password),
            identity=identity,
            employee_no=employee_no,
            employee_id=employee_id,
            dept_id=dept_id,
            team_id=team_id,
            status="ACTIVE",
            default_device="WEB",
            pwd_updated_at=_now(),
            expire_at=expire_at,
        )
        session.add(user)
        await session.flush()
    exists = await _scalar(
        session,
        select(UserRole).where(
            UserRole.tenant_id == tenant_id,
            UserRole.user_id == user.id,
            UserRole.role_id == role.id,
        ),
    )
    if exists is None:
        session.add(UserRole(tenant_id=tenant_id, user_id=user.id, role_id=role.id))
        await session.flush()
    return user


async def ensure_subscription(
    session: AsyncSession,
    tenant_id: int,
    *,
    plan_code: str = "PROFESSIONAL",
    start_date: dt.date | None = None,
    end_date: dt.date | None = None,
) -> Subscription:
    row = await _scalar(
        session,
        select(Subscription).where(Subscription.tenant_id == tenant_id),
    )
    if row is not None:
        return row
    today = dt.date.today()
    row = Subscription(
        tenant_id=tenant_id,
        plan_code=plan_code,
        status="ACTIVE",
        start_date=start_date or today.replace(month=1, day=1),
        end_date=end_date or today.replace(year=today.year + 1, month=1, day=1),
    )
    session.add(row)
    await session.flush()
    return row


async def ensure_features(session: AsyncSession, tenant_id: int) -> None:
    existing = {
        row.feature_code
        for row in (
            await session.execute(
                select(TenantFeature).where(TenantFeature.tenant_id == tenant_id)
            )
        ).scalars().all()
    }
    for code, enabled, quota, used in FEATURE_SPECS:
        if code in existing:
            continue
        session.add(
            TenantFeature(
                tenant_id=tenant_id,
                feature_code=code,
                enabled=enabled,
                quota=quota,
                used=used,
            )
        )
    await session.flush()


async def ensure_notification_rules(session: AsyncSession, tenant_id: int) -> None:
    existing = {
        row.code
        for row in (
            await session.execute(
                select(NotificationRule).where(NotificationRule.tenant_id == tenant_id)
            )
        ).scalars().all()
    }
    seq = 0
    for event, label, channels in NOTIFY_SPECS:
        for channel in ("INBOX", "WECHAT", "SMS", "EMAIL"):
            seq += 1
            code = f"NR-{seq:02d}"
            if code in existing:
                continue
            session.add(
                NotificationRule(
                    tenant_id=tenant_id,
                    code=code,
                    name=f"{label}（{channel}）",
                    event=event,
                    channel=channel,
                    receivers={"roles": ["R1"], "users": []},
                    template=f"{label}：{{title}}",
                    enabled=1 if channel in channels else 0,
                )
            )
    await session.flush()


async def ensure_notification_channels(session: AsyncSession, tenant_id: int) -> None:
    """通知通道接入配置（幂等，仅在缺失时补齐）。"""
    existing = {
        row.code
        for row in (
            await session.execute(
                select(NotificationChannel).where(
                    NotificationChannel.tenant_id == tenant_id
                )
            )
        ).scalars().all()
    }
    specs: list[tuple[str, str, int, str | None, dict]] = [
        ("INBOX", "站内信", 1, None, {"retentionDays": "90"}),
        ("WECHAT", "企业微信", 1, "企业微信应用",
         {"corpId": "", "agentId": "", "secret": "", "agentName": settings.app_name}),
        ("SMS", "短信", 1, "阿里云短信",
         {"provider": "阿里云短信", "signName": "草莓工业", "templateCode": "SMS_2024001"}),
        ("EMAIL", "邮件", 0, "SMTP",
         {"smtpHost": "", "smtpPort": "465", "username": "", "password": "",
          "fromName": settings.app_name, "ssl": "true"}),
    ]
    for code, name, enabled, provider, config in specs:
        if code in existing:
            continue
        session.add(
            NotificationChannel(
                tenant_id=tenant_id,
                code=code,
                name=name,
                enabled=enabled,
                provider=provider,
                config=config,
            )
        )

    setting = await _scalar(
        session,
        select(NotificationSetting).where(NotificationSetting.tenant_id == tenant_id),
    )
    if setting is None:
        session.add(
            NotificationSetting(
                tenant_id=tenant_id,
                quiet_enabled=1,
                quiet_start="22:00",
                quiet_end="07:00",
                quiet_channels=["WECHAT", "SMS", "EMAIL"],
                remark="免打扰时段内只发送站内信",
            )
        )
    await session.flush()


async def ensure_ip_rules(session: AsyncSession, tenant_id: int) -> None:
    row = await _scalar(
        session,
        select(IpRule).where(
            IpRule.tenant_id == tenant_id, IpRule.name == "内网白名单"
        ),
    )
    if row is None:
        session.add(
            IpRule(
                tenant_id=tenant_id,
                name="内网白名单",
                rule_type="ALLOW",
                cidrs=["127.0.0.1", "10.0.0.0/8", "192.168.0.0/16"],
                scope="ALL",
                enabled=1,
            )
        )
        await session.flush()


async def ensure_anomaly_rules(session: AsyncSession, tenant_id: int) -> None:
    """异常责任人分派规则（AI-023，幂等）：按 ``DEFAULT_RULES`` 补齐缺失项。"""
    from app.models.andon import AnomalyAssignRule
    from app.services.anomaly_service import DEFAULT_RULES

    existing = {
        row.name
        for row in (
            await session.execute(
                select(AnomalyAssignRule).where(
                    AnomalyAssignRule.tenant_id == tenant_id
                )
            )
        ).scalars().all()
    }
    for spec in DEFAULT_RULES:
        if spec["name"] in existing:
            continue
        session.add(
            AnomalyAssignRule(
                tenant_id=tenant_id,
                name=spec["name"],
                category_5m1e=spec["category_5m1e"],
                assignee_source=spec["assignee_source"],
                assignee_role=spec.get("assignee_role"),
                priority=int(spec.get("priority") or 100),
                notify_channel="INBOX",
                enabled=1,
                status="ACTIVE",
            )
        )
    await session.flush()


async def bootstrap_org(session: AsyncSession, tenant_id: int) -> dict[str, Any]:
    """建部门树 + 班组 + 六个内置角色 + 管理员账号（幂等）。"""
    depts: dict[str, Dept] = {}
    for code, name, parent_code in DEPT_SPECS:
        parent_id = depts[parent_code].id if parent_code and parent_code in depts else None
        depts[code] = await ensure_dept(session, tenant_id, code, name, parent_id)

    for code, name, dept_code in TEAM_SPECS:
        team = await _scalar(
            session,
            select(Team).where(Team.tenant_id == tenant_id, Team.code == code),
        )
        if team is None:
            session.add(
                Team(
                    tenant_id=tenant_id,
                    code=code,
                    name=name,
                    dept_id=depts[dept_code].id if dept_code in depts else None,
                    status="ACTIVE",
                )
            )
            await session.flush()

    roles: dict[str, Role] = {}
    for code, name, is_admin in ROLE_SPECS:
        roles[code] = await ensure_role(session, tenant_id, code, name, is_admin)
    from app.services.system_service import PERMISSION_CATALOG

    await grant(
        session,
        tenant_id,
        roles["R1"],
        {module: str(meta["actions"]) for module, meta in PERMISSION_CATALOG.items()},
    )
    for code, spec in ROLE_PERMISSIONS.items():
        await grant(session, tenant_id, roles[code], spec)

    return {"depts": depts, "roles": roles, "plantDeptId": depts["D01"].id}


async def ensure_base_master(session: AsyncSession, tenant_id: int) -> dict[str, Any]:
    """最小可用的基础资料：三个单位、两个仓库、一个客户、一个供应商。

    完整的示范主数据（产品/BOM/工艺）属于"演示种子"，不属于"开户"，
    保持开户轻量：注册完能进系统、能建档，但不预置业务单据。
    """
    units: dict[str, Unit] = {}
    for code, name, dim, is_base, places in (
        ("PCS", "件", "COUNT", 1, 0),
        ("KG", "千克", "WEIGHT", 1, 3),
        ("M", "米", "LENGTH", 1, 2),
    ):
        unit = await _scalar(
            session,
            select(Unit).where(Unit.tenant_id == tenant_id, Unit.code == code),
        )
        if unit is None:
            unit = Unit(
                tenant_id=tenant_id,
                code=code,
                name=name,
                dimension=dim,
                decimal_places=places,
                is_base=is_base,
                status="ACTIVE",
            )
            session.add(unit)
            await session.flush()
        units[code] = unit

    warehouses: dict[str, Warehouse] = {}
    for code, name, wtype in (("WH01", "原料仓", "RAW"), ("WH02", "成品仓", "FINISHED")):
        wh = await _scalar(
            session,
            select(Warehouse).where(
                Warehouse.tenant_id == tenant_id, Warehouse.code == code
            ),
        )
        if wh is None:
            wh = Warehouse(
                tenant_id=tenant_id,
                code=code,
                name=name,
                type=wtype,
                status="ACTIVE",
            )
            session.add(wh)
            await session.flush()
        warehouses[code] = wh

    partners: dict[str, Any] = {}
    for model, code, name, contact, phone in (
        (Customer, "C001", "默认客户", "待补充", "13900000000"),
        (Supplier, "S001", "默认供应商", "待补充", "13900000001"),
    ):
        row = await _scalar(
            session,
            select(model).where(model.tenant_id == tenant_id, model.code == code),
        )
        if row is None:
            row = model(
                tenant_id=tenant_id,
                code=code,
                name=name,
                contact=contact,
                phone=phone,
                status="ACTIVE",
            )
            session.add(row)
            await session.flush()
        partners[code] = row

    return {"units": units, "warehouses": warehouses, "partners": partners}


# ------------------------------------------------------------------------- 工具
def generate_tenant_code(seed: int | None = None) -> str:
    """生成候选租户编码：``F`` + 4 位数字，超出后回落到随机后缀。"""
    if seed is None or seed <= 0 or seed > 9999:
        return f"F{uuid.uuid4().hex[:6].upper()}"
    return f"F{seed:04d}"


async def tenant_code_exists(session: AsyncSession, code: str) -> bool:
    row = await _scalar(session, select(Tenant.id).where(Tenant.code == code))
    return row is not None


async def suggest_tenant_code(session: AsyncSession) -> str:
    """按现有最大编号递增，冲突则重试，最后兜底随机。

    与 ``OrderService._unique_order_no`` 同一范式：编号生成必须做占用检测，
    否则并发注册会撞码（缺陷 D-03 就是 ``product.code`` 并发重复）。
    """
    rows = (
        await session.execute(select(Tenant.code).where(Tenant.code.like("F%")))
    ).scalars().all()
    biggest = 0
    for code in rows:
        match = re.fullmatch(r"F(\d{1,4})", str(code or ""))
        if match:
            biggest = max(biggest, int(match.group(1)))
    for attempt in range(_TENANT_CODE_RETRY):
        candidate = generate_tenant_code(biggest + 1 + attempt)
        if not await tenant_code_exists(session, candidate):
            return candidate
    for _ in range(_TENANT_CODE_RETRY):
        candidate = f"F{uuid.uuid4().hex[:8].upper()}"
        if not await tenant_code_exists(session, candidate):
            return candidate
    raise AppError(ErrorCode.CONFLICT_DUPLICATED, "租户编码生成失败，请稍后重试")


def normalize_tenant_code(value: str | None) -> str | None:
    if not value:
        return None
    code = str(value).strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{1,31}", code):
        raise AppError(
            ErrorCode.VALIDATION,
            "租户编码只能包含字母、数字、下划线与短横线（2–32 位）",
            detail={"field": "tenantCode"},
        )
    return code


# ------------------------------------------------------------------------ 服务
class OnboardingService(BaseService):
    """自助开户与自助注册。"""

    async def _throttle(self, scope: str, ident: str) -> None:
        limit = int(settings.rate_limit_register or 0)
        if limit <= 0:
            return
        cache = get_cache()
        if not cache:
            return
        key = rate_key(scope, ident)
        hits = int(await cache.get(key) or 0)
        if hits >= limit:
            raise AppError(
                ErrorCode.RATE_LIMITED,
                "注册过于频繁，请稍后再试",
                detail={"limit": limit, "window": "1h"},
            )
        await cache.incr(key, ttl=3600)

    async def register_tenant(self, payload: dict, *, ip: str | None = None) -> dict:
        """开户：一次事务建出「租户 + 组织 + 六角色 + 管理员 + 试用订阅」。

        返回 ``tenant`` / ``admin`` / ``initStatus`` 摘要，令牌由端点签发。
        """
        await self._throttle("register", ip or "unknown")

        tenant_name = str(required(payload, "tenantName", "工厂名称")).strip()
        account = str(required(payload, "account", "管理员账号")).strip()
        password = str(required(payload, "password", "管理员密码"))
        check_password_strength(password)
        if len(tenant_name) > 100:
            raise AppError(ErrorCode.VALIDATION, "工厂名称不能超过 100 个字符")
        if not re.fullmatch(r"[A-Za-z0-9_.@-]{3,50}", account):
            raise AppError(
                ErrorCode.VALIDATION,
                "管理员账号需 3–50 位，仅允许字母、数字与 _ . @ -",
                detail={"field": "account"},
            )

        code = normalize_tenant_code(get(payload, "tenantCode"))
        if code and await tenant_code_exists(self.session, code):
            raise AppError(
                ErrorCode.CONFLICT_DUPLICATED,
                "该工厂编码已被占用，请更换",
                detail={"field": "tenantCode", "tenantCode": code},
            )
        code = code or await suggest_tenant_code(self.session)
        industry = str(get(payload, "industry") or "金属加工")[:50]
        # 管理员姓名：`adminName` 是规范键，`name` 是前端表单的简写键，两者都接受，
        # 否则开户表单里填的真名会被静默丢掉、落库成默认的「系统管理员」。
        contact_name = str(
            get(payload, "adminName") or get(payload, "name") or get(payload, "contactName") or "管理员"
        )[:50]
        contact_phone = str(get(payload, "contactPhone") or "")[:20] or None

        tenant = Tenant(
            code=code,
            name=tenant_name,
            industry=industry,
            contact_name=contact_name,
            contact_phone=contact_phone,
            status="ACTIVE",
        )
        self.session.add(tenant)
        await self.session.flush()

        # 开户的写入都发生在**新租户**上下文里：先落 ctx，仓储层才不会写到租户 1
        from app.core.context import RequestContext, reset_ctx, set_ctx

        token = set_ctx(
            RequestContext(
                tenant_id=tenant.id,
                user_id=None,
                device="WEB",
                is_admin=True,
                trace_id=f"register:{code}",
                timezone=tenant.timezone or "Asia/Shanghai",
            )
        )
        try:
            trial_days = max(1, settings.register_trial_days)
            trial_expire = dt.datetime.now() + dt.timedelta(days=trial_days)
            org = await bootstrap_org(self.session, tenant.id)
            admin = await ensure_user(
                self.session,
                tenant.id,
                account,
                str(get(payload, "adminName") or get(payload, "name") or "系统管理员")[:50],
                org["roles"]["R1"],
                identity="ADMIN",
                password=password,
                dept_id=org["plantDeptId"],
                expire_at=trial_expire,
            )
            await ensure_subscription(
                self.session,
                tenant.id,
                plan_code=TRIAL_PLAN_CODE,
                start_date=dt.date.today(),
                end_date=dt.date.today() + dt.timedelta(days=trial_days),
            )
            await ensure_features(self.session, tenant.id)
            await ensure_notification_rules(self.session, tenant.id)
            await ensure_notification_channels(self.session, tenant.id)
            await ensure_ip_rules(self.session, tenant.id)
            await ensure_anomaly_rules(self.session, tenant.id)
            master = await ensure_base_master(self.session, tenant.id)
        finally:
            reset_ctx(token)

        return {
            "tenant": {
                "id": tenant.id,
                "code": tenant.code,
                "name": tenant.name,
                "industry": tenant.industry,
                "status": tenant.status,
                "trialDays": trial_days,
                "expireAt": trial_expire.strftime("%Y-%m-%d %H:%M:%S"),
            },
            "admin": {"id": admin.id, "account": admin.account, "name": admin.name},
            "seeded": {
                "depts": len(org["depts"]),
                "roles": len(org["roles"]),
                "features": len(FEATURE_SPECS),
                "warehouses": len(master["warehouses"]),
                "units": len(master["units"]),
            },
        }

    async def register_user(self, payload: dict, *, ip: str | None = None) -> dict:
        """既有租户内自助注册普通员工账号（只给车间工人角色）。"""
        await self._throttle("register", ip or "unknown")

        account = str(required(payload, "account", "账号")).strip()
        password = str(required(payload, "password", "密码"))
        name = str(required(payload, "name", "姓名")).strip()
        check_password_strength(password)
        if not re.fullmatch(r"[A-Za-z0-9_.@-]{3,50}", account):
            raise AppError(
                ErrorCode.VALIDATION,
                "账号需 3–50 位，仅允许字母、数字与 _ . @ -",
                detail={"field": "account"},
            )
        if not name or len(name) > 50:
            raise AppError(ErrorCode.VALIDATION, "姓名不能为空且不超过 50 个字符")

        duplicated = await _scalar(
            self.session,
            select(User.id).where(
                User.tenant_id == self.tenant_id, User.account == account
            ),
        )
        if duplicated:
            raise AppError(
                ErrorCode.CONFLICT_DUPLICATED,
                "该账号已存在",
                detail={"field": "account", "account": account},
            )

        role = await _scalar(
            self.session,
            select(Role).where(
                Role.tenant_id == self.tenant_id, Role.code == SELF_SERVICE_ROLE
            ),
        )
        if role is None:
            raise AppError(
                ErrorCode.NOT_FOUND,
                f"租户缺少内置角色 {SELF_SERVICE_ROLE}，请先完成初始化",
                detail={"roleCode": SELF_SERVICE_ROLE},
            )

        expire_at = dt.datetime.now() + dt.timedelta(
            days=max(1, settings.register_trial_days)
        )
        user = await ensure_user(
            self.session,
            self.tenant_id,
            account,
            name,
            role,
            password=password,
            dept_id=get(payload, "deptId"),
            expire_at=expire_at,
        )
        return {
            "user": {"id": user.id, "account": user.account, "name": user.name},
            "roleCode": SELF_SERVICE_ROLE,
            "expireAt": expire_at.strftime("%Y-%m-%d %H:%M:%S"),
        }
