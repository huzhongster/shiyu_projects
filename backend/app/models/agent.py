"""Agent 市场相关模型（AI 原生能力层）。

七张表分三类：

**目录与配置**

* :class:`AgentCatalog` —— 租户级 Agent 目录。代码里 :mod:`app.agents.registry`
  定义「有哪些 Agent」，本表记录「本租户启用了哪些、参数怎么调」。分开的原因是：
  新增 Agent 不该要求跑迁移，而租户想关掉某个 Agent 也不该改代码。

**运行留痕**

* :class:`AgentRun` —— 一次运行（含 token、耗时、状态、触发来源）；
* :class:`AgentMessage` —— 运行内的消息流水（用户指令 / 模型输出 / 工具调用）；
* :class:`AgentActionLog` —— 真正产生业务副作用的动作台账（派工、下发、关闭）。

**产物**

* :class:`AgentFinding` —— 风险预警条目（可 ACK，按天去重）；
* :class:`AgentSuggestion` —— 建议（派工方案 / 根因假设），需人确认才落地。

**基础数据**

* :class:`EmployeeSkill` —— 员工技能矩阵，是派工 Agent 的核心输入。
  现有 ``employee`` 表只有岗位与工资，没有任何技能/等级字段，因此单开一张表。
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    JSON,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class AgentCatalog(Base, TimestampMixin):
    """租户级 Agent 目录（每租户 × 每 Agent 一行）。

    ``code`` 与 :data:`app.agents.registry.AGENTS` 的键一一对应；``config`` 里放
    该 Agent 的可调参数（如风险预警的「逾期判定天数」），与代码里的默认值合并后生效。
    """

    __tablename__ = "agent_catalog"
    __table_args__ = (
        Index("uq_agent_catalog_tenant_code", "tenant_id", "code", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    #: 分类：RISK / BRIEF / DISPATCH / ROOT_CAUSE / CHAT / EXCEPTION
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    #: 卡片上的副标题
    scene: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1, nullable=False)
    #: 是否纳入主动巡检（只有风险预警这类有心跳的 Agent 才置 1）
    patrol: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    sort_no: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    config: Mapped[dict | None] = mapped_column(JSON)
    last_run_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    run_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class AgentRun(Base, TimestampMixin):
    """一次 Agent 运行的完整留痕。

    ``status``：``RUNNING`` / ``SUCCESS`` / ``FAILED`` / ``CANCELLED`` /
    ``WAITING``（HITL 待确认）/ ``DEGRADED``（规则降级产出，没走大模型）。

    ``thread_id`` 是 LangGraph 的检查点键。同一会话线程的多轮对话共用一个
    ``thread_id``，这样模型能记住上文；一次运行一个 ``run_id``，用于事件流与
    前端断线重连。
    """

    __tablename__ = "agent_run"
    __table_args__ = (
        Index("ix_agent_run_tenant_code_time", "tenant_id", "agent_code", "created_at"),
        Index("ix_agent_run_thread", "tenant_id", "thread_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    agent_code: Mapped[str] = mapped_column(String(32), nullable=False)
    thread_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    #: USER（页面点按钮）/ PATROL（后台巡检）/ SCHEDULE（定时）/ API（开放接口）
    trigger: Mapped[str] = mapped_column(String(16), nullable=False, default="USER")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="RUNNING")
    input: Mapped[dict | None] = mapped_column(JSON)
    output: Mapped[dict | None] = mapped_column(JSON)
    #: 纯文本结论，供列表页直接展示，省得每次解析 ``output``
    summary: Mapped[str | None] = mapped_column(String(500))
    model: Mapped[str | None] = mapped_column(String(128))
    token_in: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    token_out: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    steps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    elapsed_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_code: Mapped[int | None] = mapped_column(Integer)
    error_message: Mapped[str | None] = mapped_column(String(500))
    operator_id: Mapped[int | None] = mapped_column(BigInteger)
    operator_name: Mapped[str | None] = mapped_column(String(64))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class AgentMessage(Base, TimestampMixin):
    """运行内的消息流水（会话回放与调试用）。

    与 LangGraph 检查点**不是**重复存储：检查点是给模型看的（含完整 tool_calls
    结构，体积大、格式随 SDK 版本变），本表是给人和接口看的稳定视图。
    """

    __tablename__ = "agent_message"
    __table_args__ = (
        Index("ix_agent_message_run_seq", "run_id", "seq"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    run_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    thread_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    seq: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    #: user / assistant / tool / system
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="assistant")
    content: Mapped[str | None] = mapped_column(Text)
    tool_name: Mapped[str | None] = mapped_column(String(64))
    payload: Mapped[dict | None] = mapped_column(JSON)


class AgentFinding(Base, TimestampMixin):
    """风险预警条目（风险预警 Agent 的持久化产物）。

    ``finding_key`` 是**业务指纹**（如 ``OVERDUE:task:1234``），配合 ``brief_date``
    做天级去重：同一件事今天被抓到两次只留一条，但明天再次命中会新开一条，
    这样才能统计「连续 N 天未处理」。
    """

    __tablename__ = "agent_finding"
    __table_args__ = (
        Index(
            "uq_agent_finding_key",
            "tenant_id", "agent_code", "finding_key", "brief_date",
            unique=True,
        ),
        Index("ix_agent_finding_open", "tenant_id", "status", "level", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    agent_code: Mapped[str] = mapped_column(String(32), nullable=False, default="risk_patrol")
    run_id: Mapped[int | None] = mapped_column(BigInteger)
    brief_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    finding_key: Mapped[str] = mapped_column(String(128), nullable=False)
    #: HIGH / MEDIUM / LOW
    level: Mapped[str] = mapped_column(String(8), nullable=False, default="MEDIUM")
    #: OVERDUE / LACK_MATERIAL / DEFECT_SPIKE / CAPACITY_BOTTLENECK / STALE_TASK / OTHER
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="OTHER")
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    detail: Mapped[str | None] = mapped_column(Text)
    entity_type: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[int | None] = mapped_column(BigInteger)
    entity_no: Mapped[str | None] = mapped_column(String(64))
    #: 命中的指标值，如 ``{"overdueDays": 3, "planQty": 500}``
    metrics: Mapped[dict | None] = mapped_column(JSON)
    #: 证据链（命中了哪条规则、关联了哪些单据），复盘时靠它
    evidence: Mapped[dict | None] = mapped_column(JSON)
    #: OPEN / ACK / CLOSED / IGNORED
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="OPEN")
    handled_by: Mapped[int | None] = mapped_column(BigInteger)
    handled_name: Mapped[str | None] = mapped_column(String(64))
    handled_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    handled_note: Mapped[str | None] = mapped_column(String(255))


class AgentSuggestion(Base, TimestampMixin):
    """Agent 给出的建议（派工方案 / 根因假设 / 异常流转），需人确认。

    ``kind``：``DISPATCH``（派工）/ ``ROOT_CAUSE``（根因）/ ``EXCEPTION_ROUTE``
    （异常流转对象）。``payload`` 保存结构化方案，前端按 ``kind`` 渲染不同的卡片。
    """

    __tablename__ = "agent_suggestion"
    __table_args__ = (
        Index("ix_agent_suggestion_pending", "tenant_id", "status", "kind", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    agent_code: Mapped[str] = mapped_column(String(32), nullable=False)
    run_id: Mapped[int | None] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(24), nullable=False, default="DISPATCH")
    #: PENDING / ACCEPTED / REJECTED / EXPIRED
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    summary: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict | None] = mapped_column(JSON)
    #: 0~1 的置信度，前端画进度条
    confidence: Mapped[float | None] = mapped_column(Float)
    #: 关联的业务对象（工单 / 任务 / 异常单）
    ref_type: Mapped[str | None] = mapped_column(String(32))
    ref_id: Mapped[int | None] = mapped_column(BigInteger)
    ref_no: Mapped[str | None] = mapped_column(String(64))
    decided_by: Mapped[int | None] = mapped_column(BigInteger)
    decided_name: Mapped[str | None] = mapped_column(String(64))
    decided_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    decided_note: Mapped[str | None] = mapped_column(String(255))


class AgentActionLog(Base, TimestampMixin):
    """Agent 触发的业务动作台账（只增不改）。

    每一次真正改了业务数据的动作都必须留痕：谁批准的、Agent 建议了什么、
    最终执行结果是什么。``idempotency_key`` 保证「用户连点两次确认」只落一次。
    """

    __tablename__ = "agent_action_log"
    __table_args__ = (
        Index("ix_agent_action_log_lookup", "tenant_id", "agent_code", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    run_id: Mapped[int | None] = mapped_column(BigInteger)
    agent_code: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    #: 动作名，与工具名一致，如 ``dispatch_task`` / ``apply_dispatch_plan``
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[int | None] = mapped_column(BigInteger)
    payload: Mapped[dict | None] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON)
    ok: Mapped[int] = mapped_column(SmallInteger, default=1, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    operator_id: Mapped[int | None] = mapped_column(BigInteger)
    operator_name: Mapped[str | None] = mapped_column(String(64))


class EmployeeSkill(Base, TimestampMixin):
    """员工技能矩阵（派工 Agent 的核心输入）。

    ``level``：1 入门 / 2 熟练 / 3 精通 / 4 带徒 / 5 专家。派工打分时按
    「工序要求等级 ≤ 员工等级」做硬过滤，再按 ``level`` 与熟练度排序。

    ``(tenant_id, employee_id, process_id)`` 唯一：一个员工对一道工序只有一条记录。
    """

    __tablename__ = "employee_skill"
    __table_args__ = (
        Index("uq_employee_skill", "tenant_id", "employee_id", "process_id", unique=True),
        Index("ix_employee_skill_process", "tenant_id", "process_id", "level"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    employee_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    process_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    level: Mapped[int] = mapped_column(SmallInteger, default=2, nullable=False)
    #: 该工序上的单位工时效率系数（1.0 = 标准），用于派工时的完工时间预估
    efficiency: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    cert_no: Mapped[str | None] = mapped_column(String(64))
    cert_date: Mapped[dt.date | None] = mapped_column(Date)
    expire_date: Mapped[dt.date | None] = mapped_column(Date)
    remark: Mapped[str | None] = mapped_column(String(255))


__all__ = [
    "AgentCatalog",
    "AgentRun",
    "AgentMessage",
    "AgentFinding",
    "AgentSuggestion",
    "AgentActionLog",
    "EmployeeSkill",
]
