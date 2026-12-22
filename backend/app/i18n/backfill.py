"""把 content_en.py 的英文译文回填到 content_translations（幂等）。

用法（在 backend 目录下）：
    python -m app.i18n.backfill
    python -m app.i18n.backfill --no-alerts   # 只回填实体译文，不重扫告警
"""
from __future__ import annotations

import argparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    AlertItem, CommercialMilestone, ContentTranslation, Deliverable, GateAction,
    GateDecision, GateReview, Invitation, LaunchTask, Meeting, MilestoneTracker,
    PmsPhase, Project, ProjectPhaseProgress, Role, Task, TeamMember, User,
)
from app.i18n.content_en import catalog


def _rows_with_key(db: Session, entity: str) -> list[tuple[int, str, object]]:
    """返回 (id, business_key, row) 列表，键的构造与 content_en.py 一致。"""
    if entity == "project":
        rows = db.scalars(select(Project)).all()
        return [(r.id, r.project_code, r) for r in rows]
    if entity == "pms_phase":
        rows = db.scalars(select(PmsPhase)).all()
        return [(r.id, r.phase_code, r) for r in rows]
    if entity == "role":
        rows = db.scalars(select(Role)).all()
        return [(r.id, r.role_code, r) for r in rows]
    if entity == "team_member":
        rows = db.scalars(select(TeamMember)).all()
        return [(r.id, r.member_code, r) for r in rows]
    if entity == "user":
        rows = db.scalars(select(User)).all()
        return [(r.id, r.username, r) for r in rows]
    if entity == "commercial_milestone":
        rows = db.scalars(select(CommercialMilestone)).all()
        return [(r.id, r.code, r) for r in rows]
    if entity == "milestone_tracker":
        rows = db.scalars(select(MilestoneTracker)).all()
        return [(r.id, r.name, r) for r in rows]
    if entity == "project_phase_progress":
        rows = db.scalars(select(ProjectPhaseProgress)).all()
        return [(r.id, r.phase_label, r) for r in rows]
    if entity == "task":
        rows = db.scalars(select(Task)).all()
        return [(r.id, r.wbs_code, r) for r in rows]
    if entity == "launch_task":
        rows = db.scalars(select(LaunchTask)).all()
        return [(r.id, r.wbs_code, r) for r in rows]
    if entity == "deliverable":
        rows = db.scalars(select(Deliverable)).all()
        return [(r.id, f"{r.track}:{r.wbs_code}", r) for r in rows]
    if entity == "gate_review":
        rows = db.scalars(select(GateReview)).all()
        return [(r.id, r.code, r) for r in rows]
    if entity == "gate_action":
        rows = db.scalars(select(GateAction)).all()
        gate_codes = {
            g.id: g.code for g in db.scalars(select(GateReview)).all()
        }
        return [(r.id, f"{gate_codes.get(r.gate_id, '')}:{r.seq_no}", r) for r in rows]
    if entity == "gate_decision":
        rows = db.scalars(select(GateDecision)).all()
        gate_codes = {
            g.id: g.code for g in db.scalars(select(GateReview)).all()
        }
        return [
            (r.id, f"{gate_codes.get(r.gate_id, '')}:{r.member_code}", r) for r in rows
        ]
    if entity == "meeting":
        rows = db.scalars(select(Meeting)).all()
        return [(r.id, f"{r.track}:{r.title}", r) for r in rows]
    if entity == "invitation":
        rows = db.scalars(select(Invitation)).all()
        return [(r.id, r.meeting_label, r) for r in rows]
    return []


