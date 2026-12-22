"""门评审服务：委员决策提交、汇总归档、整改措施闭环。"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy.orm import Session

from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.i18n import tmsg
from app.i18n import Translator, get_locale
from app.repositories.repositories import AuditRepository, GateRepository, MemberRepository
from app.realtime.broker import broker

DECISION_OPTIONS = ("Go", "Conditional Go", "No-Go")
PENDING = "待决策"


class GateService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.tr = Translator(db)
        self.gates = GateRepository(db)
        self.audit = AuditRepository(db)

    # ------------------------------------------------------------- 查询
    def list_gates(self, project_id: int) -> list[dict]:
        return [self._serialize(g) for g in self.gates.list(project_id)]

    def get_gate(self, gate_id: int) -> dict:
        gate = self.gates.get(gate_id)
        if gate is None:
            raise NotFoundError(tmsg("error.notFound.gate"))
        return self._serialize(gate)

    def get_by_code(self, project_id: int, code: str) -> dict:
        gate = self.gates.by_code(project_id, code)
        if gate is None:
            raise NotFoundError(tmsg("error.notFound.gateCode", code=code))
        return self._serialize(gate)

    # ------------------------------------------------------------- 决策
    def submit_decision(
        self, *, gate_id: int, member_code: str, decision: str, comments: str,
        operator: str, role_code: str,
    ) -> dict:
        gate = self.gates.get(gate_id)
        if gate is None:
            raise NotFoundError(tmsg("error.notFound.gate"))
        if gate.status in ("已关闭",):
            raise ConflictError(tmsg("error.validation.gateClosed", code=gate.code))
        if decision not in DECISION_OPTIONS:
            raise ValidationError(
                tmsg("error.validation.decisionOption", values=DECISION_OPTIONS), details={"got": decision}
            )

        row = self.gates.decision(gate_id, member_code)
        if row is None:
            raise NotFoundError(tmsg("error.notFound.member", code=member_code))

        # PMC 只能提交自己的票；PM/ADMIN 可代提交
        from app.api.deps import has_permission

        if not has_permission(role_code, "gate:decision:any"):
            if not has_permission(role_code, "gate:decision:own"):
                raise ForbiddenError(tmsg("error.validation.gateDecisionForbidden", role=role_code))

        row.decision = decision
        if comments and get_locale() == "en":
            self.tr.set_field("gate_decision", row.id, "comments", comments)
        else:
            row.comments = comments or ""
        row.submitted_at = datetime.now(timezone.utc)
        self.audit.log(
            actor=operator, action="gate_decision_submit", target=gate.code,
            detail=f"{member_code}={decision}",
        )
        self.db.flush()
        broker.publish_sync(
            "gate.decision",
            {"gate_id": gate.id, "gate_code": gate.code, "member_code": member_code,
             "decision": decision, "operator": operator},
        )
        return self._serialize(gate)

    def finalize(
        self, *, gate_id: int, operator: str, role_code: str, summary: str = ""
    ) -> dict:
        """汇总全部委员决策并归档门评审记录。"""
        gate = self.gates.get(gate_id)
        if gate is None:
            raise NotFoundError(tmsg("error.notFound.gate"))

        decisions = gate.decisions
        if not decisions:
            raise ConflictError(tmsg("error.validation.gateNoMembers"))

        pending = [d for d in decisions if d.decision == PENDING]
        if pending:
            raise ConflictError(
                tmsg("error.validation.gatePendingMembers", n=len(pending)),
                details={"pending_members": [d.member_name for d in pending]},
            )

        tally = {opt: 0 for opt in DECISION_OPTIONS}
        for d in decisions:
            tally[d.decision] = tally.get(d.decision, 0) + 1

        if tally["No-Go"] > 0:
            outcome = "No-Go"
            summary_text = f"No-Go：{tally['No-Go']} 票，门未通过"
            summary_en = f"No-Go: {tally['No-Go']} votes, gate not passed"
        elif tally["Conditional Go"] > 0:
            outcome = "Conditional Go"
            summary_text = f"Conditional Go：{tally['Conditional Go']} 票，附条件放行"
            summary_en = (
                f"Conditional Go: {tally['Conditional Go']} votes, conditional release"
            )
        else:
            outcome = "Go"
            summary_text = "Go：全体一致通过"
            summary_en = "Go: unanimously approved"

        open_blockers = [a for a in gate.actions if a.is_blocker and a.status != "闭环"]
        if open_blockers and outcome == "Go":
            raise ConflictError(
                tmsg("error.validation.gateOpenBlockers"),
                details={"blockers": [a.content for a in open_blockers]},
            )

        gate.outcome = outcome
        gate.status = "已关闭"
        gate.outcome_summary = summary or summary_text
        if not summary:
            self.tr.set_field("gate_review", gate.id, "outcome_summary", summary_en)
        else:
            # 用户手写摘要：中文态写原字段，英文态写入英文译文槽，避免互相覆盖
            if get_locale() == "en":
                gate.outcome_summary = ""
                self.tr.set_field("gate_review", gate.id, "outcome_summary", summary)
        self.audit.log(
            actor=operator, action="gate_finalize", target=gate.code,
            detail=f"{outcome} (Go={tally['Go']} CGo={tally['Conditional Go']} NoGo={tally['No-Go']})",
        )
        self.db.flush()
        broker.publish_sync(
            "gate.finalized",
            {"gate_id": gate.id, "gate_code": gate.code, "outcome": outcome,
             "summary": gate.outcome_summary, "tally": tally, "operator": operator},
        )
        return self._serialize(gate)

    # ------------------------------------------------------------- 整改措施
    def upsert_action(
        self, *, gate_id: int, payload: dict, operator: str, role_code: str
    ) -> dict:
        gate = self.gates.get(gate_id)
        if gate is None:
            raise NotFoundError(tmsg("error.notFound.gate"))
        if not payload.get("content"):
            raise ValidationError(tmsg("error.validation.actionContentRequired"))

        seq = payload.get("seq_no") or self.gates.next_action_seq(gate_id)
        payload["seq_no"] = seq
        if isinstance(payload.get("due_date"), str) and payload["due_date"]:
            payload["due_date"] = date.fromisoformat(payload["due_date"])
        existing_action = self.gates.action(gate_id, seq)
        new_content = str(payload.get("content") or "")
        if get_locale() == "en" and existing_action is not None:
            # 英文态编辑：只更新英文译文槽，保留中文原内容
            payload["content"] = existing_action.content
            self.gates.upsert_action(gate_id, payload)
            if new_content != existing_action.content:
                self.tr.set_field("gate_action", existing_action.id, "content", new_content)
        else:
            self.gates.upsert_action(gate_id, payload)
        self.audit.log(actor=operator, action="gate_action_upsert",
                       target=gate.code, detail=payload["content"][:120])
        self.db.flush()
        broker.publish_sync(
            "gate.action", {"gate_id": gate.id, "gate_code": gate.code,
                            "seq_no": seq, "operator": operator}
        )
        return self._serialize(gate)

    def update_action_status(
        self, *, action_id: int, status: str, operator: str
    ) -> dict:
        from app.repositories.repositories import GateAction

        from sqlalchemy import select

        allowed = {"未闭环", "进行中", "闭环"}
        if status not in allowed:
            raise ValidationError(tmsg("error.validation.statusAllowed", values=sorted(allowed)))
        row = self.db.scalar(select(GateAction).where(GateAction.id == action_id))
        if row is None:
            raise NotFoundError(tmsg("error.notFound.action"))
        row.status = status
        self.audit.log(actor=operator, action="gate_action_status",
                       target=row.content[:64], detail=status)
        self.db.flush()
        gate = self.gates.get(row.gate_id)
        broker.publish_sync(
            "gate.action", {"gate_id": row.gate_id,
                            "gate_code": gate.code if gate else "",
                            "action_id": action_id, "status": status, "operator": operator}
        )
        return self._serialize(gate) if gate else {}

    def delete_action(self, *, action_id: int, operator: str) -> dict:
        from app.repositories.repositories import GateAction

        from sqlalchemy import select

        row = self.db.scalar(select(GateAction).where(GateAction.id == action_id))
        gate_id = row.gate_id if row else None
        if not self.gates.delete_action(action_id):
            raise NotFoundError(tmsg("error.notFound.action"))
        self.audit.log(actor=operator, action="gate_action_delete", target=str(action_id))
        self.db.flush()
        gate = self.gates.get(gate_id) if gate_id else None
        return self._serialize(gate) if gate else {}

    # ------------------------------------------------------------- 序列化
    def _serialize(self, g) -> dict:
        decisions = sorted(g.decisions, key=lambda d: d.sort_order)
        tally = {opt: 0 for opt in DECISION_OPTIONS}
        pending_count = 0
        for d in decisions:
            if d.decision == PENDING:
                pending_count += 1
            else:
                tally[d.decision] = tally.get(d.decision, 0) + 1
        member_by_code = {
            m.member_code: m for m in MemberRepository(self.db).all()
        }
        return {
            "id": g.id,
            "code": g.code,
            "name": self.tr.field("gate_review", g.id, "name", g.name),
            "review_date": g.review_date.isoformat() if g.review_date else None,
            "transition": self.tr.field("gate_review", g.id, "transition", g.transition),
            "status": g.status,
            "outcome": g.outcome,
            "outcome_summary": self.tr.field(
                "gate_review", g.id, "outcome_summary", g.outcome_summary
            ),
            "chair": self.tr.field("gate_review", g.id, "chair", g.chair),
            "tally": tally,
            "pending_count": pending_count,
            "decisions": [
                {
                    "id": d.id,
                    "member_code": d.member_code,
                    "member_name": self._member_name(d, member_by_code),
                    "member_title": self.tr.field(
                        "gate_decision", d.id, "member_title", d.member_title
                    ),
                    "decision": d.decision,
                    "comments": self.tr.field(
                        "gate_decision", d.id, "comments", d.comments
                    ),
                    "submitted_at": d.submitted_at.isoformat() if d.submitted_at else None,
                }
                for d in decisions
            ],
            "actions": [
                {
                    "id": a.id,
                    "seq_no": a.seq_no,
                    "content": self.tr.field("gate_action", a.id, "content", a.content),
                    "owner_role": a.owner_role,
                    "due_date": a.due_date.isoformat() if a.due_date else None,
                    "is_blocker": a.is_blocker,
                    "status": a.status,
                    "related_wbs": a.related_wbs,
                }
                for a in sorted(g.actions, key=lambda x: x.seq_no)
            ],
        }

    def _member_name(self, d, member_by_code: dict) -> str:  # noqa: ANN001
        m = member_by_code.get(d.member_code)
        if m is not None:
            return self.tr.field("team_member", m.id, "name", m.name)
        return d.member_name
