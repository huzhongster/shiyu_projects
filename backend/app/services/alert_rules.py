"""告警规则引擎。

设计要点
--------
1. **纯函数**：每条规则都是一个 ``(RuleContext) -> list[AlertCandidate]`` 的纯函数，
   不触碰数据库、不读系统时钟。当前日期由调用方通过 ``RuleContext.today`` 注入，
   因此规则可被单元测试精确控制（把 today 设成任意一天来验证边界）。
2. **稳定指纹**：``fingerprint = "{rule_code}:{source_type}:{source_ref}"``。
   同一业务对象在同一规则下永远得到同一个指纹，供扫描服务做 upsert 去重。
3. **可解释**：每个候选都带 ``node_date``（关键节点日期）与 ``days_delta``
   （相对 today 的天数，负数=已超期），前端可直接展示。

规则分类（对应「未完成 / 已延期 / 未建立 / 待批准 / 即将到期」等告警类型）
-------------------------------------------------------------------------
- 任务线 task      : TASK_OVERDUE / TASK_DUE_SOON / TASK_NO_SCHEDULE
- 交付物 deliverable: DELIVERABLE_OVERDUE
- 门评审 gate      : GATE_OVERDUE / GATE_DUE_SOON / GATE_PENDING_DECISION / GATE_ACTION_OVERDUE
- 商务里程碑 milestone: MILESTONE_OVERDUE / MILESTONE_DUE_SOON / MILESTONE_NOT_STARTED
- 投产线 launch    : LAUNCH_NODE_OVERDUE / LAUNCH_NODE_DUE_SOON
- 项目级 project   : PROJECT_KEYNODE
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

from app.i18n.messages import enum_text, msg

ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

# 完成 / 关闭语义的取值（各实体的终态）
TASK_DONE = "绿"
GATE_CLOSED = "已关闭"
ACTION_CLOSED = "闭环"
MILESTONE_DONE = "已完成"
TRACKER_DONE = "已完成"

SEVERITY_RANK = {"高": 0, "中": 1, "低": 2}


def _tone(days: int | None, locale: str = "zh") -> str:
    """把 days_delta 格式化成人类可读描述（按语言）。"""
    if days is None:
        return ""
    if days < 0:
        return msg("alert.tone.overdue", locale, n=abs(days))
    if days == 0:
        return msg("alert.tone.today", locale)
    return msg("alert.tone.remaining", locale, n=days)


def _bi(key: str, **params: Any) -> tuple[str, str]:
    """返回 (zh, en) 两条模板文案。"""
    return msg(key, "zh", **params), msg(key, "en", **params)


def sev_sort_order(severity: str, days_delta: int | None, tie: int = 0) -> int:
    """排序权重：级别优先，其次越超期越靠前（升序展示）。

    ``days_delta`` 为负表示已超期，因此直接参与累加即可让「超期最多的」排在最前。
    每个级别占据 10000 的区间，不会跨级别串位。
    """
    rank = SEVERITY_RANK.get(severity, 3)
    delta = 0 if days_delta is None else max(-365, min(int(days_delta), 365))
    return rank * 10000 + (delta + 400) * 10 + tie


@dataclass(frozen=True)
class AlertCandidate:
    """扫描命中的一条告警候选（尚未落库）。"""

    rule_code: str
    title: str
    detail: str
    severity: str
    track: str
    source_type: str
    source_ref: str
    node_date: date | None = None
    days_delta: int | None = None
    owner_role: str | None = None
    sort_order: int = 0
    title_en: str = ""
    detail_en: str = ""

    @property
    def fingerprint(self) -> str:
        return f"{self.rule_code}:{self.source_type}:{self.source_ref}"


def make_candidate(
    *,
    rule_code: str,
    title: str,
    detail: str,
    severity: str,
    track: str,
    source_type: str,
    source_ref: str,
    node_date: date | None,
    days_delta: int | None,
    owner_role: str | None = None,
    tie: int = 0,
    title_en: str = "",
    detail_en: str = "",
) -> AlertCandidate:
    return AlertCandidate(
        rule_code=rule_code,
        title=title,
        detail=detail[:255],
        title_en=title_en[:160],
        detail_en=detail_en[:255],
        severity=severity,
        track=track,
        source_type=source_type,
        source_ref=str(source_ref)[:32],
        node_date=node_date,
        days_delta=days_delta,
        owner_role=owner_role,
        sort_order=sev_sort_order(severity, days_delta, tie),
    )


@dataclass
class RuleContext:
    """一次扫描所需的全部只读上下文。"""

    today: date
    due_soon_days: int = 3
    grace_days: int = 0
    project: object | None = None
    tasks: list = field(default_factory=list)
    gates: list = field(default_factory=list)
    deliverables: list = field(default_factory=list)
    milestones: list = field(default_factory=list)
    trackers: list = field(default_factory=list)
    members: list = field(default_factory=list)
    # 英文取词器：(obj, entity, field, fallback) -> str；由扫描服务用 Translator 注入
    en: Callable[[Any, str, str, str], str] | None = None

    def owner_name(self, role_code: str | None) -> str:
        """把角色代码翻译成责任人姓名（找不到时回退为角色代码本身）。"""
        if not role_code:
            return ""
        for m in self.members:
            if getattr(m, "role_code", None) == role_code:
                return getattr(m, "name", "") or role_code
        return role_code

    def en_field(self, obj: Any, entity: str, field: str, fallback: str) -> str:
        if self.en is not None:
            return self.en(obj, entity, field, fallback)
        return fallback

    def owner_name_en(self, role_code: str | None) -> str:
        if not role_code:
            return ""
        for m in self.members:
            if getattr(m, "role_code", None) == role_code:
                raw = getattr(m, "name", "") or role_code
                return self.en_field(m, "team_member", "name", raw)
        return role_code

    def member_name_en(self, code: str | None, fallback: str = "") -> str:
        if not code:
            return fallback
        for m in self.members:
            if getattr(m, "member_code", None) == code:
                raw = getattr(m, "name", "") or fallback or code
                return self.en_field(m, "team_member", "name", raw)
        return fallback or code


# ---------------------------------------------------------------- 工具
def is_overdue(node_date: date | None, ctx: RuleContext) -> int | None:
    """返回 days_delta（负数=超期），超出宽限期才算超期，否则返回 None。"""
    if node_date is None:
        return None
    delta = (node_date - ctx.today).days
    if delta + ctx.grace_days < 0:
        return delta
    return None


def days_to(node_date: date | None, ctx: RuleContext) -> int | None:
    return None if node_date is None else (node_date - ctx.today).days


def extract_iso_date(text: str | None) -> date | None:
    """从「W24 · 2026-12-28」这类文本里抽出 ISO 日期。

    注意：投产线的相对周号 W1-W36 与自然周并非线性对应（W24/W36 实测仅差 3 个自然周），
    因此绝不做「周号换算日期」，只认文本中显式写死的 ISO 日期。
    """
    if not text:
        return None
    m = ISO_DATE_RE.search(text)
    if not m:
        return None
    try:
        return date.fromisoformat(m.group(0))
    except ValueError:
        return None


def _task_done(task) -> bool:
    return getattr(task, "status", None) == TASK_DONE


# ---------------------------------------------------------------- 任务线
def rule_task_overdue(ctx: RuleContext) -> list[AlertCandidate]:
    """任务已延期：截止日期已过（含宽限）且未完成。"""
    out: list[AlertCandidate] = []
    for t in ctx.tasks:
        if _task_done(t):
            continue
        delta = is_overdue(getattr(t, "due_date", None), ctx)
        if delta is None:
            continue
        overdue_days = abs(delta)
        priority = getattr(t, "priority", "") or ""
        severity = "高" if (overdue_days > 7 or priority in ("P0", "高", "A")) else "中"
        t_name_en = ctx.en_field(t, "task", "task_name", t.task_name)
        owner_en = ctx.owner_name_en(t.owner_role)
        out.append(
            make_candidate(
                rule_code="TASK_OVERDUE",
                title=f"任务未完成已延期：{t.task_name}",
                detail=(
                    f"{t.wbs_code} · 责任人 {ctx.owner_name(t.owner_role)} · "
                    f"计划 {t.due_date} · {_tone(delta)}"
                ),
                title_en=msg("alert.TASK_OVERDUE.title", "en", task_name=t_name_en),
                detail_en=msg(
                    "alert.TASK_OVERDUE.detail", "en",
                    wbs=t.wbs_code, owner=owner_en, due=t.due_date,
                    tone=_tone(delta, "en"),
                ),
                severity=severity,
                track="project",
                source_type="task",
                source_ref=t.wbs_code,
                node_date=t.due_date,
                days_delta=delta,
                owner_role=t.owner_role,
            )
        )
    return out


def rule_task_due_soon(ctx: RuleContext) -> list[AlertCandidate]:
    """任务即将到期：节点日落在 due_soon_days 窗口内且未完成。"""
    out: list[AlertCandidate] = []
    for t in ctx.tasks:
        if _task_done(t):
            continue
        delta = days_to(getattr(t, "due_date", None), ctx)
        if delta is None or delta < 0 or delta > ctx.due_soon_days:
            continue
        severity = "中" if delta <= 1 else "低"
        t_name_en = ctx.en_field(t, "task", "task_name", t.task_name)
        out.append(
            make_candidate(
                rule_code="TASK_DUE_SOON",
                title=f"任务即将到期：{t.task_name}",
                detail=(
                    f"{t.wbs_code} · 责任人 {ctx.owner_name(t.owner_role)} · "
                    f"计划 {t.due_date} · {_tone(delta)}"
                ),
                title_en=msg("alert.TASK_DUE_SOON.title", "en", task_name=t_name_en),
                detail_en=msg(
                    "alert.TASK_DUE_SOON.detail", "en",
                    wbs=t.wbs_code, owner=ctx.owner_name_en(t.owner_role),
                    due=t.due_date, tone=_tone(delta, "en"),
                ),
                severity=severity,
                track="project",
                source_type="task",
                source_ref=t.wbs_code,
                node_date=t.due_date,
                days_delta=delta,
                owner_role=t.owner_role,
            )
        )
    return out


def rule_task_no_schedule(ctx: RuleContext) -> list[AlertCandidate]:
    """任务未建立排期：任务缺少计划起止日期。"""
    out: list[AlertCandidate] = []
    for t in ctx.tasks:
        sch = getattr(t, "schedule", None)
        plan_start = getattr(sch, "plan_start", None) if sch else None
        plan_end = getattr(sch, "plan_end", None) if sch else None
        if plan_start and plan_end:
            continue
        t_name_en = ctx.en_field(t, "task", "task_name", t.task_name)
        out.append(
            make_candidate(
                rule_code="TASK_NO_SCHEDULE",
                title=f"任务未建立排期：{t.task_name}",
                detail=f"{t.wbs_code} · 责任人 {ctx.owner_name(t.owner_role)} · 缺少计划起止日期",
                title_en=msg("alert.TASK_NO_SCHEDULE.title", "en", task_name=t_name_en),
                detail_en=msg(
                    "alert.TASK_NO_SCHEDULE.detail", "en",
                    wbs=t.wbs_code, owner=ctx.owner_name_en(t.owner_role),
                ),
                severity="低",
                track="project",
                source_type="task",
                source_ref=t.wbs_code,
                node_date=None,
                days_delta=None,
                owner_role=t.owner_role,
                tie=1,
            )
        )
    return out


# ---------------------------------------------------------------- 交付物
def rule_deliverable_overdue(ctx: RuleContext) -> list[AlertCandidate]:
    """交付物未完成：其归属任务的节点日期已过而交付物仍未完成。

    交付物本身没有日期字段，通过 ``wbs_code`` 关联到任务的关键节点日期。
    若同一 WBS 的任务已由 ``TASK_OVERDUE`` 上报，则此处不再重复上报（同一条关键节点）。
    """
    task_by_wbs = {getattr(t, "wbs_code", ""): t for t in ctx.tasks}
    out: list[AlertCandidate] = []
    for d in ctx.deliverables:
        if getattr(d, "status", "") == "已完成":
            continue
        task = task_by_wbs.get(getattr(d, "wbs_code", ""))
        if task is None:
            continue
        delta = is_overdue(getattr(task, "due_date", None), ctx)
        if delta is None:
            continue
        if not _task_done(task):
            # 任务本身也会触发 TASK_OVERDUE，避免同一节点重复告警
            continue
        d_name_en = ctx.en_field(d, "deliverable", "name", d.name)
        out.append(
            make_candidate(
                rule_code="DELIVERABLE_OVERDUE",
                title=f"交付物未完成：{d.name}",
                detail=(
                    f"{d.wbs_code} · 责任人 {ctx.owner_name(d.owner_role)} · "
                    f"状态 {d.status} · 节点 {task.due_date} · {_tone(delta)}"
                ),
                title_en=msg("alert.DELIVERABLE_OVERDUE.title", "en", name=d_name_en),
                detail_en=msg(
                    "alert.DELIVERABLE_OVERDUE.detail", "en",
                    wbs=d.wbs_code, owner=ctx.owner_name_en(d.owner_role),
                    status=enum_text("deliverable", d.status, "en"),
                    node=task.due_date, tone=_tone(delta, "en"),
                ),
                severity="中",
                track=getattr(d, "track", "project") or "project",
                source_type="deliverable",
                source_ref=f"{getattr(d, 'track', 'project')}-{d.wbs_code}",
                node_date=task.due_date,
                days_delta=delta,
                owner_role=d.owner_role,
            )
        )
    return out


# ---------------------------------------------------------------- 门评审
def rule_gate_overdue(ctx: RuleContext) -> list[AlertCandidate]:
    """门评审已延期：评审日期已过但门仍未关闭。"""
    out: list[AlertCandidate] = []
    for g in ctx.gates:
        if getattr(g, "status", "") == GATE_CLOSED:
            continue
        delta = is_overdue(getattr(g, "review_date", None), ctx)
        if delta is None:
            continue
        g_name_en = ctx.en_field(g, "gate_review", "name", g.name)
        chair_en = ctx.en_field(g, "gate_review", "chair", g.chair)
        out.append(
            make_candidate(
                rule_code="GATE_OVERDUE",
                title=f"门评审已延期未关闭：{g.code} {g.name}",
                detail=(
                    f"{g.code} · 召集人 {g.chair} · 计划评审 {g.review_date} · "
                    f"状态 {g.status} · {_tone(delta)}"
                ),
                title_en=msg(
                    "alert.GATE_OVERDUE.title", "en", code=g.code, name=g_name_en
                ),
                detail_en=msg(
                    "alert.GATE_OVERDUE.detail", "en",
                    code=g.code, chair=chair_en, date=g.review_date,
                    status=enum_text("gate", g.status, "en"),
                    tone=_tone(delta, "en"),
                ),
                severity="高",
                track="project",
                source_type="gate",
                source_ref=g.code,
                node_date=g.review_date,
                days_delta=delta,
                owner_role="PM",
            )
        )
    return out


def rule_gate_due_soon(ctx: RuleContext) -> list[AlertCandidate]:
    """门评审即将到期：评审日临近但仍未启动。"""
    out: list[AlertCandidate] = []
    for g in ctx.gates:
        if getattr(g, "status", "") == GATE_CLOSED:
            continue
        delta = days_to(getattr(g, "review_date", None), ctx)
        if delta is None or delta < 0 or delta > ctx.due_soon_days:
            continue
        g_name_en = ctx.en_field(g, "gate_review", "name", g.name)
        chair_en = ctx.en_field(g, "gate_review", "chair", g.chair)
        out.append(
            make_candidate(
                rule_code="GATE_DUE_SOON",
                title=f"门评审即将召开待准备：{g.code} {g.name}",
                detail=(
                    f"{g.code} · 召集人 {g.chair} · 计划评审 {g.review_date} · "
                    f"状态 {g.status} · {_tone(delta)}"
                ),
                title_en=msg(
                    "alert.GATE_DUE_SOON.title", "en", code=g.code, name=g_name_en
                ),
                detail_en=msg(
                    "alert.GATE_DUE_SOON.detail", "en",
                    code=g.code, chair=chair_en, date=g.review_date,
                    status=enum_text("gate", g.status, "en"),
                    tone=_tone(delta, "en"),
                ),
                severity="中",
                track="project",
                source_type="gate",
                source_ref=g.code,
                node_date=g.review_date,
                days_delta=delta,
                owner_role="PM",
            )
        )
    return out


def rule_gate_pending_decision(ctx: RuleContext) -> list[AlertCandidate]:
    """待批准：评审日已到/已过，委员仍有未投票的决策票。"""
    out: list[AlertCandidate] = []
    for g in ctx.gates:
        if getattr(g, "status", "") == GATE_CLOSED:
            continue
        delta = days_to(getattr(g, "review_date", None), ctx)
        if delta is None or delta > 0:
            continue
        pending = [d for d in getattr(g, "decisions", []) if getattr(d, "decision", "") == "待决策"]
        if not pending:
            continue
        names = "、".join(getattr(d, "member_name", "") for d in pending[:4])
        names_en = ", ".join(
            ctx.member_name_en(
                getattr(d, "member_code", None), getattr(d, "member_name", "")
            )
            for d in pending[:4]
        )
        out.append(
            make_candidate(
                rule_code="GATE_PENDING_DECISION",
                title=f"门评审待批准：{g.code} {len(pending)} 位委员未投票",
                detail=f"{g.code} · 待决策委员：{names} · 计划评审 {g.review_date}",
                title_en=msg(
                    "alert.GATE_PENDING_DECISION.title", "en",
                    code=g.code, n=len(pending),
                ),
                detail_en=msg(
                    "alert.GATE_PENDING_DECISION.detail", "en",
                    code=g.code, names=names_en, date=g.review_date,
                ),
                severity="中",
                track="project",
                source_type="gate",
                source_ref=g.code,
                node_date=g.review_date,
                days_delta=delta,
                owner_role="PM",
                tie=1,
            )
        )
    return out


def rule_gate_action_overdue(ctx: RuleContext) -> list[AlertCandidate]:
    """整改措施已延期：到期未闭环（阻断项升级为高级别）。"""
    out: list[AlertCandidate] = []
    for g in ctx.gates:
        for a in getattr(g, "actions", []):
            if getattr(a, "status", "") == ACTION_CLOSED:
                continue
            delta = is_overdue(getattr(a, "due_date", None), ctx)
            if delta is None:
                continue
            blocker = bool(getattr(a, "is_blocker", False))
            content = getattr(a, "content", "")
            content_en = ctx.en_field(a, "gate_action", "content", content)
            owner_en = ctx.owner_name_en(getattr(a, "owner_role", None))
            title_en = msg(
                "alert.GATE_ACTION_OVERDUE.title_blocker"
                if blocker else "alert.GATE_ACTION_OVERDUE.title",
                "en", content=content_en,
            )
            detail_en = msg(
                "alert.GATE_ACTION_OVERDUE.detail", "en",
                code=g.code, owner=owner_en, due=a.due_date,
                status=enum_text("gateAction", a.status, "en"),
                tone=_tone(delta, "en"),
            ) + (
                msg("alert.GATE_ACTION_OVERDUE.blockerSuffix", "en") if blocker else ""
            )
            out.append(
                make_candidate(
                    rule_code="GATE_ACTION_OVERDUE",
                    title=("阻断项整改超期：" if blocker else "整改措施超期：")
                    + f"{content}",
                    detail=(
                        f"{g.code} · 责任人 {ctx.owner_name(getattr(a, 'owner_role', None))} · "
                        f"截止 {a.due_date} · 状态 {a.status} · {_tone(delta)}"
                        + (" · 阻断项" if blocker else "")
                    ),
                    title_en=title_en,
                    detail_en=detail_en,
                    severity="高" if blocker else "中",
                    track="project",
                    source_type="gate_action",
                    source_ref=f"{g.code}-{getattr(a, 'seq_no', 0)}",
                    node_date=a.due_date,
                    days_delta=delta,
                    owner_role=getattr(a, "owner_role", None),
                )
            )
    return out


# ---------------------------------------------------------------- 商务里程碑
def rule_milestone_overdue(ctx: RuleContext) -> list[AlertCandidate]:
    """商务里程碑已延期：S1-S5 节点日期已过仍未达成。"""
    out: list[AlertCandidate] = []
    for m in ctx.milestones:
        if getattr(m, "status", "") == MILESTONE_DONE:
            continue
        delta = is_overdue(getattr(m, "due_date", None), ctx)
        if delta is None:
            continue
        severity = "高" if getattr(m, "code", "") in ("S1", "S2") else "中"
        m_name_en = ctx.en_field(m, "commercial_milestone", "name", m.name)
        out.append(
            make_candidate(
                rule_code="MILESTONE_OVERDUE",
                title=f"商务里程碑已延期：{m.code} {m.name}",
                detail=(
                    f"{m.code} · 责任人 {ctx.owner_name(m.owner_role)} · "
                    f"节点 {m.due_date} · 状态 {m.status} · {_tone(delta)}"
                ),
                title_en=msg(
                    "alert.MILESTONE_OVERDUE.title", "en", code=m.code, name=m_name_en
                ),
                detail_en=msg(
                    "alert.MILESTONE_OVERDUE.detail", "en",
                    code=m.code, owner=ctx.owner_name_en(m.owner_role),
                    due=m.due_date, status=enum_text("milestone", m.status, "en"),
                    tone=_tone(delta, "en"),
                ),
                severity=severity,
                track="project",
                source_type="milestone",
                source_ref=m.code,
                node_date=m.due_date,
                days_delta=delta,
                owner_role=m.owner_role,
            )
        )
    return out


def rule_milestone_due_soon(ctx: RuleContext) -> list[AlertCandidate]:
    """商务里程碑即将到期：节点日期临近且尚未达成。"""
    out: list[AlertCandidate] = []
    for m in ctx.milestones:
        if getattr(m, "status", "") == MILESTONE_DONE:
            continue
        delta = days_to(getattr(m, "due_date", None), ctx)
        if delta is None or delta < 0 or delta > ctx.due_soon_days:
            continue
        m_name_en = ctx.en_field(m, "commercial_milestone", "name", m.name)
        out.append(
            make_candidate(
                rule_code="MILESTONE_DUE_SOON",
                title=f"商务里程碑即将到期：{m.code} {m.name}",
                detail=(
                    f"{m.code} · 责任人 {ctx.owner_name(m.owner_role)} · "
                    f"节点 {m.due_date} · 状态 {m.status} · {_tone(delta)}"
                ),
                title_en=msg(
                    "alert.MILESTONE_DUE_SOON.title", "en", code=m.code, name=m_name_en
                ),
                detail_en=msg(
                    "alert.MILESTONE_DUE_SOON.detail", "en",
                    code=m.code, owner=ctx.owner_name_en(m.owner_role),
                    due=m.due_date, status=enum_text("milestone", m.status, "en"),
                    tone=_tone(delta, "en"),
                ),
                severity="中",
                track="project",
                source_type="milestone",
                source_ref=m.code,
                node_date=m.due_date,
                days_delta=delta,
                owner_role=m.owner_role,
            )
        )
    return out


def rule_milestone_not_started(ctx: RuleContext) -> list[AlertCandidate]:
    """里程碑未建立/未启动：缺少节点日期，或已进入启动窗口但仍处于「未开始」。

    注意：节点日期已过的不在此处重复上报（那是 ``MILESTONE_OVERDUE`` 的职责），
    避免同一里程碑产生两条告警。
    """
    out: list[AlertCandidate] = []
    for m in ctx.milestones:
        if getattr(m, "status", "") != "未开始":
            continue
        due = getattr(m, "due_date", None)
        m_name_en = ctx.en_field(m, "commercial_milestone", "name", m.name)
        if due is None:
            out.append(
                make_candidate(
                    rule_code="MILESTONE_NOT_STARTED",
                    title=f"里程碑未建立节点日期：{m.code} {m.name}",
                    detail=f"{m.code} · 责任人 {ctx.owner_name(m.owner_role)} · 缺少节点日期",
                    title_en=msg(
                        "alert.MILESTONE_NOT_STARTED.title_nodate", "en",
                        code=m.code, name=m_name_en,
                    ),
                    detail_en=msg(
                        "alert.MILESTONE_NOT_STARTED.detail_nodate", "en",
                        code=m.code, owner=ctx.owner_name_en(m.owner_role),
                    ),
                    severity="低",
                    track="project",
                    source_type="milestone",
                    source_ref=m.code,
                    node_date=None,
                    days_delta=None,
                    owner_role=m.owner_role,
                    tie=2,
                )
            )
            continue
        delta = days_to(due, ctx)
        if delta is None or delta < 0 or delta > 14:
            continue
        out.append(
            make_candidate(
                rule_code="MILESTONE_NOT_STARTED",
                title=f"里程碑未启动：{m.code} {m.name}",
                detail=(
                    f"{m.code} · 责任人 {ctx.owner_name(m.owner_role)} · "
                    f"节点 {due} · 仍未开始 · {_tone(delta)}"
                ),
                title_en=msg(
                    "alert.MILESTONE_NOT_STARTED.title", "en",
                    code=m.code, name=m_name_en,
                ),
                detail_en=msg(
                    "alert.MILESTONE_NOT_STARTED.detail", "en",
                    code=m.code, owner=ctx.owner_name_en(m.owner_role),
                    due=due, tone=_tone(delta, "en"),
                ),
                severity="低",
                track="project",
                source_type="milestone",
                source_ref=m.code,
                node_date=due,
                days_delta=delta,
                owner_role=m.owner_role,
                tie=2,
            )
        )
    return out


# ---------------------------------------------------------------- 投产线
def rule_launch_node_overdue(ctx: RuleContext) -> list[AlertCandidate]:
    """投产节点已延期：节点日期已过但里程碑未完成。"""
    out: list[AlertCandidate] = []
    for tr in ctx.trackers:
        if getattr(tr, "status", "") == TRACKER_DONE:
            continue
        node = extract_iso_date(getattr(tr, "window_text", ""))
        delta = is_overdue(node, ctx)
        if delta is None:
            continue
        tr_name_en = ctx.en_field(tr, "milestone_tracker", "name", tr.name)
        tr_window_en = ctx.en_field(
            tr, "milestone_tracker", "window_text", tr.window_text
        )
        out.append(
            make_candidate(
                rule_code="LAUNCH_NODE_OVERDUE",
                title=f"投产节点已延期：{tr.name}",
                detail=(
                    f"{tr.window_text} · 节点 {node} · 状态 {tr.status} · {_tone(delta)}"
                ),
                title_en=msg(
                    "alert.LAUNCH_NODE_OVERDUE.title", "en", name=tr_name_en
                ),
                detail_en=msg(
                    "alert.LAUNCH_NODE_OVERDUE.detail", "en",
                    window=tr_window_en, node=node,
                    status=enum_text("tracker", tr.status, "en"),
                    tone=_tone(delta, "en"),
                ),
                severity="高",
                track="launch",
                source_type="tracker",
                source_ref=f"T{getattr(tr, 'sort_order', 0)}",
                node_date=node,
                days_delta=delta,
                owner_role="PML",
            )
        )
    return out


def rule_launch_node_due_soon(ctx: RuleContext) -> list[AlertCandidate]:
    """投产节点即将到期：节点日期临近且里程碑未完成。"""
    out: list[AlertCandidate] = []
    for tr in ctx.trackers:
        if getattr(tr, "status", "") == TRACKER_DONE:
            continue
        node = extract_iso_date(getattr(tr, "window_text", ""))
        delta = days_to(node, ctx)
        if delta is None or delta < 0 or delta > ctx.due_soon_days:
            continue
        tr_name_en = ctx.en_field(tr, "milestone_tracker", "name", tr.name)
        tr_window_en = ctx.en_field(
            tr, "milestone_tracker", "window_text", tr.window_text
        )
        out.append(
            make_candidate(
                rule_code="LAUNCH_NODE_DUE_SOON",
                title=f"投产节点即将到期：{tr.name}",
                detail=f"{tr.window_text} · 节点 {node} · 状态 {tr.status} · {_tone(delta)}",
                title_en=msg(
                    "alert.LAUNCH_NODE_DUE_SOON.title", "en", name=tr_name_en
                ),
                detail_en=msg(
                    "alert.LAUNCH_NODE_DUE_SOON.detail", "en",
                    window=tr_window_en, node=node,
                    status=enum_text("tracker", tr.status, "en"),
                    tone=_tone(delta, "en"),
                ),
                severity="中",
                track="launch",
                source_type="tracker",
                source_ref=f"T{getattr(tr, 'sort_order', 0)}",
                node_date=node,
                days_delta=delta,
                owner_role="PML",
            )
        )
    return out


# ---------------------------------------------------------------- 项目级
PROJECT_KEYNODES: tuple[tuple[str, str, str], ...] = (
    ("sop_date", "SOP 量产", "PML"),
    ("ramp_full_date", "产能爬坡满产", "PML"),
)


def rule_project_keynode(ctx: RuleContext) -> list[AlertCandidate]:
    """项目关键节点：SOP / 满产爬坡的节点日期超期或临近。"""
    out: list[AlertCandidate] = []
    p = ctx.project
    if p is None:
        return out
    for attr, label, owner in PROJECT_KEYNODES:
        node: date | None = getattr(p, attr, None)
        if node is None:
            continue
        is_ramp = attr == "ramp_full_date"
        overall = getattr(p, "overall_status", "绿")
        if not is_ramp and overall == "绿":
            continue
        delta = days_to(node, ctx)
        if delta is None:
            continue
        label_en = msg(
            "alert.PROJECT_KEYNODE.label.ramp" if is_ramp else "alert.PROJECT_KEYNODE.label.sop",
            "en",
        )
        detail_en = msg(
            "alert.PROJECT_KEYNODE.detail", "en",
            code=p.project_code, node=node,
            status=enum_text("status", overall, "en"),
            tone=_tone(delta, "en"),
        )
        if delta < -ctx.grace_days:
            out.append(
                make_candidate(
                    rule_code="PROJECT_KEYNODE",
                    title=f"项目关键节点已延期：{label}",
                    detail=(
                        f"{p.project_code} · 计划 {node} · 项目状态 {overall} · {_tone(delta)}"
                    ),
                    title_en=msg(
                        "alert.PROJECT_KEYNODE.title_overdue", "en", label=label_en
                    ),
                    detail_en=detail_en,
                    severity="高",
                    track="project",
                    source_type="project",
                    source_ref=attr,
                    node_date=node,
                    days_delta=delta,
                    owner_role=owner,
                )
            )
        elif delta <= ctx.due_soon_days:
            out.append(
                make_candidate(
                    rule_code="PROJECT_KEYNODE",
                    title=f"项目关键节点临近：{label}",
                    detail=(
                        f"{p.project_code} · 计划 {node} · 项目状态 {overall} · {_tone(delta)}"
                    ),
                    title_en=msg(
                        "alert.PROJECT_KEYNODE.title_soon", "en", label=label_en
                    ),
                    detail_en=detail_en,
                    severity="中",
                    track="project",
                    source_type="project",
                    source_ref=attr,
                    node_date=node,
                    days_delta=delta,
                    owner_role=owner,
                )
            )
    return out


RULES: tuple[Callable[[RuleContext], list[AlertCandidate]], ...] = (
    rule_task_overdue,
    rule_task_due_soon,
    rule_task_no_schedule,
    rule_deliverable_overdue,
    rule_gate_overdue,
    rule_gate_due_soon,
    rule_gate_pending_decision,
    rule_gate_action_overdue,
    rule_milestone_overdue,
    rule_milestone_due_soon,
    rule_milestone_not_started,
    rule_launch_node_overdue,
    rule_launch_node_due_soon,
    rule_project_keynode,
)


RULE_CATALOG: list[dict[str, str]] = [
    {"rule_code": "TASK_OVERDUE", "category": "已延期", "track": "project",
     "label": "任务未完成已延期", "description": "任务截止日期已过且未完成（未上传证据并通过批准）"},
    {"rule_code": "TASK_DUE_SOON", "category": "即将到期", "track": "project",
     "label": "任务即将到期", "description": "任务截止日期临近且未完成（窗口由 alert_due_soon_days 配置）"},
    {"rule_code": "TASK_NO_SCHEDULE", "category": "未建立", "track": "project",
     "label": "任务未建立排期", "description": "任务缺少计划起止日期"},
    {"rule_code": "DELIVERABLE_OVERDUE", "category": "未完成", "track": "project",
     "label": "交付物未完成", "description": "交付物关联任务的节点日期已过但交付物仍未完成"},
    {"rule_code": "GATE_OVERDUE", "category": "已延期", "track": "project",
     "label": "门评审已延期未关闭", "description": "评审日期已过但门评审仍未关闭"},
    {"rule_code": "GATE_DUE_SOON", "category": "即将到期", "track": "project",
     "label": "门评审即将召开", "description": "评审日期临近且门评审未启动"},
    {"rule_code": "GATE_PENDING_DECISION", "category": "待批准", "track": "project",
     "label": "门评审待批准", "description": "评审日已到，仍有委员未投票"},
    {"rule_code": "GATE_ACTION_OVERDUE", "category": "已延期", "track": "project",
     "label": "整改措施超期", "description": "门评审整改措施到期未闭环（阻断项为高级别）"},
    {"rule_code": "MILESTONE_OVERDUE", "category": "已延期", "track": "project",
     "label": "商务里程碑已延期", "description": "S1-S5 节点日期已过仍未达成"},
    {"rule_code": "MILESTONE_DUE_SOON", "category": "即将到期", "track": "project",
     "label": "商务里程碑即将到期", "description": "S1-S5 节点日期临近且尚未达成"},
    {"rule_code": "MILESTONE_NOT_STARTED", "category": "未建立", "track": "project",
     "label": "里程碑未启动", "description": "里程碑处于未开始状态，或缺少节点日期"},
    {"rule_code": "LAUNCH_NODE_OVERDUE", "category": "已延期", "track": "launch",
     "label": "投产节点已延期", "description": "投产里程碑节点日期已过且未完成"},
    {"rule_code": "LAUNCH_NODE_DUE_SOON", "category": "即将到期", "track": "launch",
     "label": "投产节点即将到期", "description": "投产里程碑节点日期临近且未完成"},
    {"rule_code": "PROJECT_KEYNODE", "category": "已延期", "track": "project",
     "label": "项目关键节点风险", "description": "SOP / 满产爬坡节点已超期或临近"},
]