def seed_translations(db: Session, *, overwrite: bool = False) -> int:
    """幂等补齐英文译文，返回本次写入/更新的字段数。

    默认只补缺失项，不覆盖已有译文（避免启动时冲掉用户在英文界面改过的内容）；
    ``overwrite=True`` 时用 content_en.py 目录强制刷新（目录更新后的维护用）。
    """
    data = catalog()
    count = 0
    existing = {
        (r.entity, r.entity_id, r.field): r
        for r in db.scalars(
            select(ContentTranslation).where(ContentTranslation.locale == "en")
        ).all()
    }
    for entity, entries in data.items():
        for row_id, key, row in _rows_with_key(db, entity):
            fields = entries.get(key)
            if not fields:
                continue
            for field, text in fields.items():
                if not hasattr(row, field):
                    continue
                cache_key = (entity, row_id, field)
                obj = existing.get(cache_key)
                if obj is None:
                    obj = ContentTranslation(
                        entity=entity, entity_id=row_id, field=field, locale="en", text=text
                    )
                    db.add(obj)
                    existing[cache_key] = obj
                    count += 1
                    continue
                elif overwrite and obj.text != text:
                    obj.text = text
                    count += 1
                    continue
                elif not overwrite:
                    continue
    db.flush()
    return count


def _tone_en(days: int | None) -> str:
    from app.i18n.messages import msg

    if days is None:
        return ""
    if days < 0:
        return msg("alert.tone.overdue", "en", n=abs(days))
    if days == 0:
        return msg("alert.tone.today", "en")
    return msg("alert.tone.remaining", "en", n=days)


