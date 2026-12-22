"""项目路由：基本信息、阶段、角色、成员、里程碑、看板 KPI。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permission
from app.db.models import User
from app.db.session import get_db
from app.services.project_service import ProjectService

router = APIRouter(prefix="/project", tags=["project"])


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=128)
    customer_name: str | None = Field(default=None, max_length=128)
    plant: str | None = Field(default=None, max_length=128)
    award_date: str | None = None
    sop_date: str | None = None
    ramp_full_date: str | None = None
    ramp_oee_target: str | None = Field(default=None, max_length=16)
    current_phase: str | None = Field(default=None, max_length=48)
    overall_status: str | None = Field(default=None, max_length=8)
    gate_status: str | None = Field(default=None, max_length=32)
    launch_week: int | None = Field(default=None, ge=1, le=200)
    launch_total_weeks: int | None = Field(default=None, ge=1, le=200)


class MilestoneUpdate(BaseModel):
    status: str = Field(pattern="^(未开始|进行中|已完成)$")


@router.get("")
def get_project(
    _user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    svc = ProjectService(db)
    project_id = svc.default_project_id()
    return svc.get_project(project_id)


@router.put("")
def update_project(
    payload: ProjectUpdate,
    user: User = Depends(require_permission("project:write")),
    db: Session = Depends(get_db),
) -> dict:
    svc = ProjectService(db)
    project_id = svc.default_project_id()
    result = svc.update_project(
        project_id=project_id, payload=payload.model_dump(exclude_none=True),
        operator=user.username,
    )
    db.commit()
    return result


@router.get("/phases")
def phases(_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return {"items": ProjectService(db).list_phases()}


@router.get("/roles")
def roles(_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return {"items": ProjectService(db).list_roles()}


@router.get("/members")
def members(
    group: str | None = Query(default=None, pattern="^(core|extended|pmc|customer)$"),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return {"items": ProjectService(db).list_members(group)}


@router.get("/milestones")
def milestones(
    _user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    svc = ProjectService(db)
    return {"items": svc.milestones(svc.default_project_id())}


@router.patch("/milestones/{code}")
def update_milestone(
    code: str,
    payload: MilestoneUpdate,
    user: User = Depends(require_permission("milestone:write")),
    db: Session = Depends(get_db),
) -> dict:
    svc = ProjectService(db)
    project_id = svc.default_project_id()
    result = svc.update_milestone(
        project_id=project_id, code=code, status=payload.status, operator=user.username
    )
    db.commit()
    return result


@router.get("/dashboard")
def dashboard(
    _user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    svc = ProjectService(db)
    return svc.dashboard(svc.default_project_id())


@router.get("/kpi")
def kpi(_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    svc = ProjectService(db)
    return svc.kpi(svc.default_project_id())
