# -*- coding: utf-8 -*-
"""services.warning —— 预警工单闭环（人工处置唯一写模型）。

状态机：
    待处理 --确认并认领--> 处理中 --闭环--> 已闭环
    待处理/处理中 --派单--> 已派单 --闭环--> 已闭环
    处理中 --处理时限到期--> 待处理（定时任务）
    已闭环 --回撤--> 处理中/待处理（补偿式，不删除原闭环记录）

关键约束：
* 每个 alarm_id 只生成一张工单；扫描器只写检测信号，不直接关闭工单；
* 所有写动作必须带 ``requestId``（幂等）与 ``version``（乐观锁），并写流水；
* 闭环必须填处置说明，误报必须选结构化原因码；
* 派单复用既有整改工单表，确定性 rw_no 保证重试不重复建单；
* 负责人校验与权限校验在服务层完成，界面隐藏按钮只是体验优化。
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping, Sequence

from core.api_errors import bad_param, conflict, not_found, role_denied, unprocessable
from core.cache import clear_all
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, normalize_page, now
from services import warning_common as wc
from services import warning_context as wctx
from services import warning_domains as wd
from services import warning_scope as ws

logger = logging.getLogger("jac_s800.warning")


def _tt() -> str:
    """当前请求业务域的工单表名（默认涂装）。"""
    return wd.tables_for_domain(wctx.current_domain())[0]


def _at() -> str:
    """当前请求业务域的动作流水表名（默认涂装）。"""
    return wd.tables_for_domain(wctx.current_domain())[1]

__all__ = [
    "workflow_mode",
    "list_tickets",
    "get_ticket",
    "ticket_stats",
    "ticket_meta",
    "confirm_ticket",
    "dispatch_ticket",
    "close_ticket",
    "reopen_ticket",
    "reassign_ticket",
    "batch_confirm",
    "batch_close",
    "ensure_ticket_for_alarm",
    "mark_signal_recovered",
    "sweep_due_tickets",
    "backfill_tickets",
    "lock_ticket_tx",
    "insert_action_tx",
    "sync_alarm_tx",
    "ticket_dto",
    "ticket_summaries_for_alarms",
]

_TICKET_COLS = wc.TICKET_COLS

_KIND_NAMES = {
    "spc": "SPC 判异",
    "cpk": "过程能力",
    "equipment": "设备健康",
    "rectify": "整改超期",
    "supplier": "供应商风险",
    "supplier_spc": "供应商 SPC 判异",
    "ts_limit": "设备时序越限",
    "ts_anomaly": "设备时序异常",
    "ts_snapshot": "设备时序检测",
    "ts_summary": "设备时序汇总",
    "tightening_spc": "拧紧判异",
}


# ============================================================
# 基础工具
# ============================================================
def workflow_mode() -> str:
    raw = (os.environ.get("JAC_WARNING_WORKFLOW") or "on").strip().lower()
    return raw if raw in ("off", "shadow", "on") else "on"


def _actor(value: Any) -> dict[str, Any]:
    return wc.actor_from_user(value)


def _need_perm(actor: Mapping[str, Any], permission: str, message: str) -> None:
    if not wc.has_perm(actor, permission):
        raise role_denied(
            message,
            detail={"required": permission, "role": actor.get("role") or "anonymous"},
        )


def _request_id(value: Any) -> str:
    req = wc.text(value)
    if not req:
        raise bad_param("requestId 不能为空", detail={"field": "requestId"})
    if len(req) > 80:
        raise bad_param("requestId 过长（上限 80 字符）", detail={"field": "requestId"})
    return req


def _version(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError) as exc:
        raise bad_param("version 必填且必须为整数", detail={"field": "version"}) from exc
    if n < 1:
        raise bad_param("version 必须大于 0", detail={"field": "version"})
    return n


def _ticket_ref(value: Any) -> str:
    ref = wc.text(value)
    if not ref:
        raise bad_param("缺少预警工单号", detail={"field": "id"})
    return ref


def _row_has_suppressed(raw: Mapping[str, Any]) -> bool:
    return raw.get("suppressed_silence_id") is not None


def _json_dump(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, default=str)


def _state_conflict(raw: Mapping[str, Any], message: str, **extra: Any):
    detail = {
        "ticketId": wc.text(raw.get("ticket_no")),
        "version": int(raw.get("version") or 0),
        "status": wc.text(raw.get("status")),
        "assigneeName": wc.text(raw.get("assignee_name")) or None,
        "assigneeUid": wc.text(raw.get("assignee_uid")) or None,
    }
    detail.update(extra)
    return conflict(message, detail=detail)


def _check_version(raw: Mapping[str, Any], version: int) -> None:
    if int(raw.get("version") or 0) != version:
        raise _state_conflict(
            raw,
            "工单已被其他人更新，请刷新后重试",
            currentVersion=int(raw.get("version") or 0),
            expectedVersion=version,
        )


def _lock_ticket(cur, ref: str) -> dict[str, Any] | None:
    key = wc.text(ref)
    if key.isdigit():
        cur.execute(
            f"SELECT {_TICKET_COLS} FROM {_tt()} WHERE id=%s FOR UPDATE",
            (int(key),),
        )
    else:
        cur.execute(
            f"SELECT {_TICKET_COLS} FROM {_tt()} WHERE ticket_no=%s FOR UPDATE",
            (key,),
        )
    row = cur.fetchone()
    return row if isinstance(row, dict) else None


def _fetch_ticket_tx(cur, ticket_id: int) -> dict[str, Any] | None:
    cur.execute(
        f"SELECT {_TICKET_COLS} FROM {_tt()} WHERE id=%s",
        (int(ticket_id),),
    )
    row = cur.fetchone()
    return row if isinstance(row, dict) else None


def _sync_linked_rectify_tx(
    cur, rw_no: str, *, person: str, dept: str, plan_finish: datetime | None = None
) -> None:
    """预警工单是关联整改单责任人/计划时间的唯一真相源。"""
    key = wc.text(rw_no)
    if not key:
        return
    if plan_finish:
        cur.execute(
            "UPDATE jac_rectify_ticket SET resp_person=%s, resp_dept=%s, plan_finish=%s "
            "WHERE rw_no=%s",
            (wc.clip(person, 64), wc.clip(dept, 64),
             fmt_time(plan_finish)[:10], key),
        )
    else:
        cur.execute(
            "UPDATE jac_rectify_ticket SET resp_person=%s, resp_dept=%s WHERE rw_no=%s",
            (wc.clip(person, 64), wc.clip(dept, 64), key),
        )


def _check_self_claim_eligibility(actor: Mapping[str, Any], level: str) -> None:
    """真实账号认领前检查部门/联系方式；测试或系统假身份不存在时保持兼容。"""
    from services import warning_owners  # noqa: PLC0415

    user = warning_owners.get_user(wc.text(actor.get("uid")))
    if not user:
        return
    elig = warning_owners.eligibility(user, level)
    if not elig["eligible"]:
        raise bad_param(
            "当前账号暂不可认领工单：" + "；".join(elig["reasons"]),
            detail={"reasons": elig["reasons"]},
        )


def _cancel_events_tx(cur, ticket_no: str, reason: str, **kwargs: Any) -> int:
    try:
        from services import warning_notify  # noqa: PLC0415

        return warning_notify.cancel_ticket_tasks_tx(
            cur, ticket_no, reason=reason, **kwargs,
        )
    except Exception:  # noqa: BLE001 - 取消失败不影响主业务
        logger.info("取消预警通知任务失败 | ticket=%s reason=%s", ticket_no, reason, exc_info=True)
        return 0


def lock_ticket_tx(cur, ref: str) -> dict[str, Any] | None:
    """事务内锁工单（区域静默模块复用）。"""
    return _lock_ticket(cur, ref)


def _existing_action(cur, ticket_id: int, request_id: str) -> dict[str, Any] | None:
    cur.execute(
        f"SELECT * FROM {_at()} WHERE ticket_id=%s AND request_id=%s",
        (int(ticket_id), request_id),
    )
    row = cur.fetchone()
    return row if isinstance(row, dict) else None


def _action_idempotent(
    cur, raw: Mapping[str, Any], request_id: str, expected: str
) -> bool:
    hit = _existing_action(cur, int(raw["id"]), request_id)
    if not hit:
        return False
    if wc.text(hit.get("action")) != expected:
        raise conflict(
            "requestId 已用于其他操作，请生成新的 requestId",
            detail={"ticketId": wc.text(raw.get("ticket_no")),
                    "requestId": request_id},
        )
    return True


def insert_action_tx(
    cur,
    ticket_id: int,
    action: str,
    *,
    from_status: str = "",
    to_status: str = "",
    actor: Mapping[str, Any] | None = None,
    at: datetime | None = None,
    request_id: str,
    reason_code: str | None = None,
    note: str | None = None,
    related_action_id: int | None = None,
    snapshot: Mapping[str, Any] | None = None,
    action_table: str | None = None,
) -> int:
    """事务内追加一条工单流水；返回流水 id（按业务域选择动作表）。"""
    actor = dict(actor or wc.SYSTEM_ACTOR)
    from core import db_driver  # noqa: PLC0415

    table = dao_base.assert_table(action_table or _at())
    return db_driver.insert_id(
        cur,
        f"INSERT INTO {table} "
        "(ticket_id, action, from_status, to_status, actor_uid, actor_name, at, "
        " reason_code, note, request_id, related_action_id, snapshot) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            int(ticket_id), action, from_status or "", to_status or "",
            wc.text(actor.get("uid")) or "system",
            wc.text(actor.get("name")) or "系统",
            at or wc.now_dt(), wc.clip(reason_code, 64) or None,
            wc.clip(note, 1024) or None, request_id,
            int(related_action_id) if related_action_id else None,
            _json_dump(dict(snapshot)) if snapshot is not None else None,
        ),
        dialect=getattr(cur, "dialect", None),
    )


def sync_alarm_tx(
    cur,
    alarm_id: str,
    event: str,
    *,
    actor: Mapping[str, Any] | None = None,
    note: str | None = None,
    rw_no: str | None = None,
) -> None:
    """把人工动作同步到旧报警表，保证报警中心/巡检页仍看到一致状态。

    新页面以工单状态为准；旧接口是兼容视图，因此这里只做摘要同步。
    """
    key = wc.text(alarm_id)
    if not key:
        return
    actor = dict(actor or wc.SYSTEM_ACTOR)
    name = wc.clip(actor.get("name"), 64) or "系统"
    at = wc.now_dt()
    if event == "confirmed":
        cur.execute(
            "UPDATE jac_alarm_event SET status='已确认', ack_by=%s, ack_note=%s, "
            "ack_at=%s, mute_until=NULL WHERE alarm_id=%s",
            (name, wc.clip(note, 500) or None, at, key),
        )
    elif event == "returned":
        cur.execute(
            "UPDATE jac_alarm_event SET status='待处理', ack_by=NULL, ack_note=NULL, "
            "ack_at=NULL, mute_until=NULL WHERE alarm_id=%s AND status<>'已闭环'",
            (key,),
        )
    elif event == "dispatched":
        cur.execute(
            "UPDATE jac_alarm_event SET status='已派单', rw_no=%s WHERE alarm_id=%s",
            (wc.clip(rw_no, 32) or None, key),
        )
    elif event == "closed":
        cur.execute(
            "UPDATE jac_alarm_event SET status='已闭环', closed_at=%s, ack_by=%s, "
            "ack_note=%s, ack_at=COALESCE(ack_at, %s), mute_until=NULL WHERE alarm_id=%s",
            (at, name, wc.clip(note, 500) or None, at, key),
        )
    elif event == "reopened":
        # 有负责人时恢复为已确认；无负责人时回到待处理。
        cur.execute(
            "UPDATE jac_alarm_event SET "
            f"status=CASE WHEN EXISTS (SELECT 1 FROM {_tt()} "
            "WHERE alarm_id=%s AND assignee_uid IS NOT NULL) THEN '已确认' ELSE '待处理' END, "
            "closed_at=NULL, ack_note=%s, ack_at=COALESCE(ack_at, %s) WHERE alarm_id=%s",
            (key, wc.clip(note, 500) or None, at, key),
        )


# ============================================================
# 证据快照与 DTO
# ============================================================
def _point_meta(point_id: str) -> dict[str, Any]:
    if not point_id:
        return {}
    try:
        from services import points as points_service

        return points_service.get_point(point_id) or {}
    except Exception:  # noqa: BLE001
        return {}


def _first_scalar(*values: Any) -> str:
    for value in values:
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            text = wc.text(value)
            if text:
                return text
    return ""


def _snapshot_from_alarm(alarm: Mapping[str, Any]) -> dict[str, Any]:
    kind = wc.text(alarm.get("kind"))
    subject = wc.text(alarm.get("subject"))
    payload = wc.json_obj(alarm.get("payload"), {})
    if not isinstance(payload, dict):
        payload = {}
    seg = payload.get("segment") if isinstance(payload.get("segment"), dict) else {}
    win = payload.get("window") if isinstance(payload.get("window"), dict) else {}
    point = _point_meta(subject) if kind in ("spc", "cpk") else {}

    device_code = _first_scalar(
        payload.get("deviceCode"), payload.get("device_code"),
        payload.get("equipment"), payload.get("code"),
    )
    if kind in ("supplier", "supplier_spc"):
        device_code = ""
    if not device_code and kind in ("equipment", "ts_limit", "ts_anomaly"):
        device_code = subject
    if not device_code and point:
        device_code = _first_scalar(point.get("equipment"), point.get("tool"))
    if not device_code and kind in ("spc", "cpk"):
        # SPC 台账没有独立设备号时，点位 ID 是现场可定位的最小标识；
        # 不把它伪装成设备主数据，仅作为展示/跳转锚点。
        device_code = subject

    entity = _first_scalar(payload.get("entity"), payload.get("pointId"), subject)
    if kind in ("spc", "cpk"):
        entity = subject or entity
    point_key = _first_scalar(
        payload.get("pointId"), payload.get("point"),
        payload.get("pointKey"), subject if kind in ("spc", "cpk") else "",
    )
    device_name = _first_scalar(
        payload.get("deviceName"), payload.get("device_name"), payload.get("name"),
        point.get("process_name"), point.get("part"),
    ) or wc.resolve_device_name(device_code)
    area = wc.resolve_area(device_code or point_key, payload)

    occurred = (
        wc.parse_dt(alarm.get("first_seen_at"))
        or wc.dt_from_ms(payload.get("occurredMs"))
        or wc.parse_dt(payload.get("occurred_at"))
        or wc.now_dt()
    )
    start = (
        wc.dt_from_ms(seg.get("startMs")) or wc.dt_from_ms(win.get("startMs"))
        or wc.parse_dt(payload.get("windowStart")) or wc.parse_dt(seg.get("start"))
        or occurred
    )
    end = (
        wc.dt_from_ms(seg.get("endMs")) or wc.dt_from_ms(win.get("stopMs"))
        or wc.parse_dt(payload.get("windowEnd")) or wc.parse_dt(seg.get("end"))
        or wc.parse_dt(alarm.get("last_seen_at")) or start
    )
    if end < start:
        start, end = end, start

    param = wc.text(payload.get("param") or payload.get("column") or "")
    metric = wc.text(alarm.get("metric"))
    if not param and kind in ("ts_limit", "ts_anomaly"):
        param = metric

    return {
        "kind": kind,
        "level": wc.text(alarm.get("level")) or "预警",
        "source": wc.text(alarm.get("source")),
        "title": wc.clip(alarm.get("title"), 255),
        "detail": wc.clip(alarm.get("detail"), 1024),
        "ruleCode": wc.clip(alarm.get("rule_code"), 32),
        "ruleName": wc.clip(alarm.get("rule_name"), 64),
        "deviceCode": wc.clip(device_code, 128),
        "deviceName": wc.clip(device_name, 128),
        "areaName": wc.clip(area, 128),
        "entity": wc.clip(entity, 128),
        "pointKey": wc.clip(point_key, 128),
        "param": wc.clip(param, 64),
        "metric": wc.clip(metric, 64),
        "value": alarm.get("value"),
        "threshold": alarm.get("threshold"),
        "occurredAt": occurred,
        "windowStartAt": start,
        "windowEndAt": end,
        "payload": payload,
    }


def _initial_state(alarm: Mapping[str, Any]) -> dict[str, Any]:
    """旧报警迁移到工单时的状态映射；历史数据不伪造新处置结论。"""
    status = wc.text(alarm.get("status"))
    ack_by = wc.text(alarm.get("ack_by")) or None
    ack_note = wc.text(alarm.get("ack_note")) or None
    closed_at = wc.parse_dt(alarm.get("closed_at"))
    rw_no = wc.text(alarm.get("rw_no")) or None
    base: dict[str, Any] = {
        "status": "待处理",
        "assignee_uid": None,
        "assignee_name": None,
        "assignee_dept": None,
        "assign_source": "legacy",
        "owner_rule_id": None,
        "backup_assignee_uid": None,
        "backup_assignee_name": None,
        "claimed_at": None,
        "handle_due_at": None,
        "rw_no": None,
        "dispatched_by": None,
        "dispatched_at": None,
        "close_type": None,
        "close_reason_code": None,
        "close_note": None,
        "closed_by_uid": None,
        "closed_by_name": None,
        "closed_at": None,
        "is_legacy": 0,
    }
    if status == "已闭环":
        base.update({
            "status": "已闭环",
            "close_type": "历史迁移",
            "close_reason_code": "legacy",
            "close_note": ack_note or "历史数据迁移：无处置说明",
            "closed_by_name": ack_by,
            "closed_at": closed_at or wc.parse_dt(alarm.get("last_seen_at")),
            "is_legacy": 1,
        })
        return base
    if rw_no:
        base.update({
            "status": "已派单",
            "rw_no": rw_no,
            "assignee_name": ack_by,
            "is_legacy": 1,
        })
        return base
    if status in ("已确认", "已静默") and ack_by:
        base.update({
            "status": "处理中",
            "assignee_name": ack_by,
            "claimed_at": wc.parse_dt(alarm.get("ack_at")),
            "is_legacy": 1,
        })
    return base


def _active_silence_at(area: str, at: datetime) -> int | None:
    if not area or not at:
        return None
    try:
        row = dao_base.query_one(
            "SELECT id FROM jac_area_silence WHERE area_name=%s AND status='active' "
            "AND start_at<=%s AND end_at>=%s ORDER BY id DESC LIMIT 1",
            (area, at, at),
        )
        return int(row["id"]) if row else None
    except Exception:  # noqa: BLE001 - 静默查询失败不阻塞建单
        return None


def ensure_ticket_for_alarm(
    alarm_id: str, *, force: bool = False, notify: bool = True
) -> str | None:
    """按检测信号幂等生成预警工单；新工单在同一事务内写入无主通知任务。"""
    if workflow_mode() == "off" and not force:
        return None
    key = wc.text(alarm_id)
    if not key:
        return None

    alarm = dao_base.query_one(
        "SELECT alarm_id, fingerprint, kind, level, source, subject, title, detail, "
        "rule_code, rule_name, metric, value, threshold, first_seen_at, last_seen_at, "
        "occur_count, status, ack_by, ack_note, ack_at, rw_no, closed_at, payload "
        "FROM jac_alarm_event WHERE alarm_id=%s",
        [key],
    )
    if not alarm:
        return None
    tables = wd.tables_for_kind(alarm.get("kind"))
    if not tables:
        return None
    ticket_table, action_table = tables
    existing = dao_base.query_one(
        f"SELECT ticket_no FROM {ticket_table} WHERE alarm_id=%s", [key]
    )
    if existing:
        return wc.text(existing.get("ticket_no")) or None

    domain = wd.domain_for_kind(alarm.get("kind"))
    is_paint = domain == wd.PIPELINE_DOMAIN
    snap = _snapshot_from_alarm(alarm)
    init = _initial_state(alarm)
    occurred = snap["occurredAt"]
    area = snap["areaName"]
    # 新建工单按“最近一次命中”判断区域静默（仅涂装域）；历史回填沿用原信号 last_seen。
    silence_check_at = wc.parse_dt(alarm.get("last_seen_at")) or occurred
    silence_id = (
        _active_silence_at(area, silence_check_at)
        if is_paint and init["status"] != "已闭环" else None
    )
    ticket_no = wc.ticket_no_for(key)
    row = {
        "ticket_no": ticket_no,
        "alarm_id": key,
        "alarm_fingerprint": wc.clip(alarm.get("fingerprint"), 40),
        "kind": snap["kind"],
        "level": snap["level"],
        "source": snap["source"],
        "title": snap["title"],
        "detail": snap["detail"],
        "rule_code": snap["ruleCode"],
        "rule_name": snap["ruleName"],
        "device_code": snap["deviceCode"],
        "device_name": snap["deviceName"],
        "area_name": area,
        "entity": snap["entity"],
        "point_key": snap["pointKey"],
        "param": snap["param"],
        "metric": snap["metric"],
        "value": snap["value"],
        "threshold": snap["threshold"],
        "occurred_at": occurred,
        "window_start_at": snap["windowStartAt"],
        "window_end_at": snap["windowEndAt"],
        "signal_recovered_at": (
            wc.parse_dt(alarm.get("closed_at"))
            if init["status"] == "已闭环" else None
        ),
        **init,
        # 新建自动工单还没有责任人，不应标成历史来源。
        "assign_source": "legacy" if init.get("is_legacy") else "",
        "suppressed_silence_id": silence_id,
        "suppressed_at": occurred if silence_id else None,
        "payload": _json_dump(snap["payload"]),
        "version": 1,
        "created_at": wc.now_dt(),
        "updated_at": wc.now_dt(),
    }
    cols = list(row)
    try:
        with dao_base.transaction() as cur:
            from core import db_driver  # noqa: PLC0415

            ticket_id = db_driver.insert_id(
                cur,
                f"INSERT INTO {dao_base.assert_table(ticket_table)} ({', '.join(cols)}) "
                f"VALUES ({', '.join(['%s'] * len(cols))})",
                tuple(row[k] for k in cols),
                dialect=getattr(cur, "dialect", None),
            )
            insert_action_tx(
                cur, int(ticket_id), "created",
                from_status="", to_status=row["status"],
                actor=wc.SYSTEM_ACTOR, request_id=f"create:{key}",
                note="由检测信号生成预警工单",
                snapshot={
                    "alarmId": key,
                    "alarmStatus": wc.text(alarm.get("status")),
                    "suppressedSilenceId": silence_id,
                    "domain": domain,
                },
                action_table=action_table,
            )
            # 自动建单通知只属于涂装预警主流程；拧紧使用自己的 outbox。
            now_at = wc.now_dt()
            recent = bool(occurred and (now_at - occurred) <= timedelta(days=7))
            if (
                is_paint and notify and recent and not silence_id
                and not init.get("is_legacy")
                and init.get("status") == "待处理" and not init.get("assignee_uid")
            ):
                from services import warning_notify  # noqa: PLC0415

                warning_notify.enqueue_event_tx(
                    cur, warning_notify.EV_CREATED, row, now_at=now_at,
                )
    except Exception as exc:  # noqa: BLE001
        try:
            from core import db_driver

            dup = bool(db_driver.is_duplicate_key(exc))
        except Exception:  # noqa: BLE001
            dup = "Duplicate" in str(exc) or "duplicate" in str(exc).lower()
        if not dup:
            raise
        again = dao_base.query_one(
            f"SELECT ticket_no FROM {ticket_table} WHERE alarm_id=%s", [key]
        )
        return wc.text((again or {}).get("ticket_no")) or None
    clear_all()
    return ticket_no


def mark_signal_recovered(alarm_id: str, *, at: datetime | None = None) -> None:
    """检测信号恢复：只写工单的恢复标记，不关闭人工工单。"""
    key = wc.text(alarm_id)
    if not key:
        return
    try:
        dao_base.execute(
            f"UPDATE {_tt()} SET signal_recovered_at=COALESCE(signal_recovered_at, %s) "
            "WHERE alarm_id=%s AND status<>'已闭环'",
            [at or wc.now_dt(), key],
        )
    except Exception:  # noqa: BLE001 - 恢复标记失败不影响扫描
        logger.debug("更新预警工单信号恢复标记失败 | alarm_id=%s", key, exc_info=True)


def _close_type_meta(code: str) -> dict[str, Any] | None:
    for item in wc.config().get("closeTypes") or []:
        if wc.text(item.get("code")) == code:
            return item
    return None


def _validate_close(close_type: Any, reason_code: Any, note: Any) -> tuple[str, str | None, str]:
    ct = wc.text(close_type)
    meta = _close_type_meta(ct)
    if not meta:
        known = [wc.text(x.get("code")) for x in (wc.config().get("closeTypes") or [])]
        raise bad_param(
            "closeType 不合法",
            detail={"field": "closeType", "known": known},
        )
    text = wc.text(note)
    if not text:
        raise unprocessable("闭环处置说明不能为空", detail={"field": "note"})
    if len(text) > 1000:
        text = text[:1000]
    rc = wc.text(reason_code) or None
    allowed = {
        wc.text(x.get("code"))
        for x in (meta.get("reasonCodes") or [])
        if isinstance(x, dict)
    }
    if meta.get("requiresReason") and not rc:
        raise unprocessable(
            f"{ct}必须选择原因码",
            detail={"field": "reasonCode", "allowed": sorted(allowed)},
        )
    if rc and rc not in allowed:
        raise bad_param(
            "reasonCode 与闭环类型不匹配",
            detail={"field": "reasonCode", "allowed": sorted(allowed)},
        )
    return ct, rc, text


def _parse_due(due_at: Any, due_minutes: Any) -> datetime:
    cfg = wc.config()
    now_at = wc.now_dt()
    minutes = None
    if due_minutes is not None and due_minutes != "":
        try:
            minutes = int(due_minutes)
        except (TypeError, ValueError) as exc:
            raise bad_param("dueMinutes 必须为整数", detail={"field": "dueMinutes"}) from exc
        if minutes < 1:
            raise bad_param("处理时限必须大于 0 分钟", detail={"field": "dueMinutes"})
        due = now_at + timedelta(minutes=minutes)
    elif due_at:
        due = wc.parse_dt(due_at)
        if due is None:
            raise bad_param("dueAt 时间格式不合法", detail={"field": "dueAt"})
    else:
        minutes = int(cfg.get("defaultDueMinutes") or 120)
        due = now_at + timedelta(minutes=minutes)
    max_days = int(cfg.get("maxDueDays") or 7)
    if due <= now_at:
        raise bad_param("处理时限必须晚于当前时间", detail={"field": "dueAt"})
    if due > now_at + timedelta(days=max_days):
        raise bad_param(f"处理时限不得超过 {max_days} 天", detail={"field": "dueAt"})
    return due


def _parse_plan_finish(value: Any) -> datetime:
    raw = wc.text(value)
    now_at = wc.now_dt()
    if not raw:
        dt = now_at + timedelta(days=3)
        return dt.replace(hour=23, minute=59, second=59, microsecond=0)
    dt = wc.parse_dt(raw)
    if dt is None:
        raise bad_param("planFinish 时间格式不合法", detail={"field": "planFinish"})
    if len(raw) <= 10:
        dt = dt.replace(hour=23, minute=59, second=59, microsecond=0)
    return dt


def _evidence_target(raw: Mapping[str, Any]) -> dict[str, Any]:
    kind = wc.text(raw.get("kind"))
    typ = "ticket"
    if kind.startswith("ts_") and kind not in ("ts_snapshot", "ts_summary"):
        typ = "ts"
    elif kind == "equipment":
        typ = "pdm"
    elif kind in ("spc", "cpk"):
        typ = "spc"
    elif kind == "tightening_spc" or kind.startswith("tightening"):
        typ = "tightening"
    payload = wc.json_obj(raw.get("payload"), {})
    return {
        "type": typ,
        "deviceCode": wc.text(raw.get("device_code")),
        "entity": wc.text(raw.get("entity")),
        "pointKey": wc.text(raw.get("point_key")),
        "param": wc.text(raw.get("param")),
        "windowStartMs": wc.dt_to_ms(raw.get("window_start_at")),
        "windowEndMs": wc.dt_to_ms(raw.get("window_end_at")),
        "occurredAtMs": wc.dt_to_ms(raw.get("occurred_at")),
        "alarmId": wc.text(raw.get("alarm_id")),
        "anomalyId": wc.text(payload.get("anomalyId")) or None,
        "ruleCode": wc.text(raw.get("rule_code")) or None,
    }


def _caps(raw: Mapping[str, Any], actor: Mapping[str, Any] | None) -> tuple[dict[str, bool], dict[str, str]]:
    status = wc.text(raw.get("status"))
    suppressed = _row_has_suppressed(raw)
    actor = actor or {}
    uid = wc.text(actor.get("uid"))
    assignee = wc.text(raw.get("assignee_uid"))
    actions = {
        "confirm": False,
        "dispatch": False,
        "close": False,
        "reassign": False,
        "reopen": False,
        "viewEvidence": True,
    }
    reasons: dict[str, str] = {}
    if suppressed:
        reason = "区域静默中，撤销静默后再处理"
        for key in ("confirm", "dispatch", "close", "reassign", "reopen"):
            reasons[key] = reason
        return actions, reasons

    if status == "待处理" and not wc.text(raw.get("rw_no")) and wc.has_perm(actor, "warning:confirm"):
        actions["confirm"] = True
    elif status != "待处理":
        reasons["confirm"] = "仅待处理工单可确认"
    elif wc.text(raw.get("rw_no")):
        reasons["confirm"] = "工单已派单"
    else:
        reasons["confirm"] = "当前账号无确认权限"

    if status in ("待处理", "处理中") and not wc.text(raw.get("rw_no")):
        if wc.has_perm(actor, "warning:dispatch"):
            actions["dispatch"] = True
        else:
            reasons["dispatch"] = "当前账号无派单权限"
    else:
        reasons["dispatch"] = "当前状态不可派单"

    if status in ("处理中", "已派单"):
        if not assignee:
            reasons["close"] = "工单尚无已绑定处理人，请先转派"
        elif uid != assignee:
            name = wc.text(raw.get("assignee_name")) or "其他处理人"
            reasons["close"] = f"仅当前处理人（{name}）可闭环"
        elif not wc.has_perm(actor, "warning:close"):
            reasons["close"] = "当前账号无闭环权限"
        else:
            actions["close"] = True
    else:
        reasons["close"] = "仅处理中或已派单工单可闭环"

    if status in ("处理中", "已派单"):
        if wc.has_perm(actor, "warning:dispatch"):
            actions["reassign"] = True
        else:
            reasons["reassign"] = "当前账号无派单/转派权限"

    if status == "已闭环":
        if raw.get("is_legacy"):
            reasons["reopen"] = "历史迁移工单不支持回撤"
        elif wc.text(raw.get("closed_by_uid")) == uid or wc.has_perm(actor, "warning:reopen"):
            actions["reopen"] = True
        else:
            reasons["reopen"] = "仅闭环操作人或具备回撤权限者可回撤"
    else:
        reasons["reopen"] = "仅已闭环工单可回撤"
    return actions, reasons


def _action_dto(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "action": wc.text(row.get("action")),
        "fromStatus": wc.text(row.get("from_status")),
        "toStatus": wc.text(row.get("to_status")),
        "actorUid": wc.text(row.get("actor_uid")) or None,
        "actorName": wc.text(row.get("actor_name")) or None,
        "at": fmt_time(row.get("at")),
        "reasonCode": wc.text(row.get("reason_code")) or None,
        "note": wc.text(row.get("note")) or None,
        "requestId": wc.text(row.get("request_id")) or None,
        "relatedActionId": row.get("related_action_id"),
        "voidedByActionId": row.get("voided_by_action_id"),
        "snapshot": wc.json_obj(row.get("snapshot"), {}),
    }


def ticket_dto(
    raw: Mapping[str, Any],
    actor: Mapping[str, Any] | None = None,
    *,
    detail: bool = False,
) -> dict[str, Any]:
    actions, reasons = _caps(raw, actor)
    now_at = wc.now_dt()
    due = wc.parse_dt(raw.get("handle_due_at"))
    overdue = bool(
        wc.text(raw.get("status")) == "处理中" and due and due <= now_at
    )
    remaining = int((due - now_at).total_seconds() // 60) if due else None
    payload = wc.json_obj(raw.get("payload"), {})
    status_value = wc.text(raw.get("status"))
    has_owner = bool(wc.text(raw.get("assignee_uid")))
    if status_value == "已闭环":
        ownership = "closed"
    elif status_value == "已派单":
        ownership = "dispatched"
    elif status_value == "处理中":
        ownership = "assigned"
    elif has_owner:
        ownership = "assigned"
    elif int(raw.get("return_count") or 0) > 0:
        ownership = "returned"
    else:
        ownership = "unassigned"
    out: dict[str, Any] = {
        "id": raw.get("id"),
        "ticketNo": wc.text(raw.get("ticket_no")),
        "alarmId": wc.text(raw.get("alarm_id")),
        "kind": wc.text(raw.get("kind")),
        "kindName": _KIND_NAMES.get(wc.text(raw.get("kind")), wc.text(raw.get("kind"))),
        "level": wc.text(raw.get("level")),
        "source": wc.text(raw.get("source")),
        "title": wc.text(raw.get("title")),
        "detail": wc.text(raw.get("detail")),
        "ruleCode": wc.text(raw.get("rule_code")) or None,
        "ruleName": wc.text(raw.get("rule_name")) or None,
        "deviceCode": wc.text(raw.get("device_code")),
        "deviceName": wc.text(raw.get("device_name")),
        "areaName": wc.text(raw.get("area_name")),
        "entity": wc.text(raw.get("entity")),
        "pointKey": wc.text(raw.get("point_key")),
        "param": wc.text(raw.get("param")),
        "metric": wc.text(raw.get("metric")),
        "value": raw.get("value"),
        "threshold": raw.get("threshold"),
        "occurredAt": fmt_time(raw.get("occurred_at")),
        "windowStart": fmt_time(raw.get("window_start_at")),
        "windowEnd": fmt_time(raw.get("window_end_at")),
        "signalRecovered": bool(raw.get("signal_recovered_at")),
        "signalRecoveredAt": fmt_time(raw.get("signal_recovered_at")),
        "status": wc.text(raw.get("status")),
        "assigneeUid": wc.text(raw.get("assignee_uid")) or None,
        "assigneeName": wc.text(raw.get("assignee_name")) or None,
        "assigneeDept": wc.text(raw.get("assignee_dept")) or None,
        "assignSource": wc.text(raw.get("assign_source")) or None,
        "ownerRuleId": raw.get("owner_rule_id"),
        "backupAssigneeUid": wc.text(raw.get("backup_assignee_uid")) or None,
        "backupAssigneeName": wc.text(raw.get("backup_assignee_name")) or None,
        "ownershipStatus": ownership,
        "claimedAt": fmt_time(raw.get("claimed_at")),
        "handleDueAt": fmt_time(raw.get("handle_due_at")),
        "overdue": overdue,
        "remainingMinutes": remaining,
        "returnCount": int(raw.get("return_count") or 0),
        "lastReturnAt": fmt_time(raw.get("last_return_at")),
        "rwNo": wc.text(raw.get("rw_no")) or None,
        "dispatchedBy": wc.text(raw.get("dispatched_by")) or None,
        "dispatchedAt": fmt_time(raw.get("dispatched_at")),
        "closeType": wc.text(raw.get("close_type")) or None,
        "closeReasonCode": wc.text(raw.get("close_reason_code")) or None,
        "closeNote": wc.text(raw.get("close_note")) or None,
        "closedByUid": wc.text(raw.get("closed_by_uid")) or None,
        "closedByName": wc.text(raw.get("closed_by_name")) or None,
        "closedAt": fmt_time(raw.get("closed_at")),
        "isLegacy": bool(raw.get("is_legacy")),
        "suppressed": _row_has_suppressed(raw),
        "suppressedSilenceId": raw.get("suppressed_silence_id"),
        "suppressedAt": fmt_time(raw.get("suppressed_at")),
        "version": int(raw.get("version") or 1),
        "createdAt": fmt_time(raw.get("created_at")),
        "updatedAt": fmt_time(raw.get("updated_at")),
        "actions": actions,
        "disabledReasons": reasons,
        "evidenceTarget": _evidence_target(raw),
        "payload": payload if detail else None,
    }
    if detail:
        # 避免列表响应带 payload；详情才给原始证据。
        out["payload"] = payload
    else:
        out.pop("payload", None)
    return out


def _linked_rectify(rw_no: str) -> dict[str, Any] | None:
    rw = wc.text(rw_no)
    if not rw:
        return None
    row = dao_base.query_one(
        "SELECT rw_no, status, resp_dept, resp_person, plan_finish, actual_finish, "
        "verify_result, feedback_kb, kb_doc_id FROM jac_rectify_ticket WHERE rw_no=%s",
        [rw],
    )
    if not row:
        return None
    return {
        "rwNo": rw,
        "status": wc.text(row.get("status")),
        "dept": wc.text(row.get("resp_dept")),
        "person": wc.text(row.get("resp_person")),
        "planFinish": fmt_time(row.get("plan_finish")),
        "actualFinish": fmt_time(row.get("actual_finish")),
        "verifyResult": wc.text(row.get("verify_result")) or None,
        "feedbackKb": wc.text(row.get("feedback_kb")),
        "kbDocId": wc.text(row.get("kb_doc_id")) or None,
    }


def _ticket_row(ref: str) -> dict[str, Any] | None:
    key = wc.text(ref)
    if key.isdigit():
        return dao_base.query_one(
            f"SELECT {_TICKET_COLS} FROM {_tt()} WHERE id=%s", [int(key)]
        )
    return dao_base.query_one(
        f"SELECT {_TICKET_COLS} FROM {_tt()} WHERE ticket_no=%s", [key]
    )


def find_ticket_by_alarm(alarm_id: str) -> dict[str, Any] | None:
    """按检测信号 ID 查工单摘要（旧接口兼容适配用）。"""
    row = _ticket_row(wc.ticket_no_for(alarm_id))
    if row and wc.text(row.get("alarm_id")) == wc.text(alarm_id):
        return row
    return dao_base.query_one(
        f"SELECT {_TICKET_COLS} FROM {_tt()} WHERE alarm_id=%s",
        [wc.text(alarm_id)],
    )


def _notification_summaries(
    ticket_nos: list[str], domain: str = "paint"
) -> dict[str, dict[str, Any]]:
    """批量读取工单通知摘要（避免告警列表 N+1 查询）。"""
    if not ticket_nos:
        return {}
    try:
        from services import warning_notify

        biz_type = wd.biz_type_for_domain(domain)
        marks = ",".join(["%s"] * len(ticket_nos))
        rows = dao_base.query(
            "SELECT id, biz_id, event, channel, recipient_role, target_name, status, "
            "attempts, last_error, created_at, sent_at FROM jac_notify_outbox "
            f"WHERE biz_type=%s AND biz_id IN ({marks}) ORDER BY id DESC",
            [biz_type] + ticket_nos,
            limit=min(max(len(ticket_nos) * 20, 50), 1500),
        )
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            grouped.setdefault(wc.text(row.get("biz_id")), []).append(row)
        out: dict[str, dict[str, Any]] = {}
        for ticket_no in ticket_nos:
            items = grouped.get(ticket_no, [])
            counts: dict[str, int] = {}
            for item in items:
                st = wc.text(item.get("status"))
                if st:
                    counts[st] = counts.get(st, 0) + 1
            latest = items[0] if items else None
            if latest:
                st = wc.text(latest.get("status"))
                ch = wc.text(latest.get("channel"))
                ev = wc.text(latest.get("event"))
                out[ticket_no] = {
                    "total": len(items),
                    "counts": counts,
                    "pending": counts.get("pending", 0) + counts.get("sending", 0),
                    "sent": counts.get("sent", 0),
                    "failed": counts.get("failed", 0) + counts.get("dead", 0) + counts.get("blocked", 0),
                    "blocked": counts.get("blocked", 0),
                    "latest": {
                        "event": ev,
                        "eventLabel": warning_notify.EVENT_LABELS.get(ev, ev),
                        "channel": ch,
                        "channelLabel": warning_notify.CHANNEL_LABELS.get(ch, ch),
                        "status": st,
                        "statusLabel": warning_notify.STATUS_LABELS.get(st, st),
                        "createdAt": fmt_time(latest.get("created_at")),
                        "lastError": wc.text(latest.get("last_error")) or None,
                    },
                }
            else:
                out[ticket_no] = {
                    "total": 0, "counts": {}, "pending": 0, "sent": 0,
                    "failed": 0, "blocked": 0, "latest": None,
                }
        return out
    except Exception:  # noqa: BLE001 - 通知摘要读取失败不影响列表
        return {}


def ticket_summaries_for_alarms(
    alarm_ids: Sequence[str] | list[str],
    actor: Any = None,
    *,
    domains: Sequence[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """按 alarm_id 批量组装告警列表行所需的预警工单摘要与能力标志。

    - 默认按业务域依次查询对应工单表（涂装 / 拧紧 / 供应商 / 整改）；
    - 未生成工单或不在涂装真实告警范围的返回 ``available=False`` + 原因；
    - 可见工单返回与 WarningTickets 页面一致的 ``actions/disabledReasons``；
    - 额外附加 ``domain`` 字段与批量通知摘要 ``notificationSummary``。
    """
    ids = list(dict.fromkeys(wc.text(x) for x in (alarm_ids or []) if wc.text(x)))
    if not ids:
        return {}
    out: dict[str, dict[str, Any]] = {
        aid: {"available": False, "reason": "尚未生成预警工单"} for aid in ids
    }
    domain_names = [
        d for d in (domains if domains is not None else tuple(wd.DOMAINS.keys()))
        if d in wd.DOMAINS
    ]
    resolved: set[str] = set()
    had_error = False
    for domain in domain_names:
        try:
            with wctx.use_domain(domain):
                marks = ",".join(["%s"] * len(ids))
                rows = dao_base.query(
                    f"SELECT {_TICKET_COLS} FROM {_tt()} WHERE alarm_id IN ({marks}) ORDER BY id ASC",
                    ids,
                    limit=max(len(ids) * 2, 50),
                )
                ticket_nos = [
                    wc.text(r.get("ticket_no")) for r in rows if wc.text(r.get("ticket_no"))
                ]
                notif_map = _notification_summaries(ticket_nos, domain)
                actor_n = _actor(actor)
                for row in rows:
                    aid = wc.text(row.get("alarm_id"))
                    if not aid or aid in resolved:
                        continue
                    resolved.add(aid)
                    ticket_no = wc.text(row.get("ticket_no"))
                    dto = ticket_dto(row, actor_n)
                    visible = is_ticket_visible(ticket_no)
                    actions = dto.get("actions") if visible else {
                        "confirm": False, "dispatch": False, "close": False,
                        "reassign": False, "reopen": False, "viewEvidence": True,
                    }
                    reasons = dict(dto.get("disabledReasons") or {})
                    if not visible:
                        reason = "历史告警或不在涂装真实告警范围"
                        reasons = {
                            "confirm": reason, "dispatch": reason, "close": reason,
                            "reassign": reason, "reopen": reason,
                        }
                    out[aid] = {
                        "available": visible,
                        "reason": None if visible else "历史告警或不在涂装真实告警范围",
                        "domain": domain,
                        "ticketNo": ticket_no,
                        "alarmId": aid,
                        "kind": dto.get("kind"),
                        "kindName": dto.get("kindName"),
                        "level": dto.get("level"),
                        "source": dto.get("source"),
                        "title": dto.get("title"),
                        "detail": dto.get("detail"),
                        "deviceCode": dto.get("deviceCode"),
                        "deviceName": dto.get("deviceName"),
                        "areaName": dto.get("areaName"),
                        "entity": dto.get("entity"),
                        "metric": dto.get("metric"),
                        "ruleCode": dto.get("ruleCode"),
                        "ruleName": dto.get("ruleName"),
                        "occurredAt": dto.get("occurredAt"),
                        "windowStart": dto.get("windowStart"),
                        "windowEnd": dto.get("windowEnd"),
                        "evidenceTarget": dto.get("evidenceTarget"),
                        "status": dto.get("status"),
                        "assigneeUid": dto.get("assigneeUid"),
                        "assigneeName": dto.get("assigneeName"),
                        "assigneeDept": dto.get("assigneeDept"),
                        "assignSource": dto.get("assignSource"),
                        "backupAssigneeUid": dto.get("backupAssigneeUid"),
                        "backupAssigneeName": dto.get("backupAssigneeName"),
                        "ownershipStatus": dto.get("ownershipStatus"),
                        "handleDueAt": dto.get("handleDueAt"),
                        "overdue": dto.get("overdue"),
                        "remainingMinutes": dto.get("remainingMinutes"),
                        "returnCount": dto.get("returnCount"),
                        "rwNo": dto.get("rwNo"),
                        "suppressed": dto.get("suppressed"),
                        "suppressedSilenceId": dto.get("suppressedSilenceId"),
                        "isLegacy": dto.get("isLegacy"),
                        "closeType": dto.get("closeType"),
                        "closeNote": dto.get("closeNote"),
                        "closedByName": dto.get("closedByName"),
                        "closedAt": dto.get("closedAt"),
                        "version": dto.get("version"),
                        "actions": actions,
                        "disabledReasons": reasons,
                        "notificationSummary": notif_map.get(ticket_no) or {
                            "total": 0, "counts": {}, "pending": 0, "sent": 0,
                            "failed": 0, "blocked": 0, "latest": None,
                        },
                    }
        except Exception as exc:  # noqa: BLE001 - 单域失败不影响其它域/告警列表
            had_error = True
            logger.warning("按业务域关联预警工单摘要失败 | domain=%s | %s", domain, exc)
    if had_error:
        for aid in ids:
            if aid not in resolved:
                out[aid] = {"available": False, "reason": "预警工单数据暂不可用"}
    return out


def is_ticket_visible(ref: str) -> bool:
    """工单是否属于涂装域真实告警展示范围（用于详情/动作接口兜底）。"""
    raw = _ticket_row(_ticket_ref(ref))
    if not raw:
        return False
    if wctx.current_domain() != "paint":
        return True
    scope_sql, scope_args = ws.where_clause("t")
    hit = dao_base.scalar(
        f"SELECT 1 AS n FROM {_tt()} t "
        f"WHERE t.ticket_no=%s AND ({scope_sql})",
        [wc.text(raw.get("ticket_no"))] + scope_args,
        0,
    )
    return bool(hit)


def get_ticket(
    ref: str, actor: Any = None, *, scope: str | None = None
) -> dict[str, Any] | None:
    raw = _ticket_row(_ticket_ref(ref))
    if not raw:
        return None
    if wc.text(scope) == "paint" and not is_ticket_visible(ref):
        return None
    dto = ticket_dto(raw, _actor(actor), detail=True)
    rows = dao_base.query(
        f"SELECT * FROM {_at()} WHERE ticket_id=%s ORDER BY at ASC, id ASC",
        [raw["id"]],
        limit=500,
    )
    dto["timeline"] = [_action_dto(x) for x in rows]
    dto["linkedRectify"] = _linked_rectify(wc.text(raw.get("rw_no")))
    try:
        from services import warning_notify  # noqa: PLC0415

        dto["notifications"] = warning_notify.list_ticket_notifications(
            wc.text(raw.get("ticket_no")), limit=100
        )
    except Exception:  # noqa: BLE001 - 通知记录读取失败不影响详情
        dto["notifications"] = []
    return dto


# ============================================================
# 列表 / 统计 / 元数据
# ============================================================
def list_tickets(
    actor: Any,
    *,
    status: str | None = None,
    level: str | None = None,
    kind: str | None = None,
    area: str | None = None,
    device: str | None = None,
    assignee_uid: str | None = None,
    mine: bool = False,
    overdue: bool = False,
    ownership: str | None = None,
    suppressed: str = "exclude",
    keyword: str | None = None,
    start: str | None = None,
    end: str | None = None,
    page: int = 1,
    page_size: int = 20,
    scope: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    actor_n = _actor(actor)
    page_no, size = normalize_page(page, page_size)
    where: list[str] = []
    args: list[Any] = []
    status_text = wc.text(status)
    if status_text:
        if status_text == "active":
            where.append("status IN ('待处理','处理中','已派单')")
        else:
            parts = [p.strip() for p in status_text.split(",") if p.strip()]
            if parts:
                marks = ", ".join(["%s"] * len(parts))
                where.append(f"status IN ({marks})")
                args.extend(parts)
    if wc.text(level):
        where.append("level=%s")
        args.append(wc.text(level))
    if wc.text(kind):
        where.append("kind=%s")
        args.append(wc.text(kind))
    if wc.text(area):
        where.append("area_name=%s")
        args.append(wc.text(area))
    if wc.text(device):
        where.append("(device_code LIKE %s OR device_name LIKE %s OR entity LIKE %s)")
        like = f"%{wc.text(device)}%"
        args.extend([like, like, like])
    if mine:
        where.append("assignee_uid=%s")
        args.append(wc.text(actor_n.get("uid")))
    elif wc.text(assignee_uid):
        where.append("assignee_uid=%s")
        args.append(wc.text(assignee_uid))
    if overdue:
        where.append("status='处理中' AND handle_due_at IS NOT NULL AND handle_due_at<=%s")
        args.append(wc.now_dt())
    own = wc.text(ownership).lower()
    if own == "unassigned":
        where.append("status='待处理' AND assignee_uid IS NULL AND return_count=0")
    elif own == "returned":
        where.append("status='待处理' AND assignee_uid IS NULL AND return_count>0")
    elif own == "assigned":
        where.append("status='处理中' AND assignee_uid IS NOT NULL")
    elif own == "dispatched":
        where.append("status='已派单'")
    sup = wc.text(suppressed).lower() or "exclude"
    if sup == "exclude":
        where.append("suppressed_silence_id IS NULL")
    elif sup == "only":
        where.append("suppressed_silence_id IS NOT NULL")
    if wc.text(keyword):
        like = f"%{wc.text(keyword)}%"
        where.append(
            "(ticket_no LIKE %s OR title LIKE %s OR detail LIKE %s OR device_code LIKE %s "
            "OR alarm_id LIKE %s OR rw_no LIKE %s OR assignee_name LIKE %s)"
        )
        args.extend([like] * 7)
    sdt = wc.parse_dt(start) if wc.text(start) else None
    edt = wc.parse_dt(end) if wc.text(end) else None
    if sdt:
        where.append("occurred_at>=%s")
        args.append(sdt)
    if edt:
        where.append("occurred_at<=%s")
        args.append(edt)
    if wc.text(scope) == "paint" and wctx.current_domain() == "paint":
        scope_sql, scope_args = ws.where_clause("t")
        where.append(f"({scope_sql})")
        args.extend(scope_args)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    order = (
        " ORDER BY CASE status WHEN '已闭环' THEN 1 ELSE 0 END, "
        "CASE WHEN status='处理中' AND handle_due_at IS NOT NULL AND handle_due_at<=%s THEN 0 ELSE 1 END, "
        "COALESCE(handle_due_at, occurred_at) DESC, id DESC"
    )
    # 占位符顺序：WHERE 在前、ORDER BY（超时优先）在后，参数不能放反。
    query_args = list(args) + [wc.now_dt()]
    base = f"SELECT {_TICKET_COLS} FROM {_tt()} t{clause}{order}"
    rows, total = dao_base.paginate(
        base, query_args, page=page_no, page_size=size,
    )
    return [ticket_dto(r, actor_n) for r in rows], total


def ticket_stats(actor: Any = None, *, scope: str | None = None) -> dict[str, Any]:
    now_at = wc.now_dt()
    day_start = now_at.replace(hour=0, minute=0, second=0, microsecond=0)
    scope_sql, scope_args = ("", [])
    if wc.text(scope) == "paint" and wctx.current_domain() == "paint":
        scope_sql, scope_args = ws.where_clause("t")
    where = "suppressed_silence_id IS NULL"
    if scope_sql:
        where += f" AND ({scope_sql})"
    row = dao_base.query_one(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN status='待处理' THEN 1 ELSE 0 END) AS pending, "
        "SUM(CASE WHEN status='处理中' THEN 1 ELSE 0 END) AS processing, "
        "SUM(CASE WHEN status='已派单' THEN 1 ELSE 0 END) AS dispatched, "
        "SUM(CASE WHEN status='已闭环' THEN 1 ELSE 0 END) AS closed, "
        "SUM(CASE WHEN status='处理中' AND handle_due_at IS NOT NULL AND handle_due_at<=%s THEN 1 ELSE 0 END) AS overdue, "
        "SUM(CASE WHEN status='已派单' AND handle_due_at IS NOT NULL AND handle_due_at<=%s THEN 1 ELSE 0 END) AS dispatched_overdue, "
        "SUM(CASE WHEN status='待处理' AND assignee_uid IS NULL AND return_count=0 THEN 1 ELSE 0 END) AS unassigned, "
        "SUM(CASE WHEN status='待处理' AND assignee_uid IS NULL AND return_count>0 THEN 1 ELSE 0 END) AS returned_waiting, "
        "SUM(CASE WHEN last_return_at IS NOT NULL AND last_return_at>=%s THEN 1 ELSE 0 END) AS returned_today, "
        "SUM(CASE WHEN closed_at IS NOT NULL AND closed_at>=%s THEN 1 ELSE 0 END) AS closed_today "
        f"FROM {_tt()} t WHERE {where}",
        [now_at, now_at, day_start, day_start] + scope_args,
    ) or {}
    sup_sql = f"SELECT COUNT(*) FROM {_tt()} t WHERE suppressed_silence_id IS NOT NULL"
    if scope_sql:
        sup_sql += f" AND ({scope_sql})"
    suppressed = dao_base.scalar(sup_sql, scope_args)
    def _n(key: str) -> int:
        try:
            return int(row.get(key) or 0)
        except (TypeError, ValueError):
            return 0
    return {
        "total": _n("total"),
        "pending": _n("pending"),
        "processing": _n("processing"),
        "dispatched": _n("dispatched"),
        "closed": _n("closed"),
        "overdue": _n("overdue"),
        "dispatchedOverdue": _n("dispatched_overdue"),
        "unassigned": _n("unassigned"),
        "returnedWaiting": _n("returned_waiting"),
        "returnedToday": _n("returned_today"),
        "closedToday": _n("closed_today"),
        "suppressed": int(suppressed or 0),
        "byStatus": {
            "待处理": _n("pending"),
            "处理中": _n("processing"),
            "已派单": _n("dispatched"),
            "已闭环": _n("closed"),
        },
        "generatedAt": fmt_time(now_at),
    }


def list_dispositions(
    *, include_voided: bool = False, limit: int = 500
) -> list[dict[str, Any]]:
    """人工闭环处置明细（有效样本口径；回撤作废的闭环默认不进入 AI 回流）。"""
    where = ["a.action='closed'"]
    if not include_voided:
        # 有效样本：当前仍闭环且闭环动作未被回撤作废。
        where.extend(["t.status='已闭环'", "a.voided_by_action_id IS NULL"])
    rows = dao_base.query(
        "SELECT t.ticket_no, t.alarm_id, t.kind, t.level, t.device_code, t.area_name, "
        "t.occurred_at, t.window_start_at, t.window_end_at, t.close_type, "
        "t.close_reason_code, t.close_note, t.closed_by_uid, t.closed_by_name, t.closed_at, "
        "t.is_legacy, t.payload, a.id AS action_id, a.voided_by_action_id, "
        "a.actor_uid AS action_actor_uid, a.at AS action_at "
        f"FROM {_tt()} t JOIN {_at()} a ON a.ticket_id=t.id "
        f"WHERE {' AND '.join(where)} ORDER BY a.id DESC",
        [],
        limit=max(1, min(int(limit or 500), 5000)),
    )
    return [
        {
            "ticketNo": wc.text(r.get("ticket_no")),
            "alarmId": wc.text(r.get("alarm_id")),
            "kind": wc.text(r.get("kind")),
            "level": wc.text(r.get("level")),
            "deviceCode": wc.text(r.get("device_code")),
            "areaName": wc.text(r.get("area_name")),
            "occurredAt": fmt_time(r.get("occurred_at")),
            "windowStart": fmt_time(r.get("window_start_at")),
            "windowEnd": fmt_time(r.get("window_end_at")),
            "closeType": wc.text(r.get("close_type")),
            "reasonCode": wc.text(r.get("close_reason_code")) or None,
            "note": wc.text(r.get("close_note")) or None,
            "closedByUid": wc.text(r.get("closed_by_uid")) or None,
            "closedByName": wc.text(r.get("closed_by_name")) or None,
            "closedAt": fmt_time(r.get("closed_at")),
            "isLegacy": bool(r.get("is_legacy")),
            "valid": not bool(r.get("voided_by_action_id")),
            "voidedByActionId": r.get("voided_by_action_id"),
            "actionId": r.get("action_id"),
            "evidence": wc.json_obj(r.get("payload"), {}),
        }
        for r in rows
    ]


def list_assignees() -> list[dict[str, Any]]:
    """可指派负责人：启用 + 具备 warning:close + 部门/联系方式完整度标注。"""
    from services import warning_owners  # noqa: PLC0415

    return warning_owners.list_assignees()


def owner_candidates(ticket_ref: str) -> dict[str, Any]:
    from services import warning_owners  # noqa: PLC0415

    raw = _ticket_row(_ticket_ref(ticket_ref))
    if not raw:
        raise not_found(f"预警工单 {ticket_ref} 不存在")
    return warning_owners.owner_candidates(raw)


def preview_assignment(
    ticket_ref: str, assignee_uid: str, backup_uid: str = ""
) -> dict[str, Any]:
    from services import warning_notify  # noqa: PLC0415

    raw = _ticket_row(_ticket_ref(ticket_ref))
    if not raw:
        raise not_found(f"预警工单 {ticket_ref} 不存在")
    return warning_notify.preview_assignment(raw, assignee_uid, backup_uid)


def ticket_meta(actor: Any = None) -> dict[str, Any]:
    actor_n = _actor(actor)
    cfg = wc.config()
    dom = wctx.current_domain()
    dom_cfg = wd.DOMAINS.get(dom) or wd.DOMAINS[wd.PIPELINE_DOMAIN]
    kinds = list(dom_cfg["kinds"])
    if dom == "paint":
        kinds = ws.paint_kinds()
    return {
        "workflowMode": workflow_mode(),
        "closeTypes": cfg.get("closeTypes") or [],
        "duePresets": cfg.get("duePresets") or [],
        "defaultDueMinutes": int(cfg.get("defaultDueMinutes") or 120),
        "maxDueDays": int(cfg.get("maxDueDays") or 7),
        "maxBatch": int(cfg.get("maxBatch") or 100),
        "reopenWindowMinutes": int(cfg.get("reopenWindowMinutes") or 1440),
        "statuses": list(wc.TICKET_STATUSES),
        "scope": dom,
        "domainLabel": dom_cfg.get("label"),
        "paintKinds": ws.paint_kinds(),
        "kinds": [{"value": k, "label": _KIND_NAMES.get(k, k)} for k in kinds],
        "permissions": actor_n.get("permissions") or [],
    }


# ============================================================
# 动作：确认 / 派单 / 闭环 / 回撤 / 转派
# ============================================================
def confirm_ticket(
    ticket_ref: str,
    actor: Any,
    *,
    request_id: str,
    version: int,
    due_at: Any = None,
    due_minutes: Any = None,
    note: str = "",
) -> dict[str, Any]:
    actor_n = _actor(actor)
    _need_perm(actor_n, "warning:confirm", "当前账号无确认权限")
    req = _request_id(request_id)
    ver = _version(version)
    due = _parse_due(due_at, due_minutes)
    ref = _ticket_ref(ticket_ref)
    note_text = wc.clip(note, 1000) or None
    with dao_base.transaction() as cur:
        raw = _lock_ticket(cur, ref)
        if not raw:
            raise not_found(f"预警工单 {ref} 不存在")
        if not _action_idempotent(cur, raw, req, "confirmed"):
            if _row_has_suppressed(raw):
                raise _state_conflict(raw, "区域静默中的工单不能确认，请先撤销静默")
            _check_version(raw, ver)
            if wc.text(raw.get("status")) != "待处理":
                raise _state_conflict(raw, "仅待处理工单可确认")
            if wc.text(raw.get("rw_no")):
                raise _state_conflict(raw, "工单已派单，请转派处理人")
            _check_self_claim_eligibility(actor_n, wc.text(raw.get("level")))
            from services import warning_owners  # noqa: PLC0415

            actor_user = warning_owners.get_user(wc.text(actor_n.get("uid"))) or {}
            dept = wc.text(actor_user.get("dept")) or None
            now_at = wc.now_dt()
            cur.execute(
                f"UPDATE {_tt()} SET status='处理中', assignee_uid=%s, "
                "assignee_name=%s, assignee_dept=%s, assign_source='claim', "
                "owner_rule_id=NULL, claimed_at=%s, handle_due_at=%s, version=version+1, "
                "updated_at=%s WHERE id=%s AND version=%s",
                (wc.text(actor_n.get("uid")), wc.clip(actor_n.get("name"), 64), dept,
                 now_at, due, now_at, raw["id"], int(raw.get("version") or 1)),
            )
            insert_action_tx(
                cur, int(raw["id"]), "confirmed",
                from_status="待处理", to_status="处理中",
                actor=actor_n, request_id=req, note=note_text,
                snapshot={"dueAt": fmt_time(due), "assigneeUid": actor_n.get("uid"),
                          "assigneeName": actor_n.get("name"), "assigneeDept": dept,
                          "assignSource": "claim"},
            )
            sync_alarm_tx(cur, wc.text(raw.get("alarm_id")), "confirmed",
                          actor=actor_n, note=note_text)
            _cancel_events_tx(
                cur, wc.text(raw.get("ticket_no")), "claimed",
                events=["ticket.created_unassigned", "ticket.unclaimed_escalation",
                        "ticket.returned"],
            )
    clear_all()
    return get_ticket(ref, actor_n) or {}


def dispatch_ticket(
    ticket_ref: str,
    actor: Any,
    *,
    request_id: str,
    version: int,
    dept: str = "",
    assignee_uid: str,
    backup_assignee_uid: str | None = None,
    owner_rule_id: Any = None,
    measure: str | None = None,
    plan_finish: Any = None,
    note: str = "",
) -> dict[str, Any]:
    actor_n = _actor(actor)
    _need_perm(actor_n, "warning:dispatch", "当前账号无派单权限")
    req = _request_id(request_id)
    ver = _version(version)
    from services import warning_notify  # noqa: PLC0415
    from services import warning_owners  # noqa: PLC0415

    plan_dt = _parse_plan_finish(plan_finish)
    ref = _ticket_ref(ticket_ref)
    raw_for_rule = _ticket_row(ref)
    if not raw_for_rule:
        raise not_found(f"预警工单 {ref} 不存在")
    level = wc.text(raw_for_rule.get("level"))
    # 真实登录账号严格校验资料；无真实登录记录的旧调用保持兼容。
    strict = bool(warning_owners.get_user(wc.text(actor_n.get("uid"))))
    target = warning_owners.require_assignable(assignee_uid, level, strict=strict)
    target_dept = wc.text(target.get("dept")) or ("" if strict else (wc.text(dept) or "设备部"))
    backup = None
    if wc.text(backup_assignee_uid):
        backup = warning_owners.require_assignable(
            backup_assignee_uid, level, field="backupAssigneeUid", strict=strict
        )
        if backup["uid"] == target["uid"]:
            raise bad_param("备份人不能与主责人相同", detail={"field": "backupAssigneeUid"})
    rule_id = None
    if owner_rule_id not in (None, ""):
        try:
            rule_id = int(owner_rule_id)
        except (TypeError, ValueError) as exc:
            raise bad_param("ownerRuleId 必须为整数", detail={"field": "ownerRuleId"}) from exc
        exists = dao_base.query_one(
            "SELECT id FROM jac_warning_owner_rule WHERE id=%s", [rule_id]
        )
        if not exists:
            raise bad_param("责任人规则不存在", detail={"field": "ownerRuleId"})
    source = "dispatch_recommended" if rule_id else "dispatch_manual"
    rw_no = ""
    with dao_base.transaction() as cur:
        raw = _lock_ticket(cur, ref)
        if not raw:
            raise not_found(f"预警工单 {ref} 不存在")
        if _action_idempotent(cur, raw, req, "dispatched"):
            rw_no = wc.text(raw.get("rw_no"))
        else:
            if _row_has_suppressed(raw):
                raise _state_conflict(raw, "区域静默中的工单不能派单")
            _check_version(raw, ver)
            status = wc.text(raw.get("status"))
            if status not in ("待处理", "处理中"):
                raise _state_conflict(raw, "当前状态不可派单")
            if wc.text(raw.get("rw_no")):
                raise _state_conflict(raw, "工单已关联整改单，不能重复派单")
            rw_no = wc.rw_no_for(wc.text(raw.get("ticket_no")))
            from services import rectify as rectify_service  # noqa: PLC0415

            rectify_service.insert_linked_tx(
                cur,
                rw_no,
                source=wc.text(raw.get("source")) or "预测维护",
                problem_desc=wc.text(raw.get("title")) or "预警工单整改",
                resp_dept=target_dept,
                resp_person=target["name"],
                measure=wc.text(measure) or wc.text(raw.get("detail"))[:500] or None,
                plan_finish=fmt_time(plan_dt)[:10] if plan_dt else None,
                link_type="alarm",
                link_ref=wc.text(raw.get("alarm_id")),
                operator=wc.text(actor_n.get("name")),
            )
            now_at = wc.now_dt()
            cur.execute(
                f"UPDATE {_tt()} SET status='已派单', rw_no=%s, "
                "assignee_uid=%s, assignee_name=%s, assignee_dept=%s, assign_source=%s, "
                "owner_rule_id=%s, backup_assignee_uid=%s, backup_assignee_name=%s, "
                "claimed_at=COALESCE(claimed_at, %s), handle_due_at=%s, "
                "dispatched_by=%s, dispatched_at=%s, version=version+1, updated_at=%s "
                "WHERE id=%s AND version=%s",
                (rw_no, target["uid"], wc.clip(target["name"], 64), target_dept, source,
                 rule_id, backup["uid"] if backup else None,
                 wc.clip(backup["name"], 64) if backup else None,
                 now_at, plan_dt, wc.clip(actor_n.get("name"), 64), now_at, now_at,
                 raw["id"], int(raw.get("version") or 1)),
            )
            insert_action_tx(
                cur, int(raw["id"]), "dispatched",
                from_status=status, to_status="已派单",
                actor=actor_n, request_id=req, note=wc.clip(note, 1000) or None,
                snapshot={
                    "rwNo": rw_no, "dept": target_dept,
                    "assigneeUid": target["uid"], "assigneeName": target["name"],
                    "backupAssigneeUid": backup["uid"] if backup else None,
                    "backupAssigneeName": backup["name"] if backup else None,
                    "assignSource": source, "ownerRuleId": rule_id,
                    "planFinish": fmt_time(plan_dt),
                },
            )
            sync_alarm_tx(cur, wc.text(raw.get("alarm_id")), "dispatched",
                          actor=actor_n, note=note, rw_no=rw_no)
            _cancel_events_tx(cur, wc.text(raw.get("ticket_no")), "dispatched")
            updated = _fetch_ticket_tx(cur, int(raw["id"])) or {}
            warning_notify.enqueue_event_tx(
                cur, warning_notify.EV_DISPATCHED, updated,
                actor=actor_n, note=note,
            )
    clear_all()
    return get_ticket(ref, actor_n) or {}


def _rectify_is_closed(rw_no: str) -> bool:
    row = dao_base.query_one(
        "SELECT status FROM jac_rectify_ticket WHERE rw_no=%s", [rw_no]
    )
    return bool(row and wc.text(row.get("status")) == "已闭环")


def close_ticket(
    ticket_ref: str,
    actor: Any,
    *,
    request_id: str,
    version: int,
    close_type: str,
    reason_code: str | None = None,
    note: str,
) -> dict[str, Any]:
    actor_n = _actor(actor)
    _need_perm(actor_n, "warning:close", "当前账号无闭环权限")
    req = _request_id(request_id)
    ver = _version(version)
    ct, rc, note_text = _validate_close(close_type, reason_code, note)
    ref = _ticket_ref(ticket_ref)
    with dao_base.transaction() as cur:
        raw = _lock_ticket(cur, ref)
        if not raw:
            raise not_found(f"预警工单 {ref} 不存在")
        if not _action_idempotent(cur, raw, req, "closed"):
            if _row_has_suppressed(raw):
                raise _state_conflict(raw, "区域静默中的工单不能闭环")
            _check_version(raw, ver)
            status = wc.text(raw.get("status"))
            if status not in ("处理中", "已派单"):
                raise _state_conflict(raw, "仅处理中或已派单工单可闭环")
            assignee = wc.text(raw.get("assignee_uid"))
            if not assignee:
                raise _state_conflict(raw, "工单尚无已绑定处理人，请先转派")
            if assignee != wc.text(actor_n.get("uid")):
                raise role_denied(
                    "只有当前处理人可以闭环该工单",
                    detail={"assigneeName": wc.text(raw.get("assignee_name")) or None,
                            "ticketId": wc.text(raw.get("ticket_no"))},
                )
            rw_no = wc.text(raw.get("rw_no"))
            if status == "已派单":
                if not rw_no:
                    raise _state_conflict(raw, "已派单工单缺少关联整改单")
                if not _rectify_is_closed(rw_no):
                    raise _state_conflict(
                        raw, "关联整改工单尚未闭环，暂不能闭环预警工单",
                        rwNo=rw_no,
                    )
            now_at = wc.now_dt()
            cur.execute(
                f"UPDATE {_tt()} SET status='已闭环', close_type=%s, "
                "close_reason_code=%s, close_note=%s, closed_by_uid=%s, closed_by_name=%s, "
                "closed_at=%s, version=version+1, updated_at=%s WHERE id=%s AND version=%s",
                (ct, rc, note_text, wc.text(actor_n.get("uid")),
                 wc.clip(actor_n.get("name"), 64), now_at, now_at, raw["id"],
                 int(raw.get("version") or 1)),
            )
            insert_action_tx(
                cur, int(raw["id"]), "closed",
                from_status=status, to_status="已闭环",
                actor=actor_n, request_id=req, reason_code=rc, note=note_text,
                snapshot={"closeType": ct, "reasonCode": rc, "note": note_text,
                          "rwNo": rw_no or None},
            )
            sync_alarm_tx(cur, wc.text(raw.get("alarm_id")), "closed",
                          actor=actor_n, note=f"{ct}：{note_text}")
            _cancel_events_tx(
                cur, wc.text(raw.get("ticket_no")), "ticket_closed",
            )
    clear_all()
    return get_ticket(ref, actor_n) or {}


def _latest_valid_close_action(cur, ticket_id: int) -> dict[str, Any] | None:
    cur.execute(
        f"SELECT * FROM {_at()} WHERE ticket_id=%s AND action='closed' "
        "AND voided_by_action_id IS NULL ORDER BY id DESC LIMIT 1",
        (int(ticket_id),),
    )
    row = cur.fetchone()
    return row if isinstance(row, dict) else None


def reopen_ticket(
    ticket_ref: str,
    actor: Any,
    *,
    request_id: str,
    version: int,
    reason: str,
) -> dict[str, Any]:
    actor_n = _actor(actor)
    req = _request_id(request_id)
    ver = _version(version)
    reason_text = wc.text(reason)
    if not reason_text:
        raise bad_param("回撤原因不能为空", detail={"field": "reason"})
    reason_text = reason_text[:1000]
    ref = _ticket_ref(ticket_ref)
    with dao_base.transaction() as cur:
        raw = _lock_ticket(cur, ref)
        if not raw:
            raise not_found(f"预警工单 {ref} 不存在")
        if not _action_idempotent(cur, raw, req, "reopened"):
            _check_version(raw, ver)
            if wc.text(raw.get("status")) != "已闭环":
                raise _state_conflict(raw, "仅已闭环工单可回撤")
            if raw.get("is_legacy"):
                raise _state_conflict(raw, "历史迁移工单不支持回撤")
            closed_action = _latest_valid_close_action(cur, int(raw["id"]))
            if not closed_action:
                raise _state_conflict(raw, "未找到可回撤的闭环记录")
            closed_by = wc.text(raw.get("closed_by_uid"))
            is_closer = closed_by and closed_by == wc.text(actor_n.get("uid"))
            can_override = wc.has_perm(actor_n, "warning:reopen")
            if not is_closer and not can_override:
                raise role_denied(
                    "只有闭环操作人或具备回撤权限者可回撤",
                    detail={"closedByName": wc.text(raw.get("closed_by_name")) or None},
                )
            window = int(wc.config().get("reopenWindowMinutes") or 1440)
            closed_at = wc.parse_dt(raw.get("closed_at")) or wc.parse_dt(closed_action.get("at"))
            if closed_at and wc.now_dt() - closed_at > timedelta(minutes=window) and not can_override:
                raise _state_conflict(
                    raw, f"已超过 {window} 分钟回撤窗口，请联系有回撤权限的管理人员",
                )
            now_at = wc.now_dt()
            from services import warning_notify  # noqa: PLC0415
            from services import warning_owners  # noqa: PLC0415

            assignee_uid = wc.text(raw.get("assignee_uid")) or None
            assignee_name = wc.text(raw.get("assignee_name")) or None
            assignee_dept = wc.text(raw.get("assignee_dept")) or None
            if assignee_uid:
                user = warning_owners.get_user(assignee_uid)
                # 历史/迁移工单可能只有姓名没有账号；有账号时按资格校验。
                if user and not warning_owners.eligibility(
                    user, wc.text(raw.get("level"))
                )["eligible"]:
                    assignee_uid = None
                    assignee_name = None
                    assignee_dept = None
                elif user:
                    assignee_name = user.get("name") or assignee_name
                    assignee_dept = user.get("dept") or assignee_dept
            if assignee_uid:
                new_status = "处理中"
                old_due = wc.parse_dt(raw.get("handle_due_at"))
                grace = int(wc.config().get("reopenGraceMinutes") or 60)
                due = old_due if old_due and old_due > now_at else now_at + timedelta(minutes=grace)
            else:
                new_status = "待处理"
                due = None
            cur.execute(
                f"UPDATE {_tt()} SET status=%s, handle_due_at=%s, "
                "assignee_uid=%s, assignee_name=%s, assignee_dept=%s, "
                "close_type=NULL, close_reason_code=NULL, close_note=NULL, "
                "closed_by_uid=NULL, closed_by_name=NULL, closed_at=NULL, "
                "version=version+1, updated_at=%s WHERE id=%s AND version=%s",
                (new_status, due, assignee_uid, assignee_name, assignee_dept,
                 now_at, raw["id"], int(raw.get("version") or 1)),
            )
            action_id = insert_action_tx(
                cur, int(raw["id"]), "reopened",
                from_status="已闭环", to_status=new_status,
                actor=actor_n, request_id=req, note=reason_text,
                related_action_id=int(closed_action["id"]),
                snapshot={"reason": reason_text, "restoredStatus": new_status,
                          "assigneeUid": assignee_uid, "dueAt": fmt_time(due),
                          "closedActionId": closed_action["id"]},
            )
            cur.execute(
                f"UPDATE {_at()} SET voided_by_action_id=%s WHERE id=%s",
                (action_id, int(closed_action["id"])),
            )
            sync_alarm_tx(cur, wc.text(raw.get("alarm_id")), "reopened",
                          actor=actor_n, note=reason_text)
            _cancel_events_tx(cur, wc.text(raw.get("ticket_no")), "reopened")
            updated = _fetch_ticket_tx(cur, int(raw["id"])) or {}
            warning_notify.enqueue_event_tx(
                cur, warning_notify.EV_REOPENED, updated, actor=actor_n,
            )
    clear_all()
    return get_ticket(ref, actor_n) or {}


def reassign_ticket(
    ticket_ref: str,
    actor: Any,
    *,
    request_id: str,
    version: int,
    assignee_uid: str,
    backup_assignee_uid: str | None = None,
    due_at: Any = None,
    reason: str,
) -> dict[str, Any]:
    actor_n = _actor(actor)
    _need_perm(actor_n, "warning:dispatch", "当前账号无转派权限")
    req = _request_id(request_id)
    ver = _version(version)
    reason_text = wc.text(reason)
    if not reason_text:
        raise bad_param("转派原因不能为空", detail={"field": "reason"})
    ref = _ticket_ref(ticket_ref)
    raw_hint = _ticket_row(ref)
    if not raw_hint:
        raise not_found(f"预警工单 {ref} 不存在")
    from services import warning_notify  # noqa: PLC0415
    from services import warning_owners  # noqa: PLC0415

    level = wc.text(raw_hint.get("level"))
    strict = bool(warning_owners.get_user(wc.text(actor_n.get("uid"))))
    target = warning_owners.require_assignable(assignee_uid, level, strict=strict)
    target_dept = (
        wc.text(target.get("dept"))
        or ("" if strict else (wc.text(raw_hint.get("assignee_dept")) or "设备部"))
    )
    backup = None
    if wc.text(backup_assignee_uid):
        backup = warning_owners.require_assignable(
            backup_assignee_uid, level, field="backupAssigneeUid", strict=strict
        )
        if backup["uid"] == target["uid"]:
            raise bad_param("备份人不能与主责人相同", detail={"field": "backupAssigneeUid"})
    new_due = None
    if due_at:
        new_due = _parse_due(due_at, None)
    old_uid = ""
    with dao_base.transaction() as cur:
        raw = _lock_ticket(cur, ref)
        if not raw:
            raise not_found(f"预警工单 {ref} 不存在")
        if not _action_idempotent(cur, raw, req, "reassigned"):
            if _row_has_suppressed(raw):
                raise _state_conflict(raw, "区域静默中的工单不能转派")
            _check_version(raw, ver)
            status = wc.text(raw.get("status"))
            if status not in ("处理中", "已派单"):
                raise _state_conflict(raw, "仅处理中或已派单工单可转派")
            now_at = wc.now_dt()
            old_uid = wc.text(raw.get("assignee_uid"))
            old_name = wc.text(raw.get("assignee_name")) or None
            due = new_due
            if due is None:
                old_due = wc.parse_dt(raw.get("handle_due_at"))
                if status == "处理中":
                    cfg_min = int(wc.config().get("defaultDueMinutes") or 120)
                    due = old_due if old_due and old_due > now_at else now_at + timedelta(minutes=cfg_min)
                else:
                    due = old_due
            cur.execute(
                f"UPDATE {_tt()} SET assignee_uid=%s, assignee_name=%s, "
                "assignee_dept=%s, assign_source='reassign', owner_rule_id=NULL, "
                "backup_assignee_uid=%s, backup_assignee_name=%s, "
                "claimed_at=COALESCE(claimed_at, %s), handle_due_at=%s, "
                "version=version+1, updated_at=%s WHERE id=%s AND version=%s",
                (target["uid"], wc.clip(target["name"], 64), target_dept,
                 backup["uid"] if backup else None,
                 wc.clip(backup["name"], 64) if backup else None,
                 now_at, due, now_at, raw["id"], int(raw.get("version") or 1)),
            )
            insert_action_tx(
                cur, int(raw["id"]), "reassigned",
                from_status=status, to_status=status,
                actor=actor_n, request_id=req, note=reason_text[:1000],
                snapshot={"fromUid": old_uid or None, "fromName": old_name,
                          "toUid": target["uid"], "toName": target["name"],
                          "toDept": target_dept,
                          "backupAssigneeUid": backup["uid"] if backup else None,
                          "backupAssigneeName": backup["name"] if backup else None,
                          "dueAt": fmt_time(due)},
            )
            rw_no = wc.text(raw.get("rw_no"))
            if rw_no:
                _sync_linked_rectify_tx(
                    cur, rw_no, person=target["name"], dept=target_dept,
                    plan_finish=due if status == "已派单" else None,
                )
            cur.execute(
                "UPDATE jac_alarm_event SET ack_by=%s WHERE alarm_id=%s",
                (wc.clip(target["name"], 64), wc.text(raw.get("alarm_id"))),
            )
            _cancel_events_tx(cur, wc.text(raw.get("ticket_no")), "reassigned")
            updated = _fetch_ticket_tx(cur, int(raw["id"])) or {}
            warning_notify.enqueue_event_tx(
                cur, warning_notify.EV_REASSIGNED, updated,
                actor=actor_n, old_owner_uid=old_uid, old_owner_name=old_name or "",
                note=reason_text,
            )
    clear_all()
    return get_ticket(ref, actor_n) or {}


# ============================================================
# 批量
# ============================================================
def _batch_limit() -> int:
    return int(wc.config().get("maxBatch") or 100)


def _batch_result(ref: str, fn) -> dict[str, Any]:
    from core.api_errors import ApiError

    try:
        data = fn()
        return {"id": ref, "ok": True, "ticket": data}
    except ApiError as exc:
        return {"id": ref, "ok": False,
                "error": {"code": exc.code, "message": exc.message,
                          "detail": exc.detail}}
    except Exception as exc:  # noqa: BLE001
        logger.exception("批量操作单项失败 | id=%s", ref)
        return {"id": ref, "ok": False,
                "error": {"code": 50001, "message": f"服务端异常：{type(exc).__name__}"}}


def _batch_summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    ok = sum(1 for r in results if r.get("ok"))
    return {
        "results": results,
        "succeeded": ok,
        "failed": len(results) - ok,
        "total": len(results),
    }


def batch_confirm(
    items: Sequence[Mapping[str, Any]], actor: Any, *, request_id: str
) -> dict[str, Any]:
    req = _request_id(request_id)
    rows = list(items or [])
    if not rows:
        raise bad_param("批量确认至少选择一条工单")
    if len(rows) > _batch_limit():
        raise bad_param(f"单次批量操作最多 {_batch_limit()} 条")
    results: list[dict[str, Any]] = []
    for idx, item in enumerate(rows, start=1):
        ref = _ticket_ref(item.get("id"))
        sub_req = f"{req}:{idx}"
        if len(sub_req) > 80:
            raise bad_param("requestId 过长，无法生成批量幂等键")
        results.append(_batch_result(ref, lambda ref=ref, item=item, sub_req=sub_req: confirm_ticket(
            ref, actor, request_id=sub_req, version=item.get("version"),
            due_at=item.get("dueAt"), due_minutes=item.get("dueMinutes"),
            note=item.get("note") or "",
        )))
    return _batch_summary(results)


def batch_close(
    items: Sequence[Mapping[str, Any]], actor: Any, *, request_id: str
) -> dict[str, Any]:
    req = _request_id(request_id)
    rows = list(items or [])
    if not rows:
        raise bad_param("批量闭环至少选择一条工单")
    if len(rows) > _batch_limit():
        raise bad_param(f"单次批量操作最多 {_batch_limit()} 条")
    results: list[dict[str, Any]] = []
    for idx, item in enumerate(rows, start=1):
        ref = _ticket_ref(item.get("id"))
        sub_req = f"{req}:{idx}"
        if len(sub_req) > 80:
            raise bad_param("requestId 过长，无法生成批量幂等键")
        results.append(_batch_result(ref, lambda ref=ref, item=item, sub_req=sub_req: close_ticket(
            ref, actor, request_id=sub_req, version=item.get("version"),
            close_type=item.get("closeType"), reason_code=item.get("reasonCode"),
            note=item.get("note") or "",
        )))
    return _batch_summary(results)


# ============================================================
# 超时回退
# ============================================================
def _return_due_one(
    ticket_id: int, now_at: datetime
) -> tuple[dict[str, Any] | None, str | None, dict[str, Any]]:
    """到期回退单张工单；同一事务内取消旧提醒并生成退回/无主通知。"""
    with dao_base.transaction() as cur:
        cur.execute(
            f"SELECT {_TICKET_COLS} FROM {_tt()} WHERE id=%s FOR UPDATE",
            (int(ticket_id),),
        )
        raw = cur.fetchone()
        if not isinstance(raw, dict):
            return None, None, {}
        if wc.text(raw.get("status")) != "处理中" or _row_has_suppressed(raw):
            return None, None, {}
        due = wc.parse_dt(raw.get("handle_due_at"))
        if not due or due > now_at:
            return None, None, {}
        version = int(raw.get("version") or 1)
        req = f"return:{wc.text(raw.get('ticket_no'))}:{version}"
        old_uid = wc.text(raw.get("assignee_uid")) or None
        old_name = wc.text(raw.get("assignee_name")) or None
        cur.execute(
            f"UPDATE {_tt()} SET status='待处理', assignee_uid=NULL, "
            "assignee_name=NULL, assignee_dept=NULL, assign_source='returned', "
            "owner_rule_id=NULL, claimed_at=NULL, handle_due_at=NULL, "
            "return_count=return_count+1, last_return_at=%s, "
            "version=version+1, updated_at=%s WHERE id=%s AND version=%s",
            (now_at, now_at, raw["id"], version),
        )
        insert_action_tx(
            cur, int(raw["id"]), "returned",
            from_status="处理中", to_status="待处理",
            actor=wc.SYSTEM_ACTOR, at=now_at, request_id=req,
            note="处理时限到期，系统自动退回待处理",
            snapshot={"previousAssigneeUid": old_uid, "previousAssigneeName": old_name,
                      "previousDueAt": fmt_time(due), "returnCount": int(raw.get("return_count") or 0) + 1},
        )
        sync_alarm_tx(cur, wc.text(raw.get("alarm_id")), "returned")
        _cancel_events_tx(cur, wc.text(raw.get("ticket_no")), "ticket_returned")
        updated = _fetch_ticket_tx(cur, int(raw["id"])) or {}
        notify_result: dict[str, Any] = {}
        if updated:
            from services import warning_notify  # noqa: PLC0415

            notify_result = warning_notify.enqueue_event_tx(
                cur, warning_notify.EV_RETURNED, updated,
                now_at=now_at, old_owner_uid=old_uid or "",
                old_owner_name=old_name or "",
            )
    return (updated or None), old_uid, notify_result


def sweep_due_tickets(
    *, now_at: datetime | None = None, limit: int = 200, scope: str | None = None
) -> dict[str, Any]:
    """扫描并回退超时未处理工单（多 worker 安全，逐单条件更新）。"""
    at = now_at or wc.now_dt()
    scope_sql, scope_args = ("", [])
    if wc.text(scope) == "paint" and wctx.current_domain() == "paint":
        scope_sql, scope_args = ws.where_clause("t")
    extra = f" AND ({scope_sql})" if scope_sql else ""
    args = [at] + scope_args
    ids = dao_base.query(
        f"SELECT t.id FROM {_tt()} t WHERE t.status='处理中' "
        "AND t.suppressed_silence_id IS NULL AND t.handle_due_at IS NOT NULL "
        f"AND t.handle_due_at<=%s{extra} "
        "ORDER BY t.handle_due_at ASC, t.id ASC",
        args,
        limit=max(1, min(int(limit or 200), 1000)),
    )
    returned = 0
    notifications = 0
    for row in ids:
        try:
            ticket, old_uid, notify_res = _return_due_one(int(row["id"]), at)
        except Exception:  # noqa: BLE001 - 单张失败不影响其他
            logger.exception("超时回退失败 | ticket_id=%s", row.get("id"))
            continue
        if not ticket:
            continue
        returned += 1
        notifications += int((notify_res or {}).get("enqueued") or 0)
    if returned:
        clear_all()
    return {"scanned": len(ids), "returned": returned,
            "notifications": notifications, "at": fmt_time(at)}


# ============================================================
# 回填
# ============================================================
def backfill_tickets(
    *, days: int = 90, all_open: bool = True, dry_run: bool = False, limit: int = 5000
) -> dict[str, Any]:
    """把历史报警补成预警工单（幂等；历史闭环单标 is_legacy）。"""
    cutoff = wc.now_dt() - timedelta(days=max(1, int(days or 90)))
    where = ["t.id IS NULL"]
    args: list[Any] = []
    # 回填只针对涂装 5 类真实判异告警；拧紧/供应商/整改由各自域负责。
    cfg = ws.config()
    kinds = ws.paint_kinds()
    marks = ", ".join(["%s"] * len(kinds))
    where.append(f"a.kind IN ({marks})")
    args.extend(kinds)
    if cfg.get("requireSourceAlarmRun", True):
        where.append("a.run_id IS NOT NULL AND a.run_id<>''")
        where.append("EXISTS (SELECT 1 FROM jac_inspect_run r WHERE r.run_id=a.run_id)")
        if cfg.get("excludeTestRunError", True):
            where.append(
                "NOT EXISTS (SELECT 1 FROM jac_inspect_run r WHERE r.run_id=a.run_id AND ("
                "LOWER(COALESCE(r.error_text, '')) LIKE '%%test%%' "
                "OR LOWER(COALESCE(r.error_text, '')) LIKE '%%cleanup%%'))"
            )
    for source in cfg.get("excludeTestSources") or []:
        text = wc.text(source)
        if text:
            where.append("COALESCE(a.source, '')<>%s")
            args.append(text)
    if all_open:
        where.append("(a.status<>'已闭环' OR COALESCE(a.last_seen_at, a.first_seen_at)>=%s)")
        args.append(cutoff)
    else:
        where.append("COALESCE(a.last_seen_at, a.first_seen_at)>=%s")
        args.append(cutoff)
    rows = dao_base.query(
        "SELECT a.alarm_id FROM jac_alarm_event a "
        "LEFT JOIN jac_warning_ticket t ON t.alarm_id=a.alarm_id "
        f"WHERE {' AND '.join(where)} ORDER BY a.last_seen_at DESC, a.id DESC",
        args,
        limit=max(1, min(int(limit or 5000), 20000)),
    )
    created = 0
    failed = 0
    errors: list[dict[str, Any]] = []
    for row in rows:
        alarm_id = wc.text(row.get("alarm_id"))
        if dry_run:
            created += 1
            continue
        try:
            ticket_no = ensure_ticket_for_alarm(alarm_id, force=True, notify=False)
            if ticket_no:
                created += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            if len(errors) < 20:
                errors.append({"alarmId": alarm_id, "error": f"{type(exc).__name__}: {exc}"})
    return {
        "dryRun": bool(dry_run),
        "candidates": len(rows),
        "created": created,
        "failed": failed,
        "errors": errors,
        "days": int(days),
        "allOpen": bool(all_open),
    }
