"""异常（报障）服务：5M1E 归类、知识召回、责任人匹配与规则维护。

职责边界
--------
* **不创建安灯单**：真正的落库仍然走 ``AndonService.create()``，保证状态机、
  SLA、升级与看板口径完全一致；
* 本服务只回答三个问题：**这是什么原因**（5M1E）、**以前怎么解决**（知识召回）、
  **该找谁**（责任人匹配）。

责任人匹配顺序（逐级回落，保证总有人接单）：

1. ``anomaly_assign_rule`` 按 ``priority`` 命中，且 ``assignee_source`` 能找到人；
2. 该 ``(type, level)`` 的 ``andon_sla_rule.escalate_role`` 角色成员；
3. ``settings.andon_escalate_role``（默认 R2）角色成员。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from sqlalchemy import select

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.andon import AndonSlaRule, AnomalyAssignRule
from app.models.master import Device, Employee, Warehouse
from app.models.org import Dept, Role, Team, User, UserRole
from app.repositories.after_sales_repo import ComplaintKnowledgeRepo
from app.services import anomaly_taxonomy as tax
from app.services.base import BaseService, as_int, get

settings = get_settings()

#: ``assignee_source`` 可选值
ASSIGNEE_SOURCES = {
    "DEVICE_OWNER": "设备责任人",
    "TEAM_LEADER": "班组长",
    "WAREHOUSE_MANAGER": "仓库管理员",
    "DEPT_LEADER": "部门负责人",
    "ROLE": "角色成员",
}

#: 角色码 → 中文岗位名（仅用于给工人看的「报给谁」文案，不参与鉴权）
ROLE_LABELS = {
    "R1": "厂长",
    "R2": "生产主管",
    "R3": "车间工人",
    "R4": "仓库管理员",
    "R5": "质检员",
    "R6": "财务",
}


def role_label(code: str | None) -> str:
    """角色码转中文岗位名，未知码原样返回（不猜、不报错）。"""
    key = str(code or "").strip().upper()
    if not key:
        return ""
    return ROLE_LABELS.get(key, key)

#: 内置规则（``cmd_seed`` 幂等写入；测试可直接依赖）
DEFAULT_RULES: tuple[dict[str, Any], ...] = (
    {"name": "设备故障 → 设备责任人", "category_5m1e": "MACHINE",
     "assignee_source": "DEVICE_OWNER", "assignee_role": "R2", "priority": 10},
    {"name": "来料/缺料 → 仓库管理员", "category_5m1e": "MATERIAL",
     "assignee_source": "WAREHOUSE_MANAGER", "assignee_role": "R4", "priority": 20},
    {"name": "工艺/图纸 → 生产主管", "category_5m1e": "METHOD",
     "assignee_source": "ROLE", "assignee_role": "R2", "priority": 30},
    {"name": "检测/量具 → 质检员", "category_5m1e": "MEASUREMENT",
     "assignee_source": "ROLE", "assignee_role": "R5", "priority": 40},
    {"name": "人员操作 → 班组长", "category_5m1e": "MAN",
     "assignee_source": "TEAM_LEADER", "assignee_role": "R2", "priority": 50},
    {"name": "环境/场地 → 生产主管", "category_5m1e": "ENVIRONMENT",
     "assignee_source": "ROLE", "assignee_role": "R2", "priority": 60},
)

#: 知识库类目映射（售后知识库里没有 5M1E，只做弱映射，不做强过滤）
KNOWLEDGE_CATEGORY = {
    "MEASUREMENT": "DIMENSION",
    "MATERIAL": "FUNCTION",
    "ENVIRONMENT": "APPEARANCE",
}


class AnomalyAssignService(BaseService):
    """5M1E 归类 / 知识召回 / 责任人匹配。"""

    # -------------------------------------------------------------- 规则读取
    def rule_view(self, row: AnomalyAssignRule) -> dict:
        return {
            "id": row.id,
            "name": row.name,
            "category5m1e": row.category_5m1e,
            "categoryLabel": tax.CATEGORY_5M1E.get(str(row.category_5m1e or "").upper(), "全部"),
            "processId": row.process_id,
            "deviceId": row.device_id,
            "teamId": row.team_id,
            "assigneeSource": row.assignee_source,
            "assigneeSourceLabel": ASSIGNEE_SOURCES.get(row.assignee_source or "", ""),
            "assigneeRole": row.assignee_role,
            "assigneeId": row.assignee_id,
            "priority": int(row.priority or 0),
            "notifyChannel": row.notify_channel,
            "enabled": bool(row.enabled),
            "status": row.status,
        }

    async def rules(self, *, only_enabled: bool = False) -> list[AnomalyAssignRule]:
        stmt = select(AnomalyAssignRule).where(
            AnomalyAssignRule.tenant_id == self.tenant_id,
            AnomalyAssignRule.is_deleted == 0,
        )
        if only_enabled:
            stmt = stmt.where(AnomalyAssignRule.enabled == 1,
                              AnomalyAssignRule.status == "ACTIVE")
        stmt = stmt.order_by(AnomalyAssignRule.priority.asc(), AnomalyAssignRule.id.asc())
        return list((await self.session.execute(stmt)).scalars().all())

    async def rule_list(self) -> dict:
        rows = await self.rules()
        return {
            "items": [self.rule_view(row) for row in rows],
            "sources": [{"value": key, "label": value}
                        for key, value in ASSIGNEE_SOURCES.items()],
            "categories": tax.catalog()["categories"],
        }

    @transactional
    async def rule_save(self, rule_id: int | None, payload: Mapping[str, Any]) -> dict:
        row = None
        if rule_id:
            row = (await self.session.execute(
                select(AnomalyAssignRule).where(
                    AnomalyAssignRule.tenant_id == self.tenant_id,
                    AnomalyAssignRule.id == int(rule_id),
                    AnomalyAssignRule.is_deleted == 0,
                ).limit(1)
            )).scalars().first()
            if row is None:
                raise AppError(ErrorCode.NOT_FOUND, "责任人规则不存在")
        else:
            row = AnomalyAssignRule(tenant_id=self.tenant_id, name="未命名规则")
            self.session.add(row)
        if get(payload, "name"):
            row.name = str(get(payload, "name"))[:64]
        if get(payload, "category5m1e") is not None:
            value = str(get(payload, "category5m1e") or "*").upper()
            if value not in ("*", *tax.CATEGORY_5M1E):
                raise AppError(ErrorCode.VALIDATION, "5M1E 分类不正确",
                               detail={"field": "category5m1e"})
            row.category_5m1e = value
        for field, column in (("processId", "process_id"), ("deviceId", "device_id"),
                              ("teamId", "team_id"), ("assigneeId", "assignee_id")):
            if get(payload, field) is not None:
                raw = get(payload, field)
                setattr(row, column, as_int(raw, field) if raw not in ("", 0) else None)
        if get(payload, "assigneeSource"):
            source = str(get(payload, "assigneeSource")).upper()
            if source not in ASSIGNEE_SOURCES:
                raise AppError(ErrorCode.VALIDATION, "责任人来源不正确",
                               detail={"field": "assigneeSource"})
            row.assignee_source = source
        if get(payload, "assigneeRole") is not None:
            row.assignee_role = str(get(payload, "assigneeRole") or "")[:16] or None
        if get(payload, "priority") is not None:
            row.priority = as_int(get(payload, "priority"), "优先级")
        if get(payload, "notifyChannel"):
            row.notify_channel = str(get(payload, "notifyChannel"))[:32]
        if "enabled" in payload:
            row.enabled = 1 if get(payload, "enabled") else 0
        if get(payload, "status"):
            row.status = str(get(payload, "status"))[:20]
        await self.session.flush()
        return self.rule_view(row)

    @transactional
    async def rule_delete(self, rule_id: int) -> dict:
        row = (await self.session.execute(
            select(AnomalyAssignRule).where(
                AnomalyAssignRule.tenant_id == self.tenant_id,
                AnomalyAssignRule.id == int(rule_id),
                AnomalyAssignRule.is_deleted == 0,
            ).limit(1)
        )).scalars().first()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "责任人规则不存在")
        row.is_deleted = 1
        row.status = "DELETED"
        await self.session.flush()
        return {"id": row.id, "deleted": True}

    # -------------------------------------------------------------- 责任人匹配
    async def resolve(
        self,
        *,
        category_5m1e: str,
        call_type: str = "",
        level: str = "L1",
        process_id: int | None = None,
        device_id: int | None = None,
        team_id: int | None = None,
        dept_id: int | None = None,
    ) -> dict:
        """返回 ``{userId, name, source, role, ruleId, ruleName, reason}``。

        ``userId`` 为 ``None`` 表示找不到人 —— 调用方仍应创建安灯单，
        由升级通知兜住（不能因为没配人就不让报异常）。
        """
        category = str(category_5m1e or "").upper() or "*"
        for rule in await self.rules(only_enabled=True):
            if str(rule.category_5m1e or "*").upper() not in ("*", category):
                continue
            if rule.process_id and process_id and int(rule.process_id) != int(process_id):
                continue
            if rule.device_id and device_id and int(rule.device_id) != int(device_id):
                continue
            if rule.team_id and team_id and int(rule.team_id) != int(team_id):
                continue
            hit = await self._assignee_of(rule, device_id=device_id, team_id=team_id,
                                          dept_id=dept_id)
            if hit:
                return {**hit, "ruleId": rule.id, "ruleName": rule.name,
                        "reason": f"命中责任人规则「{rule.name}」"}
        # 回落 1：SLA 规则上的升级角色
        role = await self._sla_role(call_type, level)
        hit = await self._member_of_role(role) if role else None
        if hit:
            return {**hit, "ruleId": None, "ruleName": "", "source": "ROLE",
                    "role": role,
                    "reason": f"按异常等级升级给{role_label(role) or '当班负责人'}"}
        # 回落 2：全局默认角色
        role = str(settings.andon_escalate_role or "R2")
        hit = await self._member_of_role(role)
        if hit:
            return {**hit, "ruleId": None, "ruleName": "", "source": "ROLE",
                    "role": role,
                    "reason": f"默认指派给{role_label(role) or '当班负责人'}"}
        return {"userId": None, "name": None, "source": "NONE", "role": None,
                "ruleId": None, "ruleName": "", "reason": "未匹配到责任人"}

    async def _assignee_of(
        self, rule: AnomalyAssignRule, *, device_id: int | None,
        team_id: int | None, dept_id: int | None,
    ) -> dict | None:
        if rule.assignee_id:
            row = await self._user(int(rule.assignee_id))
            if row is not None:
                return {"userId": row.id, "name": row.name}
        source = str(rule.assignee_source or "").upper()
        if source == "DEVICE_OWNER" and device_id:
            device = (await self.session.execute(
                select(Device).where(Device.id == int(device_id)).limit(1)
            )).scalars().first()
            if device is not None and device.owner_id:
                return await self._user_of_employee(int(device.owner_id))
        if source == "TEAM_LEADER" and team_id:
            team = (await self.session.execute(
                select(Team).where(Team.id == int(team_id)).limit(1)
            )).scalars().first()
            if team is not None and team.leader_employee_id:
                return await self._user_of_employee(int(team.leader_employee_id))
        if source == "DEPT_LEADER" and dept_id:
            dept = (await self.session.execute(
                select(Dept).where(Dept.id == int(dept_id)).limit(1)
            )).scalars().first()
            if dept is not None and dept.leader_user_id:
                row = await self._user(int(dept.leader_user_id))
                if row is not None:
                    return {"userId": row.id, "name": row.name}
        if source == "WAREHOUSE_MANAGER":
            manager = (await self.session.execute(
                select(Warehouse.manager_employee_id)
                .where(Warehouse.tenant_id == self.tenant_id,
                       Warehouse.manager_employee_id.is_not(None))
                .limit(1)
            )).scalar()
            if manager:
                return await self._user_of_employee(int(manager))
        if source == "ROLE" and rule.assignee_role:
            return await self._member_of_role(str(rule.assignee_role))
        # 配置的 source 找不到人时，用规则上的角色兜底
        if rule.assignee_role:
            return await self._member_of_role(str(rule.assignee_role))
        return None

    async def _user(self, user_id: int) -> User | None:
        return (await self.session.execute(
            select(User).where(
                User.tenant_id == self.tenant_id,
                User.id == int(user_id),
                User.is_deleted == 0,
                User.status == "ACTIVE",
            ).limit(1)
        )).scalars().first()

    async def _user_of_employee(self, employee_id: int) -> dict | None:
        row = (await self.session.execute(
            select(User).where(
                User.tenant_id == self.tenant_id,
                User.employee_id == int(employee_id),
                User.is_deleted == 0,
                User.status == "ACTIVE",
            ).limit(1)
        )).scalars().first()
        if row is not None:
            return {"userId": row.id, "name": row.name}
        name = (await self.session.execute(
            select(Employee.name).where(Employee.id == int(employee_id)).limit(1)
        )).scalar()
        # 有员工没账号：给出姓名但 userId 为空，安灯照样能派给"这个人"
        return {"userId": None, "name": name} if name else None

    async def _member_of_role(self, role_code: str) -> dict | None:
        role_code = str(role_code or "").strip()
        if not role_code:
            return None
        stmt = (
            select(User.id, User.name)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                User.tenant_id == self.tenant_id,
                User.is_deleted == 0,
                User.status == "ACTIVE",
                Role.code == role_code,
                UserRole.tenant_id == self.tenant_id,
            )
            .order_by(User.id.asc())
            .limit(1)
        )
        row = (await self.session.execute(stmt)).first()
        if row is None:
            return None
        return {"userId": int(row[0]), "name": row[1]}

    async def _sla_role(self, call_type: str, level: str) -> str | None:
        stmt = (
            select(AndonSlaRule.escalate_role)
            .where(
                AndonSlaRule.tenant_id == self.tenant_id,
                AndonSlaRule.is_deleted == 0,
                AndonSlaRule.enabled == 1,
                AndonSlaRule.level == str(level or "L1"),
                AndonSlaRule.type.in_((str(call_type or ""), "*")),
                AndonSlaRule.escalate_role.is_not(None),
            )
            .order_by(AndonSlaRule.type.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar()

    async def role_members(self, role_code: str) -> list[int]:
        """某角色的全部有效用户 id（通知用）。"""
        stmt = (
            select(User.id)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                User.tenant_id == self.tenant_id,
                User.is_deleted == 0,
                User.status == "ACTIVE",
                Role.code == str(role_code or ""),
                UserRole.tenant_id == self.tenant_id,
            )
        )
        return [int(item) for item in
                (await self.session.execute(stmt)).scalars().all()]

    # -------------------------------------------------------------- 知识召回
    async def knowledge(
        self, keywords: Sequence[str], *, category_5m1e: str = "", limit: int = 3,
        hit_count: bool = True,
    ) -> list[dict]:
        """从**既有**售后知识库召回解决方案（不新建知识表）。

        ``hit_count=True`` 时给命中条目 ``hit_count + 1``，让常用知识浮上来。
        """
        words = [word for word in (keywords or []) if str(word).strip()][:8]
        if not words:
            return []
        category = KNOWLEDGE_CATEGORY.get(str(category_5m1e or "").upper())
        repo = ComplaintKnowledgeRepo(self.session)
        rows = await repo.search(words, category=category, limit=max(1, int(limit)))
        if not rows and category:
            rows = await repo.search(words, limit=max(1, int(limit)))
        out: list[dict] = []
        for row in rows:
            if hit_count:
                row.hit_count = int(row.hit_count or 0) + 1
            out.append({
                "id": row.id,
                "title": row.title,
                "category": row.category,
                "symptom": row.symptom,
                "cause": row.cause,
                "solution": row.solution,
                "keywords": row.keywords,
                "hitCount": int(row.hit_count or 0),
            })
        return out

    async def suggest(self, params: Mapping[str, Any]) -> dict:
        """``GET /voice/knowledge/suggest``：按关键词召回解决建议。"""
        raw = get(params, "keywords") or get(params, "q") or ""
        if isinstance(raw, (list, tuple)):
            words = [str(item) for item in raw]
        else:
            words = [item for item in str(raw).replace("，", ",").split(",") if item.strip()]
        category = str(get(params, "category5m1e") or "").upper()
        if not words and category:
            words = tax.all_keywords([category])[:8]
        items = await self.knowledge(words, category_5m1e=category,
                                     limit=int(get(params, "limit") or 3),
                                     hit_count=False)
        return {"keywords": words, "category5m1e": category or None, "items": items}

    # -------------------------------------------------------------- 归类
    def classify(self, text: str) -> dict:
        """规则层归类（大模型不可用时的兜底，也用于交叉校验）。"""
        category, hits = tax.classify(text)
        call_type = tax.call_type_of(category, text)
        return {
            "category5m1e": category,
            "categoryLabel": tax.CATEGORY_5M1E.get(category, ""),
            "callType": call_type,
            "level": tax.level_of(text),
            "isLineStop": tax.is_line_stop(text),
            "keywords": hits or tax.keywords_of(text),
        }


__all__ = [
    "ASSIGNEE_SOURCES",
    "DEFAULT_RULES",
    "KNOWLEDGE_CATEGORY",
    "AnomalyAssignService",
]
