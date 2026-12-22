"""任务路由：清单、筛选、状态流转、Evidence、派工、甘特、到期预警。"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permission
from app.core.errors import ValidationError
from app.db.models import User
from app.db.session import get_db
from app.i18n import tmsg
from app.services.project_service import ProjectService
from app.services.task_service import STATUS_RULE_TEXT, TaskService

router = APIRouter(prefix="/tasks", tags=["tasks"])

ALLOWED_EVIDENCE_SUFFIX = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt",
    ".csv", ".png", ".jpg", ".jpeg", ".webp", ".zip", ".md",
}
MAX_EVIDENCE_BYTES = 20 * 1024 * 1024


class StatusUpdate(BaseModel):
    evidence_uploaded: bool | None = None
    approved: bool | None = None
    deviation: bool | None = None


class TaskPatch(BaseModel):
    task_name: str | None = Field(default=None, max_length=160)
    owner_role: str | None = Field(default=None, max_length=32)
    due_date: str | None = None
    task_nature: str | None = None
    priority: str | None = None
    key_points: str | None = None
    input_desc: str | None = None
    output_desc: str | None = None
    milestone: str | None = None
    support_roles: str | None = None
    phase_code: str | None = Field(default=None, max_length=16)
    apqp_phase: str | None = Field(default=None, max_length=32)
    apqp_element: str | None = Field(default=None, max_length=128)
    wbs_code: str | None = Field(default=None, max_length=16)


class TaskSchedulePayload(BaseModel):
    start_week: int | None = None
    end_week: int | None = None
    plan_start: str | None = None
    plan_end: str | None = None


class TaskCreate(BaseModel):
    """新增任务。status 不接受入参——由 evidence/approved/deviation 推导。"""

    wbs_code: str = Field(min_length=2, max_length=16)
    phase_code: str = Field(min_length=2, max_length=16)
    task_name: str = Field(min_length=1, max_length=160)
    owner_role: str = Field(min_length=1, max_length=32)
    task_nature: str
    priority: str
    key_points: str = ""
    input_desc: str = ""
    output_desc: str = ""
    support_roles: str = ""
    apqp_phase: str = ""
    apqp_element: str = ""
    milestone: str = ""
    due_date: str | None = None
    deviation: bool = False
    schedule: TaskSchedulePayload | None = None


@router.get("/rules")
def status_rules() -> dict:
    from app.i18n import tmsg

    return {
        "rule": tmsg("task.rules.text"),
        "statuses": ["绿", "黄", "红"],
        "natures": ["必须项", "关键项", "普通项"],
        "priorities": ["P0", "P1", "P2"],
    }


@router.get("")
def list_tasks(
    status: str | None = Query(default=None, pattern="^[绿黄红]$"),
    owner_role: str | None = None,
    phase_code: str | None = None,
    nature: str | None = None,
    priority: str | None = None,
    keyword: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=200),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    project_id = ProjectService(db).default_project_id()
    svc = TaskService(db)
    items = svc.list_tasks(
        project_id, status=status, owner_role=owner_role, phase_code=phase_code,
        nature=nature, priority=priority, keyword=keyword, limit=limit,
    )
    counts = svc.tasks.status_counts(project_id)
    return {"items": items, "total": len(items),
            "status_counts": {**counts, "total": sum(counts.values())}}


@router.post("", status_code=201)
def create_task(
    payload: TaskCreate,
    user: User = Depends(require_permission("task:create")),
    db: Session = Depends(get_db),
) -> dict:
    """新增任务（仅 PM / ADMIN）。新任务从红灯起步，状态由业务字段推导。"""
    project_id = ProjectService(db).default_project_id()
    result = TaskService(db).create_task(
        project_id=project_id,
        payload=payload.model_dump(exclude_none=True),
        operator=user.username,
    )
    db.commit()
    return result


@router.delete("/{task_id}")
def delete_task(
    task_id: int,
    user: User = Depends(require_permission("task:delete")),
    db: Session = Depends(get_db),
) -> dict:
    """软删除任务（仅 PM / ADMIN）。数据保留可追溯。"""
    result = TaskService(db).delete_task(task_id=task_id, operator=user.username)
    db.commit()
    return result


@router.get("/dispatch")
def dispatch(_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    project_id = ProjectService(db).default_project_id()
    groups = TaskService(db).dispatch_view(project_id)
    return {"groups": groups, "total_owners": len(groups)}


@router.get("/gantt")
def gantt(_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    project_id = ProjectService(db).default_project_id()
    return TaskService(db).gantt(project_id)


@router.get("/due")
def due(
    week_offset: int = Query(default=0, ge=-12, le=12),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    project_id = ProjectService(db).default_project_id()
    return {"items": TaskService(db).due_this_week(project_id, week_offset=week_offset)}


@router.get("/{task_id}")
def get_task(
    task_id: int, _user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    return TaskService(db).get_task(task_id)


@router.patch("/{task_id}")
def patch_task(
    task_id: int,
    payload: TaskPatch,
    user: User = Depends(require_permission("task:write")),
    db: Session = Depends(get_db),
) -> dict:
    data = payload.model_dump(exclude_none=True)
    if not data:
        raise ValidationError(tmsg("error.validation.noFields"))
    result = TaskService(db).patch_task(
        task_id=task_id, payload=data, operator=user.username, role_code=user.role_code
    )
    db.commit()
    return result


@router.post("/{task_id}/status")
def update_status(
    task_id: int,
    payload: StatusUpdate,
    user: User = Depends(require_permission("task:write")),
    db: Session = Depends(get_db),
) -> dict:
    data = payload.model_dump(exclude_none=True)
    if not data:
        raise ValidationError(tmsg("error.validation.taskNoStatusField"))
    result = TaskService(db).update_status(
        task_id=task_id,
        evidence_uploaded=payload.evidence_uploaded,
        approved=payload.approved,
        deviation=payload.deviation,
        operator=user.username,
        role_code=user.role_code,
    )
    db.commit()
    return result


@router.post("/{task_id}/evidence")
async def upload_evidence(
    task_id: int,
    file: UploadFile = File(...),
    user: User = Depends(require_permission("task:write")),
    db: Session = Depends(get_db),
) -> dict:
    name = file.filename or "evidence.bin"
    suffix = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if suffix not in ALLOWED_EVIDENCE_SUFFIX:
        raise ValidationError(
            tmsg("error.validation.fileType", suffix=suffix or '(no extension)'),
            details={"allowed": sorted(ALLOWED_EVIDENCE_SUFFIX)},
        )

    content = await file.read()
    if len(content) > MAX_EVIDENCE_BYTES:
        raise ValidationError(
            tmsg("error.validation.fileSize", mb=MAX_EVIDENCE_BYTES // 1024 // 1024),
            details={"size_bytes": len(content)},
        )

    # 落盘：backend/storage/evidence/<task_id>/
    from pathlib import Path
    import secrets

    base = Path(__file__).resolve().parents[2] / "storage" / "evidence" / str(task_id)
    base.mkdir(parents=True, exist_ok=True)
    stored = base / f"{secrets.token_hex(6)}_{name}"
    stored.write_bytes(content)

    result = TaskService(db).add_evidence(
        task_id=task_id, file_name=name, stored_path=str(stored),
        size=len(content), content_type=file.content_type or "",
        operator=user.username, role_code=user.role_code,
    )
    db.commit()
    return {"task": result, "file": {"name": name, "size_bytes": len(content)}}


@router.delete("/evidence/{evidence_id}")
def delete_evidence(
    evidence_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    from app.api.deps import has_permission
    from app.core.errors import ForbiddenError

    if not (has_permission(user.role_code, "task:write")
            or has_permission(user.role_code, "task:evidence:any")):
        raise ForbiddenError(tmsg("error.validation.evidenceDeleteForbidden", role=user.role_code))
    result = TaskService(db).delete_evidence(
        evidence_id=evidence_id, operator=user.username
    )
    db.commit()
    return result
