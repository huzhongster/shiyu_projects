"""AI 项目助手：基于真实业务数据的意图识别与检索式问答。

当前为规则+检索实现（零外部依赖、可离线运行）。若要接入大模型，
在 `answer()` 中改为把 `_build_context()` 的检索结果作为 prompt 上下文
调用 LLM 即可，接口契约不变。

双语支持：回答/建议/推荐问题走 app.i18n.messages 模板；任务名、门评审名、
成员姓名等业务内容走 Translator 的当前语言译文。
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.core.errors import ValidationError
from app.i18n import Translator, enum_text, get_locale, msg, tmsg
from app.repositories.repositories import (
    GateRepository, LaunchTaskRepository, MemberRepository, PhaseRepository,
    ProjectRepository, TaskRepository,
)

SUGGESTIONS: dict[str, tuple[str, ...]] = {
    "zh": (
        "哪些任务红色预警？",
        "GR3 门评审还缺什么？",
        "本周有哪些任务到期？",
        "生成本周项目周报",
        "范舒玲负责哪些任务？",
        "投产当前进度如何？",
        "PMS 各阶段对应 APQP 哪些内容？",
    ),
    "en": (
        "Which tasks are red alerts?",
        "What is missing for the GR3 gate review?",
        "Which tasks are due this week?",
        "Generate the weekly project report",
        "What tasks does Shuling Fan own?",
        "What is the current launch progress?",
        "How do PMS phases map to APQP?",
    ),
}


def suggestions(locale: str | None = None) -> list[str]:
    loc = locale or get_locale()
    return list(SUGGESTIONS["en" if loc == "en" else "zh"])


class AssistantService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.tr = Translator(db)
        self.locale = "zh"
        self.tasks = TaskRepository(db)
        self.launch = LaunchTaskRepository(db)
        self.gates = GateRepository(db)
        self.projects = ProjectRepository(db)
        self.phases = PhaseRepository(db)
        self.members = MemberRepository(db)

    # ------------------------------------------------------------ i18n 辅助
    def _m(self, key: str, **params) -> str:
        return msg(key, self.locale, **params)

    def _f(self, entity: str, obj, field: str) -> str:
        raw = getattr(obj, field, "") or ""
        if self.locale != "en":
            return raw
        return self.tr.en_field(entity, getattr(obj, "id", None), field, raw)

    def _e(self, domain: str, value):
        return enum_text(domain, value, self.locale)

    def answer(self, *, project_id: int, question: str, locale: str | None = None) -> dict:
        self.locale = locale or get_locale()
        q = (question or "").strip()
        if not q:
            raise ValidationError(tmsg("assistant.error.empty"))

        intent = self._detect_intent(q)
        handler = getattr(self, f"_handle_{intent}", self._handle_fallback)
        payload = handler(project_id, q)
        payload["intent"] = intent
        payload["question"] = q
        return payload

    # ------------------------------------------------------------ 意图
    def _detect_intent(self, q: str) -> str:
        if re.search(
            r"红|预警|延期|阻塞|风险|red|alert|overdue|delay|blocker|risk|critical",
            q, re.IGNORECASE,
        ):
            return "red_alerts"
        if re.search(
            r"GR\d|门评审|放行|缺口|gate|review|release|gap",
            q, re.IGNORECASE,
        ):
            return "gate_gap"
        if re.search(
            r"周报|汇总|总结|汇报|weekly|report|summary",
            q, re.IGNORECASE,
        ):
            return "weekly_report"
        if re.search(
            r"本周|到期|deadline|派工|派发|\bdue\b|this week|dispatch",
            q, re.IGNORECASE,
        ):
            return "due_tasks"
        if re.search(
            r"负责|责任人|谁|owner|who|responsible|\bowns?\b",
            q, re.IGNORECASE,
        ):
            return "owner_query"
        if re.search(r"阶段|phase|APQP", q, re.IGNORECASE):
            return "phase_info"
        if re.search(r"投产|launch|爬坡|ramp|OEE", q, re.IGNORECASE):
            return "launch_info"
        if re.search(
            r"进度|完成|百分比|KPI|看板|progress|completion|percent|dashboard",
            q, re.IGNORECASE,
        ):
            return "progress"
        return "fallback"

    # ------------------------------------------------------------ 处理
    def _handle_red_alerts(self, project_id: int, q: str) -> dict:
        rows = self.tasks.list(project_id, status="红")
        items = [
            {
                "wbs_code": t.wbs_code,
                "task_name": self._f("task", t, "task_name"),
                "owner_role": t.owner_role,
                "due_date": t.due_date.isoformat() if t.due_date else None,
                "task_nature": self._e("nature", t.task_nature),
                "priority": t.priority,
                "evidence_uploaded": t.evidence_uploaded,
                "approved": t.approved,
                "deviation": t.deviation,
            }
            for t in rows
        ]
        today = date.today()
        overdue = [i for i in items if i["due_date"] and date.fromisoformat(i["due_date"]) < today]
        return {
            "answer": self._m(
                "assistant.answer.redAlerts", n=len(items), overdue=len(overdue)
            ),
            "items": items,
            "suggestion": self._m("assistant.suggestion.redAlerts"),
            "data": {"count": len(items), "overdue": len(overdue)},
        }

    def _handle_gate_gap(self, project_id: int, q: str) -> dict:
        m = re.search(r"GR\s*(\d[A-B]?)", q.upper())
        code = f"GR{m.group(1)}" if m else "GR3"
        gate = self.gates.by_code(project_id, code)
        if gate is None:
            return {"answer": self._m("assistant.answer.gateNotFound", code=code),
                    "items": [],
                    "suggestion": self._m("assistant.suggestion.gateNotFound"),
                    "data": {}}

        open_actions = [a for a in gate.actions if a.status != "闭环"]
        blockers = [a for a in open_actions if a.is_blocker]
        items = [
            {
                "content": self._f("gate_action", a, "content"),
                "owner_role": a.owner_role,
                "due_date": a.due_date.isoformat() if a.due_date else None,
                "status": self._e("gateAction", a.status),
                "is_blocker": a.is_blocker,
                "related_wbs": a.related_wbs,
            }
            for a in sorted(open_actions, key=lambda x: x.seq_no)
        ]
        owners = " / ".join(sorted({b.owner_role for b in blockers}))
        return {
            "answer": self._m(
                "assistant.answer.gateGap",
                code=gate.code,
                name=self._f("gate_review", gate, "name"),
                date=gate.review_date.isoformat() if gate.review_date else "—",
                open=len(open_actions),
                blockers=len(blockers),
            ),
            "items": items,
            "suggestion": (
                self._m("assistant.suggestion.gateBlockers", owners=owners)
                if blockers else self._m("assistant.suggestion.gateNoBlockers")
            ),
            "data": {
                "gate_code": gate.code,
                "status": gate.status,
                "outcome": gate.outcome,
                "open_actions": len(open_actions),
                "blockers": len(blockers),
                "pending_decisions": sum(1 for d in gate.decisions if d.decision == "待决策"),
            },
        }

    def _handle_weekly_report(self, project_id: int, q: str) -> dict:
        p = self.projects.get(project_id)
        counts = self.tasks.status_counts(project_id)
        total = sum(counts.values())
        today = date.today()
        week_start = today - timedelta(days=today.weekday())
        week_end = week_start + timedelta(days=6)
        due = self.tasks.due_between(project_id, week_start, week_end)
        progress = self.projects.progress(project_id)
        phase3 = next((x.percent for x in progress if "Phase 3" in x.phase_label), 0.0)

        items = [
            {
                "wbs_code": t.wbs_code,
                "task_name": self._f("task", t, "task_name"),
                "owner_role": t.owner_role,
                "due_date": t.due_date.isoformat() if t.due_date else None,
                "status": self._e("status", t.status),
            }
            for t in due
        ]
        return {
            "answer": self._m(
                "assistant.answer.weeklyReport",
                start=week_start.isoformat(), end=week_end.isoformat(),
                phase3=phase3, total=total,
                green=counts["绿"], yellow=counts["黄"], red=counts["红"],
                due=len(items),
            ),
            "items": items,
            "suggestion": self._m("assistant.suggestion.weeklyReport"),
            "data": {
                "week_start": week_start.isoformat(),
                "week_end": week_end.isoformat(),
                "project": self._f("project", p, "name") if p else "",
                "phase3_percent": phase3,
                "status": counts,
                "total": total,
                "due_count": len(items),
            },
        }

    def _handle_due_tasks(self, project_id: int, q: str) -> dict:
        today = date.today()
        week_start = today - timedelta(days=today.weekday())
        week_end = week_start + timedelta(days=6)
        rows = self.tasks.due_between(project_id, week_start, week_end)
        items = [
            {
                "wbs_code": t.wbs_code,
                "task_name": self._f("task", t, "task_name"),
                "owner_role": t.owner_role,
                "due_date": t.due_date.isoformat() if t.due_date else None,
                "status": self._e("status", t.status),
                "task_nature": self._e("nature", t.task_nature),
            }
            for t in rows
        ]
        by_owner: dict[str, list[str]] = {}
        for i in items:
            by_owner.setdefault(i["owner_role"], []).append(i["wbs_code"])
        sep = "；" if self.locale != "en" else "; "
        summary_items = sep.join(
            self._m("assistant.suggestion.dueTasksItem", owner=k, n=len(v))
            for k, v in by_owner.items()
        )
        return {
            "answer": self._m(
                "assistant.answer.dueTasks",
                start=week_start.isoformat(), end=week_end.isoformat(), n=len(items),
            ),
            "items": items,
            "suggestion": self._m("assistant.suggestion.dueTasks", items=summary_items),
            "data": {"count": len(items), "by_owner": by_owner},
        }

    def _handle_owner_query(self, project_id: int, q: str) -> dict:
        members = self.members.all()
        q_lower = q.lower()
        hit = None
        for m in members:
            names = [m.name or "", self._f("team_member", m, "name")]
            if any(n and (n in q or n.lower() in q_lower) for n in names):
                hit = m
                break
        if hit is None:
            hit = next(
                (m for m in members if m.role_code and m.role_code in q.upper()), None
            )
        if hit is None:
            return {
                "answer": self._m("assistant.answer.ownerMissing"),
                "items": [],
                "suggestion": "",
                "data": {"members": [
                    {
                        "name": self._f("team_member", m, "name"),
                        "role_code": m.role_code,
                        "title": self._f("team_member", m, "title"),
                    }
                    for m in members
                ]},
            }
        rows = self.tasks.list(project_id, owner_role=hit.role_code)
        items = [
            {
                "wbs_code": t.wbs_code,
                "task_name": self._f("task", t, "task_name"),
                "due_date": t.due_date.isoformat() if t.due_date else None,
                "status": self._e("status", t.status),
                "priority": t.priority,
            }
            for t in rows
        ]
        red = [i for i in items if i["status"] == ("Red" if self.locale == "en" else "红")]
        member_name = self._f("team_member", hit, "name")
        sep = "、" if self.locale != "en" else ", "
        return {
            "answer": self._m(
                "assistant.answer.ownerQuery",
                name=member_name,
                role=hit.role_code,
                title=self._f("team_member", hit, "title"),
                total=len(items),
                red=len(red),
            ),
            "items": items,
            "suggestion": (
                self._m(
                    "assistant.suggestion.ownerRed",
                    wbs=sep.join(i["wbs_code"] for i in red),
                )
                if red else self._m("assistant.suggestion.ownerNone")
            ),
            "data": {
                "member": member_name,
                "role_code": hit.role_code,
                "total": len(items),
                "red": len(red),
            },
        }

    def _handle_phase_info(self, project_id: int, q: str) -> dict:
        phases = self.phases.all()
        items = [
            {
                "phase_code": ph.phase_code,
                "phase_name": self._f("pms_phase", ph, "phase_name"),
                "apqp_phase_name": self._f("pms_phase", ph, "apqp_phase_name"),
                "gate_review": self._f("pms_phase", ph, "gate_review"),
                "commercial_milestone": self._f(
                    "pms_phase", ph, "commercial_milestone"
                ),
                "apqp_tools": self._f("pms_phase", ph, "apqp_tools"),
            }
            for ph in phases
        ]
        return {
            "answer": self._m("assistant.answer.phaseInfo", n=len(items)),
            "items": items,
            "suggestion": self._m("assistant.suggestion.phaseInfo"),
            "data": {"count": len(items)},
        }

    def _handle_launch_info(self, project_id: int, q: str) -> dict:
        p = self.projects.get(project_id)
        counts = self.launch.status_counts(project_id)
        rows = self.launch.list(project_id)
        red = [t for t in rows if t.status == "红"]
        items = [
            {
                "wbs_code": t.wbs_code,
                "task_name": self._f("launch_task", t, "task_name"),
                "owner_role": t.owner_role,
                "week_window": t.week_window,
                "status": self._e("status", t.status),
                "milestone": self._f("launch_task", t, "milestone"),
            }
            for t in red
        ]
        return {
            "answer": self._m(
                "assistant.answer.launchInfo",
                week=p.launch_week if p else 0,
                total_weeks=p.launch_total_weeks if p else 36,
                total=sum(counts.values()),
                green=counts["绿"], yellow=counts["黄"], red=counts["红"],
                oee=p.ramp_oee_target if p else "85%",
            ),
            "items": items,
            "suggestion": self._m(
                "assistant.suggestion.launchInfo", red=len(red)
            ),
            "data": {
                "current_week": p.launch_week if p else 0,
                "total_weeks": p.launch_total_weeks if p else 36,
                "status": counts,
                "oee_target": p.ramp_oee_target if p else "85%",
            },
        }

    def _handle_progress(self, project_id: int, q: str) -> dict:
        counts = self.tasks.status_counts(project_id)
        total = sum(counts.values())
        progress = self.projects.progress(project_id)
        items = [
            {
                "phase_label": self._f("project_phase_progress", x, "phase_label"),
                "percent": x.percent,
                "color_key": x.color_key,
            }
            for x in progress
        ]
        return {
            "answer": self._m(
                "assistant.answer.progress",
                total=total,
                green=counts["绿"], yellow=counts["黄"], red=counts["红"],
                green_pct=round(counts["绿"] / total * 100) if total else 0,
            ),
            "items": items,
            "suggestion": self._m("assistant.suggestion.progress"),
            "data": {"status": counts, "total": total},
        }

    def _handle_fallback(self, project_id: int, q: str) -> dict:
        caps = [
            self._m("assistant.capability.redAlerts"),
            self._m("assistant.capability.gateGap"),
            self._m("assistant.capability.dueTasks"),
            self._m("assistant.capability.weeklyReport"),
            self._m("assistant.capability.ownerQuery"),
            self._m("assistant.capability.phaseInfo"),
            self._m("assistant.capability.launchInfo"),
        ]
        return {
            "answer": self._m("assistant.answer.fallback", q=q),
            "items": [],
            "suggestion": self._m("assistant.suggestion.fallback"),
            "data": {"capabilities": caps},
        }
