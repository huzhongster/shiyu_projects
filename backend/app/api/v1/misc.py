"""会议 / 邀请 / AI 助手 / SSE 事件 路由。"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permission
from app.i18n import tmsg
from app.db.models import User
from app.db.session import get_db
from app.realtime.broker import (
    HEARTBEAT_SECONDS, broker, encode_heartbeat, encode_sse,
)
from app.services.assistant_service import AssistantService, suggestions
from app.services.project_service import MeetingService, ProjectService

router = APIRouter(tags=["misc"])


# ============================================================ 会议
class InviteRequest(BaseModel):
    meeting_id: int | None = None
    meeting_label: str = Field(min_length=1, max_length=160)
    scope: str = Field(min_length=1, max_length=32)
    names: list[str] = Field(default_factory=list)


class MeetingCreate(BaseModel):
    title: str = Field(min_length=1, max_length=128)
    track: str = "project"
    series: str = ""
    schedule_text: str = ""
    location: str = ""
    meeting_date: str | None = None
    time_text: str = ""
    agenda: str = ""
    attendee_count: int = 0
    attendee_scope: str = ""
    state: str = "计划中"


class MeetingPatch(BaseModel):
    title: str | None = Field(default=None, max_length=128)
    track: str | None = None
    series: str | None = None
    schedule_text: str | None = None
    location: str | None = None
    meeting_date: str | None = None
    time_text: str | None = None
    agenda: str | None = None
    attendee_count: int | None = None
    attendee_scope: str | None = None
    state: str | None = None


class AssistantRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)


class InvitePreview(BaseModel):
    scope: str = Field(min_length=1, max_length=32)


@router.get("/meetings")
def list_meetings(
    track: str | None = Query(default=None, pattern="^(project|launch)$"),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    svc = ProjectService(db)
    return {"items": MeetingService(db).list(svc.default_project_id(), track)}


@router.post("/meetings", status_code=201)
def create_meeting(
    payload: MeetingCreate,
    user: User = Depends(require_permission("meeting:create")),
    db: Session = Depends(get_db),
) -> dict:
    """新增会议（仅 PM / ADMIN）。"""
    project_id = ProjectService(db).default_project_id()
    result = MeetingService(db).create(
        project_id=project_id, payload=payload.model_dump(exclude_none=True),
        operator=user.username,
    )
    db.commit()
    return result


@router.patch("/meetings/{meeting_id}")
def update_meeting(
    meeting_id: int,
    payload: MeetingPatch,
    user: User = Depends(require_permission("meeting:write")),
    db: Session = Depends(get_db),
) -> dict:
    data = payload.model_dump(exclude_unset=True)
    if not data:
        from app.core.errors import ValidationError

        raise ValidationError(tmsg("error.validation.noFields"))
    result = MeetingService(db).update(
        meeting_id=meeting_id, payload=data, operator=user.username
    )
    db.commit()
    return result


@router.delete("/meetings/{meeting_id}")
def delete_meeting(
    meeting_id: int,
    user: User = Depends(require_permission("meeting:delete")),
    db: Session = Depends(get_db),
) -> dict:
    """软删除会议（仅 PM / ADMIN）。"""
    result = MeetingService(db).delete(meeting_id=meeting_id, operator=user.username)
    db.commit()
    return result


@router.post("/meetings/invite/preview")
def preview_invite(
    payload: InvitePreview,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    svc = ProjectService(db)
    return MeetingService(db).preview_invite(
        project_id=svc.default_project_id(), scope=payload.scope
    )


@router.post("/meetings/invite")
def send_invite(
    payload: InviteRequest,
    user: User = Depends(require_permission("invitation:send")),
    db: Session = Depends(get_db),
) -> dict:
    svc = ProjectService(db)
    result = MeetingService(db).send_invite(
        project_id=svc.default_project_id(), meeting_id=payload.meeting_id,
        meeting_label=payload.meeting_label, scope=payload.scope,
        names=payload.names, operator=user.username,
    )
    db.commit()
    return result


@router.get("/invitations")
def list_invitations(
    limit: int = Query(default=50, ge=1, le=200),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return {"items": MeetingService(db).invitations(limit)}


# ============================================================ AI 助手
@router.post("/assistant/ask")
def ask(
    payload: AssistantRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    svc = ProjectService(db)
    return AssistantService(db).answer(
        project_id=svc.default_project_id(), question=payload.question
    )


@router.get("/assistant/suggestions")
def assistant_suggestions(_user: User = Depends(get_current_user)) -> dict:
    return {"items": suggestions()}


# ============================================================ SSE
@router.get("/events/stream")
async def event_stream(request: Request, token: str = Query(default="")) -> StreamingResponse:
    """SSE 实时事件流。

    浏览器 EventSource 无法自定义请求头，故允许通过查询参数传 access token。
    该 token 仅短时效（默认 30 分钟），且端点不返回任何敏感数据。
    """
    from app.core.errors import UnauthorizedError
    from app.services.security import decode_token

    if not token:
        raise UnauthorizedError(tmsg("error.missingToken"))
    payload = decode_token(token, expected_type="access")
    username = payload.get("username", "anonymous")

    sub = broker.subscribe()

    async def generator():
        try:
            yield encode_sse(
                {
                    "type": "system.connected",
                    "ts": 0,
                    "data": {
                        "subscriber": sub.id,
                        "user": username,
                        "subscribers": broker.subscriber_count,
                        "recent": broker.recent_events(5),
                    },
                }
            )
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(
                        sub.queue.get(), timeout=HEARTBEAT_SECONDS
                    )
                    yield encode_sse(event)
                except asyncio.TimeoutError:
                    yield encode_heartbeat()
        except asyncio.CancelledError:  # pragma: no cover
            pass
        finally:
            broker.unsubscribe(sub)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/events/status")
def event_status(_user: User = Depends(get_current_user)) -> dict:
    return {
        "subscribers": broker.subscriber_count,
        "recent": broker.recent_events(20),
        "heartbeat_seconds": HEARTBEAT_SECONDS,
    }
