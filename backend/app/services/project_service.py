"""项目 / 看板 / 交付物 / 投产 / 会议 服务。"""
from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.db.models import Deliverable, LaunchTask, Meeting
from app.i18n import Translator, get_locale, tmsg
from app.repositories.repositories import (
    AuditRepository, DeliverableRepository, GateRepository, LaunchTaskRepository,
    MeetingRepository, MemberRepository, PhaseRepository, ProjectRepository,
    RoleRepository, TaskRepository,
)
from app.realtime.broker import broker


class ProjectService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.tr = Translator(db)
        self.projects = ProjectRepository(db)
        self.phases = PhaseRepository(db)
        self.roles = RoleRepository(db)
        self.members = MemberRepository(db)
        self.tasks = TaskRepository(db)
        self.launch = LaunchTaskRepository(db)
        self.gates = GateRepository(db)
        self.audit = AuditRepository(db)

    def default_project_id(self) -> int:
        p = self.projects.get_default()
        if p is None:
            raise NotFoundError(tmsg("error.notFound.projectNotInit"))
        return p.id

    def get_project(self, project_id: int) -> dict:
        p = self.projects.get(project_id)
        if p is None:
            raise NotFoundError(tmsg("error.notFound.project"))
        return self._serialize(p)

    def update_project(self, *, project_id: int, payload: dict, operator: str) -> dict:
        p = self.projects.get(project_id)
        if p is None:
            raise NotFoundError(tmsg("error.notFound.project"))

        allowed = {
            "name", "customer_name", "plant", "award_date", "sop_date",
            "ramp_full_date", "ramp_oee_target", "current_phase", "overall_status",
            "gate_status", "launch_week", "launch_total_weeks",
        }
        unknown = set(payload) - allowed
        if unknown:
            raise ValidationError(tmsg("error.validation.unknownFields", fields=sorted(unknown)))
        if not str(payload.get("name", p.name)).strip():
            raise ValidationError(tmsg("error.validation.projectName"))

        translatable = {"name", "customer_name", "plant", "current_phase", "gate_status"}
        for field, value in payload.items():
            if field in ("award_date", "sop_date", "ramp_full_date") and isinstance(value, str):
                value = date.fromisoformat(value) if value else None
            if get_locale() == "en" and field in translatable:
                self.tr.set_field("project", p.id, field, str(value or ""))
                continue
            setattr(p, field, value)

        self.audit.log(actor=operator, action="project_update", target=p.project_code,
                       detail=",".join(payload))
        self.db.flush()
        broker.publish_sync("project.updated", {"project_id": p.id, "operator": operator})
        return self._serialize(p)

    def list_phases(self) -> list[dict]:
        return [
            {
                "phase_code": ph.phase_code,
                "phase_name": self.tr.field("pms_phase", ph.id, "phase_name", ph.phase_name),
                "phase_scope": self.tr.field("pms_phase", ph.id, "phase_scope", ph.phase_scope),
                "apqp_phase": self.tr.field("pms_phase", ph.id, "apqp_phase", ph.apqp_phase),
                "apqp_phase_name": self.tr.field(
                    "pms_phase", ph.id, "apqp_phase_name", ph.apqp_phase_name
                ),
                "apqp_tools": self.tr.field("pms_phase", ph.id, "apqp_tools", ph.apqp_tools),
                "gate_review": self.tr.field(
                    "pms_phase", ph.id, "gate_review", ph.gate_review
                ),
                "commercial_milestone": self.tr.field(
                    "pms_phase", ph.id, "commercial_milestone", ph.commercial_milestone
                ),
            }
            for ph in self.phases.all()
        ]

    def list_roles(self) -> list[dict]:
        return [
            {
                "role_code": r.role_code,
                "role_name": self.tr.field("role", r.id, "role_name", r.role_name),
                "full_name": self.tr.field("role", r.id, "full_name", r.full_name),
                "responsibility": self.tr.field(
                    "role", r.id, "responsibility", r.responsibility
                ),
                "key_nodes": self.tr.field("role", r.id, "key_nodes", r.key_nodes),
                "team_group": r.team_group,
            }
            for r in self.roles.all()
        ]

    def list_members(self, group: str | None = None) -> list[dict]:
        rows = self.members.by_group(group) if group else self.members.all()
        return [
            {
                "member_code": m.member_code,
                "name": self.tr.field("team_member", m.id, "name", m.name),
                "role_code": m.role_code,
                "title": self.tr.field("team_member", m.id, "title", m.title),
                "duty": self.tr.field("team_member", m.id, "duty", m.duty),
                "email": m.email,
                "group_name": m.group_name,
                "pmc_role": (
                    self.tr.field("team_member", m.id, "pmc_role", m.pmc_role)
                    if m.pmc_role else None
                ),
            }
            for m in rows
        ]

    def milestones(self, project_id: int) -> list[dict]:
        return [
            {
                "code": m.code,
                "name": self.tr.field(
                    "commercial_milestone", m.id, "name", m.name
                ),
                "status": m.status,
                "owner_role": m.owner_role,
            }
            for m in self.projects.milestones(project_id)
        ]

    def update_milestone(
        self, *, project_id: int, code: str, status: str, operator: str
    ) -> dict:
        allowed = {"未开始", "进行中", "已完成"}
        if status not in allowed:
            raise ValidationError(tmsg("error.validation.milestoneStatus", values=allowed))
        row = next(
            (m for m in self.projects.milestones(project_id) if m.code == code), None
        )
        if row is None:
            raise NotFoundError(tmsg("error.notFound.milestone", code=code))
        row.status = status
        self.audit.log(actor=operator, action="milestone_update", target=code, detail=status)
        self.db.flush()
        broker.publish_sync("milestone.updated", {"code": code, "status": status,
                                                  "operator": operator})
        return {"code": row.code,
                "name": self.tr.field("commercial_milestone", row.id, "name", row.name),
                "status": row.status, "owner_role": row.owner_role}

    # ------------------------------------------------------------- 看板
    def dashboard(self, project_id: int) -> dict:
        p = self.projects.get(project_id)
        if p is None:
            raise NotFoundError(tmsg("error.notFound.project"))

        counts = self.tasks.status_counts(project_id)
        total = sum(counts.values())
        launch_counts = self.launch.status_counts(project_id)

        green_pct = round(counts["绿"] / total * 100) if total else 0
        progress_rows = self.projects.progress(project_id)
        progress = [
            {
                "phase_label": self.tr.field(
                    "project_phase_progress", x.id, "phase_label", x.phase_label
                ),
                "percent": x.percent,
                "color_key": x.color_key,
            }
            for x in progress_rows
        ]
        current = next(
            (x.percent for x in progress_rows if "Phase 3" in x.phase_label), 0.0
        )

        due = self.tasks.due_between(
            project_id,
            date.today(),
            date.today().replace(year=date.today().year + 1),
        )[:6]

        return {
            "project": self._serialize(p),
            "task_status": {**counts, "total": total, "green_percent": green_pct},
            "launch_status": {**launch_counts, "total": sum(launch_counts.values())},
            "phase_progress": progress,
            "phase3_percent": current,
            "gate_milestones": [
                {
                    "code": g.code,
                    "name": self.tr.field("gate_review", g.id, "name", g.name),
                    "review_date": g.review_date.isoformat() if g.review_date else None,
                    "status": g.status,
                    "outcome": g.outcome,
                }
                for g in self.gates.list(project_id)
            ],
            "milestones_tracker": [
                {
                    "icon": self.tr.field("milestone_tracker", m.id, "icon", m.icon),
                    "name": self.tr.field("milestone_tracker", m.id, "name", m.name),
                    "window_text": self.tr.field(
                        "milestone_tracker", m.id, "window_text", m.window_text
                    ),
                    "status": m.status,
                }
                for m in self.projects.milestones_tracker(project_id)
            ],
            "alerts": [
                {
                    "id": a.id,
                    "title": ((a.title_en or a.title) if get_locale() == "en" else a.title),
                    "detail": ((a.detail_en or a.detail) if get_locale() == "en" else a.detail),
                    "level": a.level,
                    "severity": a.severity,
                    "track": a.track,
                    "status": a.status,
                    "rule_code": a.rule_code,
                    "node_date": a.node_date.isoformat() if a.node_date else None,
                    "days_delta": a.days_delta,
                    "owner_role": a.owner_role,
                }
                for a in self.projects.active_alerts(project_id)
            ],
            "due_tasks": [
                {
                    "wbs_code": t.wbs_code,
                    "task_name": self.tr.field("task", t.id, "task_name", t.task_name),
                    "due_date": t.due_date.isoformat() if t.due_date else None,
                    "owner_role": t.owner_role,
                    "status": t.status,
                    "task_nature": t.task_nature,
                    "priority": t.priority,
                }
                for t in due
            ],
            "recent_events": broker.recent_events(10),
        }

    def kpi(self, project_id: int) -> dict:
        counts = self.tasks.status_counts(project_id)
        total = sum(counts.values())
        launch_counts = self.launch.status_counts(project_id)
        return {
            "total_tasks": total,
            "status": counts,
            "green_percent": round(counts["绿"] / total * 100) if total else 0,
            "launch": {**launch_counts, "total": sum(launch_counts.values())},
            "owner_workload": self.tasks.count_by_owner(project_id),
        }

    def _serialize(self, p) -> dict:
        return {
            "id": p.id,
            "project_code": p.project_code,
            "name": self.tr.field("project", p.id, "name", p.name),
            "customer_name": self.tr.field("project", p.id, "customer_name", p.customer_name),
            "plant": self.tr.field("project", p.id, "plant", p.plant),
            "award_date": p.award_date.isoformat() if p.award_date else None,
            "sop_date": p.sop_date.isoformat() if p.sop_date else None,
            "ramp_full_date": p.ramp_full_date.isoformat() if p.ramp_full_date else None,
            "ramp_oee_target": p.ramp_oee_target,
            "current_phase": self.tr.field("project", p.id, "current_phase", p.current_phase),
            "overall_status": p.overall_status,
            "gate_status": self.tr.field("project", p.id, "gate_status", p.gate_status),
            "launch_week": p.launch_week,
            "launch_total_weeks": p.launch_total_weeks,
        }


