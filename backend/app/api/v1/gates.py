"""门评审路由：决策提交、汇总归档、整改措施闭环。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permission
from app.db.models import User
from app.db.session import get_db
from app.repositories.repositories import AuditRepository
from app.services.gate_service import DECISION_OPTIONS, GateService
from app.services.project_service import ProjectService

router = APIRouter(prefix="/gates", tags=["gates"])


class DecisionSubmit(BaseModel):
    member_code: str = Field(min_length=1, max_length=32)
    decision: str = Field(min_length=1, max_length=24)
    comments: str = Field(default="", max_length=2000)


class FinalizeRequest(BaseModel):
    summary: str = Field(default="", max_length=2000)


class ActionUpsert(BaseModel):
    seq_no: int | None = Field(default=None, ge=1, le=99)
    content: str = Field(min_length=1, max_length=255)
    owner_role: str = Field(min_length=1, max_length=32)
    due_date: str | None = None
    is_blocker: bool = False
    status: str = Field(default="未闭环", max_length=16)
    related_wbs: str = Field(default="", max_length=16)


class ActionStatusUpdate(BaseModel):
    status: str = Field(pattern="^(未闭环|进行中|闭环)$")


@router.get("")
def list_gates(
    _user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    svc = ProjectService(db)
    return {"items": GateService(db).list_gates(svc.default_project_id()),
            "decision_options": list(DECISION_OPTIONS)}


@router.get("/{code}")
def get_gate(
    code: str, _user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    svc = ProjectService(db)
    return GateService(db).get_by_code(svc.default_project_id(), code.upper())


@router.post("/{gate_id}/decisions")
def submit_decision(
    gate_id: int,
    payload: DecisionSubmit,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    result = GateService(db).submit_decision(
        gate_id=gate_id, member_code=payload.member_code,
        decision=payload.decision, comments=payload.comments,
        operator=user.username, role_code=user.role_code,
    )
    db.commit()
    return result


@router.post("/{gate_id}/finalize")
def finalize(
    gate_id: int,
    payload: FinalizeRequest,
    user: User = Depends(require_permission("gate:finalize")),
    db: Session = Depends(get_db),
) -> dict:
    result = GateService(db).finalize(
        gate_id=gate_id, operator=user.username, role_code=user.role_code,
        summary=payload.summary,
    )
    db.commit()
    return result


@router.post("/{gate_id}/actions")
def upsert_action(
    gate_id: int,
    payload: ActionUpsert,
    user: User = Depends(require_permission("gate:action:write")),
    db: Session = Depends(get_db),
) -> dict:
    result = GateService(db).upsert_action(
        gate_id=gate_id, payload=payload.model_dump(exclude_none=True),
        operator=user.username, role_code=user.role_code,
    )
    db.commit()
    return result


@router.patch("/actions/{action_id}")
def update_action(
    action_id: int,
    payload: ActionStatusUpdate,
    user: User = Depends(require_permission("gate:action:write")),
    db: Session = Depends(get_db),
) -> dict:
    result = GateService(db).update_action_status(
        action_id=action_id, status=payload.status, operator=user.username
    )
    db.commit()
    return result


@router.delete("/actions/{action_id}")
def delete_action(
    action_id: int,
    user: User = Depends(require_permission("gate:action:write")),
    db: Session = Depends(get_db),
) -> dict:
    result = GateService(db).delete_action(action_id=action_id, operator=user.username)
    db.commit()
    return result
