"""任务服务：Evidence/批准双字段驱动的红黄绿判定、变更审计与派生视图。"""
from __future__ import annotations

import re
from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.i18n import tmsg
from app.db.models import Task, TaskSchedule
from app.i18n import Translator, enum_text, get_locale, tmsg
from app.repositories.repositories import (
    AlertItem, AuditRepository, PhaseRepository, ProjectRepository, TaskRepository,
)
from app.realtime.broker import broker

# 可被 PATCH 的字段白名单（绝不允许客户端直接写 status）
EDITABLE_FIELDS = {
    "task_name", "owner_role", "due_date", "task_nature", "priority",
    "key_points", "input_desc", "output_desc", "milestone", "support_roles",
    "phase_code", "apqp_phase", "apqp_element", "wbs_code",
}

# 新增任务时必填字段
REQUIRED_CREATE_FIELDS = {"wbs_code", "phase_code", "task_name", "owner_role", "task_nature", "priority"}

ALLOWED_NATURES = {"必须项", "关键项", "普通项"}
ALLOWED_PRIORITIES = {"P0", "P1", "P2"}
WBS_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-\.]{1,15}$")

STATUS_RULE_TEXT = (
    "绿：截止日期前已上传 Evidence 且获上级批准；"
    "黄：已上传 Evidence 未获批准，或无 Evidence 但有 Deviation 豁免；"
    "红：未上传 Evidence 且未获批准且无 Deviation。"
)


def _as_date(value):  # noqa: ANN001
    """把 'YYYY-MM-DD' 字符串或 date 归一化为 date，空值返回 None。"""
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValidationError(tmsg("error.validation.dateFormat", value=value), details={"value": str(value)}) from exc