ALLOWED_DELIVERABLE_STATUS = {"绿", "黄", "红", "待评审", "未开始", "进行中"}
ALLOWED_TRACKS = {"project", "launch"}
ALLOWED_NATURES = {"必须项", "关键项", "普通项"}
ALLOWED_PRIORITIES = {"P0", "P1", "P2"}
ALLOWED_STATUSES = {"绿", "黄", "红"}


class DeliverableService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.tr = Translator(db)
        self.repo = DeliverableRepository(db)
        self.audit = AuditRepository(db)

    def list(self, project_id: int, track: str | None = None) -> list[dict]:
        return [self._serialize(d) for d in self.repo.list(project_id, track)]

    def _serialize(self, d) -> dict:  # noqa: ANN001
        return {
            "id": d.id,
            "track": d.track,
            "wbs_code": d.wbs_code,
            "name": self.tr.field("deliverable", d.id, "name", d.name),
            "owner_role": d.owner_role,
            "verification": self.tr.field(
                "deliverable", d.id, "verification", d.verification
            ),
            "milestone": self.tr.field("deliverable", d.id, "milestone", d.milestone),
            "status": d.status,
        }

    def create(self, *, project_id: int, payload: dict, operator: str) -> dict:
        """新增交付物（仅 PM / ADMIN）。"""
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValidationError(tmsg("error.validation.deliverableName"), details={"field": "name"})
        owner = str(payload.get("owner_role") or "").strip()
        if not owner:
            raise ValidationError(tmsg("error.validation.ownerRequired"), details={"field": "owner_role"})
        track = str(payload.get("track") or "project").strip()
        if track not in ALLOWED_TRACKS:
            raise ValidationError(
                tmsg("error.validation.track", values=sorted(ALLOWED_TRACKS)), details={"track": track}
            )
        status = str(payload.get("status") or "未开始").strip()
        if status not in ALLOWED_DELIVERABLE_STATUS:
            raise ValidationError(
                tmsg("error.validation.statusAllowed", values=sorted(ALLOWED_DELIVERABLE_STATUS)), details={"status": status}
            )

        row = Deliverable(
            project_id=project_id,
            track=track,
            wbs_code=str(payload.get("wbs_code") or "").strip(),
            name=name,
            owner_role=owner,
            verification=str(payload.get("verification") or ""),
            milestone=str(payload.get("milestone") or ""),
            status=status,
            sort_order=self.repo.next_sort_order(project_id),
        )
        self.repo.create(row)
        self.audit.log(actor=operator, action="deliverable_create",
                       target=name[:64], detail=f"{track} / {status}")
        self.db.flush()
        broker.publish_sync("deliverable.created",
                            {"deliverable_id": row.id, "name": row.name,
                             "track": row.track, "operator": operator})
        return self._serialize(row)

    def update(self, *, deliverable_id: int, payload: dict, operator: str) -> dict:
        """编辑交付物（PM/ADMIN 或职能 Leader 改自己口径的）。"""
        row = self.repo.get(deliverable_id)
        if row is None:
            raise NotFoundError(tmsg("error.notFound.deliverable"))

        if "status" in payload:
            status = str(payload["status"]).strip()
            if status not in ALLOWED_DELIVERABLE_STATUS:
                raise ValidationError(
                    tmsg("error.validation.statusAllowed", values=sorted(ALLOWED_DELIVERABLE_STATUS)),
                    details={"status": status},
                )
        if "track" in payload:
            track = str(payload["track"]).strip()
            if track not in ALLOWED_TRACKS:
                raise ValidationError(
                    tmsg("error.validation.track", values=sorted(ALLOWED_TRACKS)), details={"track": track}
                )
        if "name" in payload and not str(payload["name"]).strip():
            raise ValidationError(tmsg("error.validation.deliverableName"), details={"field": "name"})
        if "owner_role" in payload and not str(payload["owner_role"]).strip():
            raise ValidationError(tmsg("error.validation.ownerRequired"), details={"field": "owner_role"})

        changed = []
        translatable = {"name", "verification", "milestone"}
        for field in ("track", "wbs_code", "name", "owner_role", "verification",
                      "milestone", "status"):
            if field not in payload:
                continue
            value = payload[field]
            if isinstance(value, str):
                value = value.strip() if field in ("name", "owner_role") else value
            if get_locale() == "en" and field in translatable:
                # 英文态编辑写入英文译文槽，不改中文原字段
                self.tr.set_field("deliverable", row.id, field, str(value or ""))
                changed.append((field, field, value))
                continue
            if getattr(row, field) != value:
                changed.append((field, getattr(row, field), value))
                setattr(row, field, value)

        self.audit.log(
            actor=operator, action="deliverable_update", target=row.name[:64],
            detail="; ".join(f"{f}: {o} -> {n}" for f, o, n in changed) or "无变化",
        )
        self.db.flush()
        broker.publish_sync("deliverable.updated",
                            {"deliverable_id": row.id, "status": row.status,
                             "operator": operator})
        return self._serialize(row)

    def delete(self, *, deliverable_id: int, operator: str) -> dict:
        """软删除交付物（仅 PM / ADMIN）。"""
        row = self.repo.get(deliverable_id, include_deleted=True)
        if row is None:
            raise NotFoundError(tmsg("error.notFound.deliverable"))
        if row.is_deleted:
            raise ConflictError(tmsg("error.conflict.deliverableDeleted", name=row.name))
        row.mark_deleted(operator)
        self.audit.log(actor=operator, action="deliverable_delete",
                       target=row.name[:64], detail="软删除")
        self.db.flush()
        broker.publish_sync("deliverable.deleted",
                            {"deliverable_id": row.id, "name": row.name,
                             "operator": operator})
        return {"id": row.id, "name": row.name, "deleted": True,
                "deleted_by": row.deleted_by,
                "deleted_at": row.deleted_at.isoformat() if row.deleted_at else None}

    def update_status(self, *, deliverable_id: int, status: str, operator: str) -> dict:
        return self.update(
            deliverable_id=deliverable_id, payload={"status": status}, operator=operator
        )


