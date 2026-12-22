"""告警中心路由：查询 / 汇总 / 规则清单 / 人工确认 / 手动扫描。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permission
from app.i18n import tmsg
from app.core.errors import ValidationError
from app.db.models import AlertItem, User
from app.db.session import get_db
from app.realtime.broker import broker
from app.repositories.repositories import AlertRepository, AuditRepository, ProjectRepository
from app.services.alert_rules import RULE_CATALOG
from app.services.alert_service import AlertScanService

router = APIRouter(prefix="/alerts", tags=["alerts"])


def serialize(row: AlertItem) -> dict:
    from app.i18n import get_locale

    en = get_locale() == "en"
    return {
        "id": row.id,
        "project_id": row.project_id,
        "track": row.track,
        "title": ((row.title_en or row.title) if en else row.title),
        "detail": ((row.detail_en or row.detail) if en else row.detail),
        "level": row.level,
        "severity": row.severity,
        "sort_order": row.sort_order,
        "rule_code": row.rule_code,
        "source_type": row.source_type,
        "source_ref": row.source_ref,
        "node_date": row.node_date.isoformat() if row.node_date else None,
        "days_delta": row.days_delta,
        "owner_role": row.owner_role,
        "status": row.status,
        "first_seen_at": row.first_seen_at.isoformat() if row.first_seen_at else None,
        "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
        "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
    }


def _default_project_id(db: Session) -> int:
    from app.core.errors import NotFoundError

    p = ProjectRepository(db).get_default()
    if p is None:
        raise NotFoundError(tmsg("error.notFound.projectNotInit"))
    return p.id


class AckRequest(BaseModel):
    status: str = Field(default="已忽略", max_length=16)


class ScanRequest(BaseModel):
    project_id: int | None = None
    dry_run: bool = False


@router.get("")
def list_alerts(
    status: str | None = Query(default=None),
    severity: str | None = Query(default=None, pattern="^(高|中|低)$"),
    track: str | None = Query(default=None, pattern="^(project|launch)$"),
    rule_code: str | None = Query(default=None),
    include_resolved: bool = Query(default=False),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    project_id = _default_project_id(db)
    repo = AlertRepository(db)
    rows = repo.list(
        project_id,
        status=status,
        severity=severity,
        track=track,
        rule_code=rule_code,
        include_resolved=include_resolved,
        limit=limit,
        offset=offset,
    )
    total = repo.count(
        project_id,
        status=status,
        severity=severity,
        track=track,
        rule_code=rule_code,
        include_resolved=include_resolved,
    )
    return {"items": [serialize(r) for r in rows], "total": total}


@router.get("/summary")
def alert_summary(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return AlertScanService(db).summary(_default_project_id(db))


@router.get("/rules")
def alert_rules(_user: User = Depends(get_current_user)) -> dict:
    from app.i18n import get_locale, msg

    if get_locale() != "en":
        return {"items": RULE_CATALOG}
    items = []
    for row in RULE_CATALOG:
        code = row["rule_code"]
        items.append({
            **row,
            "category": msg(f"rule.category.{row['category']}", "en"),
            "label": msg(f"rule.{code}.label", "en"),
            "description": msg(f"rule.{code}.description", "en"),
        })
    return {"items": items}


@router.post("/scan")
def trigger_scan(
    payload: ScanRequest | None = None,
    user: User = Depends(require_permission("alert:scan")),
    db: Session = Depends(get_db),
) -> dict:
    body = payload or ScanRequest()
    svc = AlertScanService(db)
    result = svc.scan(body.project_id or _default_project_id(db), dry_run=body.dry_run)
    if not body.dry_run:
        AuditRepository(db).log(
            actor=user.username,
            action="alert.scan",
            target=",".join(str(i) for i in result.project_ids),
            detail=(
                f"created={result.created} updated={result.updated} "
                f"resolved={result.resolved} reopened={result.reopened}"
            ),
        )
        db.commit()
        broker.publish_sync("alerts.scanned", result.as_dict())
    return result.as_dict()


@router.post("/{alert_id}/ack")
def ack_alert(
    alert_id: int,
    payload: AckRequest | None = None,
    user: User = Depends(require_permission("alert:ack")),
    db: Session = Depends(get_db),
) -> dict:
    body = payload or AckRequest()
    if body.status not in ("未处理", "已忽略", "已解决"):
        raise ValidationError(tmsg("error.validation.alertStatusOption"))
    row = AlertScanService(db).acknowledge(alert_id, status=body.status, operator=user.username)
    data = serialize(row)
    broker.publish_sync("alert.updated", data)
    return data
