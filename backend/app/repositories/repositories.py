"""仓储层：只负责数据查询与写入，不含业务规则，避免 N+1。"""
from __future__ import annotations

import hashlib
from datetime import date, datetime, timezone

from sqlalchemy import Select, delete, exists, func, select
from sqlalchemy.orm import Session, selectinload

from app.db.models import (
    AlertItem, CommercialMilestone, ContentTranslation, Deliverable, Evidence,
    GateAction, GateDecision, GateReview, Invitation, LaunchTask, Meeting,
    MilestoneTracker, PmsPhase, Project, ProjectPhaseProgress, RefreshToken, Role,
    Task, TaskHistory, TaskSchedule, TeamMember, User,
)
from app.services.security import token_fingerprint


class UserRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def by_username(self, username: str) -> User | None:
        return self.db.scalar(select(User).where(User.username == username))

    def by_id(self, user_id: int) -> User | None:
        return self.db.scalar(select(User).where(User.id == user_id))

    def touch_login(self, user: User) -> None:
        user.last_login_at = datetime.now(timezone.utc)


class RefreshTokenRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def issue(self, *, user_id: int, token: str, expires_at: datetime,
              user_agent: str | None = None) -> RefreshToken:
        row = RefreshToken(
            user_id=user_id,
            token_hash=token_fingerprint(token),
            expires_at=expires_at,
            user_agent=(user_agent or "")[:255],
        )
        self.db.add(row)
        self.db.flush()
        return row

    def active_by_token(self, token: str) -> RefreshToken | None:
        fp = token_fingerprint(token)
        row = self.db.scalar(select(RefreshToken).where(RefreshToken.token_hash == fp))
        if row is None or row.revoked_at is not None:
            return None
        expires = row.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires < datetime.now(timezone.utc):
            return None
        return row

    def revoke(self, row: RefreshToken, *, replaced_by: str | None = None) -> None:
        row.revoked_at = datetime.now(timezone.utc)
        row.replaced_by = replaced_by

    def revoke_all_for_user(self, user_id: int) -> int:
        rows = self.db.scalars(
            select(RefreshToken).where(
                RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)
            )
        ).all()
        now = datetime.now(timezone.utc)
        for r in rows:
            r.revoked_at = now
        return len(rows)


class ProjectRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_default(self) -> Project | None:
        return self.db.scalar(select(Project).order_by(Project.id).limit(1))

    def get(self, project_id: int) -> Project | None:
        return self.db.scalar(select(Project).where(Project.id == project_id))

    def milestones(self, project_id: int) -> list[CommercialMilestone]:
        return list(
            self.db.scalars(
                select(CommercialMilestone)
                .where(CommercialMilestone.project_id == project_id)
                .order_by(CommercialMilestone.sort_order)
            ).all()
        )

    def progress(self, project_id: int) -> list[ProjectPhaseProgress]:
        return list(
            self.db.scalars(
                select(ProjectPhaseProgress)
                .where(ProjectPhaseProgress.project_id == project_id)
                .order_by(ProjectPhaseProgress.sort_order)
            ).all()
        )

    def milestones_tracker(self, project_id: int) -> list[MilestoneTracker]:
        return list(
            self.db.scalars(
                select(MilestoneTracker)
                .where(MilestoneTracker.project_id == project_id)
                .order_by(MilestoneTracker.sort_order)
            ).all()
        )

    def alerts(self, project_id: int, track: str | None = None,
               status: str | None = None) -> list[AlertItem]:
        stmt: Select = select(AlertItem).where(AlertItem.project_id == project_id)
        if track:
            stmt = stmt.where(AlertItem.track == track)
        if status is not None:
            stmt = stmt.where(AlertItem.status == status)
        return list(self.db.scalars(stmt.order_by(AlertItem.sort_order)).all())

    def active_alerts(self, project_id: int, track: str | None = None) -> list[AlertItem]:
        """未解决（含已忽略）的告警，用于看板展示。"""
        stmt: Select = select(AlertItem).where(
            AlertItem.project_id == project_id, AlertItem.status != "已解决"
        )
        if track:
            stmt = stmt.where(AlertItem.track == track)
        return list(self.db.scalars(stmt.order_by(AlertItem.sort_order)).all())


class PhaseRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def all(self) -> list[PmsPhase]:
        return list(self.db.scalars(select(PmsPhase).order_by(PmsPhase.sort_order)).all())


class RoleRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def all(self) -> list[Role]:
        return list(self.db.scalars(select(Role).order_by(Role.sort_order)).all())


class MemberRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def all(self) -> list[TeamMember]:
        return list(self.db.scalars(select(TeamMember).order_by(TeamMember.sort_order)).all())

    def by_group(self, group: str) -> list[TeamMember]:
        return list(
            self.db.scalars(
                select(TeamMember)
                .where(TeamMember.group_name == group)
                .order_by(TeamMember.sort_order)
            ).all()
        )

    def by_names(self, names: list[str]) -> list[TeamMember]:
        if not names:
            return []
        return list(
            self.db.scalars(select(TeamMember).where(TeamMember.name.in_(names))).all()
        )


class TaskRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def _base(self, *, include_deleted: bool = False) -> Select:
        stmt = select(Task).options(selectinload(Task.schedule))
        if not include_deleted:
            stmt = stmt.where(Task.is_deleted.is_(False))
        return stmt

    def list(
        self,
        project_id: int,
        *,
        status: str | None = None,
        owner_role: str | None = None,
        phase_code: str | None = None,
        nature: str | None = None,
        priority: str | None = None,
        keyword: str | None = None,
        limit: int | None = None,
    ) -> list[Task]:
        stmt = self._base().where(Task.project_id == project_id)
        if status:
            stmt = stmt.where(Task.status == status)
        if owner_role:
            stmt = stmt.where(Task.owner_role == owner_role)
        if phase_code:
            stmt = stmt.where(Task.phase_code == phase_code)
        if nature:
            stmt = stmt.where(Task.task_nature == nature)
        if priority:
            stmt = stmt.where(Task.priority == priority)
        if keyword:
            like = f"%{keyword}%"
            translated = exists().where(
                ContentTranslation.entity == "task",
                ContentTranslation.entity_id == Task.id,
                ContentTranslation.field == "task_name",
                ContentTranslation.locale == "en",
                ContentTranslation.text.like(like),
            )
            stmt = stmt.where(
                Task.task_name.like(like) | Task.wbs_code.like(like) | translated
            )
        stmt = stmt.order_by(Task.sort_order)
        if limit:
            stmt = stmt.limit(limit)
        return list(self.db.scalars(stmt).all())

    def get(self, task_id: int, *, include_deleted: bool = False) -> Task | None:
        return self.db.scalar(
            self._base(include_deleted=include_deleted).where(Task.id == task_id)
        )

    def by_wbs(self, project_id: int, wbs: str) -> Task | None:
        """WBS 唯一性校验：包含已软删除的行，避免恢复时撞号。"""
        return self.db.scalar(
            self._base(include_deleted=True).where(
                Task.project_id == project_id, Task.wbs_code == wbs
            )
        )

    def next_seq_no(self, project_id: int) -> int:
        current = self.db.scalar(
            select(func.max(Task.seq_no)).where(Task.project_id == project_id)
        )
        return int(current or 0) + 1

    def status_counts(self, project_id: int) -> dict[str, int]:
        rows = self.db.execute(
            select(Task.status, func.count(Task.id))
            .where(Task.project_id == project_id, Task.is_deleted.is_(False))
            .group_by(Task.status)
        ).all()
        counts = {"绿": 0, "黄": 0, "红": 0}
        for status, num in rows:
            counts[status] = num
        return counts

    def due_between(self, project_id: int, start: date, end: date) -> list[Task]:
        return list(
            self.db.scalars(
                self._base()
                .where(
                    Task.project_id == project_id,
                    Task.due_date.is_not(None),
                    Task.due_date >= start,
                    Task.due_date <= end,
                )
                .order_by(Task.due_date)
            ).all()
        )

    def count_by_owner(self, project_id: int) -> dict[str, int]:
        rows = self.db.execute(
            select(Task.owner_role, func.count(Task.id))
            .where(Task.project_id == project_id, Task.is_deleted.is_(False))
            .group_by(Task.owner_role)
        ).all()
        return {role: num for role, num in rows}

    def create(self, task: Task) -> Task:
        self.db.add(task)
        self.db.flush()
        return task

    def add_history(self, task: Task, field: str, old: str, new: str, operator: str) -> None:
        self.db.add(
            TaskHistory(task_id=task.id, field=field, old_value=old[:255],
                        new_value=new[:255], operator=operator[:64])
        )

    def history(self, task_id: int, limit: int = 50) -> list[TaskHistory]:
        return list(
            self.db.scalars(
                select(TaskHistory)
                .where(TaskHistory.task_id == task_id)
                .order_by(TaskHistory.created_at.desc())
                .limit(limit)
            ).all()
        )

    def add_evidence(self, *, task_id: int, file_name: str, stored_path: str,
                     size: int, content_type: str, uploaded_by: str) -> Evidence:
        row = Evidence(
            task_id=task_id, file_name=file_name[:255], stored_path=stored_path[:512],
            size_bytes=size, content_type=content_type[:128], uploaded_by=uploaded_by[:64],
        )
        self.db.add(row)
        self.db.flush()
        return row

    def evidences(self, task_id: int) -> list[Evidence]:
        return list(
            self.db.scalars(
                select(Evidence).where(Evidence.task_id == task_id).order_by(Evidence.id.desc())
            ).all()
        )

    def delete_evidence(self, evidence_id: int) -> Evidence | None:
        row = self.db.scalar(select(Evidence).where(Evidence.id == evidence_id))
        if row:
            self.db.delete(row)
        return row


class LaunchTaskRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def list(
        self,
        project_id: int,
        *,
        status: str | None = None,
        owner_role: str | None = None,
        wbs_prefix: str | None = None,
    ) -> list[LaunchTask]:
        stmt = select(LaunchTask).where(
            LaunchTask.project_id == project_id, LaunchTask.is_deleted.is_(False)
        )
        if status:
            stmt = stmt.where(LaunchTask.status == status)
        if owner_role:
            stmt = stmt.where(LaunchTask.owner_role == owner_role)
        if wbs_prefix:
            stmt = stmt.where(LaunchTask.wbs_code.like(f"{wbs_prefix}%"))
        return list(self.db.scalars(stmt.order_by(LaunchTask.sort_order)).all())

    def get(self, task_id: int, *, include_deleted: bool = False) -> LaunchTask | None:
        stmt = select(LaunchTask).where(LaunchTask.id == task_id)
        if not include_deleted:
            stmt = stmt.where(LaunchTask.is_deleted.is_(False))
        return self.db.scalar(stmt)

    def by_wbs(self, project_id: int, wbs: str) -> LaunchTask | None:
        return self.db.scalar(
            select(LaunchTask).where(
                LaunchTask.project_id == project_id, LaunchTask.wbs_code == wbs
            )
        )

    def create(self, row: LaunchTask) -> LaunchTask:
        self.db.add(row)
        self.db.flush()
        return row

    def next_sort_order(self, project_id: int) -> int:
        current = self.db.scalar(
            select(func.max(LaunchTask.sort_order)).where(LaunchTask.project_id == project_id)
        )
        return int(current or 0) + 1

    def status_counts(self, project_id: int) -> dict[str, int]:
        rows = self.db.execute(
            select(LaunchTask.status, func.count(LaunchTask.id))
            .where(
                LaunchTask.project_id == project_id, LaunchTask.is_deleted.is_(False)
            )
            .group_by(LaunchTask.status)
        ).all()
        counts = {"绿": 0, "黄": 0, "红": 0}
        for status, num in rows:
            counts[status] = num
        return counts


class DeliverableRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def list(self, project_id: int, track: str | None = None) -> list[Deliverable]:
        stmt = select(Deliverable).where(
            Deliverable.project_id == project_id, Deliverable.is_deleted.is_(False)
        )
        if track:
            stmt = stmt.where(Deliverable.track == track)
        return list(self.db.scalars(stmt.order_by(Deliverable.sort_order)).all())

    def get(self, deliverable_id: int, *, include_deleted: bool = False) -> Deliverable | None:
        stmt = select(Deliverable).where(Deliverable.id == deliverable_id)
        if not include_deleted:
            stmt = stmt.where(Deliverable.is_deleted.is_(False))
        return self.db.scalar(stmt)

    def create(self, row: Deliverable) -> Deliverable:
        self.db.add(row)
        self.db.flush()
        return row

    def next_sort_order(self, project_id: int) -> int:
        current = self.db.scalar(
            select(func.max(Deliverable.sort_order)).where(Deliverable.project_id == project_id)
        )
        return int(current or 0) + 1


class GateRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def list(self, project_id: int) -> list[GateReview]:
        return list(
            self.db.scalars(
                select(GateReview)
                .options(
                    selectinload(GateReview.decisions),
                    selectinload(GateReview.actions),
                )
                .where(GateReview.project_id == project_id)
                .order_by(GateReview.sort_order)
            ).all()
        )

    def get(self, gate_id: int) -> GateReview | None:
        return self.db.scalar(
            select(GateReview)
            .options(
                selectinload(GateReview.decisions),
                selectinload(GateReview.actions),
            )
            .where(GateReview.id == gate_id)
        )

    def by_code(self, project_id: int, code: str) -> GateReview | None:
        return self.db.scalar(
            select(GateReview)
            .options(
                selectinload(GateReview.decisions),
                selectinload(GateReview.actions),
            )
            .where(GateReview.project_id == project_id, GateReview.code == code)
        )

    def decision(self, gate_id: int, member_code: str) -> GateDecision | None:
        return self.db.scalar(
            select(GateDecision).where(
                GateDecision.gate_id == gate_id,
                GateDecision.member_code == member_code,
            )
        )

    def action(self, gate_id: int, seq_no: int) -> GateAction | None:
        return self.db.scalar(
            select(GateAction).where(
                GateAction.gate_id == gate_id, GateAction.seq_no == seq_no
            )
        )

    def upsert_action(self, gate_id: int, payload: dict) -> GateAction:
        row = self.action(gate_id, payload.get("seq_no", 1))
        if row is None:
            row = GateAction(gate_id=gate_id, seq_no=payload.get("seq_no", 1))
            self.db.add(row)
        for key in ("content", "owner_role", "due_date", "is_blocker", "status", "related_wbs"):
            if key in payload:
                setattr(row, key, payload[key])
        self.db.flush()
        return row

    def delete_action(self, action_id: int) -> bool:
        row = self.db.scalar(select(GateAction).where(GateAction.id == action_id))
        if row is None:
            return False
        self.db.delete(row)
        return True

    def next_action_seq(self, gate_id: int) -> int:
        current = self.db.scalar(
            select(func.max(GateAction.seq_no)).where(GateAction.gate_id == gate_id)
        )
        return int(current or 0) + 1


class MeetingRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def list(self, project_id: int, track: str | None = None) -> list[Meeting]:
        stmt = select(Meeting).where(
            Meeting.project_id == project_id, Meeting.is_deleted.is_(False)
        )
        if track:
            stmt = stmt.where(Meeting.track == track)
        return list(self.db.scalars(stmt.order_by(Meeting.sort_order)).all())

    def get(self, meeting_id: int, *, include_deleted: bool = False) -> Meeting | None:
        stmt = select(Meeting).where(Meeting.id == meeting_id)
        if not include_deleted:
            stmt = stmt.where(Meeting.is_deleted.is_(False))
        return self.db.scalar(stmt)

    def create(self, row: Meeting) -> Meeting:
        self.db.add(row)
        self.db.flush()
        return row

    def next_sort_order(self, project_id: int) -> int:
        current = self.db.scalar(
            select(func.max(Meeting.sort_order)).where(Meeting.project_id == project_id)
        )
        return int(current or 0) + 1

    def by_title(self, project_id: int, title: str, track: str | None = None) -> Meeting | None:
        stmt = select(Meeting).where(
            Meeting.project_id == project_id,
            Meeting.title == title,
            Meeting.is_deleted.is_(False),
        )
        if track:
            stmt = stmt.where(Meeting.track == track)
        return self.db.scalar(stmt)

    def add_invitation(self, **kwargs) -> Invitation:
        row = Invitation(**kwargs)
        self.db.add(row)
        self.db.flush()
        return row

    def invitations(self, limit: int = 50) -> list[Invitation]:
        return list(
            self.db.scalars(
                select(Invitation).order_by(Invitation.sent_at.desc()).limit(limit)
            ).all()
        )


class AuditRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def log(self, *, actor: str, action: str, target: str = "",
            detail: str = "", request_id: str = "") -> None:
        from app.db.models import AuditLog

        self.db.add(
            AuditLog(actor=actor[:64], action=action[:64], target=target[:128],
                     detail=detail, request_id=request_id[:64])
        )


class AlertRepository:
    """告警条目仓储：查询 / 汇总 / 指纹索引。"""

    def __init__(self, db: Session) -> None:
        self.db = db

    def by_fingerprint(self, project_id: int, fingerprint: str) -> AlertItem | None:
        return self.db.scalar(
            select(AlertItem).where(
                AlertItem.project_id == project_id,
                AlertItem.fingerprint == fingerprint,
            )
        )

    def fingerprints(self, project_id: int) -> dict[str, AlertItem]:
        rows = self.db.scalars(
            select(AlertItem).where(
                AlertItem.project_id == project_id, AlertItem.fingerprint.is_not(None)
            )
        ).all()
        return {r.fingerprint: r for r in rows if r.fingerprint}

    def legacy_rows(self, project_id: int) -> list[AlertItem]:
        """历史硬编码告警（无 rule_code），由扫描服务一次性清理。"""
        return list(
            self.db.scalars(
                select(AlertItem).where(
                    AlertItem.project_id == project_id, AlertItem.rule_code.is_(None)
                )
            ).all()
        )

    def list(
        self,
        project_id: int,
        *,
        status: str | None = None,
        severity: str | None = None,
        track: str | None = None,
        rule_code: str | None = None,
        include_resolved: bool = False,
        limit: int = 200,
        offset: int = 0,
    ) -> list[AlertItem]:
        stmt: Select = select(AlertItem).where(AlertItem.project_id == project_id)
        if status:
            stmt = stmt.where(AlertItem.status == status)
        elif not include_resolved:
            stmt = stmt.where(AlertItem.status != "已解决")
        if severity:
            stmt = stmt.where(AlertItem.severity == severity)
        if track:
            stmt = stmt.where(AlertItem.track == track)
        if rule_code:
            stmt = stmt.where(AlertItem.rule_code == rule_code)
        stmt = stmt.order_by(AlertItem.sort_order, AlertItem.id).limit(limit).offset(offset)
        return list(self.db.scalars(stmt).all())

    def count(
        self,
        project_id: int,
        *,
        status: str | None = None,
        severity: str | None = None,
        track: str | None = None,
        rule_code: str | None = None,
        include_resolved: bool = False,
    ) -> int:
        stmt = select(func.count(AlertItem.id)).where(AlertItem.project_id == project_id)
        if status:
            stmt = stmt.where(AlertItem.status == status)
        elif not include_resolved:
            stmt = stmt.where(AlertItem.status != "已解决")
        if severity:
            stmt = stmt.where(AlertItem.severity == severity)
        if track:
            stmt = stmt.where(AlertItem.track == track)
        if rule_code:
            stmt = stmt.where(AlertItem.rule_code == rule_code)
        return int(self.db.scalar(stmt) or 0)

    def group_counts(self, project_id: int, column, *, include_resolved: bool = False) -> dict[str, int]:
        stmt = select(column, func.count(AlertItem.id)).where(AlertItem.project_id == project_id)
        if not include_resolved:
            stmt = stmt.where(AlertItem.status != "已解决")
        stmt = stmt.group_by(column)
        return {str(k or ""): int(v) for k, v in self.db.execute(stmt).all()}

    def get(self, alert_id: int) -> AlertItem | None:
        return self.db.scalar(select(AlertItem).where(AlertItem.id == alert_id))