class LaunchService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.tr = Translator(db)
        self.repo = LaunchTaskRepository(db)
        self.audit = AuditRepository(db)

    def list_tasks(self, project_id: int, **filters) -> list[dict]:
        return [self._serialize(t) for t in self.repo.list(project_id, **filters)]

    def update_status(self, *, task_id: int, status: str, operator: str) -> dict:
        return self.update(task_id=task_id, payload={"status": status}, operator=operator)

    def create(self, *, project_id: int, payload: dict, operator: str) -> dict:
        """新增投产任务（仅 PM / ADMIN）。"""
        wbs = str(payload.get("wbs_code") or "").strip()
        if not wbs:
            raise ValidationError(tmsg("error.validation.wbsRequired"), details={"field": "wbs_code"})
        if self.repo.by_wbs(project_id, wbs) is not None:
            raise ConflictError(tmsg("error.conflict.launchWbsExists", wbs=wbs), details={"wbs_code": wbs})
        name = str(payload.get("task_name") or "").strip()
        if not name:
            raise ValidationError(tmsg("error.validation.taskNameRequired"), details={"field": "task_name"})
        owner = str(payload.get("owner_role") or "").strip()
        if not owner:
            raise ValidationError(tmsg("error.validation.ownerRequired"), details={"field": "owner_role"})

        nature = str(payload.get("task_nature") or "普通项").strip()
        if nature not in ALLOWED_NATURES:
            raise ValidationError(
                tmsg("error.validation.nature", values=sorted(ALLOWED_NATURES)), details={"task_nature": nature}
            )
        priority = str(payload.get("priority") or "P2").strip()
        if priority not in ALLOWED_PRIORITIES:
            raise ValidationError(
                tmsg("error.validation.priority", values=sorted(ALLOWED_PRIORITIES)), details={"priority": priority}
            )
        status = str(payload.get("status") or "红").strip()
        if status not in ALLOWED_STATUSES:
            raise ValidationError(
                tmsg("error.validation.statusAllowed", values=sorted(ALLOWED_STATUSES)), details={"status": status}
            )

        sw = payload.get("start_week")
        ew = payload.get("end_week")
        start_week = int(sw) if sw is not None else 1
        end_week = int(ew) if ew is not None else start_week
        if start_week < 1 or end_week < start_week:
            raise ValidationError(
                tmsg("error.validation.weekWindow"),
                details={"start_week": start_week, "end_week": end_week},
            )

        row = LaunchTask(
            project_id=project_id,
            wbs_code=wbs,
            task_name=name,
            owner_role=owner,
            week_window=str(payload.get("week_window") or f"W{start_week}-W{end_week}"),
            start_week=start_week,
            end_week=end_week,
            task_nature=nature,
            priority=priority,
            status=status,
            milestone=str(payload.get("milestone") or "—"),
            deviation=bool(payload.get("deviation") or False),
            sort_order=self.repo.next_sort_order(project_id),
        )
        self.repo.create(row)
        self.audit.log(actor=operator, action="launch_task_create",
                       target=wbs, detail=f"{owner} / W{start_week}-W{end_week}")
        self.db.flush()
        broker.publish_sync("launch.created",
                            {"task_id": row.id, "wbs_code": row.wbs_code,
                             "status": row.status, "operator": operator})
        return self._serialize(row)

    def update(self, *, task_id: int, payload: dict, operator: str) -> dict:
        """编辑投产任务。"""
        row = self.repo.get(task_id)
        if row is None:
            raise NotFoundError(tmsg("error.notFound.launchTask"))

        if "status" in payload and str(payload["status"]).strip() not in ALLOWED_STATUSES:
            raise ValidationError(
                tmsg("error.validation.statusAllowed", values=sorted(ALLOWED_STATUSES)),
                details={"status": str(payload["status"])},
            )
        if "task_nature" in payload and str(payload["task_nature"]).strip() not in ALLOWED_NATURES:
            raise ValidationError(
                tmsg("error.validation.nature", values=sorted(ALLOWED_NATURES)),
                details={"task_nature": str(payload["task_nature"])},
            )
        if "priority" in payload and str(payload["priority"]).strip() not in ALLOWED_PRIORITIES:
            raise ValidationError(
                tmsg("error.validation.priority", values=sorted(ALLOWED_PRIORITIES)),
                details={"priority": str(payload["priority"])},
            )
        if "task_name" in payload and not str(payload["task_name"]).strip():
            raise ValidationError(tmsg("error.validation.taskNameRequired"), details={"field": "task_name"})
        if "owner_role" in payload and not str(payload["owner_role"]).strip():
            raise ValidationError(tmsg("error.validation.ownerRequired"), details={"field": "owner_role"})
        if "wbs_code" in payload:
            new_wbs = str(payload["wbs_code"]).strip()
            if not new_wbs:
                raise ValidationError(tmsg("error.validation.wbsRequired"), details={"field": "wbs_code"})
            clash = self.repo.by_wbs(row.project_id, new_wbs)
            if clash is not None and clash.id != row.id:
                raise ConflictError(tmsg("error.conflict.launchWbsExists", wbs=new_wbs), details={"wbs_code": new_wbs})

        translatable = {"task_name", "milestone"}
        for field in ("wbs_code", "task_name", "owner_role", "task_nature", "priority",
                      "status", "milestone", "week_window"):
            if field not in payload:
                continue
            value = payload[field]
            if isinstance(value, str):
                value = value.strip()
            if get_locale() == "en" and field in translatable:
                self.tr.set_field("launch_task", row.id, field, str(value or ""))
                continue
            setattr(row, field, value)

        for field in ("start_week", "end_week"):
            if payload.get(field) is not None:
                setattr(row, field, int(payload[field]))
        if row.end_week < row.start_week:
            raise ValidationError(
                tmsg("error.validation.weekOrder"),
                details={"start_week": row.start_week, "end_week": row.end_week},
            )
        if "deviation" in payload:
            row.deviation = bool(payload["deviation"])

        self.audit.log(actor=operator, action="launch_task_update",
                       target=row.wbs_code, detail=f"status={row.status}")
        self.db.flush()
        broker.publish_sync(
            "launch.updated",
            {"task_id": row.id, "wbs_code": row.wbs_code, "status": row.status,
             "operator": operator},
        )
        return self._serialize(row)

    def delete(self, *, task_id: int, operator: str) -> dict:
        """软删除投产任务（仅 PM / ADMIN）。"""
        row = self.repo.get(task_id, include_deleted=True)
        if row is None:
            raise NotFoundError(tmsg("error.notFound.launchTask"))
        if row.is_deleted:
            raise ConflictError(tmsg("error.conflict.launchTaskDeleted", wbs=row.wbs_code))
        row.mark_deleted(operator)
        self.audit.log(actor=operator, action="launch_task_delete",
                       target=row.wbs_code, detail="软删除")
        self.db.flush()
        broker.publish_sync("launch.deleted",
                            {"task_id": row.id, "wbs_code": row.wbs_code,
                             "operator": operator})
        return {"id": row.id, "wbs_code": row.wbs_code, "deleted": True,
                "deleted_by": row.deleted_by,
                "deleted_at": row.deleted_at.isoformat() if row.deleted_at else None}

    def dispatch(self, project_id: int) -> list[dict]:
        rows = self.repo.list(project_id)
        grouped: dict[str, dict] = {}
        for t in rows:
            bucket = grouped.setdefault(
                t.owner_role,
                {"owner_role": t.owner_role, "total": 0,
                 "status_counts": {"绿": 0, "黄": 0, "红": 0}, "tasks": []},
            )
            bucket["total"] += 1
            bucket["status_counts"][t.status] += 1
            bucket["tasks"].append(self._serialize(t))
        return sorted(grouped.values(), key=lambda b: b["owner_role"])

    def gantt(self, project_id: int) -> dict:
        rows = self.repo.list(project_id)
        return {
            "min_week": min((t.start_week for t in rows), default=1),
            "max_week": max((t.end_week for t in rows), default=36),
            "bars": [
                {
                    "wbs_code": t.wbs_code,
                    "task_name": self.tr.field(
                        "launch_task", t.id, "task_name", t.task_name
                    ),
                    "owner_role": t.owner_role,
                    "status": t.status,
                    "start_week": t.start_week,
                    "end_week": t.end_week,
                    "milestone": self.tr.field(
                        "launch_task", t.id, "milestone", t.milestone
                    ),
                    "is_milestone": t.milestone not in ("", "—"),
                }
                for t in rows
            ],
        }

    def _serialize(self, t) -> dict:
        return {
            "id": t.id,
            "wbs_code": t.wbs_code,
            "task_name": self.tr.field("launch_task", t.id, "task_name", t.task_name),
            "owner_role": t.owner_role,
            "week_window": t.week_window,
            "start_week": t.start_week,
            "end_week": t.end_week,
            "task_nature": t.task_nature,
            "priority": t.priority,
            "status": t.status,
            "milestone": self.tr.field("launch_task", t.id, "milestone", t.milestone),
        }