def _alert_en_texts(db: Session, tr, row: AlertItem) -> tuple[str, str]:
    """按 rule_code 与 source_ref 重建英文标题/详情（用于已解决等未在最近扫描命中的存量告警）。"""
    from app.i18n.messages import enum_text, msg

    def owner_en(role_code: str | None) -> str:
        if not role_code:
            return ""
        member = db.scalar(
            select(TeamMember).where(TeamMember.role_code == role_code).limit(1)
        )
        if member is None:
            return role_code
        return tr.en_field("team_member", member.id, "name", member.name)

    code = row.rule_code or ""
    tone = _tone_en(row.days_delta)
    if code in ("TASK_OVERDUE", "TASK_DUE_SOON", "TASK_NO_SCHEDULE"):
        task = db.scalar(
            select(Task).where(
                Task.project_id == row.project_id, Task.wbs_code == row.source_ref
            )
        )
        name_en = (
            tr.en_field("task", task.id, "task_name", task.task_name)
            if task else (row.source_ref or "")
        )
        if code == "TASK_NO_SCHEDULE":
            return (
                msg("alert.TASK_NO_SCHEDULE.title", "en", task_name=name_en),
                msg("alert.TASK_NO_SCHEDULE.detail", "en",
                    wbs=row.source_ref, owner=owner_en(row.owner_role)),
            )
        title = msg(f"alert.{code}.title", "en", task_name=name_en)
        detail = msg(
            f"alert.{code}.detail", "en",
            wbs=row.source_ref, owner=owner_en(row.owner_role),
            due=row.node_date, tone=tone,
        )
        return title, detail
    if code == "DELIVERABLE_OVERDUE":
        ref = row.source_ref or ""
        track, _, wbs = ref.partition("-")
        d = db.scalar(
            select(Deliverable).where(
                Deliverable.project_id == row.project_id,
                Deliverable.track == (track or "project"),
                Deliverable.wbs_code == wbs,
                Deliverable.is_deleted.is_(False),
            ).limit(1)
        )
        name_en = tr.en_field("deliverable", d.id, "name", d.name) if d else ref
        status = d.status if d else "红"
        return (
            msg("alert.DELIVERABLE_OVERDUE.title", "en", name=name_en),
            msg(
                "alert.DELIVERABLE_OVERDUE.detail", "en",
                wbs=wbs, owner=owner_en(row.owner_role),
                status=enum_text("deliverable", status, "en"),
                node=row.node_date, tone=tone,
            ),
        )
    if code in ("GATE_OVERDUE", "GATE_DUE_SOON", "GATE_PENDING_DECISION"):
        gate = db.scalar(
            select(GateReview).where(
                GateReview.project_id == row.project_id, GateReview.code == row.source_ref
            )
        )
        if gate is None:
            return row.title_en or row.title, row.detail_en or row.detail
        name_en = tr.en_field("gate_review", gate.id, "name", gate.name)
        chair_en = tr.en_field("gate_review", gate.id, "chair", gate.chair)
        if code == "GATE_PENDING_DECISION":
            decisions = db.scalars(
                select(GateDecision).where(
                    GateDecision.gate_id == gate.id, GateDecision.decision == "待决策"
                )
            ).all()
            names = []
            for d in decisions[:4]:
                member = db.scalar(
                    select(TeamMember).where(TeamMember.member_code == d.member_code)
                )
                names.append(
                    tr.en_field("team_member", member.id, "name", member.name)
                    if member else d.member_name
                )
            return (
                msg("alert.GATE_PENDING_DECISION.title", "en",
                    code=gate.code, n=len(decisions)),
                msg("alert.GATE_PENDING_DECISION.detail", "en",
                    code=gate.code, names=", ".join(names), date=row.node_date),
            )
        return (
            msg(f"alert.{code}.title", "en", code=gate.code, name=name_en),
            msg(
                f"alert.{code}.detail", "en",
                code=gate.code, chair=chair_en, date=row.node_date,
                status=enum_text("gate", gate.status, "en"), tone=tone,
            ),
        )
    if code == "GATE_ACTION_OVERDUE":
        ref = row.source_ref or ""
        gate_code, _, seq = ref.rpartition("-")
        gate = db.scalar(
            select(GateReview).where(
                GateReview.project_id == row.project_id, GateReview.code == gate_code
            )
        )
        action = None
        if gate is not None:
            action = db.scalar(
                select(GateAction).where(
                    GateAction.gate_id == gate.id, GateAction.seq_no == int(seq or 0)
                )
            )
        content = tr.en_field("gate_action", action.id, "content", action.content) if action else ref
        blocker = bool(action.is_blocker) if action else "阻断项" in row.title
        status = action.status if action else "未闭环"
        title_key = (
            "alert.GATE_ACTION_OVERDUE.title_blocker"
            if blocker else "alert.GATE_ACTION_OVERDUE.title"
        )
        detail = msg(
            "alert.GATE_ACTION_OVERDUE.detail", "en",
            code=gate_code, owner=owner_en(row.owner_role), due=row.node_date,
            status=enum_text("gateAction", status, "en"), tone=tone,
        )
        if blocker:
            detail += msg("alert.GATE_ACTION_OVERDUE.blockerSuffix", "en")
        return msg(title_key, "en", content=content), detail
    if code in ("MILESTONE_OVERDUE", "MILESTONE_DUE_SOON", "MILESTONE_NOT_STARTED"):
        m = db.scalar(
            select(CommercialMilestone).where(
                CommercialMilestone.project_id == row.project_id,
                CommercialMilestone.code == row.source_ref,
            )
        )
        if m is None:
            return row.title_en or row.title, row.detail_en or row.detail
        name_en = tr.en_field("commercial_milestone", m.id, "name", m.name)
        if code == "MILESTONE_NOT_STARTED" and row.node_date is None:
            return (
                msg("alert.MILESTONE_NOT_STARTED.title_nodate", "en",
                    code=m.code, name=name_en),
                msg("alert.MILESTONE_NOT_STARTED.detail_nodate", "en",
                    code=m.code, owner=owner_en(m.owner_role)),
            )
        if code == "MILESTONE_NOT_STARTED":
            return (
                msg("alert.MILESTONE_NOT_STARTED.title", "en",
                    code=m.code, name=name_en),
                msg("alert.MILESTONE_NOT_STARTED.detail", "en",
                    code=m.code, owner=owner_en(m.owner_role), due=row.node_date,
                    tone=tone),
            )
        return (
            msg(f"alert.{code}.title", "en", code=m.code, name=name_en),
            msg(
                f"alert.{code}.detail", "en",
                code=m.code, owner=owner_en(m.owner_role), due=row.node_date,
                status=enum_text("milestone", m.status, "en"), tone=tone,
            ),
        )
    if code in ("LAUNCH_NODE_OVERDUE", "LAUNCH_NODE_DUE_SOON"):
        try:
            sort_no = int((row.source_ref or "T0")[1:])
        except ValueError:
            sort_no = 0
        trk = db.scalar(
            select(MilestoneTracker).where(
                MilestoneTracker.project_id == row.project_id,
                MilestoneTracker.sort_order == sort_no,
            )
        )
        if trk is None:
            return row.title_en or row.title, row.detail_en or row.detail
        name_en = tr.en_field("milestone_tracker", trk.id, "name", trk.name)
        window_en = tr.en_field(
            "milestone_tracker", trk.id, "window_text", trk.window_text
        )
        return (
            msg(f"alert.{code}.title", "en", name=name_en),
            msg(
                f"alert.{code}.detail", "en",
                window=window_en, node=row.node_date,
                status=enum_text("tracker", trk.status, "en"), tone=tone,
            ),
        )
    if code == "PROJECT_KEYNODE":
        project = db.scalar(select(Project).where(Project.id == row.project_id))
        is_ramp = row.source_ref == "ramp_full_date"
        label_en = msg(
            "alert.PROJECT_KEYNODE.label.ramp" if is_ramp else "alert.PROJECT_KEYNODE.label.sop",
            "en",
        )
        overdue = row.days_delta is not None and row.days_delta < 0
        title_key = (
            "alert.PROJECT_KEYNODE.title_overdue" if overdue
            else "alert.PROJECT_KEYNODE.title_soon"
        )
        status = project.overall_status if project else row.owner_role or ""
        return (
            msg(title_key, "en", label=label_en),
            msg(
                "alert.PROJECT_KEYNODE.detail", "en",
                code=project.project_code if project else row.source_ref,
                node=row.node_date,
                status=enum_text("status", status, "en"), tone=tone,
            ),
        )
    return row.title_en or row.title, row.detail_en or row.detail


