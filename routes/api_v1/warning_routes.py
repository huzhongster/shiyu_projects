# -*- coding: utf-8 -*-
"""routes.api_v1.warning_routes —— 预警工单闭环（3.2 / PF-03～PF-10）。

与旧的 ``/inspect/alarms/*`` 区别：这里以 ``jac_warning_ticket`` 为人工处置
唯一写模型，所有动作带 ``requestId``（幂等）与 ``version``（乐观锁），并返回
当前用户的 ``allowedActions`` 供前端渲染。旧告警接口保留为兼容入口。
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Query, Request

from core.api_errors import bad_param
from core.permissions import require_permission
from routes.api_v1.envelope import (
    Timer,
    flag,
    new_trace_id,
    ok,
    ok_page,
)
from routes.api_v1._leak_guard import actor_of
from services import warning as warning_service
from services import warning_context as warning_context
from services import warning_notify
from services import warning_owners
from services import warning_silence as silence_service


router = APIRouter(prefix="/warning", tags=["v1 · warning"])


def _user(request: Request):
    return getattr(getattr(request, "state", None), "user", None) or {}


def _body(payload):
    if not isinstance(payload, dict):
        raise bad_param("请求体必须是 JSON 对象")
    return payload


def _visible_or_404(ticket_id: str) -> None:
    if not warning_service.is_ticket_visible(ticket_id):
        from core.api_errors import not_found

        raise not_found(f"预警工单 {ticket_id} 不存在或不在当前业务域预警范围")


def _check_batch_visible(items: list):
    for item in items:
        if isinstance(item, dict) and item.get("id") is not None:
            _visible_or_404(item.get("id"))


# ── 静态路径（必须在 /tickets/{ticket_id} 之前）────────────────
@router.get("/meta", summary="预警工单配置与当前用户权限")
def warning_meta(request: Request):
    with Timer() as t:
        data = warning_service.ticket_meta(_user(request))
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/stats", summary="预警工单计数（默认不含区域静默抑制）")
def warning_stats(request: Request):
    with Timer() as t:
        scope = "paint" if warning_context.current_domain() == "paint" else None
        data = warning_service.ticket_stats(_user(request), scope=scope)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/assignees", summary="可指派负责人（启用中的业务账号）")
def warning_assignees():
    with Timer() as t:
        data = warning_service.list_assignees()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/tickets", summary="预警工单列表")
def warning_tickets(
    request: Request,
    status: str | None = Query(None, description="待处理 / 处理中 / 已派单 / 已闭环；active=未闭环"),
    level: str | None = Query(None),
    kind: str | None = Query(None),
    area: str | None = Query(None),
    device: str | None = Query(None),
    assignee_uid: str | None = Query(None),
    mine: int = Query(0, ge=0, le=1),
    overdue: int = Query(0, ge=0, le=1),
    ownership: str | None = Query(None, description="unassigned / returned / assigned / dispatched"),
    suppressed: str = Query("exclude", description="exclude / include / only"),
    keyword: str | None = Query(None),
    start: str | None = Query(None),
    end: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    with Timer() as t:
        items, total = warning_service.list_tickets(
            _user(request), status=status, level=level, kind=kind, area=area,
            device=device, assignee_uid=assignee_uid, mine=bool(mine),
            overdue=bool(overdue), ownership=ownership, suppressed=suppressed,
            keyword=keyword, start=start, end=end, page=page, page_size=page_size,
            scope="paint" if warning_context.current_domain() == "paint" else None,
        )
    return ok_page(items, page=page, page_size=page_size, total=total,
                   query_ms=t.ms, trace_id=new_trace_id())


@router.post("/tickets/batch-confirm", summary="批量确认（认领并设置处理时限）")
def warning_batch_confirm(request: Request, payload: dict = Body(...)):
    require_permission(request, "warning:confirm")
    body = _body(payload)
    items = body.get("items")
    if not isinstance(items, list):
        raise bad_param("items 必须是数组", detail={"field": "items"})
    merged = []
    for item in items:
        if not isinstance(item, dict):
            raise bad_param("items 的每一项必须是对象")
        row = dict(item)
        if row.get("dueAt") is None and row.get("dueMinutes") is None:
            if body.get("dueAt") is not None:
                row["dueAt"] = body.get("dueAt")
            if body.get("dueMinutes") is not None:
                row["dueMinutes"] = body.get("dueMinutes")
        merged.append(row)
    _check_batch_visible(merged)
    with Timer() as t:
        data = warning_service.batch_confirm(
            merged, _user(request), request_id=body.get("requestId")
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/tickets/batch-close", summary="批量闭环（逐项校验，部分成功）")
def warning_batch_close(request: Request, payload: dict = Body(...)):
    require_permission(request, "warning:close")
    body = _body(payload)
    items = body.get("items")
    if not isinstance(items, list):
        raise bad_param("items 必须是数组", detail={"field": "items"})
    merged = []
    for item in items:
        if not isinstance(item, dict):
            raise bad_param("items 的每一项必须是对象")
        row = dict(item)
        for key in ("closeType", "reasonCode", "note"):
            if row.get(key) in (None, ""):
                row[key] = body.get(key)
        merged.append(row)
    _check_batch_visible(merged)
    with Timer() as t:
        data = warning_service.batch_close(
            merged, _user(request), request_id=body.get("requestId")
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/dispositions", summary="人工闭环处置结果（AI 数据回流口径）")
def warning_dispositions(
    request: Request,
    include_voided: int = Query(0, ge=0, le=1),
    limit: int = Query(500, ge=1, le=5000),
):
    with Timer() as t:
        data = warning_service.list_dispositions(
            include_voided=bool(include_voided), limit=limit,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/admin/sweep", summary="手动补跑超时回退扫描（运维/演示）")
def warning_admin_sweep(request: Request):
    require_permission(request, "warning:dispatch", "ops:execute")
    with Timer() as t:
        data = warning_service.sweep_due_tickets(
            scope="paint" if warning_context.current_domain() == "paint" else None
        )
        try:
            data.update(warning_notify.scan_ticket_notifications())
        except Exception:  # noqa: BLE001 - 手工扫描失败不回滚已完成的超时回退
            pass
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/areas", summary="区域列表与当前静默状态")
def warning_areas():
    with Timer() as t:
        data = {
            "areas": silence_service.list_areas(),
            "silences": silence_service.list_silences(limit=50),
        }
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/areas/{area}/silence-preview", summary="区域静默影响预览")
def warning_silence_preview(
    area: str,
    start: str = Query(...),
    end: str = Query(...),
):
    with Timer() as t:
        data = silence_service.preview_silence(area, start, end)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/areas/{area}/silences", summary="标记区域不生产并静默")
def warning_create_silence(area: str, request: Request, payload: dict = Body(...)):
    require_permission(request, "warning:silence")
    body = _body(payload)
    with Timer() as t:
        data = silence_service.create_silence(
            area, _user(request),
            request_id=body.get("requestId"),
            start_at=body.get("startAt"),
            end_at=body.get("endAt"),
            reason_code=body.get("reasonCode") or "planned_stop",
            note=body.get("note") or "",
            suppress_open=flag(body.get("suppressOpen"), True),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/silences/{silence_id}/revoke", summary="撤销区域静默（可选恢复被抑制工单）")
def warning_revoke_silence(silence_id: int, request: Request, payload: dict = Body(...)):
    require_permission(request, "warning:silence")
    body = _body(payload)
    with Timer() as t:
        data = silence_service.revoke_silence(
            silence_id, _user(request),
            note=body.get("note") or "",
            restore_tickets=flag(body.get("restoreTickets"), False),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 单工单读取与动作 ─────────────────────────────────────────
@router.get("/tickets/{ticket_id}", summary="预警工单详情（含流水与关联整改单）")
def warning_ticket_detail(ticket_id: str, request: Request):
    _visible_or_404(ticket_id)
    with Timer() as t:
        data = warning_service.get_ticket(ticket_id, _user(request))
    if data is None:
        from core.api_errors import not_found

        raise not_found(f"预警工单 {ticket_id} 不存在")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/tickets/{ticket_id}/confirm", summary="确认并认领（必须设置处理时限）")
def warning_ticket_confirm(ticket_id: str, request: Request, payload: dict = Body(...)):
    require_permission(request, "warning:confirm")
    _visible_or_404(ticket_id)
    body = _body(payload)
    with Timer() as t:
        data = warning_service.confirm_ticket(
            ticket_id, _user(request),
            request_id=body.get("requestId"),
            version=body.get("version"),
            due_at=body.get("dueAt"),
            due_minutes=body.get("dueMinutes"),
            note=body.get("note") or "",
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/tickets/{ticket_id}/dispatch", summary="派单并幂等创建整改工单")
def warning_ticket_dispatch(ticket_id: str, request: Request, payload: dict = Body(...)):
    require_permission(request, "warning:dispatch")
    _visible_or_404(ticket_id)
    body = _body(payload)
    with Timer() as t:
        data = warning_service.dispatch_ticket(
            ticket_id, _user(request),
            request_id=body.get("requestId"),
            version=body.get("version"),
            dept=body.get("dept") or "",
            assignee_uid=body.get("assigneeUid"),
            backup_assignee_uid=body.get("backupAssigneeUid"),
            owner_rule_id=body.get("ownerRuleId"),
            measure=body.get("measure"),
            plan_finish=body.get("planFinish"),
            note=body.get("note") or "",
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/tickets/{ticket_id}/close", summary="闭环（处置说明必填，误报必选原因码）")
def warning_ticket_close(ticket_id: str, request: Request, payload: dict = Body(...)):
    require_permission(request, "warning:close")
    _visible_or_404(ticket_id)
    body = _body(payload)
    with Timer() as t:
        data = warning_service.close_ticket(
            ticket_id, _user(request),
            request_id=body.get("requestId"),
            version=body.get("version"),
            close_type=body.get("closeType"),
            reason_code=body.get("reasonCode"),
            note=body.get("note") or "",
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/tickets/{ticket_id}/reopen", summary="回撤误提交的闭环")
def warning_ticket_reopen(ticket_id: str, request: Request, payload: dict = Body(...)):
    _visible_or_404(ticket_id)
    body = _body(payload)
    with Timer() as t:
        data = warning_service.reopen_ticket(
            ticket_id, _user(request),
            request_id=body.get("requestId"),
            version=body.get("version"),
            reason=body.get("reason") or "",
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/tickets/{ticket_id}/reassign", summary="转派处理人")
def warning_ticket_reassign(ticket_id: str, request: Request, payload: dict = Body(...)):
    require_permission(request, "warning:dispatch")
    _visible_or_404(ticket_id)
    body = _body(payload)
    with Timer() as t:
        data = warning_service.reassign_ticket(
            ticket_id, _user(request),
            request_id=body.get("requestId"),
            version=body.get("version"),
            assignee_uid=body.get("assigneeUid"),
            backup_assignee_uid=body.get("backupAssigneeUid"),
            due_at=body.get("dueAt"),
            reason=body.get("reason") or "",
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 责任人推荐 / 通知记录 / 规则管理 ─────────────────────────
@router.get("/tickets/{ticket_id}/owner-candidates", summary="责任人推荐与候选")
def warning_owner_candidates(ticket_id: str, request: Request):
    require_permission(request, "warning:dispatch", "warning:confirm")
    _visible_or_404(ticket_id)
    with Timer() as t:
        data = warning_service.owner_candidates(ticket_id)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/tickets/{ticket_id}/notification-preview", summary="派单通知渠道预览")
def warning_notification_preview(
    ticket_id: str,
    request: Request,
    assignee_uid: str = Query(""),
    backup_uid: str = Query(""),
):
    require_permission(request, "warning:dispatch")
    _visible_or_404(ticket_id)
    with Timer() as t:
        data = warning_service.preview_assignment(ticket_id, assignee_uid, backup_uid)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/tickets/{ticket_id}/notifications", summary="工单通知记录（脱敏）")
def warning_notifications(ticket_id: str, request: Request, limit: int = Query(100, ge=1, le=500)):
    _visible_or_404(ticket_id)
    with Timer() as t:
        data = warning_notify.list_ticket_notifications(ticket_id, limit=limit)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/tickets/{ticket_id}/notify", summary="再次通知当前责任人")
def warning_notify_current(ticket_id: str, request: Request, payload: dict = Body(...)):
    require_permission(request, "warning:dispatch")
    _visible_or_404(ticket_id)
    body = _body(payload)
    with Timer() as t:
        data = warning_notify.notify_current_owner(
            ticket_id, _user(request), request_id=body.get("requestId"),
        )
    return ok(data, message="已加入通知队列", query_ms=t.ms, trace_id=new_trace_id())


@router.post("/notifications/{outbox_id}/retry", summary="重发失败/死信通知任务")
def warning_notification_retry(outbox_id: int, request: Request):
    require_permission(request, "warning:config")
    with Timer() as t:
        data = warning_notify.retry_notification(outbox_id, _user(request))
    return ok(data, message="已重置为待发送", query_ms=t.ms, trace_id=new_trace_id())


@router.get("/admin/notify-health", summary="预警通知渠道与队列健康")
def warning_notify_health(request: Request):
    require_permission(request, "warning:config")
    with Timer() as t:
        data = warning_notify.notification_health()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/admin/owner-rules", summary="责任人规则列表")
def warning_owner_rules(request: Request, include_disabled: int = Query(1, ge=0, le=1)):
    require_permission(request, "warning:config")
    with Timer() as t:
        data = warning_owners.list_rules(include_disabled=bool(include_disabled))
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/admin/owner-rules", summary="新增责任人规则")
def warning_owner_rule_create(request: Request, payload: dict = Body(...)):
    require_permission(request, "warning:config")
    body = _body(payload)
    with Timer() as t:
        data = warning_owners.create_rule(body, _user(request))
    return ok(data, message="责任人规则已创建", query_ms=t.ms, trace_id=new_trace_id())


@router.patch("/admin/owner-rules/{rule_id}", summary="修改责任人规则")
def warning_owner_rule_update(rule_id: int, request: Request, payload: dict = Body(...)):
    require_permission(request, "warning:config")
    body = _body(payload)
    with Timer() as t:
        data = warning_owners.update_rule(rule_id, body, _user(request))
    return ok(data, message="责任人规则已更新", query_ms=t.ms, trace_id=new_trace_id())