class MeetingService:
    SCOPE_MAP = {
        "team": ["范舒玲", "张昊", "李文博", "王建国", "陈晓峰", "赵雅琴"],
        "all": ["范舒玲", "张昊", "李文博", "王建国", "陈晓峰", "赵雅琴",
                "孙志强", "刘洋", "周明", "何丽"],
        "launch_team": ["范舒玲", "王建国", "赵雅琴", "周明", "陈晓峰", "何丽",
                        "刘洋", "孙志强"],
        "launch_all": ["范舒玲", "张昊", "李文博", "王建国", "陈晓峰", "赵雅琴",
                       "孙志强", "刘洋", "周明", "何丽", "马骏", "韩雪松", "蒋卫东"],
        "pmc": ["冯德柱", "马骏", "韩雪松", "蒋卫东", "顾明", "秦立"],
    }

    def __init__(self, db: Session) -> None:
        self.db = db
        self.tr = Translator(db)
        self.repo = MeetingRepository(db)
        self.members = MemberRepository(db)
        self.audit = AuditRepository(db)

    def list(self, project_id: int, track: str | None = None) -> list[dict]:
        return [self._serialize(m) for m in self.repo.list(project_id, track)]

    def create(self, *, project_id: int, payload: dict, operator: str) -> dict:
        """新增会议（仅 PM / ADMIN）。"""
        title = str(payload.get("title") or "").strip()
        if not title:
            raise ValidationError(tmsg("error.validation.meetingTitle"), details={"field": "title"})
        track = str(payload.get("track") or "project").strip()
        if track not in ALLOWED_TRACKS:
            raise ValidationError(
                tmsg("error.validation.track", values=sorted(ALLOWED_TRACKS)), details={"track": track}
            )

        meeting_date = payload.get("meeting_date")
        if isinstance(meeting_date, str) and meeting_date:
            meeting_date = date.fromisoformat(meeting_date)
        elif isinstance(meeting_date, str):
            meeting_date = None

        row = Meeting(
            project_id=project_id,
            track=track,
            series=str(payload.get("series") or ""),
            title=title,
            schedule_text=str(payload.get("schedule_text") or ""),
            location=str(payload.get("location") or ""),
            meeting_date=meeting_date,
            time_text=str(payload.get("time_text") or ""),
            agenda=str(payload.get("agenda") or ""),
            attendee_count=int(payload.get("attendee_count") or 0),
            attendee_scope=str(payload.get("attendee_scope") or ""),
            state=str(payload.get("state") or "计划中"),
            sort_order=self.repo.next_sort_order(project_id),
        )
        self.repo.create(row)
        self.audit.log(actor=operator, action="meeting_create",
                       target=title[:64], detail=f"{track} / {row.state}")
        self.db.flush()
        broker.publish_sync("meeting.created",
                            {"meeting_id": row.id, "title": row.title,
                             "track": row.track, "operator": operator})
        return self._serialize(row)

    def update(self, *, meeting_id: int, payload: dict, operator: str) -> dict:
        """编辑会议。"""
        row = self.repo.get(meeting_id)
        if row is None:
            raise NotFoundError(tmsg("error.notFound.meeting"))

        if "title" in payload and not str(payload["title"]).strip():
            raise ValidationError(tmsg("error.validation.meetingTitle"), details={"field": "title"})
        if "track" in payload and str(payload["track"]).strip() not in ALLOWED_TRACKS:
            raise ValidationError(
                tmsg("error.validation.track", values=sorted(ALLOWED_TRACKS)),
                details={"track": str(payload["track"])},
            )

        if "meeting_date" in payload:
            value = payload["meeting_date"]
            if isinstance(value, str) and value:
                row.meeting_date = date.fromisoformat(value)
            elif value in (None, ""):
                row.meeting_date = None

        translatable = {"series", "title", "schedule_text", "location", "agenda",
                        "attendee_scope"}
        for field in ("track", "series", "title", "schedule_text", "location",
                      "time_text", "agenda", "attendee_scope", "state"):
            if field not in payload:
                continue
            value = payload[field]
            if isinstance(value, str):
                value = value.strip()
            if get_locale() == "en" and field in translatable:
                self.tr.set_field("meeting", row.id, field, str(value or ""))
                continue
            setattr(row, field, value)
        if payload.get("attendee_count") is not None:
            row.attendee_count = int(payload["attendee_count"])

        self.audit.log(actor=operator, action="meeting_update",
                       target=row.title[:64], detail=f"state={row.state}")
        self.db.flush()
        broker.publish_sync("meeting.updated",
                            {"meeting_id": row.id, "title": row.title,
                             "operator": operator})
        return self._serialize(row)

    def delete(self, *, meeting_id: int, operator: str) -> dict:
        """软删除会议（仅 PM / ADMIN）。"""
        row = self.repo.get(meeting_id, include_deleted=True)
        if row is None:
            raise NotFoundError(tmsg("error.notFound.meeting"))
        if row.is_deleted:
            raise ConflictError(tmsg("error.conflict.meetingDeleted", title=row.title))
        row.mark_deleted(operator)
        self.audit.log(actor=operator, action="meeting_delete",
                       target=row.title[:64], detail="软删除")
        self.db.flush()
        broker.publish_sync("meeting.deleted",
                            {"meeting_id": row.id, "title": row.title,
                             "operator": operator})
        return {"id": row.id, "title": row.title, "deleted": True,
                "deleted_by": row.deleted_by,
                "deleted_at": row.deleted_at.isoformat() if row.deleted_at else None}

    def preview_invite(self, *, project_id: int, scope: str,
                       custom_names: list[str] | None = None) -> dict:
        if scope == "custom":
            names = custom_names or []
        else:
            names = self.SCOPE_MAP.get(scope)
            if names is None:
                raise ValidationError(
                    tmsg("error.validation.inviteScope", scope=scope),
                    details={"allowed": sorted(self.SCOPE_MAP) + ["custom"]},
                )
        if not names:
            raise ValidationError(tmsg("error.validation.inviteEmpty"))
        labels = self._localize_names(names)
        return {"scope": scope, "recipients": names, "recipient_labels": labels,
                "count": len(names)}

    def send_invite(
        self, *, project_id: int, meeting_id: int | None, meeting_label: str,
        scope: str, names: list[str], operator: str,
    ) -> dict:
        preview = self.preview_invite(
            project_id=project_id, scope=scope, custom_names=names
        )
        recipients = preview["recipients"]

        # 用团队成员数据反查邮箱，作为真实发送的凭证
        members = {m.name: m for m in self.members.by_names(recipients)}
        resolved = [
            {"name": n, "email": members[n].email if n in members else ""}
            for n in recipients
        ]

        # 会议标签尽量以数据库中文标题为准，避免英文态新建邀请把英文标题写进中文事实源
        stored_label = meeting_label
        if meeting_id is not None:
            row_meeting = self.repo.get(meeting_id)
            if row_meeting is not None and getattr(row_meeting, "title", ""):
                stored_label = row_meeting.title
        row = self.repo.add_invitation(
            meeting_id=meeting_id,
            meeting_label=stored_label[:160],
            scope=scope,
            recipients=",".join(f"{r['name']}<{r['email']}>" if r["email"] else r["name"]
                                for r in resolved),
            recipient_count=len(recipients),
            channel="飞书日历",
            sent_by=operator[:64],
        )
        self.audit.log(actor=operator, action="invitation_send",
                       target=meeting_label[:64], detail=f"{len(recipients)} 人")
        self.db.flush()
        result = {
            "id": row.id,
            "meeting_label": row.meeting_label,
            "scope": row.scope,
            "recipients": resolved,
            "recipient_count": row.recipient_count,
            "channel": row.channel,
            "sent_by": row.sent_by,
            "sent_at": row.sent_at.isoformat(),
        }
        broker.publish_sync(
            "invitation.sent",
            {"meeting_label": row.meeting_label, "recipient_count": row.recipient_count,
             "operator": operator},
        )
        return result

    def _localize_names(self, names: list[str]) -> list[str]:
        if get_locale() != "en":
            return list(names)
        mapping: dict[str, str] = {}
        for m in self.members.all():
            en_name = self.tr.en_field("team_member", m.id, "name", m.name)
            mapping[m.name] = en_name
        return [mapping.get(n, n) for n in names]

    def _localize_label(self, label: str) -> str:
        if get_locale() != "en" or not label:
            return label
        from app.db.models import Meeting

        for m in self.db.scalars(select(Meeting)).all():
            en_title = self.tr.en_field("meeting", m.id, "title", m.title)
            if m.title and m.title != en_title and m.title in label:
                label = label.replace(m.title, en_title)
        return label

    def _localize_recipients(self, recipients: str) -> str:
        if get_locale() != "en" or not recipients:
            return recipients
        mapping: dict[str, str] = {}
        for m in self.members.all():
            en_name = self.tr.en_field("team_member", m.id, "name", m.name)
            mapping[m.name] = en_name
        out = recipients
        for zh, en in mapping.items():
            out = out.replace(zh, en)
        return out

    def invitations(self, limit: int = 50) -> list[dict]:
        return [
            {
                "id": i.id,
                "meeting_label": self.tr.field(
                    "invitation", i.id, "meeting_label",
                    self._localize_label(i.meeting_label),
                ),
                "scope": i.scope,
                "recipients": self._localize_recipients(i.recipients),
                "recipient_count": i.recipient_count,
                "channel": i.channel,
                "sent_by": i.sent_by,
                "sent_at": i.sent_at.isoformat(),
            }
            for i in self.repo.invitations(limit)
        ]

    def _serialize(self, m) -> dict:
        return {
            "id": m.id,
            "track": m.track,
            "series": self.tr.field("meeting", m.id, "series", m.series),
            "title": self.tr.field("meeting", m.id, "title", m.title),
            "schedule_text": self.tr.field(
                "meeting", m.id, "schedule_text", m.schedule_text
            ),
            "location": self.tr.field("meeting", m.id, "location", m.location),
            "meeting_date": m.meeting_date.isoformat() if m.meeting_date else None,
            "time_text": m.time_text,
            "agenda": self.tr.field("meeting", m.id, "agenda", m.agenda),
            "attendee_count": m.attendee_count,
            "attendee_scope": self.tr.field(
                "meeting", m.id, "attendee_scope", m.attendee_scope
            ),
            "state": m.state,
        }
