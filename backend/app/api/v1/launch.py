"""投产路由：投产任务、派工、甘特、交付物。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permission
from app.i18n import tmsg
from app.db.models import User
from app.db.session import get_db
from app.services.project_service import DeliverableService, LaunchService, ProjectService

router = APIRouter(prefix="/launch", tags=["launch"])


class LaunchStatusUpdate(BaseModel):
    status: str = Field(pattern="^[绿黄红]$")


class LaunchTaskCreate(BaseModel):
    wbs_code: str = Field(min_length=1, max_length=16)
    task_name: str = Field(min_length=1, max_length=160)
    owner_role: str = Field(min_length=1, max_length=32)
    task_nature: str = "普通项"
    priority: str = "P2"
    status: str = Field(default="红", pattern="^[绿黄红]$")
    week_window: str = ""
    start_week: int | None = None
    end_week: int | None = None
    milestone: str = ""
    deviation: bool = False


class LaunchTaskPatch(BaseModel):
    wbs_code: str | None = Field(default=None, max_length=16)
    task_name: str | None = Field(default=None, max_length=160)
    owner_role: str | None = Field(default=None, max_length=32)
    task_nature: str | None = None
    priority: str | None = None
    status: str | None = Field(default=None, pattern="^[绿黄红]$")
    week_window: str | None = None
    start_week: int | None = None
    end_week: int | None = None
    milestone: str | None = None
    deviation: bool | None = None


class DeliverableStatusUpdate(BaseModel):
    status: str = Field(pattern="^(绿|黄|红|待评审|未开始|进行中)$")


class DeliverableCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    owner_role: str = Field(min_length=1, max_length=32)
    track: str = "project"
    wbs_code: str = ""
    verification: str = ""
    milestone: str = ""
    status: str = "未开始"


class DeliverablePatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    owner_role: str | None = Field(default=None, max_length=32)
    track: str | None = None
    wbs_code: str | None = None
    verification: str | None = None
    milestone: str | None = None
    status: str | None = None


@router.post("/tasks", status_code=201)
def create_launch_task(
    payload: LaunchTaskCreate,
    user: User = Depends(require_permission("launch:create")),
    db: Session = Depends(get_db),
) -> dict:
    """新增投产任务（仅 PM / ADMIN）。"""
    project_id = ProjectService(db).default_project_id()
    result = LaunchService(db).create(
        project_id=project_id, payload=payload.model_dump(exclude_none=True),
        operator=user.username,
    )
    db.commit()
    return result


@router.patch("/tasks/{task_id}")
def update_launch_task(
    task_id: int,
    payload: LaunchTaskPatch,
    user: User = Depends(require_permission("launch:write")),
    db: Session = Depends(get_db),
) -> dict:
    data = payload.model_dump(exclude_none=True)
    if not data:
        from app.core.errors import ValidationError

        raise ValidationError(tmsg("error.validation.noFields"))
    result = LaunchService(db).update(
        task_id=task_id, payload=data, operator=user.username
    )
    db.commit()
    return result


@router.delete("/tasks/{task_id}")
def delete_launch_task(
    task_id: int,
    user: User = Depends(require_permission("launch:delete")),
    db: Session = Depends(get_db),
) -> dict:
    """软删除投产任务（仅 PM / ADMIN）。"""
    result = LaunchService(db).delete(task_id=task_id, operator=user.username)
    db.commit()
    return result


@router.get("/tasks")
def list_launch_tasks(
    status: str | None = Query(default=None, pattern="^[绿黄红]$"),
    owner_role: str | None = None,
    wbs_prefix: str | None = None,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    svc = ProjectService(db)
    launch = LaunchService(db)
    project_id = svc.default_project_id()
    items = launch.list_tasks(
        project_id, status=status, owner_role=owner_role, wbs_prefix=wbs_prefix
    )
    counts = launch.repo.status_counts(project_id)
    return {"items": items, "total": len(items),
            "status_counts": {**counts, "total": sum(counts.values())}}


@router.get("/dispatch")
def launch_dispatch(
    _user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    svc = ProjectService(db)
    groups = LaunchService(db).dispatch(svc.default_project_id())
    return {"groups": groups, "total_owners": len(groups)}


@router.get("/gantt")
def launch_gantt(
    _user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    svc = ProjectService(db)
    return LaunchService(db).gantt(svc.default_project_id())


@router.get("/deliverables")
def deliverable_list(
    track: str | None = Query(default=None, pattern="^(project|launch)$"),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    svc = ProjectService(db)
    items = DeliverableService(db).list(svc.default_project_id(), track)
    return {"items": items, "total": len(items)}


@router.post("/deliverables", status_code=201)
def create_deliverable(
    payload: DeliverableCreate,
    user: User = Depends(require_permission("deliverable:create")),
    db: Session = Depends(get_db),
) -> dict:
    """新增交付物（仅 PM / ADMIN）。"""
    project_id = ProjectService(db).default_project_id()
    result = DeliverableService(db).create(
        project_id=project_id, payload=payload.model_dump(exclude_none=True),
        operator=user.username,
    )
    db.commit()
    return result


@router.patch("/deliverables/{deliverable_id}")
def update_deliverable(
    deliverable_id: int,
    payload: DeliverablePatch,
    user: User = Depends(require_permission("deliverable:write")),
    db: Session = Depends(get_db),
) -> dict:
    data = payload.model_dump(exclude_none=True)
    if not data:
        from app.core.errors import ValidationError

        raise ValidationError(tmsg("error.validation.noFields"))
    result = DeliverableService(db).update(
        deliverable_id=deliverable_id, payload=data, operator=user.username
    )
    db.commit()
    return result


@router.delete("/deliverables/{deliverable_id}")
def delete_deliverable(
    deliverable_id: int,
    user: User = Depends(require_permission("deliverable:delete")),
    db: Session = Depends(get_db),
) -> dict:
    """软删除交付物（仅 PM / ADMIN）。"""
    result = DeliverableService(db).delete(
        deliverable_id=deliverable_id, operator=user.username
    )
    db.commit()
    return result
