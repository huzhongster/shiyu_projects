# -*- coding: utf-8 -*-
"""services.warning_owners —— 预警工单责任人推荐、资格校验与规则维护。

设计原则：
* 规则只推荐，不自动派单；派单员确认后才写入工单；
* 主责人必须启用、具备 ``warning:close``、有部门且至少有一种联系方式；
* 同级规则冲突时不猜人，返回冲突让人工选择。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from core import audit_log
from core.api_errors import bad_param, conflict, not_found
from core.permissions import normalize_role, permissions_for
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time
from services import warning_common as wc
from services import warning_context as wctx
from services import warning_domains as wd
from services import warning_notify_policy as policy
from services import warning_scope as ws

__all__ = [
    "get_user",
    "user_channels",
    "eligibility",
    "require_assignable",
    "list_assignees",
    "owner_candidates",
    "list_rules",
    "create_rule",
    "update_rule",
]

_USER_COLS = (
    "user_uid, username, display_name, role, status, email, phone, "
    "feishu_open_id, dept_name"
)
_RULE_COLS = (
    "id, rule_name, area_name, device_code, kind, level, primary_uid, backup_uid, "
    "escalation_group, priority, enabled, effective_from, effective_to, version, "
    "created_by_uid, created_by_name, updated_by_uid, updated_by_name, created_at, updated_at"
)


def _text(value: Any) -> str:
    return wc.text(value)


def _user_from_row(row: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    uid = _text(row.get("user_uid"))
    if not uid:
        return None
    return {
        "uid": uid,
        "username": _text(row.get("username")),
        "name": _text(row.get("display_name") or row.get("username")) or uid,
        "role": normalize_role(row.get("role")),
        "status": int(row.get("status") or 0),
        "email": _text(row.get("email")),
        "phone": _text(row.get("phone")),
        "openId": _text(row.get("feishu_open_id")),
        "dept": _text(row.get("dept_name")),
        "permissions": permissions_for(row.get("role")),
    }


def get_user(uid: str) -> dict[str, Any] | None:
    key = _text(uid)
    if not key:
        return None
    row = dao_base.query_one(
        f"SELECT {_USER_COLS} FROM jac_user WHERE user_uid=%s", [key]
    )
    return _user_from_row(row)


def _open_counts() -> dict[str, int]:
    table = wd.tables_for_domain(wctx.current_domain())[0]
    scope_sql, scope_args = ("", [])
    if wctx.current_domain() == "paint":
        scope_sql, scope_args = ws.where_clause("t")
    extra = f" AND ({scope_sql})" if scope_sql else ""
    rows = dao_base.query(
        f"SELECT t.assignee_uid, COUNT(*) AS n FROM {table} t "
        "WHERE t.assignee_uid IS NOT NULL AND t.status IN ('处理中','已派单') "
        f"{extra} GROUP BY t.assignee_uid",
        scope_args,
    )
    return {_text(r.get("assignee_uid")): int(r.get("n") or 0) for r in rows if r.get("assignee_uid")}


def user_channels(user: Mapping[str, Any]) -> dict[str, Any]:
    """用户渠道可达性（不调用外部通讯录，只判断是否具备解析条件）。"""
    email = _text(user.get("email"))
    phone = _text(user.get("phone"))
    open_id = _text(user.get("openId"))
    feishu_ready = policy._feishu_available()  # noqa: SLF001 - 同一策略模块
    feishu_possible = bool(open_id or ((email or phone) and feishu_ready))
    if open_id:
        feishu_mode = "bound"
    elif feishu_possible:
        feishu_mode = "resolvable"
    elif feishu_ready:
        feishu_mode = "unbound"
    else:
        feishu_mode = "unavailable"
    email_ok = policy.channel_available("email", target={"email": email})
    sms_ok = policy.channel_available("sms", target={"phone": phone})
    return {
        "feishu": feishu_possible,
        "feishuMode": feishu_mode,
        "email": email_ok,
        "sms": sms_ok,
        "hasContact": bool(open_id or email or phone),
    }


def eligibility(user: Mapping[str, Any] | None, level: str = "") -> dict[str, Any]:
    """返回 ``{"eligible": bool, "reasons": [...]}``，供页面禁用与后端校验共用。"""
    if not user:
        return {"eligible": False, "reasons": ["账号不存在或未启用"]}
    reasons: list[str] = []
    if int(user.get("status") or 0) != 1:
        reasons.append("账号未启用")
    if "warning:close" not in set(user.get("permissions") or []):
        reasons.append("不具备预警闭环权限（warning:close）")
    if not _text(user.get("dept")):
        reasons.append("未维护所属部门")
    channels = user_channels(user)
    if not channels.get("hasContact"):
        reasons.append("未维护飞书、邮箱或手机号")
    if _text(level) == "红灯":
        if not (channels.get("feishu") or _text(user.get("phone"))):
            reasons.append("红灯工单责任人需要绑定飞书或手机号")
    return {"eligible": not reasons, "reasons": reasons}


def _channel_brief(channels: Mapping[str, Any]) -> list[str]:
    out: list[str] = []
    if channels.get("feishu"):
        out.append("飞书")
    if channels.get("email"):
        out.append("邮件")
    if channels.get("sms"):
        out.append("短信")
    return out


def _candidate_dto(
    user: Mapping[str, Any], *, level: str = "", load: int = 0
) -> dict[str, Any]:
    ch = user_channels(user)
    elig = eligibility(user, level)
    return {
        "uid": user.get("uid"),
        "name": user.get("name"),
        "username": user.get("username"),
        "role": user.get("role"),
        "dept": user.get("dept") or "",
        "channels": {
            "feishu": bool(ch.get("feishu")),
            "email": bool(ch.get("email")),
            "sms": bool(ch.get("sms")),
        },
        "channelLabels": _channel_brief(ch),
        "feishuMode": ch.get("feishuMode"),
        "eligible": elig["eligible"],
        "reasons": elig["reasons"],
        "openCount": int(load or 0),
    }


def list_assignees() -> list[dict[str, Any]]:
    """可指派负责人候选：仅保留具备 warning:close 的启用账号，并标注不可选原因。"""
    rows = dao_base.query(
        f"SELECT {_USER_COLS} FROM jac_user WHERE status=1 "
        "ORDER BY role, display_name, username",
        limit=500,
    )
    loads = _open_counts()
    out: list[dict[str, Any]] = []
    for row in rows:
        user = _user_from_row(row)
        if not user:
            continue
        if "warning:close" not in set(user.get("permissions") or []):
            continue
        dto = _candidate_dto(user, load=loads.get(user["uid"], 0))
        out.append(dto)
    role_order = {"quality": 0, "process": 1, "engineer": 2}
    out.sort(key=lambda x: (role_order.get(x.get("role"), 9), x.get("dept") or "", x.get("name") or ""))
    return out


# ============================================================
# 规则匹配与推荐
# ============================================================
def _rule_matches(rule: Mapping[str, Any], ticket: Mapping[str, Any]) -> bool:
    for field, ticket_key in (
        ("area_name", "area_name"),
        ("device_code", "device_code"),
        ("kind", "kind"),
        ("level", "level"),
    ):
        want = _text(rule.get(field))
        if not want:
            continue
        have = _text(ticket.get(ticket_key))
        if field in ("device_code", "kind"):
            if want.lower() != have.lower():
                return False
        elif want != have:
            return False
    return True


def _rule_score(rule: Mapping[str, Any]) -> int:
    # 设备 > 区域+类型 > 区域 > 类型 > 等级 > 默认；权重只用于排序。
    score = 0
    if _text(rule.get("device_code")):
        score += 8
    if _text(rule.get("area_name")):
        score += 4
    if _text(rule.get("kind")):
        score += 2
    if _text(rule.get("level")):
        score += 1
    return score


def _rule_basis(rule: Mapping[str, Any]) -> str:
    parts: list[str] = []
    if _text(rule.get("device_code")):
        parts.append(f"设备={_text(rule.get('device_code'))}")
    if _text(rule.get("area_name")):
        parts.append(f"区域={_text(rule.get('area_name'))}")
    if _text(rule.get("kind")):
        parts.append(f"类型={_text(rule.get('kind'))}")
    if _text(rule.get("level")):
        parts.append(f"等级={_text(rule.get('level'))}")
    return " · ".join(parts) or "默认规则"


def _rule_dto(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "ruleName": _text(row.get("rule_name")),
        "areaName": _text(row.get("area_name")),
        "deviceCode": _text(row.get("device_code")),
        "kind": _text(row.get("kind")),
        "level": _text(row.get("level")),
        "primaryUid": _text(row.get("primary_uid")),
        "backupUid": _text(row.get("backup_uid")) or None,
        "escalationGroup": _text(row.get("escalation_group")) or policy.default_group_name(),
        "priority": int(row.get("priority") or 0),
        "enabled": bool(int(row.get("enabled") or 0)),
        "effectiveFrom": fmt_time(row.get("effective_from")),
        "effectiveTo": fmt_time(row.get("effective_to")),
        "version": int(row.get("version") or 1),
        "createdBy": _text(row.get("created_by_name")) or None,
        "updatedBy": _text(row.get("updated_by_name")) or None,
        "createdAt": fmt_time(row.get("created_at")),
        "updatedAt": fmt_time(row.get("updated_at")),
    }


def _active_rules(now_at: datetime) -> list[dict[str, Any]]:
    rows = dao_base.query(
        f"SELECT {_RULE_COLS} FROM jac_warning_owner_rule WHERE enabled=1 "
        "ORDER BY priority DESC, id ASC"
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        start = wc.parse_dt(row.get("effective_from"))
        end = wc.parse_dt(row.get("effective_to"))
        if start and now_at < start:
            continue
        if end and now_at > end:
            continue
        out.append(dict(row))
    return out


def _match_rules(ticket: Mapping[str, Any], now_at: datetime) -> dict[str, Any]:
    matched = [r for r in _active_rules(now_at) if _rule_matches(r, ticket)]
    if not matched:
        return {"rules": [], "conflict": False, "score": None, "priority": None}
    max_score = max(_rule_score(r) for r in matched)
    top_score = [r for r in matched if _rule_score(r) == max_score]
    max_priority = max(int(r.get("priority") or 0) for r in top_score)
    top = [r for r in top_score if int(r.get("priority") or 0) == max_priority]
    owners = {_text(r.get("primary_uid")) for r in top if _text(r.get("primary_uid"))}
    return {
        "rules": top,
        "conflict": len(owners) > 1,
        "score": max_score,
        "priority": max_priority,
    }


def _recommended_payload(
    user: Mapping[str, Any] | None,
    *,
    rule: Mapping[str, Any] | None,
    ticket_level: str,
    fallback_reason: str = "",
) -> dict[str, Any] | None:
    if not user:
        return None
    dto = _candidate_dto(user, level=ticket_level)
    if not dto["eligible"]:
        return None
    dto.update({
        "ruleId": rule.get("id") if rule else None,
        "ruleName": _text(rule.get("rule_name")) if rule else "",
        "basis": _rule_basis(rule) if rule else "",
        "reason": fallback_reason or (_rule_basis(rule) if rule else "默认推荐"),
        "escalationGroup": _text(rule.get("escalation_group")) if rule else "",
    })
    return dto


def group_for_ticket(ticket: Mapping[str, Any], *, now_at: datetime | None = None) -> str:
    """仅取派单/升级组，不加载候选人与联系人。"""
    matched = _match_rules(ticket, now_at or wc.now_dt())
    rules = matched.get("rules") or []
    if rules:
        group = _text(rules[0].get("escalation_group"))
        if group and policy.group_exists(group):
            return group
    return policy.default_group_name()


def owner_candidates(ticket: Mapping[str, Any], *, now_at: datetime | None = None) -> dict[str, Any]:
    """按规则给出推荐、冲突、候选人与升级组；不写工单。"""
    level = _text(ticket.get("level"))
    now_at = now_at or wc.now_dt()
    matched = _match_rules(ticket, now_at)
    rules = matched["rules"]
    loads = _open_counts()
    candidates = list_assignees()
    # 候选列表按等级重新计算资格（红灯要求飞书/手机号）。
    for item in candidates:
        user = get_user(item["uid"])
        if user:
            fresh = _candidate_dto(user, level=level, load=loads.get(item["uid"], 0))
            item.clear()
            item.update(fresh)

    conflicts: list[dict[str, Any]] = []
    recommended: dict[str, Any] | None = None
    reason = ""
    escalation_group = _text(rules[0].get("escalation_group")) if rules else ""
    if matched["conflict"]:
        for rule in rules:
            user = get_user(rule.get("primary_uid"))
            conflicts.append({
                "ruleId": rule.get("id"),
                "ruleName": _text(rule.get("rule_name")),
                "primaryUid": _text(rule.get("primary_uid")),
                "primaryName": (user or {}).get("name") or _text(rule.get("primary_uid")),
                "basis": _rule_basis(rule),
                "priority": int(rule.get("priority") or 0),
            })
        reason = "命中多条同级规则且主责人不同，请人工选择"
    elif rules:
        top = rules[0]
        primary_user = get_user(top.get("primary_uid"))
        primary_dto = _recommended_payload(primary_user, rule=top, ticket_level=level)
        if primary_dto:
            recommended = primary_dto
        else:
            backup_uid = _text(top.get("backup_uid"))
            backup_user = get_user(backup_uid) if backup_uid else None
            backup_dto = _recommended_payload(backup_user, rule=top, ticket_level=level)
            if backup_dto:
                backup_dto["reason"] = "原主责人当前不可指派，改为推荐备份人"
                backup_dto["fallbackFromPrimary"] = True
                recommended = backup_dto
            else:
                reason = "命中规则的主责人和备份人均不可指派，请人工选择或维护规则"
    else:
        reason = "未命中责任人规则，请人工选择"

    if not escalation_group:
        escalation_group = policy.default_group_name()
    group = policy.group(escalation_group)
    return {
        "recommended": recommended,
        "conflicts": conflicts,
        "candidates": candidates,
        "reason": reason,
        "escalationGroup": escalation_group,
        "escalationGroupName": _text(group.get("name")) or escalation_group,
        "defaultGroup": policy.default_group_name(),
        "defaultGroupName": _text(policy.group(policy.default_group_name()).get("name"))
        or policy.default_group_name(),
    }


def require_assignable(
    uid: str, level: str, *, field: str = "assigneeUid", strict: bool = True
) -> dict[str, Any]:
    """派单/转派时校验主责人或备份人。

    ``strict=False`` 仅用于兼容没有真实登录账号的历史调用/测试：账号仍必须
    启用且具备闭环权限，但暂时没有维护部门/联系方式的旧账号不阻断；真实登录
    用户（strict=True）必须资料完整。
    """
    user = get_user(uid)
    if not user:
        raise bad_param(
            "指定的负责人不存在或未启用",
            detail={"field": field},
        )
    elig = eligibility(user, level)
    if not elig["eligible"]:
        hard_reasons = [
            r for r in elig["reasons"]
            if "未启用" in r or "不存在" in r or "warning:close" in r
        ]
        if strict or hard_reasons:
            raise bad_param(
                "指定的负责人当前不可指派：" + "；".join(elig["reasons"]),
                detail={"field": field, "reasons": elig["reasons"], "uid": _text(uid)},
            )
    return user


# ============================================================
# 规则维护（管理接口）
# ============================================================
def list_rules(*, include_disabled: bool = True) -> list[dict[str, Any]]:
    dom = wctx.current_domain()
    kinds = list((wd.DOMAINS.get(dom) or wd.DOMAINS[wd.PIPELINE_DOMAIN])["kinds"])
    marks = ", ".join(["%s"] * len(kinds))
    where = [f"(kind IN ({marks}) OR kind='')"]
    args: list[Any] = list(kinds)
    if not include_disabled:
        where.append("enabled=1")
    rows = dao_base.query(
        f"SELECT {_RULE_COLS} FROM jac_warning_owner_rule "
        f"WHERE {' AND '.join(where)} ORDER BY priority DESC, id ASC",
        args,
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        dto = _rule_dto(row)
        p = get_user(dto["primaryUid"])
        b = get_user(dto["backupUid"]) if dto.get("backupUid") else None
        dto["primaryName"] = (p or {}).get("name") or dto["primaryUid"]
        dto["primaryDept"] = (p or {}).get("dept") or ""
        dto["backupName"] = (b or {}).get("name") or dto.get("backupUid") or ""
        dto["primaryEligible"] = eligibility(p, dto["level"])["eligible"] if p else False
        out.append(dto)
    return out


def _payload_field(payload: Mapping[str, Any], camel: str, snake: str, default: Any = None) -> Any:
    if camel in payload:
        return payload.get(camel)
    if snake in payload:
        return payload.get(snake)
    return default


def _normalise_rule_payload(payload: Mapping[str, Any], current: Mapping[str, Any] | None = None) -> dict[str, Any]:
    base = dict(current or {})
    def value(camel: str, snake: str, default: Any = "") -> Any:
        raw = _payload_field(payload, camel, snake, None)
        if raw is None and (camel in payload or snake in payload):
            return default
        return base.get(snake, default) if raw is None else raw

    rule = {
        "rule_name": wc.clip(value("ruleName", "rule_name", ""), 64),
        "area_name": wc.clip(value("areaName", "area_name", ""), 128),
        "device_code": wc.clip(value("deviceCode", "device_code", ""), 128),
        "kind": wc.clip(value("kind", "kind", ""), 24),
        "level": wc.clip(value("level", "level", ""), 8),
        "primary_uid": wc.clip(value("primaryUid", "primary_uid", ""), 64),
        "backup_uid": wc.clip(value("backupUid", "backup_uid", ""), 64) or None,
        "escalation_group": wc.clip(value("escalationGroup", "escalation_group", ""), 64),
        "priority": value("priority", "priority", 0),
        "enabled": value("enabled", "enabled", True),
    }
    try:
        rule["priority"] = int(rule["priority"] or 0)
    except (TypeError, ValueError) as exc:
        raise bad_param("priority 必须为整数", detail={"field": "priority"}) from exc
    rule["enabled"] = 1 if rule["enabled"] in (True, 1, "1", "true", "True") else 0
    rule["effective_from"] = (
        wc.parse_dt(value("effectiveFrom", "effective_from", None))
        if _payload_field(payload, "effectiveFrom", "effective_from") is not None
        else base.get("effective_from")
    )
    rule["effective_to"] = (
        wc.parse_dt(value("effectiveTo", "effective_to", None))
        if _payload_field(payload, "effectiveTo", "effective_to") is not None
        else base.get("effective_to")
    )
    if rule["effective_from"] and rule["effective_to"] and rule["effective_from"] >= rule["effective_to"]:
        raise bad_param("生效结束时间必须晚于开始时间", detail={"field": "effectiveTo"})
    if not rule["primary_uid"]:
        raise bad_param("必须指定主责人", detail={"field": "primaryUid"})
    primary = get_user(rule["primary_uid"])
    if not primary or int(primary.get("status") or 0) != 1:
        raise bad_param("主责人不存在或未启用", detail={"field": "primaryUid"})
    if "warning:close" not in set(primary.get("permissions") or []):
        raise bad_param("主责人必须具备预警闭环权限", detail={"field": "primaryUid"})
    if rule["backup_uid"]:
        if rule["backup_uid"] == rule["primary_uid"]:
            raise bad_param("备份人不能与主责人相同", detail={"field": "backupUid"})
        backup = get_user(rule["backup_uid"])
        if not backup or int(backup.get("status") or 0) != 1:
            raise bad_param("备份人不存在或未启用", detail={"field": "backupUid"})
        if "warning:close" not in set(backup.get("permissions") or []):
            raise bad_param("备份人必须具备预警闭环权限", detail={"field": "backupUid"})
    rule["escalation_group"] = rule["escalation_group"] or policy.default_group_name()
    if not policy.group_exists(rule["escalation_group"]):
        raise bad_param(
            "升级组不存在",
            detail={"field": "escalationGroup", "known": sorted((policy.rules().get("groups") or {}).keys())},
        )
    return rule


def _actor(actor: Mapping[str, Any] | None) -> dict[str, Any]:
    return wc.actor_from_user(actor)


def create_rule(payload: Mapping[str, Any], actor: Mapping[str, Any] | None = None) -> dict[str, Any]:
    data = _normalise_rule_payload(payload)
    now_at = wc.now_dt()
    a = _actor(actor)
    with dao_base.transaction() as cur:
        cols = [
            "rule_name", "area_name", "device_code", "kind", "level", "primary_uid",
            "backup_uid", "escalation_group", "priority", "enabled", "effective_from",
            "effective_to", "version", "created_by_uid", "created_by_name",
            "updated_by_uid", "updated_by_name", "created_at", "updated_at",
        ]
        from core import db_driver  # noqa: PLC0415

        sql = (
            f"INSERT INTO jac_warning_owner_rule ({', '.join(cols)}) "
            f"VALUES ({', '.join(['%s'] * len(cols))})"
        )
        rule_id = db_driver.insert_id(
            cur, sql,
            (
                data["rule_name"], data["area_name"], data["device_code"], data["kind"],
                data["level"], data["primary_uid"], data["backup_uid"],
                data["escalation_group"], data["priority"], data["enabled"],
                data["effective_from"], data["effective_to"], 1,
                a.get("uid"), a.get("name"), a.get("uid"), a.get("name"), now_at, now_at,
            ),
            dialect=getattr(cur, "dialect", None),
        )
    audit_log.emit("warning.owner_rule.created", actor=a.get("uid"),
                   target=f"warning_owner_rule:{rule_id}",
                   details={"changed": sorted(data.keys()), "operation": "create"})
    row = dao_base.query_one(
        f"SELECT {_RULE_COLS} FROM jac_warning_owner_rule WHERE id=%s", [rule_id]
    )
    return _rule_dto(row or {})


def update_rule(
    rule_id: int, payload: Mapping[str, Any], actor: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    row = dao_base.query_one(
        f"SELECT {_RULE_COLS} FROM jac_warning_owner_rule WHERE id=%s", [int(rule_id)]
    )
    if not row:
        raise not_found("责任人规则不存在")
    expected_version = payload.get("version")
    try:
        expected = int(expected_version)
    except (TypeError, ValueError) as exc:
        raise bad_param("version 必填且必须为整数", detail={"field": "version"}) from exc
    current_version = int(row.get("version") or 1)
    if expected != current_version:
        raise conflict(
            "规则已被其他人更新，请刷新后重试",
            detail={"id": int(rule_id), "version": current_version},
        )
    data = _normalise_rule_payload(payload, current=row)
    now_at = wc.now_dt()
    a = _actor(actor)
    with dao_base.transaction() as cur:
        affected = cur.execute(
            "UPDATE jac_warning_owner_rule SET rule_name=%s, area_name=%s, device_code=%s, "
            "kind=%s, level=%s, primary_uid=%s, backup_uid=%s, escalation_group=%s, "
            "priority=%s, enabled=%s, effective_from=%s, effective_to=%s, "
            "updated_by_uid=%s, updated_by_name=%s, version=version+1, updated_at=%s "
            "WHERE id=%s AND version=%s",
            (
                data["rule_name"], data["area_name"], data["device_code"], data["kind"],
                data["level"], data["primary_uid"], data["backup_uid"],
                data["escalation_group"], data["priority"], data["enabled"],
                data["effective_from"], data["effective_to"], a.get("uid"), a.get("name"),
                now_at, int(rule_id), expected,
            ),
        )
        affected = int(affected or 0)
    if not affected:
        raise conflict("规则已被其他人更新，请刷新后重试", detail={"id": int(rule_id)})
    audit_log.emit("warning.owner_rule.updated", actor=a.get("uid"),
                   target=f"warning_owner_rule:{int(rule_id)}",
                   details={"changed": sorted(data.keys()), "operation": "update"})
    updated = dao_base.query_one(
        f"SELECT {_RULE_COLS} FROM jac_warning_owner_rule WHERE id=%s", [int(rule_id)]
    )
    return _rule_dto(updated or {})