def backfill_missing_alert_texts(db: Session) -> int:
    """为缺少英文快照的告警（主要是历史已解决项）补齐 title_en / detail_en。"""
    from app.i18n.translator import Translator

    tr = Translator(db)
    rows = db.scalars(
        select(AlertItem).where(AlertItem.title_en.is_(None))
    ).all()
    count = 0
    for row in rows:
        try:
            title_en, detail_en = _alert_en_texts(db, tr, row)
        except Exception:  # noqa: BLE001 单条回填失败不影响整体
            continue
        row.title_en = title_en[:160] if title_en else None
        row.detail_en = detail_en[:255] if detail_en else None
        count += 1
    db.flush()
    return count


def backfill_alerts(db: Session) -> int:
    """回填完成后重扫一次告警，让存量告警写入英文标题/详情。"""
    from app.services.alert_service import AlertScanService

    db.commit()
    result = AlertScanService(db).scan(actor="i18n_backfill")
    return result.total_active


def run(refresh_alerts: bool = True, *, overwrite: bool = False) -> int:
    from app.db.session import Base, engine, run_additive_migrations, session_scope

    run_additive_migrations()
    Base.metadata.create_all(bind=engine)
    db = session_scope()
    try:
        count = seed_translations(db, overwrite=overwrite)
        db.commit()
        if refresh_alerts:
            backfill_alerts(db)
            filled = backfill_missing_alert_texts(db)
            db.commit()
            print(f"[i18n] backfilled alert en snapshots: {filled}")
        print(f"[i18n] content_translations upserted fields: {count}")
        return count
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill English content translations")
    parser.add_argument(
        "--no-alerts", action="store_true", help="Skip alert rescan/backfill"
    )
    parser.add_argument(
        "--overwrite", action="store_true",
        help="Refresh existing translations from content_en.py (default: fill missing only)",
    )
    args = parser.parse_args()
    run(refresh_alerts=not args.no_alerts, overwrite=args.overwrite)


if __name__ == "__main__":
    main()
