"""系统与组织服务：部门、用户、角色、权限、通知、日志、IP 规则。"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping, Sequence

from sqlalchemy import delete, or_, select

from app.core.errors import AppError, ErrorCode
from app.core.security import check_password_strength, hash_password
from app.infra.db import transactional
from app.infra.redis import get_cache
from app.models.org import AuditLog, Role, RoleField, RolePermission, User, UserRole
from app.models.system import NotificationChannel, NotificationSetting
from app.models.tenant import Subscription, Tenant, TenantFeature
from app.repositories.platform_repo import (
    CustomFieldRepo,
    FormLayoutRepo,
    IpRuleRepo,
    NotificationRuleRepo,
    NumberRuleRepo,
    UserIpPolicyRepo,
)
from app.repositories.system_repo import (
    AuditLogRepo,
    DeptRepo,
    LoginLogRepo,
    RoleRepo,
    TeamRepo,
    TenantRepo,
    UserRepo,
)
from app.schemas.serializer import page_payload, serialize_list, serialize_row, to_camel, to_snake
from app.services.base import BaseService, get, required
from app.services.crud import CrudService

#: 权限目录（模块 → 动作），与前端菜单一致
PERMISSION_CATALOG: dict[str, dict[str, str]] = {
    "work_order": {"name": "生产工单", "actions": "view,create,update,delete,start,finish,cancel,dispatch,print,import,export"},
    "task": {"name": "工序任务", "actions": "view,dispatch,reassign,skip,claim"},
    "work_report": {"name": "报工", "actions": "view,create,update,delete,approve,reverse,import,export"},
    "wage": {"name": "工资绩效", "actions": "view,mine,summary,recalc,lock,adjust,approve"},
    "stock": {"name": "库存管理", "actions": "view,create,confirm,void,stocktake,transfer,adjust,pick,expiry,lock,aging"},
    "purchase": {"name": "采购管理", "actions": "view,create,update,delete,audit,receive,return"},
    "sales": {
        "name": "销售管理",
        # quote*：报价链（SM-005~014）；quote-approve 报价审批，quote-convert 转销售订单
        "actions": (
            "view,create,update,delete,audit,ship,return,over-ship,credit-override,force-submit,export,"
            "quote,quote-approve,quote-convert,quote-adjust"
        ),
    },
    "quality": {
        "name": "质量追溯",
        # sample：抽样方案维护（QM-003）；concession：让步接收（QM-021）；gate-override：质检卡点强制放行
        "actions": "view,create,update,handle,void,rework,inspect,trace,sop,sample,concession,gate-override",
    },
    "ecn": {
        "name": "工程变更",
        "actions": (
            "view,create,update,delete,submit,approve,reject,execute,verify,close,impact,export"
        ),
    },
    "device": {"name": "设备管理", "actions": "view,create,update,delete,maintain,report"},
    # finance：应收应付（FN-007~015）；approve 用于坏账审批，settle 用于收付款核销
    "finance": {
        "name": "应收应付",
        "actions": "view,create,update,delete,settle,confirm,approve,bad-debt,export",
    },
    # cost：订单成本与毛利（FN-016~023）
    "cost": {"name": "成本核算", "actions": "view,collect,allocate,snapshot,export"},
    # mrp：物料需求计划（PU-006~016）
    "mrp": {"name": "MRP 运算", "actions": "view,run,convert,export"},
    "master": {"name": "基础资料", "actions": "view,create,update,delete,import,export"},
    "report": {"name": "报表看板", "actions": "view,export,config,subscribe,board_config"},
    "config": {"name": "系统配置", "actions": "view,create,update,delete"},
    # drawing：图纸管理（RD-001~009）；approve 受控审批，download/print 受水印与权限双控
    "drawing": {
        "name": "图纸管理",
        "actions": "view,create,update,delete,upload,approve,download,print,link,obsolete,export",
    },
    # schedule：排产计划（MF-011~016）；calendar 维护产能日历，ai 触发生成建议
    "schedule": {"name": "排产计划", "actions": "view,update,plan,calendar,ai,insert"},
    # andon：安灯异常（MF-055~059）；config 维护 SLA 规则
    "andon": {"name": "安灯异常", "actions": "view,create,handle,close,config,export"},
    # after_sales：售后与客诉（AS-001~023）
    "after_sales": {
        "name": "售后客诉",
        "actions": "view,create,update,handle,approve,close,config,export",
    },
    # open_api：开放平台应用与 Webhook 管理（IF-09~IF-22）
    "open_api": {"name": "开放平台", "actions": "view,create,update,delete,test,replay"},
    # voice：语音报工解析与确认（AI-011~022）
    "voice": {"name": "语音报工", "actions": "view,report,config"},
    # agent：Agent 市场（AI 原生能力层）
    #   view   查看 Agent 卡片、运行记录与产物
    #   run    发起一次 Agent 运行（含对话、生成简报）
    #   patrol 配置/触发主动巡检（风险预警 Agent 的心跳）
    #   config 维护巡检阈值与 Agent 级配置
    #   dispatch 审核并落库派工建议（写操作，必须走 HITL 确认）
    "agent": {"name": "Agent 市场", "actions": "view,run,patrol,config,dispatch"},
    "system": {
        "name": "系统管理",
        # ai-config：大模型接入配置的保存与连通性测试（SYS-12）
        "actions": "view,create,update,delete,user:edit,role:edit,ai-config",
    },
}

#: 行业文本 → 行业矩阵编码。租户行业是手填/导入的文本，
#: 与 ``industry_matrix`` 里的编码可能存在写法差异，这里做一层归一。
INDUSTRY_ALIASES: dict[str, str] = {
    "金属加工": "METAL",
    "五金加工": "METAL",
    "五金机加工": "METAL",
    "机加工": "METAL",
    "注塑成型": "PLASTIC",
    "服装": "GARMENT",
    "纺织": "GARMENT",
    "纺织服装": "GARMENT",
    "电子": "ELECTRON",
    "电子装配": "ELECTRON",
    "食品": "FOOD",
    "饮料": "FOOD",
    "食品饮料": "FOOD",
    "化工": "CHEMICAL",
}


class DeptService(CrudService):
    repo_class = DeptRepo
    entity = "部门"
    unique_fields = ("code",)

    async def tree(self) -> list[dict]:
        rows = await self.repo.find_all(order_by="sort_no")
        nodes: dict[int, dict] = {}
        for row in rows:
            node = serialize_row(row)
            node["children"] = []
            nodes[row.id] = node
        roots: list[dict] = []
        for row in rows:
            node = nodes[row.id]
            parent = nodes.get(row.parent_id) if row.parent_id else None
            if parent is None:
                roots.append(node)
            else:
                parent["children"].append(node)
        return roots

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        values = self._fields(payload)
        self._require_columns(values)
        await self._check_unique(values)
        parent_id = values.get("parent_id")
        parent = await self.repo.get_by_id(parent_id) if parent_id else None
        obj = self.repo.new(**values)
        await self.session.flush()
        level = (parent.level + 1) if parent else 1
        path = f"{parent.level_path}{obj.id}/" if parent and parent.level_path else f"/{obj.id}/"
        obj.level = level
        obj.level_path = path
        await self.session.flush()
        return self._serialize(obj)

    @transactional
    async def delete(self, pk: int) -> dict:
        children = await self.repo.children(pk)
        if children:
            raise AppError(ErrorCode.REFERENCED, "存在下级部门，无法删除")
        users = await UserRepo(self.session).count(dept_id=pk)
        if users:
            raise AppError(ErrorCode.REFERENCED, f"部门下仍有 {users} 名用户，无法删除")
        return await super().delete(pk)


class TeamService(CrudService):
    repo_class = TeamRepo
    entity = "班组"
    unique_fields = ("code",)


class UserService(CrudService):
    repo_class = UserRepo
    entity = "用户"
    unique_fields = ("account", "phone")
    writable_fields = (
        "account",
        "name",
        "phone",
        "email",
        "identity",
        "employeeNo",
        "employeeId",
        "deptId",
        "teamId",
        "loginScope",
        "defaultDevice",
        "status",
        "expireAt",
    )

    def _fields(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """``expireAt`` 走通用字段通道时也要归一化为**当日 23:59:59**。

        否则通用 ``PUT /users/{id}`` 传 ``2027-01-31`` 会变成当日 0 点失效，
        与专用接口的语义（这一天还能用）不一致。
        """
        values = super()._fields(payload)
        if "expire_at" in values:
            from app.services.expiry_service import parse_expire

            values["expire_at"] = parse_expire(values["expire_at"])
        return values

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        values = self._fields(payload)
        await self._check_unique(values)
        password = str(get(payload, "password") or "Aa123456")
        problems = check_password_strength(password)
        if problems:
            raise AppError(ErrorCode.VALIDATION, problems[0])
        values["password_hash"] = hash_password(password)
        values["pwd_updated_at"] = dt.datetime.now()
        self._require_columns(values)
        obj = self.repo.new(**values)
        await self.session.flush()
        await self.assign_roles(obj.id, [int(x) for x in (get(payload, "roleIds") or [])])
        await self._apply_custom_fields(obj, payload, enforce_required=True)
        return self._serialize(obj, custom=await self._custom_values(obj.id))

    @transactional
    async def update(self, pk: int, payload: Mapping[str, Any]) -> dict:
        data = await super().update(pk, payload)
        if get(payload, "roleIds") is not None:
            await self.assign_roles(pk, [int(x) for x in (get(payload, "roleIds") or [])])
            data["roleIds"] = [int(x) for x in (get(payload, "roleIds") or [])]
        return data

    @transactional
    async def assign_roles(self, user_id: int, role_ids: Sequence[int]) -> None:
        await self.repo.require(user_id, message="用户不存在")
        await self.session.execute(
            delete(UserRole).where(
                UserRole.tenant_id == self.tenant_id, UserRole.user_id == user_id
            )
        )
        for role_id in dict.fromkeys(int(x) for x in role_ids):
            self.session.add(UserRole(tenant_id=self.tenant_id, user_id=user_id, role_id=role_id))
        await self.session.flush()
        cache = get_cache()
        if cache:
            from app.infra.redis import perm_key

            await cache.delete(perm_key(self.tenant_id, user_id))

    @transactional
    async def set_status(self, user_id: int, status: str) -> dict:
        if status not in ("ACTIVE", "DISABLED", "LOCKED"):
            raise AppError(ErrorCode.ENUM_INVALID, "状态取值不合法")
        user = await self.repo.require(user_id, message="用户不存在")
        user.status = status
        if status == "ACTIVE":
            user.failed_count = 0
            user.locked_until = None
        await self.session.flush()
        return self._serialize(user)

    async def detail(self, pk: int) -> dict:
        data = await super().detail(pk)
        data["roleIds"] = await self.repo.role_ids(pk)
        return data

    async def list_page(self, params: Mapping[str, Any], *, extras: dict | None = None) -> dict:
        return await super().list_page(params, extras=extras)

    # ---- 账号有效期（委托 ExpiryService，保持「唯一写入点」）--------------------
    def _expiry(self):
        from app.services.expiry_service import ExpiryService

        return ExpiryService(self.session)

    async def set_expire(self, user_id: int, payload: Mapping[str, Any]) -> dict:
        return await self._expiry().set_expire(
            user_id, get(payload, "expireAt"), reason=get(payload, "reason")
        )

    async def renew(self, user_id: int, payload: Mapping[str, Any]) -> dict:
        return await self._expiry().renew(
            user_id,
            days=get(payload, "days"),
            expire_at=get(payload, "expireAt"),
            reason=get(payload, "reason"),
        )

    async def batch_expire(self, payload: Mapping[str, Any]) -> dict:
        return await self._expiry().batch(
            get(payload, "userIds") or [],
            mode=str(get(payload, "mode") or "SET"),
            expire_at=get(payload, "expireAt"),
            days=get(payload, "days"),
            reason=get(payload, "reason"),
        )

    def _serialize(self, obj, *, custom=None):  # type: ignore[override]
        from app.services.expiry_service import account_state

        data = super()._serialize(obj, custom=custom)
        data["accountState"] = account_state(getattr(obj, "expire_at", None))
        return data



class RoleService(CrudService):
    repo_class = RoleRepo
    entity = "角色"
    unique_fields = ("code",)

    async def detail(self, pk: int) -> dict:
        role = await self.repo.require(pk, message="角色不存在")
        data = self._serialize(role)
        rows = await self.repo.permissions([pk])
        data["permissions"] = [f"{row.module}:{row.action}" for row in rows]
        data["fieldPermissions"] = [
            {"entity": row.entity, "field": row.field, "access": row.access}
            for row in await self.repo.field_permissions([pk])
        ]
        return data

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        values = self._fields(payload)
        self._require_columns(values)
        await self._check_unique(values)
        role = self.repo.new(**values)
        await self.session.flush()
        await self.set_permissions(role.id, get(payload, "permissions") or [])
        return self._serialize(role)

    @transactional
    async def update(self, pk: int, payload: Mapping[str, Any]) -> dict:
        role = await self.repo.require(pk, message="角色不存在")
        if role.is_builtin and get(payload, "code") and get(payload, "code") != role.code:
            raise AppError(ErrorCode.RULE_VIOLATION, "内置角色编码不允许修改")
        values = self._fields(payload)
        await self._check_unique(values, exclude_id=pk)
        self.repo.set_fields(role, values)
        if get(payload, "permissions") is not None:
            await self.set_permissions(pk, get(payload, "permissions") or [])
        if get(payload, "fieldPermissions") is not None:
            await self.set_field_permissions(pk, get(payload, "fieldPermissions") or [])
        await self.session.flush()
        return self._serialize(role)

    @transactional
    async def set_permissions(self, role_id: int, codes: Sequence[str]) -> list[str]:
        await self.repo.require(role_id, message="角色不存在")
        await self.session.execute(
            delete(RolePermission).where(
                RolePermission.tenant_id == self.tenant_id, RolePermission.role_id == role_id
            )
        )
        cleaned: list[str] = []
        for code in dict.fromkeys(str(c) for c in codes):
            module, _, action = code.partition(":")
            if not action:
                raise AppError(ErrorCode.VALIDATION, f"权限码格式应为 module:action：{code}")
            if module not in PERMISSION_CATALOG:
                raise AppError(ErrorCode.VALIDATION, f"未知权限模块：{module}")
            self.session.add(
                RolePermission(tenant_id=self.tenant_id, role_id=role_id, module=module, action=action)
            )
            cleaned.append(code)
        await self.session.flush()
        await self._invalidate()
        return cleaned

    @transactional
    async def set_field_permissions(self, role_id: int, items: Sequence[Mapping[str, Any]]) -> None:
        await self.session.execute(
            delete(RoleField).where(RoleField.tenant_id == self.tenant_id, RoleField.role_id == role_id)
        )
        for item in items:
            entity = str(item.get("entity") or "").strip()
            field = str(item.get("field") or "").strip()
            access = str(item.get("access") or "hidden")
            if not entity or not field or access not in ("hidden", "readonly"):
                continue
            self.session.add(
                RoleField(
                    tenant_id=self.tenant_id, role_id=role_id, entity=entity, field=field, access=access
                )
            )
        await self.session.flush()
        await self._invalidate()

    async def _invalidate(self) -> None:
        cache = get_cache()
        if cache:
            await cache.delete_prefix(f"perm:{self.tenant_id}:")

    @transactional
    async def delete(self, pk: int) -> dict:
        role = await self.repo.require(pk, message="角色不存在")
        if role.is_builtin:
            raise AppError(ErrorCode.RULE_VIOLATION, "内置角色不允许删除")
        bound = (await self.session.execute(
            select(UserRole.id).where(
                UserRole.tenant_id == self.tenant_id, UserRole.role_id == pk
            ).limit(1)
        )).first()
        if bound:
            raise AppError(ErrorCode.REFERENCED, "角色已分配给用户，无法删除")
        await self.repo.soft_delete(role)
        return {"success": True, "id": pk}

    async def permission_catalog(self) -> list[dict]:
        return [
            {
                "module": module,
                "name": meta["name"],
                "actions": [
                    {"action": action, "code": f"{module}:{action}"}
                    for action in meta["actions"].split(",")
                ],
            }
            for module, meta in PERMISSION_CATALOG.items()
        ]


class AuditLogService(BaseService):
    def __init__(self, session):
        super().__init__(session)
        self.repo = AuditLogRepo(session)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.repo.paginate(params)
        return page_payload(serialize_list(result.items), result.total, result.page, result.page_size)

    async def login_logs(self, params: Mapping[str, Any]) -> dict:
        repo = LoginLogRepo(self.session)
        result = await repo.paginate(params)
        return page_payload(serialize_list(result.items), result.total, result.page, result.page_size)

    def write(
        self,
        *,
        module: str,
        action: str,
        entity: str | None = None,
        entity_id: int | None = None,
        summary: str | None = None,
        payload: dict | None = None,
    ) -> None:
        """审计日志只入 session，随业务事务一起提交。"""
        self.session.add(
            AuditLog(
                tenant_id=self.tenant_id,
                user_id=self.user_id,
                user_name=None,
                module=module,
                action=action,
                entity=entity,
                entity_id=entity_id,
                summary=(summary or "")[:255] or None,
                payload=payload,
                ip=self.ctx.ip,
            )
        )


class NotificationService(BaseService):
    def __init__(self, session):
        super().__init__(session)
        from app.repositories.platform_repo import NotificationRepo

        self.repo = NotificationRepo(session)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        if self.user_id:
            params = {**params, "userId": self.user_id}
        result = await self.repo.paginate(params)
        return page_payload(serialize_list(result.items), result.total, result.page, result.page_size)

    async def unread_count(self) -> dict:
        count = await self.repo.unread_count(self.user_id or 0)
        return {"unread": count}

    @transactional
    async def mark_read(self, ids: Sequence[int] | None = None) -> dict:
        from app.models.system import Notification

        stmt = select(Notification).where(
            Notification.tenant_id == self.tenant_id, Notification.user_id == self.user_id
        )
        if ids:
            stmt = stmt.where(Notification.id.in_([int(x) for x in ids]))
        rows = list((await self.session.execute(stmt)).scalars().all())
        for row in rows:
            row.is_read = 1
            row.read_at = dt.datetime.now()
        return {"success": True, "updated": len(rows)}

    @transactional
    async def push(
        self, *, title: str, content: str | None, user_ids: Sequence[int], category: str = "SYSTEM",
        level: str = "INFO", biz_type: str | None = None, biz_id: int | None = None,
        link: str | None = None,
    ) -> int:
        from app.models.system import Notification

        for user_id in dict.fromkeys(int(x) for x in user_ids):
            self.session.add(
                Notification(
                    tenant_id=self.tenant_id,
                    user_id=user_id,
                    category=category,
                    title=title[:128],
                    content=content,
                    level=level,
                    biz_type=biz_type,
                    biz_id=biz_id,
                    link=link,
                )
            )
        await self.session.flush()
        return len(list(dict.fromkeys(int(x) for x in user_ids)))


class IpRuleService(CrudService):
    repo_class = IpRuleRepo
    entity = "IP 规则"


class NotificationRuleService(CrudService):
    repo_class = NotificationRuleRepo
    entity = "通知规则"
    unique_fields = ("code",)
    writable_fields = (
        "code",
        "name",
        "event",
        "channel",
        "receivers",
        "template",
        "enabled",
        "remark",
    )


#: 通道目录：编码 → 名称 → 必填配置项（必填项齐全才算「已配置」）
NOTIFY_CHANNEL_CATALOG: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("INBOX", "站内信", ("retentionDays",)),
    ("WECHAT", "企业微信", ("corpId", "agentId", "secret")),
    ("SMS", "短信", ("provider", "signName", "templateCode")),
    ("EMAIL", "邮件", ("smtpHost", "smtpPort", "fromAddr")),
)

#: 敏感配置项：回显一律掩码，提交掩码值表示「不修改」
SECRET_CONFIG_FIELDS: frozenset[str] = frozenset(
    {"secret", "password", "accessKeySecret", "appSecret"}
)
SECRET_MASK = "******"


class NotificationChannelService(BaseService):
    """通知通道接入配置：企业微信应用、短信服务商、SMTP 邮件、站内信保留策略。"""

    def __init__(self, session) -> None:
        super().__init__(session)

    async def _rows(self) -> dict[str, NotificationChannel]:
        stmt = (
            select(NotificationChannel)
            .where(NotificationChannel.tenant_id == self.tenant_id)
            .order_by(NotificationChannel.id.asc())
        )
        return {row.code: row for row in (await self.session.execute(stmt)).scalars().all()}

    @staticmethod
    def _catalog(code: str) -> tuple[str, tuple[str, ...]]:
        for item_code, name, needed in NOTIFY_CHANNEL_CATALOG:
            if item_code == code:
                return name, needed
        return code, ()

    def _view(self, code: str, row: NotificationChannel | None) -> dict:
        name, needed = self._catalog(code)
        raw = dict(row.config or {}) if row is not None and row.config else {}
        masked = {
            key: (SECRET_MASK if key in SECRET_CONFIG_FIELDS and value else value)
            for key, value in raw.items()
        }
        return {
            "code": code,
            "name": (row.name if row is not None and row.name else name),
            "enabled": bool(row.enabled) if row is not None else False,
            "provider": row.provider if row is not None else None,
            "config": masked,
            "required": list(needed),
            "configured": all(str(raw.get(field) or "").strip() for field in needed),
            "remark": row.remark if row is not None else None,
        }

    async def list(self) -> dict:
        rows = await self._rows()
        items: list[dict] = []
        for code, _name, _needed in NOTIFY_CHANNEL_CATALOG:
            items.append(self._view(code, rows.pop(code, None)))
        for code, row in rows.items():  # 库里有、目录里没有的也返回
            items.append(self._view(code, row))
        return {"list": items, "total": len(items)}

    @transactional
    async def update(self, code: str, payload: Mapping[str, Any]) -> dict:
        channel = (code or "").strip().upper()
        if not channel:
            raise AppError(ErrorCode.VALIDATION, "通道编码不能为空")
        rows = await self._rows()
        row = rows.get(channel)
        default_name, _needed = self._catalog(channel)
        if row is None:
            row = NotificationChannel(
                tenant_id=self.tenant_id, code=channel, name=default_name,
                enabled=0, config={},
            )
            self.session.add(row)

        enabled = get(payload, "enabled")
        if enabled is not None:
            row.enabled = 1 if enabled else 0
        provider = get(payload, "provider")
        if provider is not None:
            row.provider = str(provider) or None
        remark = get(payload, "remark")
        if remark is not None:
            row.remark = str(remark) or None
        name = get(payload, "name")
        if name is not None and str(name).strip():
            row.name = str(name).strip()

        incoming = get(payload, "config") or {}
        config = dict(row.config or {})
        for key, value in dict(incoming).items():
            if key in SECRET_CONFIG_FIELDS and value == SECRET_MASK:
                continue  # 未修改的密文，保持原值
            if value is None or (isinstance(value, str) and not value.strip()):
                config.pop(key, None)
            else:
                config[key] = value
        row.config = config
        await self.session.flush()
        return self._view(channel, row)


class NotificationSettingService(BaseService):
    """通知发送全局设置：免打扰时段与放行通道。"""

    def __init__(self, session) -> None:
        super().__init__(session)

    async def _row(self) -> NotificationSetting:
        stmt = (
            select(NotificationSetting)
            .where(NotificationSetting.tenant_id == self.tenant_id)
            .order_by(NotificationSetting.id.asc())
            .limit(1)
        )
        row = (await self.session.execute(stmt)).scalars().first()
        if row is None:
            row = NotificationSetting(
                tenant_id=self.tenant_id, quiet_enabled=1, quiet_start="22:00",
                quiet_end="07:00", quiet_channels=["WECHAT", "SMS", "EMAIL"],
            )
            self.session.add(row)
            await self.session.flush()
        return row

    @staticmethod
    def _view(row: NotificationSetting) -> dict:
        return {
            "enabled": bool(row.quiet_enabled),
            "startTime": row.quiet_start or "22:00",
            "endTime": row.quiet_end or "07:00",
            "channels": list(row.quiet_channels or []),
            "remark": row.remark,
        }

    async def get(self) -> dict:
        return self._view(await self._row())

    @transactional
    async def update(self, payload: Mapping[str, Any]) -> dict:
        row = await self._row()
        enabled = get(payload, "enabled")
        if enabled is not None:
            row.quiet_enabled = 1 if enabled else 0
        for camel, attr in (("startTime", "quiet_start"), ("endTime", "quiet_end")):
            value = get(payload, camel)
            if value is not None and str(value).strip():
                setattr(row, attr, str(value).strip()[:5])
        channels = get(payload, "channels")
        if channels is not None:
            row.quiet_channels = [
                str(item).strip().upper() for item in channels if str(item).strip()
            ]
        remark = get(payload, "remark")
        if remark is not None:
            row.remark = str(remark) or None
        await self.session.flush()
        return self._view(row)


class UserIpPolicyService(CrudService):
    repo_class = UserIpPolicyRepo
    entity = "用户 IP 策略"
    writable_fields = ("userId", "ipRuleId", "bindIps", "enabled")

class TenantService(BaseService):
    """工厂（租户）信息：基本信息 + 订阅 + 功能开关。

    合同与订阅信息由服务商维护，这里只读；基本信息与功能开关可改。
    """

    #: 允许通过 ``PUT /system/tenant`` 修改的字段（camelCase）
    editable: tuple[str, ...] = (
        "name",
        "industry",
        "contactName",
        "contactPhone",
        "timezone",
        "remark",
    )

    def __init__(self, session) -> None:
        super().__init__(session)
        self.repo = TenantRepo(session)

    async def _tenant(self) -> Tenant:
        tenant = await self.repo.get_by_id(self.tenant_id)
        if tenant is None:
            raise AppError(ErrorCode.NOT_FOUND, "工厂信息不存在")
        return tenant

    async def _subscription(self) -> Subscription | None:
        stmt = (
            select(Subscription)
            .where(Subscription.tenant_id == self.tenant_id)
            .order_by(Subscription.id.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalars().first()

    async def _features(self) -> list[TenantFeature]:
        stmt = (
            select(TenantFeature)
            .where(TenantFeature.tenant_id == self.tenant_id)
            .order_by(TenantFeature.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def overview(self) -> dict:
        tenant = await self._tenant()
        data = serialize_row(tenant)
        data.pop("tenantId", None)
        sub = await self._subscription()
        data["subscription"] = serialize_row(sub) if sub else None
        data["remainingDays"] = (
            (sub.end_date - dt.date.today()).days if sub and sub.end_date else None
        )
        data["features"] = serialize_list(await self._features())
        from app.services.term_service import TermService

        data["termAliases"] = await TermService(self.session).for_tenant()
        return data

    @transactional
    async def update(self, payload: Mapping[str, Any]) -> dict:
        tenant = await self._tenant()
        changed = False
        for camel in self.editable:
            if camel not in payload and to_snake(camel) not in payload:
                continue
            setattr(tenant, to_snake(camel), get(payload, camel))
            changed = True
        if changed:
            await self.session.flush()
        return await self.overview()

    @transactional
    async def set_feature(self, feature_code: str, payload: Mapping[str, Any]) -> dict:
        from app.models.platform import FeatureActivationLog
        from app.services import feature_gate

        code = feature_gate.normalize_code(feature_code)
        stmt = select(TenantFeature).where(
            TenantFeature.tenant_id == self.tenant_id, TenantFeature.feature_code == code
        )
        row = (await self.session.execute(stmt.limit(1))).scalars().first()
        if row is None:
            row = TenantFeature(tenant_id=self.tenant_id, feature_code=code)
            self.session.add(row)

        before = int(row.enabled or 0)
        enabled = get(payload, "enabled")
        if enabled is not None:
            row.enabled = 1 if enabled else 0
        for camel, attr in (("quota", "quota"), ("used", "used")):
            value = get(payload, camel)
            if value is not None:
                setattr(row, attr, int(value))
        expire_at = get(payload, "expireAt")
        if expire_at is not None:
            if expire_at == "":
                row.expire_at = None
            else:
                row.expire_at = dt.datetime.fromisoformat(str(expire_at).replace("Z", "+00:00"))
        reason = get(payload, "reason")
        if reason is not None:
            row.reason = str(reason)[:500] or None
        ticket_no = get(payload, "ticketNo")
        if ticket_no is not None:
            row.ticket_no = str(ticket_no)[:64] or None

        after = int(row.enabled or 0)
        if enabled is not None and after != before:
            row.enabled_at = dt.datetime.now()
            row.enabled_by = self.user_id
            if not after and await self._is_industry_required(code):
                # BR-PLT-103：关闭行业必选能力必须挂审批工单
                if not row.ticket_no:
                    raise AppError(
                        ErrorCode.MISSING_PARAM,
                        f"关闭行业必选能力「{feature_gate.FEATURE_CATALOG.get(code, (code,))[0]}」"
                        "需填写审批工单号",
                        detail={"field": "ticketNo", "featureCode": code},
                    )
            self.session.add(
                FeatureActivationLog(
                    tenant_id=self.tenant_id,
                    feature_code=code,
                    action="ENABLE" if after else "DISABLE",
                    before_enabled=before,
                    after_enabled=after,
                    reason=row.reason,
                    ticket_no=row.ticket_no,
                    operator_id=self.user_id,
                    status="APPLIED",
                )
            )
        if after:
            # 依赖链兜底：开启本能力时，其依赖也必须开启
            for dep in feature_gate.FEATURE_CATALOG.get(code, ("", "", "", ()))[3]:
                dep_row = (
                    await self.session.execute(
                        select(TenantFeature)
                        .where(
                            TenantFeature.tenant_id == self.tenant_id,
                            TenantFeature.feature_code == dep,
                        )
                        .limit(1)
                    )
                ).scalars().first()
                if dep_row is None:
                    dep_row = TenantFeature(
                        tenant_id=self.tenant_id, feature_code=dep, enabled=1
                    )
                    self.session.add(dep_row)
                elif not dep_row.enabled:
                    dep_row.enabled = 1
                    dep_row.enabled_at = dt.datetime.now()
                    dep_row.enabled_by = self.user_id
                    dep_row.reason = f"由 {code} 依赖自动开启"
                    self.session.add(
                        FeatureActivationLog(
                            tenant_id=self.tenant_id,
                            feature_code=dep,
                            action="ENABLE",
                            before_enabled=0,
                            after_enabled=1,
                            reason=dep_row.reason,
                            operator_id=self.user_id,
                            status="APPLIED",
                        )
                    )
        await self.session.flush()
        return serialize_row(row)

    async def _industry_rows(self) -> tuple[str, list]:
        """返回（租户行业文本, 该行业的能力矩阵行）。

        租户行业可能是矩阵编码（``METAL``）、矩阵中文名（``五金机加工``），
        也可能是同义的其它写法（``金属加工``），统一在 ``INDUSTRY_ALIASES`` 归一。
        """

        from app.models.platform import IndustryMatrix

        tenant = await self._tenant()
        industry = (tenant.industry or "").strip()
        if not industry:
            return "", []
        codes = {industry.upper()}
        alias = INDUSTRY_ALIASES.get(industry)
        if alias:
            codes.add(alias)
        stmt = select(IndustryMatrix).where(
            or_(
                IndustryMatrix.industry_code.in_(codes),
                IndustryMatrix.industry_name == industry,
            )
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        return industry, rows

    async def _is_industry_required(self, feature_code: str) -> bool:
        """该能力是否为当前租户所属行业的必选项（需审批工单才能关闭）。"""

        _, rows = await self._industry_rows()
        codes = {feature_code.upper(), f"{feature_code.upper()}_ENABLED"}
        return any(
            (row.feature_code or "").upper() in codes and int(row.required or 0) == 1
            for row in rows
        )

    @transactional
    async def request_feature(self, payload: Mapping[str, Any]) -> dict:
        """提交开启/关闭申请（BR-PLT-103 审批前置）。"""

        from app.models.platform import FeatureActivationLog
        from app.services import feature_gate

        code = feature_gate.normalize_code(str(get(payload, "featureCode") or ""))
        if code not in feature_gate.FEATURE_CATALOG:
            raise AppError(ErrorCode.ENUM_INVALID, f"功能编码「{code}」不在能力目录内")
        reason = str(get(payload, "reason") or "").strip()
        if not reason:
            raise AppError(ErrorCode.MISSING_PARAM, "申请理由不能为空",
                           detail={"field": "reason"})
        action = str(get(payload, "action") or "ENABLE").upper()
        if action not in ("ENABLE", "DISABLE"):
            raise AppError(ErrorCode.ENUM_INVALID, "action 只能是 ENABLE 或 DISABLE")
        log = FeatureActivationLog(
            tenant_id=self.tenant_id,
            feature_code=code,
            action="REQUEST",
            before_enabled=None,
            after_enabled=1 if action == "ENABLE" else 0,
            reason=reason[:500],
            ticket_no=(str(get(payload, "ticketNo") or "")[:64] or None),
            operator_id=self.user_id,
            status="PENDING",
        )
        self.session.add(log)
        await self.session.flush()
        return serialize_row(log)

    async def feature_matrix(self) -> dict:
        """能力目录 + 有效状态 + 行业推荐组合。"""

        from app.services import feature_gate

        effective = await feature_gate.effective_map(self.session, tenant_id=self.tenant_id)
        rows = {
            (row.feature_code or "").strip().upper(): row
            for row in await self._features()
        }
        industry, matrix_rows = await self._industry_rows()
        recommended: dict[str, int] = {}
        for row in matrix_rows:
            recommended[row.feature_code] = int(row.required or 0) * 2 + int(
                row.default_enabled or 0
            )
        items: list[dict] = []
        for entry in feature_gate.catalog_items():
            code = entry["featureCode"]
            row = feature_gate.lookup(rows, code)
            entry.update(
                {
                    "enabled": effective.get(code, True),
                    "configured": row is not None,
                    "quota": row.quota if row else None,
                    "used": row.used if row else 0,
                    "expireAt": serialize_row(row).get("expireAt") if row else None,
                    "reason": row.reason if row else None,
                    "ticketNo": row.ticket_no if row else None,
                    "enabledAt": serialize_row(row).get("enabledAt") if row else None,
                    "industryRecommended": code in recommended,
                    "industryRequired": recommended.get(code, 0) >= 2,
                }
            )
            items.append(entry)
        return {
            "industry": industry or None,
            "industryCode": matrix_rows[0].industry_code if matrix_rows else None,
            "list": items,
            "total": len(items),
            "disabledCount": sum(1 for item in items if not item["enabled"]),
        }

    async def industry_matrix(self, industry_code: str | None = None) -> dict:
        from app.models.platform import IndustryMatrix
        from app.services import feature_gate

        stmt = select(IndustryMatrix)
        if industry_code:
            stmt = stmt.where(IndustryMatrix.industry_code == industry_code)
        rows = (await self.session.execute(
            stmt.order_by(IndustryMatrix.industry_code.asc(),
                          IndustryMatrix.sort_no.asc(),
                          IndustryMatrix.id.asc())
        )).scalars().all()
        industries: dict[str, dict] = {}
        for row in rows:
            bucket = industries.setdefault(
                row.industry_code,
                {"industryCode": row.industry_code, "industryName": row.industry_name,
                 "features": []},
            )
            bucket["features"].append(
                {
                    "featureCode": row.feature_code,
                    "name": feature_gate.FEATURE_CATALOG.get(
                        row.feature_code, (row.feature_code,)
                    )[0],
                    "defaultEnabled": bool(row.default_enabled),
                    "required": bool(row.required),
                }
            )
        return {"list": list(industries.values()), "total": len(industries)}

    # ------------------------------------------------------------------ 功能目录
    #: 与前端模块开关一一对应的功能编码（顺序即展示顺序）
    FEATURE_CATALOG: tuple[tuple[str, str], ...] = (
        ("USER_ACCOUNT", "账号数"),
        ("SMS", "短信余量"),
        ("PRODUCTION", "生产管理"),
        ("MASTER_DATA", "基础数据"),
        ("STOCK", "库存管理"),
        ("PURCHASE", "采购管理"),
        ("SALES", "销售管理"),
        ("QUALITY", "质量与设备"),
        ("REPORT", "报表看板"),
        ("CFG", "自定义配置"),
        ("MOBILE", "移动端"),
        ("PDA", "PDA 终端"),
        ("SCREEN", "车间大屏"),
        ("OPEN_API", "开放 API"),
    )

    async def features(self) -> dict:
        rows = {row.feature_code: row for row in await self._features()}
        items: list[dict] = []
        for code, name in self.FEATURE_CATALOG:
            row = rows.pop(code, None)
            if row is None:
                items.append({
                    "featureCode": code, "name": name, "enabled": False,
                    "quota": None, "used": 0, "expireAt": None, "configured": False,
                })
                continue
            data = serialize_row(row)
            data.update({"name": name, "configured": True})
            items.append(data)
        for code, row in rows.items():  # 库里有、目录里没有的也一并返回
            data = serialize_row(row)
            data.update({"name": code, "configured": True})
            items.append(data)
        return {"list": items, "total": len(items)}


class InitService(BaseService):
    """初始化向导：只读聚合各模块的完成度。"""

    async def status(self) -> dict:
        tenant = await TenantRepo(self.session).get_by_id(self.tenant_id)
        dept_count = await DeptRepo(self.session).count()
        user_count = await UserRepo(self.session).count()
        role_count = await RoleRepo(self.session).count()
        field_count = await CustomFieldRepo(self.session).count()
        rule_count = await NumberRuleRepo(self.session).count()
        layout_count = await FormLayoutRepo(self.session).count()
        rule_enabled = await NotificationRuleRepo(self.session).count(enabled=1)

        tenant_done = bool(
            tenant and tenant.name and tenant.industry and tenant.contact_phone
        )

        steps: list[dict] = [
            {
                "key": "factory",
                "title": "工厂资料",
                "desc": "补充工厂名称、所属行业与联系人",
                "done": tenant_done,
                "doneCount": 3 if tenant_done else 0,
                "totalCount": 3,
                "link": "/sys/SYS-01",
            },
            {
                "key": "dept",
                "title": "部门与班组",
                "desc": "建立部门层级，建议按工序命名",
                "done": dept_count > 0,
                "doneCount": dept_count,
                "totalCount": 1,
                "link": "/sys/SYS-02",
            },
            {
                "key": "user",
                "title": "账号与角色",
                "desc": "创建账号并分配角色权限",
                "done": user_count > 0 and role_count > 0,
                "doneCount": user_count,
                "totalCount": 1,
                "link": "/sys/SYS-03",
            },
            {
                "key": "role",
                "title": "角色权限",
                "desc": "配置角色的功能权限与字段级权限",
                "done": role_count > 0,
                "doneCount": role_count,
                "totalCount": 1,
                "link": "/sys/SYS-04",
            },
            {
                "key": "customField",
                "title": "自定义字段",
                "desc": "为工单、报工等实体补充专属字段",
                "done": field_count > 0,
                "doneCount": field_count,
                "totalCount": 1,
                "link": "/cfg/CFG-01",
            },
            {
                "key": "numberRule",
                "title": "编码规则",
                "desc": "设置工单号、报工单号等生成规则",
                "done": rule_count > 0,
                "doneCount": rule_count,
                "totalCount": 1,
                "link": "/cfg/CFG-03",
            },
            {
                "key": "layout",
                "title": "详情页布局",
                "desc": "按角色定制详情页字段分组",
                "done": layout_count > 0,
                "doneCount": layout_count,
                "totalCount": 1,
                "link": "/cfg/CFG-02",
            },
            {
                "key": "notify",
                "title": "消息通知",
                "desc": "开启关键事件的通知通道",
                "done": rule_enabled > 0,
                "doneCount": rule_enabled,
                "totalCount": 1,
                "link": "/sys/SYS-06",
            },
        ]
        done = sum(1 for step in steps if step["done"])
        return {
            "steps": steps,
            "doneCount": done,
            "totalCount": len(steps),
            "percent": round(done * 100 / len(steps)) if steps else 0,
        }


__all__ = [
    "DeptService",
    "TeamService",
    "UserService",
    "RoleService",
    "AuditLogService",
    "NotificationService",
    "IpRuleService",
    "NotificationRuleService",
    "UserIpPolicyService",
    "TenantService",
    "InitService",
    "PERMISSION_CATALOG",
]
