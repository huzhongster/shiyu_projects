"""领域实体模型。

字段口径严格对齐《PMS-APQP对照任务清单-含状态管理.xlsx》五个工作表：
阶段总览 / 任务清单 / 角色说明 / 派工视图 / 排期表。
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean, Date, DateTime, Float, ForeignKey, Index, Integer,
    String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class SoftDeleteMixin:
    """软删除：数据保留可追溯，列表查询默认过滤已删除项。

    审计要求下不物理删除业务数据；回收站/恢复能力可基于这三个字段扩展。
    """

    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    deleted_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)

    def mark_deleted(self, operator: str) -> None:
        self.is_deleted = True
        self.deleted_at = utcnow()
        self.deleted_by = operator or ""


# ============================================================
# 用户与认证
# ============================================================
class User(Base, TimestampMixin):
    """系统账号：关联到团队成员，承载 RBAC 角色。"""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role_code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    member_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class RefreshToken(Base):
    """服务端存储的刷新令牌，支持吊销与轮换。"""

    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    replaced_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    user: Mapped[User] = relationship(back_populates="refresh_tokens")


# ============================================================
# 阶段总览 / 角色说明
# ============================================================
class PmsPhase(Base, TimestampMixin):
    """阶段总览表：PMS 五阶段 ↔ APQP 阶段映射。"""

    __tablename__ = "pms_phases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    phase_code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False, index=True)
    phase_name: Mapped[str] = mapped_column(String(64), nullable=False)
    phase_scope: Mapped[str] = mapped_column(Text, nullable=False)
    apqp_phase: Mapped[str] = mapped_column(String(32), nullable=False)
    apqp_phase_name: Mapped[str] = mapped_column(String(64), nullable=False)
    apqp_tools: Mapped[str] = mapped_column(Text, nullable=False)
    gate_review: Mapped[str] = mapped_column(String(32), nullable=False)
    commercial_milestone: Mapped[str] = mapped_column(String(64), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class Role(Base, TimestampMixin):
    """角色说明表：Core Team 五职能 Leader 与 PM。"""

    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role_code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False, index=True)
    role_name: Mapped[str] = mapped_column(String(64), nullable=False)
    full_name: Mapped[str] = mapped_column(String(128), nullable=False)
    responsibility: Mapped[str] = mapped_column(Text, nullable=False)
    key_nodes: Mapped[str] = mapped_column(String(128), nullable=False)
    team_group: Mapped[str] = mapped_column(String(32), default="core", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class TeamMember(Base, TimestampMixin):
    """团队成员：执行团队 + 管理委员会 + 客户方代表。"""

    __tablename__ = "team_members"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    member_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    role_code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(64), nullable=False)
    duty: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(128), nullable=False)
    group_name: Mapped[str] = mapped_column(String(32), default="core", nullable=False, index=True)
    pmc_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


# ============================================================
# 项目
# ============================================================
class Project(Base, TimestampMixin):
    """项目基本信息：单项目为主，结构上支持多项目。"""

    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    customer_name: Mapped[str] = mapped_column(String(128), nullable=False)
    plant: Mapped[str] = mapped_column(String(128), nullable=False)
    award_date: Mapped[date] = mapped_column(Date, nullable=False)
    sop_date: Mapped[date] = mapped_column(Date, nullable=False)
    ramp_full_date: Mapped[date] = mapped_column(Date, nullable=False)
    ramp_oee_target: Mapped[str] = mapped_column(String(16), default="85%", nullable=False)
    current_phase: Mapped[str] = mapped_column(String(48), nullable=False)
    overall_status: Mapped[str] = mapped_column(String(8), default="绿", nullable=False)
    gate_status: Mapped[str] = mapped_column(String(32), nullable=False)
    launch_week: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    launch_total_weeks: Mapped[int] = mapped_column(Integer, default=36, nullable=False)

    tasks: Mapped[list["Task"]] = relationship(back_populates="project")
    milestones: Mapped[list["CommercialMilestone"]] = relationship(back_populates="project")


class CommercialMilestone(Base, TimestampMixin):
    """商务里程碑 S1-S5。"""

    __tablename__ = "commercial_milestones"
    __table_args__ = (UniqueConstraint("project_id", "code", name="uq_milestone_project_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(8), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="未开始", nullable=False)
    owner_role: Mapped[str] = mapped_column(String(16), nullable=False)
    # 关键节点日期：达成 S1-S5 的截止日，供告警扫描判定「未达成 / 临近」
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    project: Mapped[Project] = relationship(back_populates="milestones")


# ============================================================
# 任务清单 / 排期
# ============================================================
class Task(Base, TimestampMixin, SoftDeleteMixin):
    """任务清单（46 项），红黄绿状态由 Evidence + 上级批准两字段自动判定。"""

    __tablename__ = "tasks"
    __table_args__ = (
        UniqueConstraint("project_id", "wbs_code", name="uq_task_project_wbs"),
        Index("ix_tasks_project_status", "project_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    seq_no: Mapped[int] = mapped_column(Integer, nullable=False)
    wbs_code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    phase_code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    task_name: Mapped[str] = mapped_column(String(160), nullable=False)
    key_points: Mapped[str] = mapped_column(Text, default="", nullable=False)
    input_desc: Mapped[str] = mapped_column(Text, default="", nullable=False)
    output_desc: Mapped[str] = mapped_column(Text, default="", nullable=False)
    owner_role: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    support_roles: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    apqp_phase: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    apqp_element: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    milestone: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    evidence_uploaded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    deviation: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(4), default="红", nullable=False)

    task_nature: Mapped[str] = mapped_column(String(16), nullable=False)
    priority: Mapped[str] = mapped_column(String(4), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    project: Mapped[Project] = relationship(back_populates="tasks")
    schedule: Mapped["TaskSchedule | None"] = relationship(
        back_populates="task", uselist=False, cascade="all, delete-orphan"
    )
    evidence_files: Mapped[list["Evidence"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    history: Mapped[list["TaskHistory"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )

    def recompute_status(self) -> str:
        """状态判定规则（对齐 Excel 使用说明）：

        - 绿：截止日期前已上传 Evidence，且已获上级批准
        - 黄：已上传 Evidence，但未获批准
        - 红：未上传 Evidence 且未获批准且无 Deviation 豁免
        """
        if self.evidence_uploaded and self.approved:
            return "绿"
        if self.evidence_uploaded:
            return "黄"
        if self.deviation:
            return "黄"
        return "红"


class TaskSchedule(Base, TimestampMixin):
    """排期表：相对周窗口与计划起止日期。"""

    __tablename__ = "task_schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), unique=True, index=True
    )
    start_week: Mapped[int] = mapped_column(Integer, nullable=False)
    end_week: Mapped[int] = mapped_column(Integer, nullable=False)
    plan_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    plan_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    duration_weeks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    task: Mapped[Task] = relationship(back_populates="schedule")


class Evidence(Base, TimestampMixin):
    """任务证据文件记录（元数据 + 磁盘路径）。"""

    __tablename__ = "evidences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_path: Mapped[str] = mapped_column(String(512), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    uploaded_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)

    task: Mapped[Task] = relationship(back_populates="evidence_files")


class TaskHistory(Base):
    """任务字段变更审计。"""

    __tablename__ = "task_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    field: Mapped[str] = mapped_column(String(48), nullable=False)
    old_value: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    new_value: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    operator: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    task: Mapped[Task] = relationship(back_populates="history")


# ============================================================
# 交付物 / 门评审
# ============================================================
class Deliverable(Base, TimestampMixin, SoftDeleteMixin):
    """交付物检查表（项目线 + 投产线共用）。"""

    __tablename__ = "deliverables"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    track: Mapped[str] = mapped_column(String(16), default="project", nullable=False, index=True)
    wbs_code: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    owner_role: Mapped[str] = mapped_column(String(32), nullable=False)
    verification: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    milestone: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="未开始", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class GateReview(Base, TimestampMixin):
    """门评审 GR2A / GR2B / GR3 / GR4。"""

    __tablename__ = "gate_reviews"
    __table_args__ = (UniqueConstraint("project_id", "code", name="uq_gate_project_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    review_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    transition: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="待启动", nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)
    outcome_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    chair: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    decisions: Mapped[list["GateDecision"]] = relationship(
        back_populates="gate", cascade="all, delete-orphan"
    )
    actions: Mapped[list["GateAction"]] = relationship(
        back_populates="gate", cascade="all, delete-orphan"
    )


class GateDecision(Base, TimestampMixin):
    """管理委员会委员决策票。"""

    __tablename__ = "gate_decisions"
    __table_args__ = (UniqueConstraint("gate_id", "member_code", name="uq_decision_gate_member"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    gate_id: Mapped[int] = mapped_column(ForeignKey("gate_reviews.id", ondelete="CASCADE"), index=True)
    member_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    member_name: Mapped[str] = mapped_column(String(64), nullable=False)
    member_title: Mapped[str] = mapped_column(String(64), nullable=False)
    decision: Mapped[str] = mapped_column(String(24), default="待决策", nullable=False)
    comments: Mapped[str] = mapped_column(Text, default="", nullable=False)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    gate: Mapped[GateReview] = relationship(back_populates="decisions")


class GateAction(Base, TimestampMixin):
    """门评审整改措施 / Action Items。"""

    __tablename__ = "gate_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    gate_id: Mapped[int] = mapped_column(ForeignKey("gate_reviews.id", ondelete="CASCADE"), index=True)
    seq_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    content: Mapped[str] = mapped_column(String(255), nullable=False)
    owner_role: Mapped[str] = mapped_column(String(32), nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_blocker: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="未闭环", nullable=False)
    related_wbs: Mapped[str] = mapped_column(String(16), default="", nullable=False)

    gate: Mapped[GateReview] = relationship(back_populates="actions")


# ============================================================
# 会议与邀请
# ============================================================
class Meeting(Base, TimestampMixin, SoftDeleteMixin):
    """会议（项目周会 / 阶段性会议 / 投产例会）。"""

    __tablename__ = "meetings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    track: Mapped[str] = mapped_column(String(16), default="project", nullable=False, index=True)
    series: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    schedule_text: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    location: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    meeting_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    time_text: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    agenda: Mapped[str] = mapped_column(Text, default="", nullable=False)
    attendee_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attendee_scope: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    state: Mapped[str] = mapped_column(String(16), default="计划中", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    invitations: Mapped[list["Invitation"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan"
    )


class Invitation(Base, TimestampMixin):
    """会议邀请发送记录。"""

    __tablename__ = "invitations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 允许为空：支持「临时会议」直接发邀请，不强制先建会议记录
    meeting_id: Mapped[int | None] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), nullable=True, index=True
    )
    meeting_label: Mapped[str] = mapped_column(String(160), nullable=False)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    recipients: Mapped[str] = mapped_column(Text, nullable=False)
    recipient_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    channel: Mapped[str] = mapped_column(String(32), default="飞书日历", nullable=False)
    sent_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    meeting: Mapped["Meeting | None"] = relationship(back_populates="invitations")


# ============================================================
# 投产线
# ============================================================
class LaunchTask(Base, TimestampMixin, SoftDeleteMixin):
    """投产任务（28 项，WBS L0 / P3 / L4，相对周 W1-W36）。"""

    __tablename__ = "launch_tasks"
    __table_args__ = (
        UniqueConstraint("project_id", "wbs_code", name="uq_launch_project_wbs"),
        Index("ix_launch_project_status", "project_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    wbs_code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    task_name: Mapped[str] = mapped_column(String(160), nullable=False)
    owner_role: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    week_window: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    start_week: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    end_week: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    task_nature: Mapped[str] = mapped_column(String(16), nullable=False)
    priority: Mapped[str] = mapped_column(String(4), nullable=False)
    status: Mapped[str] = mapped_column(String(4), default="红", nullable=False)
    milestone: Mapped[str] = mapped_column(String(32), default="—", nullable=False)
    deviation: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class MilestoneTracker(Base, TimestampMixin):
    """投产里程碑节点台账。"""

    __tablename__ = "milestone_trackers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    icon: Mapped[str] = mapped_column(String(4), default="", nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    window_text: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="未开始", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class ProjectPhaseProgress(Base, TimestampMixin):
    """阶段完成度（看板用）。"""

    __tablename__ = "project_phase_progress"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    phase_label: Mapped[str] = mapped_column(String(64), nullable=False)
    percent: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    color_key: Mapped[str] = mapped_column(String(16), default="brand", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class AlertItem(Base, TimestampMixin):
    """关键路径预警条目。

    由 `AlertScanService` 每日扫描关键节点日期后写入，采用 upsert + 生命周期：
    命中同一 `fingerprint` 则刷新 `last_seen_at`；扫描中不再命中的条目置为
    「已解决」并记录 `resolved_at`（不物理删除，保留可追溯性）。
    """

    __tablename__ = "alert_items"
    __table_args__ = (
        UniqueConstraint("project_id", "fingerprint", name="uq_alert_project_fingerprint"),
        Index("ix_alert_project_status", "project_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    track: Mapped[str] = mapped_column(String(16), default="project", nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    detail: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    # 英文快照：扫描时按同一模板与译文生成，英文界面直接读取；缺失回退中文
    title_en: Mapped[str | None] = mapped_column(String(160), nullable=True)
    detail_en: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # 展示用级别：高 / 中 / 低（历史数据中的「红/黄」由迁移规范化为「高/中」）
    level: Mapped[str] = mapped_column(String(8), default="中", nullable=False)
    severity: Mapped[str] = mapped_column(String(8), default="中", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # ---- 扫描引擎字段 ----
    # 稳定去重键： "{rule_code}:{source_type}:{source_ref}"
    fingerprint: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    rule_code: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    source_type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    source_ref: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 触发该告警的关键节点日期
    node_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # 相对节点日期的天数：负数=已超期 N 天，正数=还有 N 天
    days_delta: Mapped[int | None] = mapped_column(Integer, nullable=True)
    owner_role: Mapped[str | None] = mapped_column(String(16), nullable=True)

    # 生命周期：未处理 / 已忽略 / 已解决
    status: Mapped[str] = mapped_column(String(16), default="未处理", nullable=False)
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)



class AuditLog(Base):
    """关键操作审计（登录、状态变更、门评审提交等）。"""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    request_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)


class ContentTranslation(Base):
    """业务内容的英文译文（键值表）。

    约定：业务表中文原字段仍是唯一事实源，这里只保存 locale='en' 的译文。
    实体用 (entity, entity_id, field) 定位，缺译文时回退中文原值。
    """

    __tablename__ = "content_translations"

    entity: Mapped[str] = mapped_column(String(32), primary_key=True)
    entity_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    field: Mapped[str] = mapped_column(String(64), primary_key=True)
    locale: Mapped[str] = mapped_column(String(8), primary_key=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
