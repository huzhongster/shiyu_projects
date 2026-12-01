"""安灯异常（MF-055~059）。

一条安灯单从"一键上报"开始，按 ``L1/L2/L3`` 分级套用 SLA：
上报 → 接单（ACK）→ 处理（HANDLING）→ 解决（RESOLVED）→ 关闭（CLOSED）。
超时未响应由 ``andon_service.escalate_scan`` 自动升级并通知责任角色。

``AndonSlaRule`` 让每种异常类型 + 等级可以配置响应/解决时长，未配置时回落到
``settings.andon_sla_default_minutes``。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, Base, SimpleModel, TimestampMixin


class AndonCall(AuditModel):
    """安灯异常单。"""

    __tablename__ = "andon_call"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    andon_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: MATERIAL / EQUIPMENT / QUALITY / DRAWING / PROCESS / OTHER
    type: Mapped[str] = mapped_column(String(16), default="MATERIAL", index=True)
    title: Mapped[str | None] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    #: L1（班组可解决）/ L2（车间）/ L3（厂级）
    level: Mapped[str] = mapped_column(String(8), default="L1", index=True)
    #: OPEN / ACK / HANDLING / RESOLVED / CLOSED / CANCELLED
    status: Mapped[str] = mapped_column(String(20), default="OPEN", index=True)
    wo_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    wo_no: Mapped[str | None] = mapped_column(String(64))
    task_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    process_id: Mapped[int | None] = mapped_column(BigInteger)
    process_name: Mapped[str | None] = mapped_column(String(128))
    device_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    device_name: Mapped[str | None] = mapped_column(String(128))
    team_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    team_name: Mapped[str | None] = mapped_column(String(100))
    dept_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    dept_name: Mapped[str | None] = mapped_column(String(100))
    reporter_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    reporter_name: Mapped[str | None] = mapped_column(String(50))
    reported_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.now, index=True)
    #: SLA 截止时间（上报时按规则写入）
    response_due_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    resolve_due_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    acked_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    handled_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    resolved_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    handler_id: Mapped[int | None] = mapped_column(BigInteger)
    handler_name: Mapped[str | None] = mapped_column(String(50))
    escalated: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    escalated_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    escalate_to: Mapped[str | None] = mapped_column(String(64))
    #: 是否停线（MF-057 看板"已停线工位"）
    is_line_stop: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    line_stop_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    line_resume_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    root_cause: Mapped[str | None] = mapped_column(Text)
    solution: Mapped[str | None] = mapped_column(Text)
    #: 停机时长（分钟，RESOLVE 时写入，用于 MF-059 停机统计）
    downtime_minutes: Mapped[int] = mapped_column(Integer, default=0)
    affect_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    #: 图片清单（复用 /files 上传，存 name 列表）
    photos: Mapped[list | None] = mapped_column(JSON)
    #: 5M1E 原因归属（MAN/MACHINE/MATERIAL/METHOD/MEASUREMENT/ENVIRONMENT）。
    #: 与 ``type`` 正交：``type`` 决定谁来处置，本字段只做统计与责任人匹配。
    category_5m1e: Mapped[str | None] = mapped_column(String(16), index=True)
    #: 工位（口语里的"三号机台/二号工位"）
    workstation: Mapped[str | None] = mapped_column(String(64))
    #: 命中的知识库条目 id（售后知识复用，不新建知识表）
    knowledge_ids: Mapped[list | None] = mapped_column(JSON)
    #: 症状关键词（规则层抽取，供检索与聚类）
    symptom_keywords: Mapped[list | None] = mapped_column(JSON)
    #: 来源语音记录 id（语音报异常时回填，便于追溯原始转写）
    voice_log_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    #: 自动匹配到的责任人（首响人）
    assignee_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    assignee_name: Mapped[str | None] = mapped_column(String(50))
    note: Mapped[str | None] = mapped_column(Text)


class AndonAction(Base, TimestampMixin):
    """安灯处理动作留痕（状态流转 + 备注）。"""

    __tablename__ = "andon_action"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    andon_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    #: REPORT / ACK / HANDLE / TRANSFER / RESOLVE / CLOSE / CANCEL / REOPEN / ESCALATE
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    user_id: Mapped[int | None] = mapped_column(BigInteger)
    user_name: Mapped[str | None] = mapped_column(String(50))
    note: Mapped[str | None] = mapped_column(String(500))


class AndonSlaRule(SimpleModel):
    """安灯 SLA 规则（按类型 + 等级）。"""

    __tablename__ = "andon_sla_rule"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: 异常类型（MATERIAL/EQUIPMENT/...），``*`` 表示通配
    type: Mapped[str] = mapped_column(String(16), default="*", index=True)
    level: Mapped[str] = mapped_column(String(8), default="L1", index=True)
    #: 响应时限（分钟）：超过则升级
    response_minutes: Mapped[int] = mapped_column(Integer, default=30)
    #: 解决时限（分钟）：超过则标记逾期
    resolve_minutes: Mapped[int] = mapped_column(Integer, default=120)
    #: 升级通知角色编码（R1~R6）
    escalate_role: Mapped[str | None] = mapped_column(String(16))
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class AnomalyAssignRule(SimpleModel):
    """异常责任人匹配规则（语音报异常 / 安灯自动派单）。

    按 ``category_5m1e``（可选再叠加 ``process_id`` / ``device_id`` / ``team_id``）
    匹配，``priority`` 小者优先；均未命中时依次回落到 ``andon_sla_rule.escalate_role``
    与 ``settings.andon_escalate_role``。

    ``assignee_source`` 决定"人到哪找"：
    ``DEVICE_OWNER``（设备责任人）/ ``TEAM_LEADER``（班组长）/
    ``WAREHOUSE_MANAGER``（仓管）/ ``DEPT_LEADER``（部门负责人）/ ``ROLE``（角色成员）。
    """

    __tablename__ = "anomaly_assign_rule"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: 规则名（配置页展示）
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    #: 5M1E 分类；``*`` 表示兜底
    category_5m1e: Mapped[str] = mapped_column(String(16), default="*", index=True)
    process_id: Mapped[int | None] = mapped_column(BigInteger)
    device_id: Mapped[int | None] = mapped_column(BigInteger)
    team_id: Mapped[int | None] = mapped_column(BigInteger)
    #: DEVICE_OWNER / TEAM_LEADER / WAREHOUSE_MANAGER / DEPT_LEADER / ROLE
    assignee_source: Mapped[str] = mapped_column(String(24), default="ROLE")
    #: ``assignee_source=ROLE`` 时生效（R1~R6）
    assignee_role: Mapped[str | None] = mapped_column(String(16))
    #: 直接指定的人（优先级最高，配置了就不再走 source 推导）
    assignee_id: Mapped[int | None] = mapped_column(BigInteger)
    priority: Mapped[int] = mapped_column(Integer, default=100, index=True)
    notify_channel: Mapped[str] = mapped_column(String(32), default="INBOX")
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1, index=True)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


__all__ = ["AndonCall", "AndonAction", "AndonSlaRule", "AnomalyAssignRule"]

