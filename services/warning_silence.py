# -*- coding: utf-8 -*-
"""services.warning_silence —— 区域不生产静默。

静默只做“抑制展示与通知”，不删除检测信号和工单：
* 新建静默时，把区域内与静默时段重叠的未闭环工单打上 ``suppressed_silence_id``；
* 默认列表/统计/超时回退全部排除被抑制工单；
* 撤销静默时可选择恢复这些工单，并给处理中工单留出恢复缓冲时间；
* 静默到期后新产生的告警正常展示，历史被抑制工单仍需人工审计/关闭。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Mapping, Sequence

from core.api_errors import bad_param, conflict, not_found, role_denied
from core.cache import clear_all
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time
from services import warning_common as wc
from services import warning_context as wctx
from services import warning_domains as wd

_TICKET_COLS = (
    "id, ticket_no, alarm_id, alarm_fingerprint, kind, level, source, title, detail, "
    "rule_code, rule_name, device_code, device_name, area_name, entity, point_key, param, "
    "metric, value, threshold, occurred_at, window_start_at, window_end_at, "
    "signal_recovered_at, status, assignee_uid, assignee_name, claimed_at, handle_due_at, "
    "return_count, last_return_at, rw_no, dispatched_by, dispatched_at, close_type, "
    "close_reason_code, close_note, closed_by_uid, closed_by_name, closed_at, is_legacy, "
    "suppressed_silence_id, suppressed_at, payload, version, created_at, updated_at"
)


def _tt() -> str:
    return wd.tables_for_domain(wctx.current_domain())[0]


def _insert_action_tx(*args, **kwargs):
    # 延迟导入：避免 warning → routes.envelope → warning_routes → warning_silence → warning 的循环。
    from services.warning import insert_action_tx

    return insert_action_tx(*args, **kwargs)

logger = logging.getLogger("jac_s800.warning_silence")

__all__ = [
    "list_areas",
    "preview_silence",
    "create_silence",
    "revoke_silence",
    "list_silences",
]

_SILENCE_COLS = (
    "id, domain, area_name, start_at, end_at, reason_code, note, source, status, "
    "created_by_uid, created_by_name, created_at, revoked_by_uid, revoked_by_name, "
    "revoked_at, restore_suppressed, request_id"
)

_REASON_LABELS = {
    "planned_stop": "计划停产",
    "maintenance": "设备检修",
    "model_change": "换型/换线",
    "line_stop": "临时停线",
    "other": "其他",
}


def _actor(value: Any) -> dict[str, Any]:
    return wc.actor_from_user(value)


def _need_perm(actor: Mapping[str, Any], permission: str, message: str) -> None:
    if not wc.has_perm(actor, permission):
        raise role_denied(message, detail={"required": permission,
                                          "role": actor.get("role") or "anonymous"})


def _request_id(value: Any) -> str:
    req = wc.text(value)
    if not req:
        raise bad_param("requestId 不能为空", detail={"field": "requestId"})
    if len(req) > 80:
        raise bad_param("requestId 过长（上限 80 字符）", detail={"field": "requestId"})
    return req


def _parse_range(start_at: Any, end_at: Any) -> tuple[datetime, datetime]:
    start = wc.parse_dt(start_at)
    end = wc.parse_dt(end_at)
    if not start or not end:
        raise bad_param("请输入完整的静默开始和结束时间",
                        detail={"field": "startAt/endAt"})
    if isinstance(start_at, str) and len(start_at.strip()) <= 10:
        start = start.replace(hour=0, minute=0, second=0, microsecond=0)
    if isinstance(end_at, str) and len(end_at.strip()) <= 10:
        end = end.replace(hour=23, minute=59, second=59, microsecond=0)
    if end <= start:
        raise bad_param("静默结束时间必须晚于开始时间")
    days = int(wc.config().get("maxSilenceDays") or 31)
    if end - start > timedelta(days=days):
        raise bad_param(f"单次区域静默不得超过 {days} 天")
    return start, end


def _silence_state(row: Mapping[str, Any], now_at: datetime) -> str:
    status = wc.text(row.get("status"))
    if status == "revoked":
        return "revoked"
    if status == "expired":
        return "expired"
    start = wc.parse_dt(row.get("start_at"))
    end = wc.parse_dt(row.get("end_at"))
    if end and end <= now_at:
        return "expired"
    if start and start > now_at:
        return "upcoming"
    return "active"


def _silence_dto(row: Mapping[str, Any], now_at: datetime | None = None) -> dict[str, Any]:
    at = now_at or wc.now_dt()
    state = _silence_state(row, at)
    return {
        "id": row.get("id"),
        "domain": wc.text(row.get("domain")) or "paint",
        "areaName": wc.text(row.get("area_name")),
        "startAt": fmt_time(row.get("start_at")),
        "endAt": fmt_time(row.get("end_at")),
        "reasonCode": wc.text(row.get("reason_code")) or None,
        "reasonLabel": _REASON_LABELS.get(wc.text(row.get("reason_code")), ""),
        "note": wc.text(row.get("note")) or None,
        "source": wc.text(row.get("source")) or "manual",
        "status": state,
        "createdBy": wc.text(row.get("created_by_name")) or None,
        "createdAt": fmt_time(row.get("created_at")),
        "revokedBy": wc.text(row.get("revoked_by_name")) or None,
        "revokedAt": fmt_time(row.get("revoked_at")),
        "restoreSuppressed": bool(row.get("restore_suppressed")),
    }


def list_silences(area: str | None = None, *, limit: int = 50) -> list[dict[str, Any]]:
    dom = wctx.current_domain()
    where = " WHERE domain=%s"
    args: list[Any] = [dom]
    if wc.text(area):
        where += " AND area_name=%s"
        args.append(wc.text(area))
    rows = dao_base.query(
        f"SELECT {_SILENCE_COLS} FROM jac_area_silence{where} "
        "ORDER BY start_at DESC, id DESC",
        args,
        limit=max(1, min(int(limit or 50), 200)),
    )
    at = wc.now_dt()
    return [_silence_dto(r, at) for r in rows]


def _known_areas() -> list[str]:
    dom = wctx.current_domain()
    areas: set[str] = set()
    if dom == "paint":
        try:
            from services import equipment as equipment_service

            for meta in (equipment_service._equipment_meta() or {}).values():  # noqa: SLF001
                name = wc.text(meta.get("station"))
                if name:
                    areas.add(name)
        except Exception:  # noqa: BLE001
            pass
    try:
        for row in dao_base.query(
            f"SELECT DISTINCT area_name FROM {_tt()} WHERE area_name<>''", limit=500
        ):
            name = wc.text(row.get("area_name"))
            if name:
                areas.add(name)
        for row in dao_base.query(
            "SELECT DISTINCT area_name FROM jac_area_silence "
            "WHERE domain=%s AND area_name<>''", [dom], limit=500
        ):
            name = wc.text(row.get("area_name"))
            if name:
                areas.add(name)
    except Exception:  # noqa: BLE001 - 新表未初始化时页面仍可展示台账区域
        pass
    return sorted(areas)


def list_areas() -> list[dict[str, Any]]:
    at = wc.now_dt()
    dom = wctx.current_domain()
    counts: dict[str, int] = {}
    try:
        for row in dao_base.query(
            f"SELECT area_name, COUNT(*) AS n FROM {_tt()} "
            "WHERE area_name<>'' AND status<>'已闭环' AND suppressed_silence_id IS NULL "
            "GROUP BY area_name",
            limit=500,
        ):
            counts[wc.text(row.get("area_name"))] = int(row.get("n") or 0)
    except Exception:  # noqa: BLE001
        pass
    silences: dict[str, dict[str, Any]] = {}
    try:
        rows = dao_base.query(
            f"SELECT {_SILENCE_COLS} FROM jac_area_silence "
            "WHERE status='active' AND domain=%s ORDER BY start_at ASC, id ASC",
            [dom],
            limit=500,
        )
        for row in rows:
            dto = _silence_dto(row, at)
            if dto["status"] in ("active", "upcoming"):
                silences.setdefault(dto["areaName"], dto)
    except Exception:  # noqa: BLE001
        pass
    out = []
    for name in sorted(set(_known_areas()) | set(counts) | set(silences)):
        out.append({
            "areaName": name,
            "openCount": counts.get(name, 0),
            "silence": silences.get(name),
            "silenced": bool(silences.get(name) and silences[name]["status"] == "active"),
        })
    return out


def _preview_count(cur, area: str, start: datetime, end: datetime) -> tuple[int, list[str]]:
    cur.execute(
        f"SELECT {_TICKET_COLS} FROM {_tt()} "
        "WHERE area_name=%s AND status<>'已闭环' AND suppressed_silence_id IS NULL "
        "AND COALESCE(window_end_at, occurred_at)>=%s AND occurred_at<=%s "
        "ORDER BY occurred_at DESC LIMIT 20",
        (area, start, end),
    )
    rows = cur.fetchall() or []
    cur.execute(
        f"SELECT COUNT(*) AS n FROM {_tt()} "
        "WHERE area_name=%s AND status<>'已闭环' AND suppressed_silence_id IS NULL "
        "AND COALESCE(window_end_at, occurred_at)>=%s AND occurred_at<=%s",
        (area, start, end),
    )
    total = cur.fetchone() or {}
    return int(total.get("n") or 0), [
        wc.text(r.get("ticket_no")) for r in rows if isinstance(r, dict)
    ]


def preview_silence(area: str, start_at: Any, end_at: Any) -> dict[str, Any]:
    name = wc.text(area)
    if not name:
        raise bad_param("缺少区域名称")
    start, end = _parse_range(start_at, end_at)
    with dao_base.archive() as cur:
        count, sample = _preview_count(cur, name, start, end)
    return {"areaName": name, "startAt": fmt_time(start), "endAt": fmt_time(end),
            "affected": count, "sampleTicketNos": sample}


def create_silence(
    area: str,
    actor: Any,
    *,
    request_id: str,
    start_at: Any,
    end_at: Any,
    reason_code: str = "planned_stop",
    note: str = "",
    suppress_open: bool = True,
    source: str = "manual",
) -> dict[str, Any]:
    actor_n = _actor(actor)
    _need_perm(actor_n, "warning:silence", "当前账号无区域静默权限")
    req = _request_id(request_id)
    name = wc.text(area)
    if not name:
        raise bad_param("缺少区域名称")
    start, end = _parse_range(start_at, end_at)
    reason = wc.text(reason_code) or "other"
    if reason not in _REASON_LABELS:
        raise bad_param("reasonCode 不合法", detail={"known": sorted(_REASON_LABELS)})
    src = wc.text(source) or "manual"
    if src not in ("manual", "ai_candidate"):
        src = "manual"
    now_at = wc.now_dt()
    dom = wctx.current_domain()
    silenced = 0
    silence_id = 0
    with dao_base.transaction() as cur:
        cur.execute(
            f"SELECT {_SILENCE_COLS} FROM jac_area_silence WHERE request_id=%s",
            (req,),
        )
        existing = cur.fetchone()
        if isinstance(existing, dict):
            return {
                **_silence_dto(existing, now_at),
                "affected": 0,
                "idempotent": True,
            }
        cur.execute(
            "SELECT id FROM jac_area_silence WHERE area_name=%s AND domain=%s "
            "AND status='active' AND end_at>%s AND start_at<%s AND end_at>%s FOR UPDATE",
            (name, dom, now_at, end, start),
        )
        overlap = cur.fetchone()
        if overlap:
            raise conflict(
                f"区域 {name} 在所选时段内已有生效静默，不能重复设置",
                detail={"areaName": name, "silenceId": overlap.get("id")},
            )
        from core import db_driver  # noqa: PLC0415

        silence_id = db_driver.insert_id(
            cur,
            "INSERT INTO jac_area_silence "
            "(domain, area_name, start_at, end_at, reason_code, note, source, status, "
            " created_by_uid, created_by_name, created_at, request_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, 'active', %s, %s, %s, %s)",
            (dom, name, start, end, reason, wc.clip(note, 1000) or None, src,
             wc.text(actor_n.get("uid")), wc.clip(actor_n.get("name"), 64),
             now_at, req),
            dialect=getattr(cur, "dialect", None),
        )
        if suppress_open:
            cur.execute(
                f"SELECT {_TICKET_COLS} FROM {_tt()} "
                "WHERE area_name=%s AND status<>'已闭环' AND suppressed_silence_id IS NULL "
                "AND COALESCE(window_end_at, occurred_at)>=%s AND occurred_at<=%s "
                "ORDER BY id ASC",
                (name, start, end),
            )
            rows = cur.fetchall() or []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                cur.execute(
                    f"UPDATE {_tt()} SET suppressed_silence_id=%s, "
                    "suppressed_at=%s, version=version+1, updated_at=%s "
                    "WHERE id=%s AND suppressed_silence_id IS NULL",
                    (silence_id, now_at, now_at, row["id"]),
                )
                _insert_action_tx(
                    cur, int(row["id"]), "suppressed",
                    from_status=wc.text(row.get("status")), to_status=wc.text(row.get("status")),
                    actor=actor_n, at=now_at,
                    request_id=f"suppress:{silence_id}:{row['id']}",
                    reason_code=reason,
                    note=f"区域 {name} 静默：{fmt_time(start)} ~ {fmt_time(end)}",
                    snapshot={"silenceId": silence_id, "areaName": name,
                              "startAt": fmt_time(start), "endAt": fmt_time(end)},
                )
                silenced += 1
        cur.execute(
            f"SELECT {_SILENCE_COLS} FROM jac_area_silence WHERE id=%s", (silence_id,)
        )
        created = cur.fetchone()
    clear_all()
    dto = _silence_dto(created or {}, now_at)
    return {**dto, "affected": silenced, "idempotent": False}


def revoke_silence(
    silence_id: int,
    actor: Any,
    *,
    note: str = "",
    restore_tickets: bool = False,
) -> dict[str, Any]:
    actor_n = _actor(actor)
    _need_perm(actor_n, "warning:silence", "当前账号无区域静默权限")
    try:
        sid = int(silence_id)
    except (TypeError, ValueError) as exc:
        raise bad_param("静默记录 ID 不合法") from exc
    now_at = wc.now_dt()
    restored = 0
    with dao_base.transaction() as cur:
        cur.execute(
            f"SELECT {_SILENCE_COLS} FROM jac_area_silence WHERE id=%s AND domain=%s FOR UPDATE",
            (sid, wctx.current_domain()),
        )
        raw = cur.fetchone()
        if not isinstance(raw, dict):
            raise not_found(f"区域静默记录 {sid} 不存在")
        if wc.text(raw.get("status")) != "active":
            raise conflict("该静默记录已撤销或已过期")
        cur.execute(
            "UPDATE jac_area_silence SET status='revoked', revoked_by_uid=%s, "
            "revoked_by_name=%s, revoked_at=%s, restore_suppressed=%s, note=%s "
            "WHERE id=%s",
            (wc.text(actor_n.get("uid")), wc.clip(actor_n.get("name"), 64),
             now_at, 1 if restore_tickets else 0,
             wc.clip(note, 1000) or wc.text(raw.get("note")) or None, sid),
        )
        if restore_tickets:
            cur.execute(
                f"SELECT {_TICKET_COLS} FROM {_tt()} "
                "WHERE suppressed_silence_id=%s AND status<>'已闭环' FOR UPDATE",
                (sid,),
            )
            rows = cur.fetchall() or []
            grace = int(wc.config().get("silenceRestoreGraceMinutes") or 30)
            for row in rows:
                if not isinstance(row, dict):
                    continue
                due = wc.parse_dt(row.get("handle_due_at"))
                new_due = due
                if wc.text(row.get("status")) == "处理中":
                    if not due or due <= now_at:
                        new_due = now_at + timedelta(minutes=grace)
                cur.execute(
                    f"UPDATE {_tt()} SET suppressed_silence_id=NULL, "
                    "suppressed_at=NULL, handle_due_at=%s, version=version+1, "
                    "updated_at=%s WHERE id=%s",
                    (new_due, now_at, row["id"]),
                )
                _insert_action_tx(
                    cur, int(row["id"]), "unsuppressed",
                    from_status=wc.text(row.get("status")), to_status=wc.text(row.get("status")),
                    actor=actor_n, at=now_at,
                    request_id=f"unsuppress:{sid}:{row['id']}",
                    note=wc.clip(note, 1000) or "撤销区域静默并恢复工单",
                    snapshot={"silenceId": sid, "dueAt": fmt_time(new_due)},
                )
                restored += 1
        cur.execute(
            f"SELECT {_SILENCE_COLS} FROM jac_area_silence WHERE id=%s", (sid,)
        )
        updated = cur.fetchone()
    clear_all()
    return {**_silence_dto(updated or {}, now_at),
            "restored": restored, "restoreTickets": bool(restore_tickets)}
