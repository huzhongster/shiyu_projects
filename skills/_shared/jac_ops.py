# -*- coding: utf-8 -*-
"""技能层归档运维只读查询 helper（预警工单/通知/静默/告警/日历/掩码/根因缓存）。

所有查询均通过 ``jac_archive.readonly_query`` 执行，只允许 SELECT；不在本模块
实现任何写动作（确认/派单/闭环/静默/保存日历等仍由 Web/API 权限接口负责）。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    from . import jac_archive
except ImportError:  # 技能脚本平铺导入
    import jac_archive  # type: ignore[no-redef]

__all__ = [
    "DOMAINS",
    "PAINT_KINDS",
    "DEFAULT_DOMAIN",
    "domain_label",
    "ticket_table",
    "action_table",
    "biz_type_for_domain",
    "domain_for_biz_type",
    "warning_scope_clause",
    "query_tickets",
    "get_ticket",
    "get_timeline",
    "list_dispositions",
    "list_owner_rules",
    "list_notifications",
    "notification_health",
    "mask_target",
    "list_silences",
    "list_alarms",
    "list_calendar_overrides",
    "list_nonprod_windows",
    "health_mask_summary",
    "tightening_alerts",
    "tightening_alert_summary",
    "tightening_rca",
    "tightening_correlations",
    "platform_rectify_orders",
]

ROOT = Path(__file__).resolve().parents[2]
SCOPE_FILE = ROOT / "conf" / "warning_scope.json"
DISPOSITION_FILE = ROOT / "conf" / "warning_disposition.json"

DEFAULT_DOMAIN = "paint"
PAINT_KINDS = ("spc", "cpk", "equipment", "ts_limit", "ts_anomaly")
DOMAINS: dict[str, dict[str, Any]] = {
    "paint": {
        "ticket_table": "jac_warning_ticket",
        "action_table": "jac_warning_action",
        "biz_type": "warning_ticket",
        "kinds": PAINT_KINDS,
        "label": "涂装工艺/设备/点位",
    },
    "tightening": {
        "ticket_table": "jac_tightening_warning_ticket",
        "action_table": "jac_tightening_warning_action",
        "biz_type": "tightening_warning_ticket",
        "kinds": ("tightening_spc",),
        "label": "车门拧紧",
    },
    "supplier": {
        "ticket_table": "jac_supplier_warning_ticket",
        "action_table": "jac_supplier_warning_action",
        "biz_type": "supplier_warning_ticket",
        "kinds": ("supplier", "supplier_spc"),
        "label": "供应商质量",
    },
    "rectify": {
        "ticket_table": "jac_rectify_warning_ticket",
        "action_table": "jac_rectify_warning_action",
        "biz_type": "rectify_warning_ticket",
        "kinds": ("rectify",),
        "label": "整改超期",
    },
}

_DEFAULT_SCOPE = {
    "paintKinds": list(PAINT_KINDS),
    "excludeTestSources": ["测试通知"],
    "excludeLegacy": True,
    "requireSourceAlarmRun": True,
    "excludeTestRunError": True,
}


def _s(value: Any) -> str:
    return str(value or "").strip()


def _domain(value: Any) -> str:
    name = _s(value).lower() or DEFAULT_DOMAIN
    if name not in DOMAINS:
        raise ValueError(
            f"不支持的业务域 {name!r}；可选：{', '.join(DOMAINS)}"
        )
    return name


def domain_label(domain: Any) -> str:
    return str(DOMAINS[_domain(domain)]["label"])


def ticket_table(domain: Any) -> str:
    return str(DOMAINS[_domain(domain)]["ticket_table"])


def action_table(domain: Any) -> str:
    return str(DOMAINS[_domain(domain)]["action_table"])


def biz_type_for_domain(domain: Any) -> str:
    return str(DOMAINS[_domain(domain)]["biz_type"])


def domain_for_biz_type(biz_type: Any) -> str:
    key = _s(biz_type)
    for name, cfg in DOMAINS.items():
        if cfg["biz_type"] == key:
            return name
    return DEFAULT_DOMAIN


def _load_json(path: Path, default: Any) -> Any:
    try:
        import json

        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else default
    except Exception:  # noqa: BLE001
        return default


def _scope_cfg() -> dict[str, Any]:
    data = dict(_DEFAULT_SCOPE)
    loaded = _load_json(SCOPE_FILE, {})
    if isinstance(loaded, Mapping):
        data.update(dict(loaded))
    return data


def warning_scope_clause(alias: str = "t") -> tuple[str, list[Any]]:
    """涂装预警工单真实告警范围 SQL（与 services.warning_scope.where_clause 对齐）。"""
    a = _s(alias) or "t"
    cfg = _scope_cfg()
    kinds = [k for k in (cfg.get("paintKinds") or PAINT_KINDS) if k in PAINT_KINDS]
    if not kinds:
        kinds = list(PAINT_KINDS)
    marks = ", ".join(["%s"] * len(kinds))
    parts = [f"{a}.kind IN ({marks})"]
    params: list[Any] = list(kinds)
    if cfg.get("excludeLegacy", True):
        parts.append(f"COALESCE({a}.is_legacy, 0)=0")
    for source in cfg.get("excludeTestSources") or []:
        text = _s(source)
        if text:
            parts.append(f"COALESCE({a}.source, '')<>%s")
            params.append(text)
    if cfg.get("requireSourceAlarmRun", True):
        cond = (
            f"EXISTS (SELECT 1 FROM jac_alarm_event a "
            f"WHERE a.alarm_id={a}.alarm_id "
            "AND a.run_id IS NOT NULL AND a.run_id<>''"
            " AND EXISTS (SELECT 1 FROM jac_inspect_run r WHERE r.run_id=a.run_id"
        )
        if cfg.get("excludeTestRunError", True):
            cond += (
                " AND LOWER(COALESCE(r.error_text, '')) NOT LIKE '%%test%%'"
                " AND LOWER(COALESCE(r.error_text, '')) NOT LIKE '%%cleanup%%'"
            )
        cond += "))"
        parts.append(cond)
    return " AND ".join(parts), params


def _fmt(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    text = _s(value).replace("T", " ")
    if not text:
        return None
    try:
        return datetime.fromisoformat(text[:19])
    except ValueError:
        try:
            return datetime.strptime(text[:10], "%Y-%m-%d")
        except ValueError:
            return None


def _date_bounds(start: Any, end: Any) -> tuple[str | None, str | None]:
    s = _parse_dt(start)
    e = _parse_dt(end)
    s_s = s.strftime("%Y-%m-%d %H:%M:%S") if s else None
    if e:
        if isinstance(end, str) and len(_s(end)) <= 10:
            e = e + timedelta(days=1) - timedelta(seconds=1)
        e_s = e.strftime("%Y-%m-%d %H:%M:%S")
    else:
        e_s = None
    return s_s, e_s


def _json(value: Any, default: Any = None) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        import json

        return json.loads(value)
    except Exception:  # noqa: BLE001
        return default


def mask_target(value: Any) -> str:
    text = _s(value)
    if not text:
        return ""
    if "@" in text:
        name, _, domain = text.partition("@")
        keep = name[:1] if name else ""
        return f"{keep}***@{domain}" if domain else f"{keep}***"
    if len(text) <= 6:
        return text[:1] + "***" if text else ""
    return f"{text[:3]}***{text[-2:]}"


def _ticket_dto(row: Mapping[str, Any], *, domain: str, now: datetime | None = None) -> dict[str, Any]:
    now_at = now or datetime.now()
    due = _parse_dt(row.get("handle_due_at"))
    status = _s(row.get("status"))
    overdue = bool(status == "处理中" and due and due <= now_at)
    remaining = int((due - now_at).total_seconds() // 60) if due else None
    return {
        "domain": domain,
        "domainLabel": DOMAINS[domain]["label"],
        "id": row.get("id"),
        "ticketNo": _s(row.get("ticket_no")),
        "alarmId": _s(row.get("alarm_id")),
        "kind": _s(row.get("kind")),
        "level": _s(row.get("level")),
        "source": _s(row.get("source")),
        "title": _s(row.get("title")),
        "detail": _s(row.get("detail")),
        "ruleCode": _s(row.get("rule_code")) or None,
        "ruleName": _s(row.get("rule_name")) or None,
        "deviceCode": _s(row.get("device_code")),
        "deviceName": _s(row.get("device_name")),
        "areaName": _s(row.get("area_name")),
        "entity": _s(row.get("entity")),
        "param": _s(row.get("param")),
        "metric": _s(row.get("metric")),
        "value": row.get("value"),
        "threshold": row.get("threshold"),
        "occurredAt": _fmt(row.get("occurred_at")),
        "windowStartAt": _fmt(row.get("window_start_at")),
        "windowEndAt": _fmt(row.get("window_end_at")),
        "status": status,
        "assigneeUid": _s(row.get("assignee_uid")) or None,
        "assigneeName": _s(row.get("assignee_name")) or None,
        "assigneeDept": _s(row.get("assignee_dept")) or None,
        "assignSource": _s(row.get("assign_source")) or None,
        "ownerRuleId": row.get("owner_rule_id"),
        "backupAssigneeUid": _s(row.get("backup_assignee_uid")) or None,
        "backupAssigneeName": _s(row.get("backup_assignee_name")) or None,
        "claimedAt": _fmt(row.get("claimed_at")),
        "handleDueAt": _fmt(row.get("handle_due_at")),
        "overdue": overdue,
        "remainingMinutes": remaining,
        "returnCount": int(row.get("return_count") or 0),
        "rwNo": _s(row.get("rw_no")) or None,
        "closeType": _s(row.get("close_type")) or None,
        "closeReasonCode": _s(row.get("close_reason_code")) or None,
        "closeNote": _s(row.get("close_note")) or None,
        "closedByName": _s(row.get("closed_by_name")) or None,
        "closedAt": _fmt(row.get("closed_at")),
        "isLegacy": bool(row.get("is_legacy")),
        "suppressedSilenceId": row.get("suppressed_silence_id"),
        "suppressedAt": _fmt(row.get("suppressed_at")),
        "createdAt": _fmt(row.get("created_at")),
        "updatedAt": _fmt(row.get("updated_at")),
    }


# ===========================================================================
# 工单 / 流水 / 处置
# ===========================================================================
def query_tickets(
    domain: str = DEFAULT_DOMAIN,
    *,
    status: str | None = None,
    level: str | None = None,
    kind: str | None = None,
    area: str | None = None,
    device: str | None = None,
    assignee: str | None = None,
    overdue: bool = False,
    suppressed: str = "exclude",
    keyword: str | None = None,
    start: Any = None,
    end: Any = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    dom = _domain(domain)
    table = ticket_table(dom)
    where: list[str] = []
    args: list[Any] = []
    if dom == "paint":
        clause, clause_args = warning_scope_clause("t")
        where.append(clause)
        args.extend(clause_args)
    status_text = _s(status)
    if status_text:
        parts = [p.strip() for p in status_text.split(",") if p.strip()]
        if parts == ["active"]:
            where.append("t.status IN ('待处理','处理中','已派单')")
        elif parts:
            marks = ", ".join(["%s"] * len(parts))
            where.append(f"t.status IN ({marks})")
            args.extend(parts)
    if _s(level):
        where.append("t.level=%s")
        args.append(_s(level))
    if _s(kind):
        where.append("t.kind=%s")
        args.append(_s(kind))
    if _s(area):
        where.append("t.area_name=%s")
        args.append(_s(area))
    if _s(device):
        where.append("(t.device_code=%s OR t.entity=%s OR t.device_name=%s)")
        d = _s(device)
        args.extend([d, d, d])
    if _s(assignee):
        a = _s(assignee)
        where.append("(t.assignee_uid=%s OR t.assignee_name=%s)")
        args.extend([a, a])
    if overdue:
        where.append("t.status='处理中' AND t.handle_due_at IS NOT NULL AND t.handle_due_at < CURRENT_TIMESTAMP")
    sup = _s(suppressed).lower()
    if sup == "only":
        where.append("t.suppressed_silence_id IS NOT NULL")
    elif sup != "include":
        where.append("t.suppressed_silence_id IS NULL")
    if _s(keyword):
        kw = f"%{_s(keyword)}%"
        where.append(
            "(t.ticket_no LIKE %s OR t.alarm_id LIKE %s OR t.title LIKE %s "
            "OR t.detail LIKE %s OR t.device_code LIKE %s OR t.device_name LIKE %s "
            "OR t.area_name LIKE %s)"
        )
        args.extend([kw] * 7)
    start_s, end_s = _date_bounds(start, end)
    if start_s:
        where.append("COALESCE(t.window_start_at, t.occurred_at, t.created_at) >= %s")
        args.append(start_s)
    if end_s:
        where.append("COALESCE(t.window_start_at, t.occurred_at, t.created_at) <= %s")
        args.append(end_s)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    limit_n = max(1, min(int(limit or 50), 500))
    offset_n = max(0, int(offset or 0))
    rows = jac_archive.readonly_query(
        f"SELECT t.* FROM {table} t{where_sql} "
        f"ORDER BY t.created_at DESC, t.id DESC LIMIT %s OFFSET %s",
        args + [limit_n, offset_n],
    )
    return [_ticket_dto(r, domain=dom) for r in rows]


def _find_ticket_row(dom: str, ticket_no: str | None = None, *, ticket_id: int | None = None) -> dict[str, Any] | None:
    table = ticket_table(dom)
    if ticket_id is not None:
        rows = jac_archive.readonly_query(f"SELECT * FROM {table} WHERE id=%s", [int(ticket_id)])
    else:
        no = _s(ticket_no)
        if not no:
            raise ValueError("必须提供 ticket_no 或 id")
        rows = jac_archive.readonly_query(f"SELECT * FROM {table} WHERE ticket_no=%s", [no])
    return rows[0] if rows else None


def get_ticket(domain: str, ticket_no: str | None = None, *, ticket_id: int | None = None) -> dict[str, Any] | None:
    dom = _domain(domain)
    row = _find_ticket_row(dom, ticket_no, ticket_id=ticket_id)
    if not row:
        return None
    dto = _ticket_dto(row, domain=dom)
    dto["payload"] = _json(row.get("payload"), None)
    dto["version"] = row.get("version")
    dto["readonly"] = True
    dto["actionsNote"] = "只读查询；确认/派单/闭环/回撤请由有权限用户在页面或预警接口操作"
    return dto


def get_timeline(domain: str, ticket_no: str | None = None, *, ticket_id: int | None = None) -> list[dict[str, Any]]:
    dom = _domain(domain)
    row = _find_ticket_row(dom, ticket_no, ticket_id=ticket_id)
    if not row:
        return []
    tid = int(row["id"])
    table = action_table(dom)
    rows = jac_archive.readonly_query(
        f"SELECT id, ticket_id, action, from_status, to_status, actor_uid, actor_name, "
        f"at, reason_code, note, request_id, related_action_id, voided_by_action_id, snapshot "
        f"FROM {table} WHERE ticket_id=%s ORDER BY id ASC",
        [tid],
    )
    out = []
    for r in rows:
        out.append({
            "id": r.get("id"),
            "ticketId": r.get("ticket_id"),
            "action": _s(r.get("action")),
            "fromStatus": _s(r.get("from_status")) or None,
            "toStatus": _s(r.get("to_status")) or None,
            "actorUid": _s(r.get("actor_uid")) or None,
            "actorName": _s(r.get("actor_name")) or None,
            "at": _fmt(r.get("at")),
            "reasonCode": _s(r.get("reason_code")) or None,
            "note": _s(r.get("note")) or None,
            "requestId": _s(r.get("request_id")) or None,
            "relatedActionId": r.get("related_action_id"),
            "voidedByActionId": r.get("voided_by_action_id"),
            "snapshot": _json(r.get("snapshot"), None),
        })
    return out


def list_dispositions(
    domain: str = DEFAULT_DOMAIN,
    *,
    limit: int = 200,
    close_type: str | None = None,
    reason_code: str | None = None,
) -> list[dict[str, Any]]:
    """有效人工闭环处置样本（排除回撤作废；涂装默认套真实告警范围）。"""
    dom = _domain(domain)
    table = ticket_table(dom)
    action = action_table(dom)
    where = ["a.action='closed'", "t.status='已闭环'", "a.voided_by_action_id IS NULL"]
    args: list[Any] = []
    if dom == "paint":
        clause, clause_args = warning_scope_clause("t")
        where.append(clause)
        args.extend(clause_args)
    if _s(close_type):
        where.append("t.close_type=%s")
        args.append(_s(close_type))
    if _s(reason_code):
        where.append("t.close_reason_code=%s")
        args.append(_s(reason_code))
    rows = jac_archive.readonly_query(
        f"SELECT t.ticket_no, t.alarm_id, t.kind, t.level, t.device_code, t.area_name, "
        f"t.occurred_at, t.window_start_at, t.window_end_at, t.close_type, "
        f"t.close_reason_code, t.close_note, t.closed_by_name, t.closed_at, t.is_legacy "
        f"FROM {table} t JOIN {action} a ON a.ticket_id=t.id "
        f"WHERE {' AND '.join(where)} ORDER BY a.id DESC LIMIT %s",
        args + [max(1, min(int(limit or 200), 1000))],
    )
    return [{
        "domain": dom,
        "ticketNo": _s(r.get("ticket_no")),
        "alarmId": _s(r.get("alarm_id")),
        "kind": _s(r.get("kind")),
        "level": _s(r.get("level")),
        "deviceCode": _s(r.get("device_code")),
        "areaName": _s(r.get("area_name")),
        "occurredAt": _fmt(r.get("occurred_at")),
        "windowStart": _fmt(r.get("window_start_at")),
        "windowEnd": _fmt(r.get("window_end_at")),
        "closeType": _s(r.get("close_type")) or None,
        "reasonCode": _s(r.get("close_reason_code")) or None,
        "note": _s(r.get("close_note")) or None,
        "closedByName": _s(r.get("closed_by_name")) or None,
        "closedAt": _fmt(r.get("closed_at")),
    } for r in rows]


# ===========================================================================
# 责任人 / 通知
# ===========================================================================
def list_owner_rules(*, limit: int = 100) -> list[dict[str, Any]]:
    rows = jac_archive.readonly_query(
        "SELECT id, rule_name, area_name, device_code, kind, level, primary_uid, "
        "backup_uid, escalation_group, priority, enabled, effective_from, effective_to, "
        "version, created_by_name, updated_by_name, created_at, updated_at "
        "FROM jac_warning_owner_rule ORDER BY priority DESC, id ASC LIMIT %s",
        [max(1, min(int(limit or 100), 500))],
    )
    return [{
        "id": r.get("id"),
        "ruleName": _s(r.get("rule_name")),
        "areaName": _s(r.get("area_name")) or None,
        "deviceCode": _s(r.get("device_code")) or None,
        "kind": _s(r.get("kind")) or None,
        "level": _s(r.get("level")) or None,
        "primaryUid": _s(r.get("primary_uid")),
        "backupUid": _s(r.get("backup_uid")) or None,
        "escalationGroup": _s(r.get("escalation_group")) or None,
        "priority": r.get("priority"),
        "enabled": bool(r.get("enabled")),
        "effectiveFrom": _fmt(r.get("effective_from")),
        "effectiveTo": _fmt(r.get("effective_to")),
        "version": r.get("version"),
        "updatedByName": _s(r.get("updated_by_name")) or None,
        "updatedAt": _fmt(r.get("updated_at")),
    } for r in rows]


def list_notifications(
    *,
    domain: str | None = None,
    ticket_no: str | None = None,
    status: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    where: list[str] = []
    args: list[Any] = []
    if _s(domain):
        where.append("biz_type=%s")
        args.append(biz_type_for_domain(domain))
    if _s(ticket_no):
        where.append("biz_id=%s")
        args.append(_s(ticket_no))
    if _s(status):
        parts = [p.strip() for p in _s(status).split(",") if p.strip()]
        marks = ", ".join(["%s"] * len(parts))
        where.append(f"status IN ({marks})")
        args.extend(parts)
    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    rows = jac_archive.readonly_query(
        "SELECT id, dedupe_key, channel, target, target_name, title, status, attempts, "
        "next_retry_at, last_error, biz_type, biz_id, biz_version, event, recipient_uid, "
        "recipient_role, severity, template_code, expire_at, coalesce_key, provider_msg_id, "
        "fallback_from, cancel_reason, cancelled_at, created_at, updated_at, sent_at "
        f"FROM jac_notify_outbox{wsql} ORDER BY id DESC LIMIT %s",
        args + [max(1, min(int(limit or 100), 500))],
    )
    out = []
    for r in rows:
        biz_type = _s(r.get("biz_type"))
        out.append({
            "id": r.get("id"),
            "domain": domain_for_biz_type(biz_type) if biz_type else None,
            "bizType": biz_type or None,
            "bizId": _s(r.get("biz_id")) or None,
            "event": _s(r.get("event")) or None,
            "channel": _s(r.get("channel")),
            "targetMasked": mask_target(r.get("target")),
            "targetName": _s(r.get("target_name")) or None,
            "title": _s(r.get("title")) or None,
            "status": _s(r.get("status")),
            "attempts": int(r.get("attempts") or 0),
            "nextRetryAt": _fmt(r.get("next_retry_at")),
            "lastError": _s(r.get("last_error")) or None,
            "recipientUid": _s(r.get("recipient_uid")) or None,
            "recipientRole": _s(r.get("recipient_role")) or None,
            "severity": _s(r.get("severity")) or None,
            "templateCode": _s(r.get("template_code")) or None,
            "providerMsgId": _s(r.get("provider_msg_id")) or None,
            "cancelReason": _s(r.get("cancel_reason")) or None,
            "cancelledAt": _fmt(r.get("cancelled_at")),
            "createdAt": _fmt(r.get("created_at")),
            "sentAt": _fmt(r.get("sent_at")),
        })
    return out


def notification_health(*, domain: str | None = None) -> dict[str, Any]:
    where = ""
    args: list[Any] = []
    if _s(domain):
        where = " WHERE biz_type=%s"
        args.append(biz_type_for_domain(domain))
    rows = jac_archive.readonly_query(
        "SELECT status, COUNT(*) AS n FROM jac_notify_outbox"
        f"{where} GROUP BY status ORDER BY status",
        args,
    )
    counts = {str(r.get("status") or ""): int(r.get("n") or 0) for r in rows}
    total = sum(counts.values())
    backlog = sum(counts.get(k, 0) for k in ("pending", "sending"))
    failed = sum(counts.get(k, 0) for k in ("failed", "dead", "blocked", "unknown"))
    return {
        "domain": domain or "all",
        "total": total,
        "byStatus": counts,
        "backlog": backlog,
        "failedOrBlocked": failed,
        "note": "仅统计 jac_notify_outbox 发件箱记录；不触发发送/重试",
    }


# ===========================================================================
# 静默 / 告警 / 日历 / 非生产 / 健康掩码 / 根因缓存
# ===========================================================================
def list_silences(
    *,
    domain: str = DEFAULT_DOMAIN,
    area_name: str | None = None,
    status: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    where: list[str] = []
    args: list[Any] = []
    if _s(domain):
        where.append("domain=%s")
        args.append(_s(domain).lower())
    if _s(area_name):
        where.append("area_name=%s")
        args.append(_s(area_name))
    if _s(status):
        where.append("status=%s")
        args.append(_s(status))
    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    rows = jac_archive.readonly_query(
        "SELECT id, domain, area_name, start_at, end_at, reason_code, note, source, status, "
        "created_by_uid, created_by_name, created_at, revoked_by_uid, revoked_by_name, "
        "revoked_at, restore_suppressed, request_id "
        f"FROM jac_area_silence{wsql} ORDER BY id DESC LIMIT %s",
        args + [max(1, min(int(limit or 100), 500))],
    )
    return [{
        "id": r.get("id"),
        "domain": _s(r.get("domain")) or DEFAULT_DOMAIN,
        "areaName": _s(r.get("area_name")),
        "startAt": _fmt(r.get("start_at")),
        "endAt": _fmt(r.get("end_at")),
        "reasonCode": _s(r.get("reason_code")) or None,
        "note": _s(r.get("note")) or None,
        "source": _s(r.get("source")) or "manual",
        "status": _s(r.get("status")),
        "createdByName": _s(r.get("created_by_name")) or None,
        "createdAt": _fmt(r.get("created_at")),
        "revokedByName": _s(r.get("revoked_by_name")) or None,
        "revokedAt": _fmt(r.get("revoked_at")),
        "restoreSuppressed": bool(r.get("restore_suppressed")),
        "requestId": _s(r.get("request_id")) or None,
    } for r in rows]


def list_alarms(
    *,
    kinds: Sequence[str] | None = None,
    status: str | None = None,
    level: str | None = None,
    keyword: str | None = None,
    start: Any = None,
    end: Any = None,
    limit: int = 100,
    paint_real_scope: bool = True,
) -> list[dict[str, Any]]:
    where: list[str] = []
    args: list[Any] = []
    kind_list = [k for k in (kinds or ()) if _s(k)]
    if paint_real_scope and not kind_list:
        kind_list = list(PAINT_KINDS)
    if kind_list:
        marks = ", ".join(["%s"] * len(kind_list))
        where.append(f"a.kind IN ({marks})")
        args.extend(kind_list)
    if paint_real_scope:
        where.append("a.run_id IS NOT NULL AND a.run_id<>''")
        where.append(
            "EXISTS (SELECT 1 FROM jac_inspect_run r WHERE r.run_id=a.run_id"
            " AND LOWER(COALESCE(r.error_text, '')) NOT LIKE '%%test%%'"
            " AND LOWER(COALESCE(r.error_text, '')) NOT LIKE '%%cleanup%%')"
        )
    if _s(status):
        parts = [p.strip() for p in _s(status).split(",") if p.strip()]
        marks = ", ".join(["%s"] * len(parts))
        where.append(f"a.status IN ({marks})")
        args.extend(parts)
    if _s(level):
        where.append("a.level=%s")
        args.append(_s(level))
    if _s(keyword):
        kw = f"%{_s(keyword)}%"
        where.append(
            "(a.alarm_id LIKE %s OR a.title LIKE %s OR a.detail LIKE %s "
            "OR a.subject LIKE %s OR a.rule_code LIKE %s)"
        )
        args.extend([kw] * 5)
    start_s, end_s = _date_bounds(start, end)
    if start_s:
        where.append("COALESCE(a.last_seen_at, a.first_seen_at) >= %s")
        args.append(start_s)
    if end_s:
        where.append("COALESCE(a.last_seen_at, a.first_seen_at) <= %s")
        args.append(end_s)
    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    rows = jac_archive.readonly_query(
        "SELECT a.id, a.alarm_id, a.fingerprint, a.kind, a.level, a.source, a.subject, "
        "a.title, a.detail, a.rule_code, a.rule_name, a.metric, a.value, a.threshold, "
        "a.first_seen_at, a.last_seen_at, a.occur_count, a.miss_count, a.status, "
        "a.ack_by, a.ack_at, a.mute_until, a.rw_no, a.closed_at, a.run_id, "
        "r.task_id, r.status AS run_status "
        "FROM jac_alarm_event a LEFT JOIN jac_inspect_run r ON r.run_id=a.run_id"
        f"{wsql} ORDER BY COALESCE(a.last_seen_at, a.first_seen_at) DESC, a.id DESC LIMIT %s",
        args + [max(1, min(int(limit or 100), 500))],
    )
    return [{
        "alarmId": _s(r.get("alarm_id")),
        "fingerprint": _s(r.get("fingerprint")),
        "kind": _s(r.get("kind")),
        "level": _s(r.get("level")),
        "source": _s(r.get("source")),
        "subject": _s(r.get("subject")),
        "title": _s(r.get("title")),
        "detail": _s(r.get("detail")),
        "ruleCode": _s(r.get("rule_code")) or None,
        "ruleName": _s(r.get("rule_name")) or None,
        "metric": _s(r.get("metric")) or None,
        "value": r.get("value"),
        "threshold": r.get("threshold"),
        "firstSeenAt": _fmt(r.get("first_seen_at")),
        "lastSeenAt": _fmt(r.get("last_seen_at")),
        "occurCount": r.get("occur_count"),
        "missCount": r.get("miss_count"),
        "status": _s(r.get("status")),
        "ackBy": _s(r.get("ack_by")) or None,
        "ackAt": _fmt(r.get("ack_at")),
        "muteUntil": _fmt(r.get("mute_until")),
        "rwNo": _s(r.get("rw_no")) or None,
        "closedAt": _fmt(r.get("closed_at")),
        "runId": _s(r.get("run_id")) or None,
        "taskId": _s(r.get("task_id")) or None,
        "runStatus": _s(r.get("run_status")) or None,
    } for r in rows]


def list_calendar_overrides(
    *,
    start: Any = None,
    end: Any = None,
    status: str = "active",
    scope: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    where: list[str] = []
    args: list[Any] = []
    start_d = _parse_dt(start).date() if _parse_dt(start) else None
    end_d = _parse_dt(end).date() if _parse_dt(end) else None
    if start_d:
        where.append("day >= %s")
        args.append(start_d.isoformat())
    if end_d:
        where.append("day <= %s")
        args.append(end_d.isoformat())
    st = _s(status) or "active"
    if st != "all":
        where.append("status=%s")
        args.append(st)
    if _s(scope):
        where.append("scope=%s")
        args.append(_s(scope).lower())
    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    rows = jac_archive.readonly_query(
        "SELECT id, day, scope, target_key, line_name, area_name, equipment_id, "
        "production_day, reason_code, note, status, source, request_id, "
        "created_by_name, updated_by_name, created_at, updated_at, "
        "revoked_by_name, revoked_at, revoke_reason "
        f"FROM jac_production_calendar_override{wsql} ORDER BY day DESC, id DESC LIMIT %s",
        args + [max(1, min(int(limit or 200), 500))],
    )
    return [{
        "id": r.get("id"),
        "day": _fmt(r.get("day")),
        "scope": _s(r.get("scope")),
        "targetKey": _s(r.get("target_key")),
        "lineName": _s(r.get("line_name")) or None,
        "areaName": _s(r.get("area_name")) or None,
        "equipmentId": _s(r.get("equipment_id")) or None,
        "productionDay": bool(r.get("production_day")),
        "reasonCode": _s(r.get("reason_code")) or None,
        "note": _s(r.get("note")) or None,
        "status": _s(r.get("status")),
        "source": _s(r.get("source")) or "manual",
        "createdByName": _s(r.get("created_by_name")) or None,
        "updatedByName": _s(r.get("updated_by_name")) or None,
        "updatedAt": _fmt(r.get("updated_at")),
        "revokedByName": _s(r.get("revoked_by_name")) or None,
        "revokedAt": _fmt(r.get("revoked_at")),
        "revokeReason": _s(r.get("revoke_reason")) or None,
    } for r in rows]


def list_nonprod_windows(
    *,
    status: str | None = None,
    scope: str | None = None,
    area: str | None = None,
    equipment: str | None = None,
    start: Any = None,
    end: Any = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    where: list[str] = []
    args: list[Any] = []
    if _s(status):
        where.append("status=%s")
        args.append(_s(status))
    if _s(scope):
        where.append("scope=%s")
        args.append(_s(scope))
    if _s(area):
        where.append("area_name=%s")
        args.append(_s(area))
    if _s(equipment):
        where.append("equipment_id=%s")
        args.append(_s(equipment))
    start_s, end_s = _date_bounds(start, end)
    if start_s:
        where.append("window_end_at >= %s")
        args.append(start_s)
    if end_s:
        where.append("window_start_at <= %s")
        args.append(end_s)
    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    rows = jac_archive.readonly_query(
        "SELECT id, scope, equipment_id, area_name, line_name, window_start_at, "
        "window_end_at, source, reason_code, confidence, features_json, evidence_json, "
        "status, model_version, silence_id, reviewed_by_name, reviewed_at, created_at, updated_at "
        f"FROM jac_equipment_nonprod_window{wsql} ORDER BY window_start_at DESC, id DESC LIMIT %s",
        args + [max(1, min(int(limit or 200), 500))],
    )
    return [{
        "id": r.get("id"),
        "scope": _s(r.get("scope")) or "device",
        "equipmentId": _s(r.get("equipment_id")) or None,
        "areaName": _s(r.get("area_name")) or None,
        "lineName": _s(r.get("line_name")) or None,
        "windowStartAt": _fmt(r.get("window_start_at")),
        "windowEndAt": _fmt(r.get("window_end_at")),
        "source": _s(r.get("source")) or None,
        "reasonCode": _s(r.get("reason_code")) or None,
        "confidence": row_float(r.get("confidence")),
        "features": _json(r.get("features_json"), None),
        "evidence": _json(r.get("evidence_json"), None),
        "status": _s(r.get("status")),
        "modelVersion": _s(r.get("model_version")) or None,
        "silenceId": r.get("silence_id"),
        "reviewedByName": _s(r.get("reviewed_by_name")) or None,
        "reviewedAt": _fmt(r.get("reviewed_at")),
        "createdAt": _fmt(r.get("created_at")),
        "updatedAt": _fmt(r.get("updated_at")),
    } for r in rows]


def row_float(value: Any) -> float | None:
    try:
        return round(float(value), 4) if value is not None else None
    except (TypeError, ValueError):
        return None


def health_mask_summary(
    *,
    start: Any = None,
    end: Any = None,
    equipment: str | None = None,
    production_status: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    where = ["s.breakdown IS NOT NULL"]
    args: list[Any] = []
    start_s, end_s = _date_bounds(start, end)
    if start_s:
        where.append("s.snapshot_date >= %s")
        args.append(start_s[:10])
    if end_s:
        where.append("s.snapshot_date <= %s")
        args.append(end_s[:10])
    if _s(equipment):
        where.append("s.equipment_id=%s")
        args.append(_s(equipment))
    rows = jac_archive.readonly_query(
        "SELECT s.snapshot_date, s.equipment_id, s.health_score, s.degrade_metric, "
        "s.current_value, s.threshold_value, s.breakdown "
        f"FROM jac_health_score_snapshot s WHERE {' AND '.join(where)} "
        "ORDER BY s.snapshot_date DESC, s.equipment_id ASC LIMIT %s",
        args + [max(1, min(int(limit or 200), 2000))],
    )
    records = []
    status_counts: dict[str, int] = {}
    reason_counts: dict[str, int] = {}
    for r in rows:
        bd = _json(r.get("breakdown"), {}) or {}
        mask = bd.get("mask") if isinstance(bd, dict) else {}
        if not isinstance(mask, dict) or not mask:
            continue
        ps = _s(mask.get("productionStatus")) or "production"
        status_counts[ps] = status_counts.get(ps, 0) + 1
        mr = _s(mask.get("maskReason"))
        if mr:
            reason_counts[mr] = reason_counts.get(mr, 0) + 1
        if _s(production_status) and ps != _s(production_status):
            continue
        records.append({
            "snapshotDate": _fmt(r.get("snapshot_date")),
            "equipment": _s(r.get("equipment_id")),
            "score": row_float(r.get("health_score")),
            "metric": _s(r.get("degrade_metric")) or None,
            "current": row_float(r.get("current_value")),
            "threshold": row_float(r.get("threshold_value")),
            "productionStatus": ps,
            "maskReason": mr or None,
            "maskSource": _s(mask.get("maskSource")) or None,
            "maskConfidence": row_float(mask.get("maskConfidence")),
            "calendarSource": _s(mask.get("calendarSource")) or None,
            "transitionBuffer": bool(mask.get("transitionBuffer")),
            "usedFallbackMetric": bool(mask.get("usedFallbackMetric")),
            "activeSamples": mask.get("activeSamples"),
            "excludedSamples": mask.get("excludedSamples"),
            "maskVersion": _s(mask.get("maskVersion")) or None,
            "evaluationVersion": _s(mask.get("evaluationVersion")) or None,
            "manualOverride": mask.get("manualOverride") if isinstance(mask.get("manualOverride"), dict) else None,
        })
    return {
        "totalWithMask": sum(status_counts.values()),
        "productionStatusCounts": status_counts,
        "maskReasonCounts": reason_counts,
        "items": records,
    }



def tightening_alerts(
    *,
    status: str | None = None,
    serial: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """拧紧异常事件（jac_tightening_anomaly）。"""
    where: list[str] = []
    args: list[Any] = []
    if _s(status):
        where.append("status=%s")
        args.append(_s(status))
    if _s(serial):
        where.append("serial=%s")
        args.append(_s(serial))
    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    rows = jac_archive.readonly_query(
        "SELECT anomaly_id, serial, metric, rule_code, rule_name, level, status, "
        "start_ts, end_ts, window_start, window_end, peak_value, threshold, "
        "point_count, indices, job_nos, tool_snapshot, dedupe_key, alarm_id, "
        "ticket_no, suppressed, detected_at, recovered_at "
        f"FROM jac_tightening_anomaly{wsql} ORDER BY detected_at DESC, anomaly_id DESC LIMIT %s",
        args + [max(1, min(int(limit or 100), 500))],
    )
    return [{
        "anomalyId": _s(r.get("anomaly_id")),
        "serial": _s(r.get("serial")),
        "metric": _s(r.get("metric")) or None,
        "ruleCode": _s(r.get("rule_code")) or None,
        "ruleName": _s(r.get("rule_name")) or None,
        "level": _s(r.get("level")) or None,
        "status": _s(r.get("status")) or None,
        "startTs": _fmt(r.get("start_ts")),
        "endTs": _fmt(r.get("end_ts")),
        "peakValue": row_float(r.get("peak_value")),
        "threshold": row_float(r.get("threshold")),
        "pointCount": int(r.get("point_count") or 0),
        "indices": _json(r.get("indices"), []),
        "jobNos": _json(r.get("job_nos"), []),
        "tool": _json(r.get("tool_snapshot"), None),
        "alarmId": _s(r.get("alarm_id")) or None,
        "ticketNo": _s(r.get("ticket_no")) or None,
        "suppressed": bool(r.get("suppressed")),
        "detectedAt": _fmt(r.get("detected_at")),
        "recoveredAt": _fmt(r.get("recovered_at")),
    } for r in rows]


def tightening_alert_summary() -> dict[str, Any]:
    row = jac_archive.readonly_query_one(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) AS active, "
        "SUM(CASE WHEN status='active' AND suppressed=0 THEN 1 ELSE 0 END) AS actionable, "
        "SUM(CASE WHEN suppressed=1 THEN 1 ELSE 0 END) AS suppressed "
        "FROM jac_tightening_anomaly"
    ) or {}
    out = {k: int(row.get(k) or 0) for k in ("total", "active", "actionable", "suppressed")}
    out["note"] = "只读统计；不触发异常扫描、不写工单"
    return out


def tightening_rca(
    *,
    anomaly_id: str | None = None,
    status: str | None = None,
    serial: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    where: list[str] = []
    args: list[Any] = []
    if _s(anomaly_id):
        where.append("anomaly_id=%s")
        args.append(_s(anomaly_id))
    if _s(status):
        where.append("status=%s")
        args.append(_s(status))
    if _s(serial):
        where.append("serial=%s")
        args.append(_s(serial))
    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    rows = jac_archive.readonly_query(
        "SELECT anomaly_id, dedupe_key, serial, metric, rule_code, status, result_json, "
        "llm_status, llm_error, model, attempts, next_retry_at, locked_by, locked_at, "
        "started_at, generated_at, created_at, updated_at "
        f"FROM jac_tightening_rootcause_analysis{wsql} ORDER BY updated_at DESC LIMIT %s",
        args + [max(1, min(int(limit or 100), 300))],
    )
    out = []
    for r in rows:
        result = _json(r.get("result_json"), None)
        out.append({
            "anomalyId": _s(r.get("anomaly_id")),
            "serial": _s(r.get("serial")) or None,
            "metric": _s(r.get("metric")) or None,
            "ruleCode": _s(r.get("rule_code")) or None,
            "status": _s(r.get("status")),
            "llmStatus": _s(r.get("llm_status")) or None,
            "llmError": _s(r.get("llm_error")) or None,
            "model": _s(r.get("model")) or None,
            "attempts": int(r.get("attempts") or 0),
            "nextRetryAt": _fmt(r.get("next_retry_at")),
            "generatedAt": _fmt(r.get("generated_at")),
            "updatedAt": _fmt(r.get("updated_at")),
            "hasResult": result is not None,
            "result": result,
        })
    return out


def tightening_correlations(*, anomaly_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    where = ""
    args: list[Any] = []
    if _s(anomaly_id):
        where = " WHERE anomaly_id=%s"
        args.append(_s(anomaly_id))
    rows = jac_archive.readonly_query(
        "SELECT corr_id, anomaly_id, case_id, relation, confidence, reason, created_by, "
        "created_at, updated_at FROM jac_tightening_correlation"
        f"{where} ORDER BY updated_at DESC LIMIT %s",
        args + [max(1, min(int(limit or 100), 300))],
    )
    return [{
        "corrId": _s(r.get("corr_id")),
        "anomalyId": _s(r.get("anomaly_id")),
        "caseId": _s(r.get("case_id")),
        "relation": _s(r.get("relation")) or None,
        "confidence": row_float(r.get("confidence")),
        "reason": _s(r.get("reason")) or None,
        "createdBy": _s(r.get("created_by")) or None,
        "createdAt": _fmt(r.get("created_at")),
        "updatedAt": _fmt(r.get("updated_at")),
    } for r in rows]


def platform_rectify_orders(
    *, start: Any = None, end: Any = None, status: str | None = None, limit: int = 200,
) -> list[dict[str, Any]]:
    """平台运行期整改单（jac_rectify_ticket），与 MES 历史 17 单区分。"""
    where: list[str] = []
    args: list[Any] = []
    if _s(status):
        where.append("status=%s")
        args.append(_s(status))
    start_s, end_s = _date_bounds(start, end)
    if start_s:
        where.append("COALESCE(create_time, updated_at) >= %s")
        args.append(start_s)
    if end_s:
        where.append("COALESCE(create_time, updated_at) <= %s")
        args.append(end_s)
    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    rows = jac_archive.readonly_query(
        "SELECT rw_no, source, problem_desc, resp_dept, resp_person, supplier_code, "
        "d8_stage, version, link_type, link_ref, status, create_time, actual_finish, "
        "verify_result, feedback_kb, updated_at "
        f"FROM jac_rectify_ticket{wsql} ORDER BY updated_at DESC LIMIT %s",
        args + [max(1, min(int(limit or 200), 500))],
    )
    return [{
        "rwNo": _s(r.get("rw_no")),
        "source": _s(r.get("source")) or None,
        "problemDesc": _s(r.get("problem_desc")) or None,
        "respDept": _s(r.get("resp_dept")) or None,
        "respPerson": _s(r.get("resp_person")) or None,
        "status": _s(r.get("status")),
        "supplierCode": _s(r.get("supplier_code")) or None,
        "d8Stage": _s(r.get("d8_stage")) or None,
        "version": r.get("version"),
        "linkType": _s(r.get("link_type")) or None,
        "linkRef": _s(r.get("link_ref")) or None,
        "createdAt": _fmt(r.get("create_time")),
        "actualFinish": _fmt(r.get("actual_finish")),
        "verifyResult": _s(r.get("verify_result")) or None,
        "feedbackKb": _s(r.get("feedback_kb")) or None,
        "updatedAt": _fmt(r.get("updated_at")),
    } for r in rows]