class TaskService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.tr = Translator(db)
        self.tasks = TaskRepository(db)
        self.projects = ProjectRepository(db)
        self.audit = AuditRepository(db)

    # ------------------------------------------------------------- 查询
    def list_tasks(self, project_id: int, **filters) -> list[dict]:
        rows = self.tasks.list(project_id, **filters)
        return [self._serialize(t) for t in rows]

    def get_task(self, task_id: int) -> dict:
        task = self.tasks.get(task_id)
        if task is None:
            raise NotFoundError(tmsg("error.notFound.task"))
        data = self._serialize(task)
        data["history"] = [
            {
                "field": h.field,
                "old_value": self._localize_history_value(h.field, h.old_value),
                "new_value": self._localize_history_value(h.field, h.new_value),
                "operator": h.operator,
                "created_at": h.created_at.isoformat(),
            }
            for h in self.tasks.history(task_id)
        ]
        data["evidences"] = [
            {
                "id": e.id,
                "file_name": e.file_name,
                "size_bytes": e.size_bytes,
                "content_type": e.content_type,
                "uploaded_by": e.uploaded_by,
                "created_at": e.created_at.isoformat(),
            }
            for e in self.tasks.evidences(task_id)
        ]
        return data

    def by_wbs(self, project_id: int, wbs: str) -> dict:
        task = self.tasks.by_wbs(project_id, wbs)
        if task is None:
            raise NotFoundError(tmsg("error.notFound.taskCode", wbs=wbs))
        return self._serialize(task)

    # ------------------------------------------------------------- 状态流转
    def update_status(
        self,
        *,
        task_id: int,
        evidence_uploaded: bool | None,
        approved: bool | None,
        deviation: bool | None,
        operator: str,
        role_code: str,
    ) -> dict:
        task = self.tasks.get(task_id)
        if task is None:
            raise NotFoundError(tmsg("error.notFound.task"))

        self._assert_can_write(task, operator=operator, role_code=role_code)

        changed: list[tuple[str, str, str]] = []
        for field, value in (
            ("evidence_uploaded", evidence_uploaded),
            ("approved", approved),
            ("deviation", deviation),
        ):
            if value is None:
                continue
            old = getattr(task, field)
            if old != value:
                setattr(task, field, value)
                changed.append((field, str(old), str(value)))

        # 业务约束：未上传 Evidence 不可能获得批准
        if task.approved and not task.evidence_uploaded:
            raise ConflictError(
                tmsg("error.validation.taskNotApproved"),
                details={"task": task.wbs_code},
            )

        old_status = task.status
        new_status = task.recompute_status()
        task.status = new_status
        if old_status != new_status:
            changed.append(("status", old_status, new_status))

        for field, old, new in changed:
            self.tasks.add_history(task, field, old, new, operator)

        self.audit.log(
            actor=operator,
            action="task_status_update",
            target=task.wbs_code,
            detail=f"{old_status} -> {new_status}",
        )
        self.db.flush()

        result = self._serialize(task)
        broker.publish_sync(
            "task.updated",
            {"task_id": task.id, "wbs_code": task.wbs_code, "status": new_status,
             "previous_status": old_status, "operator": operator},
        )
        return result

    def patch_task(
        self, *, task_id: int, payload: dict, operator: str, role_code: str
    ) -> dict:
        task = self.tasks.get(task_id)
        if task is None:
            raise NotFoundError(tmsg("error.notFound.task"))
        self._assert_can_write(task, operator=operator, role_code=role_code)

        unknown = set(payload) - EDITABLE_FIELDS
        if unknown:
            raise ValidationError(
                tmsg("error.validation.unknownFields", fields=sorted(unknown)),
                details={"editable": sorted(EDITABLE_FIELDS)},
            )

        translatable = {
            "task_name", "key_points", "input_desc", "output_desc", "milestone",
            "support_roles", "apqp_phase", "apqp_element",
        }
        for field, value in payload.items():
            if field == "due_date" and isinstance(value, str) and value:
                value = date.fromisoformat(value)
            old = getattr(task, field)
            if get_locale() == "en" and field in translatable:
                # 英文态编辑写入英文译文槽，不覆盖中文原字段
                current = self.tr.field("task", task.id, field, str(old or ""))
                if current != value:
                    self.tr.set_field("task", task.id, field, str(value or ""))
                    self.tasks.add_history(
                        task, field, str(current), str(value), operator
                    )
                continue
            if old != value:
                setattr(task, field, value)
                self.tasks.add_history(task, field, str(old), str(value), operator)

        self.db.flush()
        result = self._serialize(task)
        broker.publish_sync(
            "task.updated",
            {"task_id": task.id, "wbs_code": task.wbs_code, "status": task.status,
             "operator": operator},
        )
        return result

    # ------------------------------------------------------------- 新增 / 删除
    def create_task(self, *, project_id: int, payload: dict, operator: str) -> dict:
        """新增任务。新增属破坏性操作，仅 PM / ADMIN（task:create）。

        新增任务一律以「未上传证据 + 未批准」起步，因此初始状态必然是红灯，
        不允许在创建时直接把状态造绿（status 由业务字段推导，不接受入参）。
        """
        missing = sorted(f for f in REQUIRED_CREATE_FIELDS if not str(payload.get(f) or "").strip())
        if missing:
            raise ValidationError(
                tmsg("error.validation.missingFields", fields=missing), details={"required": sorted(REQUIRED_CREATE_FIELDS)}
            )

        wbs = str(payload["wbs_code"]).strip()
        if not WBS_PATTERN.match(wbs):
            raise ValidationError(tmsg("error.validation.wbsFormat"), details={"wbs_code": wbs})
        if self.tasks.by_wbs(project_id, wbs) is not None:
            raise ConflictError(tmsg("error.conflict.wbsExists", wbs=wbs), details={"wbs_code": wbs})

        nature = str(payload["task_nature"]).strip()
        if nature not in ALLOWED_NATURES:
            raise ValidationError(
                tmsg("error.validation.nature", values=sorted(ALLOWED_NATURES)), details={"task_nature": nature}
            )
        priority = str(payload["priority"]).strip()
        if priority not in ALLOWED_PRIORITIES:
            raise ValidationError(
                tmsg("error.validation.priority", values=sorted(ALLOWED_PRIORITIES)), details={"priority": priority}
            )

        phase_code = str(payload["phase_code"]).strip()
        phases = PhaseRepository(self.db).all()
        if phase_code not in {p.phase_code for p in phases}:
            raise ValidationError(
                tmsg("error.validation.phaseMissing", code=phase_code),
                details={"allowed": sorted(p.phase_code for p in phases)},
            )

        due = payload.get("due_date")
        if isinstance(due, str) and due:
            due = date.fromisoformat(due)
        elif isinstance(due, str):
            due = None

        task = Task(
            project_id=project_id,
            seq_no=self.tasks.next_seq_no(project_id),
            wbs_code=wbs,
            phase_code=phase_code,
            task_name=str(payload["task_name"]).strip(),
            key_points=str(payload.get("key_points") or ""),
            input_desc=str(payload.get("input_desc") or ""),
            output_desc=str(payload.get("output_desc") or ""),
            owner_role=str(payload["owner_role"]).strip(),
            support_roles=str(payload.get("support_roles") or ""),
            apqp_phase=str(payload.get("apqp_phase") or ""),
            apqp_element=str(payload.get("apqp_element") or ""),
            milestone=str(payload.get("milestone") or ""),
            due_date=due,
            evidence_uploaded=False,
            approved=False,
            deviation=bool(payload.get("deviation") or False),
            task_nature=nature,
            priority=priority,
            sort_order=self.tasks.next_seq_no(project_id),
        )
        task.status = task.recompute_status()
        self.tasks.create(task)

        # 排期（可选）：给出周次窗口或计划起止日期时一并建立
        schedule_payload = payload.get("schedule") or {}
        start_week = schedule_payload.get("start_week")
        end_week = schedule_payload.get("end_week")
        plan_start = schedule_payload.get("plan_start")
        plan_end = schedule_payload.get("plan_end")
        if any(v is not None for v in (start_week, end_week, plan_start, plan_end)):
            sw = int(start_week or 0)
            ew = int(end_week or sw)
            if ew < sw:
                raise ValidationError(tmsg("error.validation.scheduleOrder"), details={"start_week": sw, "end_week": ew})
            self.db.add(
                TaskSchedule(
                    task_id=task.id,
                    start_week=sw,
                    end_week=ew,
                    duration_weeks=max(1, ew - sw + 1),
                    plan_start=_as_date(plan_start),
                    plan_end=_as_date(plan_end),
                )
            )

        self.tasks.add_history(task, "created", "", wbs, operator)
        self.audit.log(
            actor=operator, action="task_create", target=wbs,
            detail=f"{phase_code} / {task.task_name}",
        )
        self.db.flush()

        result = self._serialize(self.tasks.get(task.id))
        broker.publish_sync(
            "task.created",
            {"task_id": task.id, "wbs_code": task.wbs_code, "status": task.status,
             "task_name": task.task_name, "operator": operator},
        )
        return result

    def delete_task(self, *, task_id: int, operator: str) -> dict:
        """软删除任务（保留数据可追溯）。仅 PM / ADMIN（task:delete）。"""
        task = self.tasks.get(task_id, include_deleted=True)
        if task is None:
            raise NotFoundError(tmsg("error.notFound.task"))
        if task.is_deleted:
            raise ConflictError(tmsg("error.conflict.taskDeleted", wbs=task.wbs_code), details={"wbs_code": task.wbs_code})

        task.mark_deleted(operator)
        self.tasks.add_history(task, "is_deleted", "False", "True", operator)
        self.audit.log(
            actor=operator, action="task_delete", target=task.wbs_code,
            detail=f"软删除：{task.task_name}",
        )
        self.db.flush()

        broker.publish_sync(
            "task.deleted",
            {"task_id": task.id, "wbs_code": task.wbs_code, "operator": operator},
        )
        return {"id": task.id, "wbs_code": task.wbs_code, "deleted": True,
                "deleted_by": task.deleted_by,
                "deleted_at": task.deleted_at.isoformat() if task.deleted_at else None}

    def _assert_can_write(self, task, *, operator: str, role_code: str) -> None:
        from app.api.deps import has_permission

        if has_permission(role_code, "task:write:any") or has_permission(role_code, "task:write:*"):
            return
        if not has_permission(role_code, "task:write"):
            raise ForbiddenError(tmsg("error.validation.roleEditForbidden", role=role_code))
        # 职能 Leader 只能改自己口径负责的任务
        if task.owner_role != role_code:
            raise ForbiddenError(
                tmsg("error.validation.ownerRole", owner=task.owner_role),
                details={"task_owner": task.owner_role, "actor_role": role_code},
            )

    # ------------------------------------------------------------- 证据
    def add_evidence(
        self, *, task_id: int, file_name: str, stored_path: str, size: int,
        content_type: str, operator: str, role_code: str,
    ) -> dict:
        task = self.tasks.get(task_id)
        if task is None:
            raise NotFoundError(tmsg("error.notFound.task"))
        self._assert_can_write(task, operator=operator, role_code=role_code)

        self.tasks.add_evidence(
            task_id=task_id, file_name=file_name, stored_path=stored_path,
            size=size, content_type=content_type, uploaded_by=operator,
        )
        old_status = task.status
        task.evidence_uploaded = True
        task.status = task.recompute_status()
        self.tasks.add_history(
            task, "evidence_uploaded", "False", "True", operator
        )
        if old_status != task.status:
            self.tasks.add_history(task, "status", old_status, task.status, operator)
        self.audit.log(actor=operator, action="task_evidence_upload",
                       target=task.wbs_code, detail=file_name)
        self.db.flush()
        broker.publish_sync(
            "task.updated",
            {"task_id": task.id, "wbs_code": task.wbs_code, "status": task.status,
             "previous_status": old_status, "operator": operator},
        )
        return self._serialize(task)

    def delete_evidence(self, *, evidence_id: int, operator: str) -> dict:
        row = self.tasks.delete_evidence(evidence_id)
        if row is None:
            raise NotFoundError(tmsg("error.notFound.evidence"))
        task = self.tasks.get(row.task_id)
        if task is not None:
            remaining = self.tasks.evidences(task.id)
            if not remaining:
                old_status = task.status
                task.evidence_uploaded = False
                task.approved = False
                task.status = task.recompute_status()
                self.tasks.add_history(
                    task, "evidence_uploaded", "True", "False", operator
                )
                if old_status != task.status:
                    self.tasks.add_history(task, "status", old_status, task.status, operator)
                broker.publish_sync(
                    "task.updated",
                    {"task_id": task.id, "wbs_code": task.wbs_code, "status": task.status,
                     "previous_status": old_status, "operator": operator},
                )
            self.audit.log(actor=operator, action="task_evidence_delete",
                           target=task.wbs_code, detail=row.file_name)
            self.db.flush()
            return self._serialize(task)
        return {}

    # ------------------------------------------------------------- 派生视图
    def dispatch_view(self, project_id: int) -> list[dict]:
        """派工视图：按责任人聚合任务数与涉及阶段（对齐 Excel 派工视图表）。"""
        from app.repositories.repositories import MemberRepository

        tasks = self.tasks.list(project_id)
        members = {m.role_code: m for m in MemberRepository(self.db).all()}
        grouped: dict[str, dict] = {}
        for t in tasks:
            bucket = grouped.setdefault(
                t.owner_role,
                {"owner_role": t.owner_role, "owner_name": "", "total": 0, "phases": [],
                 "status_counts": {"绿": 0, "黄": 0, "红": 0}, "tasks": []},
            )
            bucket["total"] += 1
            bucket["status_counts"][t.status] += 1
            if t.phase_code not in bucket["phases"]:
                bucket["phases"].append(t.phase_code)
            bucket["tasks"].append(self._serialize(t))

        for role_code, bucket in grouped.items():
            member = members.get(role_code)
            bucket["owner_name"] = (
                self.tr.field("team_member", member.id, "name", member.name)
                if member else role_code
            )
            bucket["tasks"].sort(key=lambda x: (x["status"] != "红", x["due_date"] or "9999"))
        return sorted(grouped.values(), key=lambda b: b["owner_role"])

    def gantt(self, project_id: int) -> dict:
        tasks = self.tasks.list(project_id)
        bars = []
        min_week, max_week = 999, 0
        for t in tasks:
            if t.schedule is None:
                continue
            min_week = min(min_week, t.schedule.start_week)
            max_week = max(max_week, t.schedule.end_week)
            bars.append(
                {
                    "wbs_code": t.wbs_code,
                    "task_name": self.tr.field("task", t.id, "task_name", t.task_name),
                    "phase_code": t.phase_code,
                    "owner_role": t.owner_role,
                    "status": t.status,
                    "priority": t.priority,
                    "start_week": t.schedule.start_week,
                    "end_week": t.schedule.end_week,
                    "plan_start": t.schedule.plan_start.isoformat() if t.schedule.plan_start else None,
                    "plan_end": t.schedule.plan_end.isoformat() if t.schedule.plan_end else None,
                    "milestone": self.tr.field("task", t.id, "milestone", t.milestone),
                    "is_milestone": t.milestone not in ("", "—"),
                }
            )
        return {
            "min_week": min_week if min_week != 999 else 1,
            "max_week": max_week or 1,
            "bars": bars,
        }

    def due_this_week(self, project_id: int, *, week_offset: int = 0) -> list[dict]:
        today = date.today()
        start = today - timedelta(days=today.weekday()) + timedelta(weeks=week_offset)
        end = start + timedelta(days=6)
        rows = self.tasks.due_between(project_id, start, end)
        return [self._serialize(t) for t in rows]

    def alerts(self, project_id: int) -> list[dict]:
        rows = self.tasks.list(project_id, status="红")
        return [self._serialize(t) for t in rows]

    def _localize_history_value(self, field: str, value: str) -> str:
        if not value:
            return value
        if field == "status":
            return enum_text("status", value)
        if field == "task_nature":
            return enum_text("nature", value)
        return value

    # ------------------------------------------------------------- 序列化
    def _serialize(self, t) -> dict:
        return {
            "id": t.id,
            "wbs_code": t.wbs_code,
            "seq_no": t.seq_no,
            "phase_code": t.phase_code,
            "task_name": self.tr.field("task", t.id, "task_name", t.task_name),
            "key_points": self.tr.field("task", t.id, "key_points", t.key_points),
            "input_desc": self.tr.field("task", t.id, "input_desc", t.input_desc),
            "output_desc": self.tr.field("task", t.id, "output_desc", t.output_desc),
            "owner_role": t.owner_role,
            "support_roles": self.tr.field(
                "task", t.id, "support_roles", t.support_roles
            ),
            "apqp_phase": self.tr.field("task", t.id, "apqp_phase", t.apqp_phase),
            "apqp_element": self.tr.field("task", t.id, "apqp_element", t.apqp_element),
            "milestone": self.tr.field("task", t.id, "milestone", t.milestone),
            "due_date": t.due_date.isoformat() if t.due_date else None,
            "evidence_uploaded": t.evidence_uploaded,
            "approved": t.approved,
            "deviation": t.deviation,
            "status": t.status,
            "task_nature": t.task_nature,
            "priority": t.priority,
            "schedule": (
                {
                    "start_week": t.schedule.start_week,
                    "end_week": t.schedule.end_week,
                    "plan_start": t.schedule.plan_start.isoformat() if t.schedule.plan_start else None,
                    "plan_end": t.schedule.plan_end.isoformat() if t.schedule.plan_end else None,
                    "duration_weeks": t.schedule.duration_weeks,
                }
                if t.schedule
                else None
            ),
        }
