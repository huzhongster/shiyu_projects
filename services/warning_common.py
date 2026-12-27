# -*- coding: utf-8 -*-
"""services.warning_common —— 预警工单的共享配置、时间与身份工具。

这里只放无状态的小工具，状态机与数据库读写分别落在
``services.warning``（工单）和 ``services.warning_silence``（区域静默）。
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from core.permissions import normalize_role, user_permissions
from dao import base as dao_base
from routes.api_v1.envelope import TZ, fmt_time, nn, now, parse_time

TICKET_COLS = (
    "id, ticket_no, alarm_id, alarm_fingerprint, kind, level, source, title, detail, "
    "rule_code, rule_name, device_code, device_name, area_name, entity, point_key, param, "
    "metric, value, threshold, occurred_at, window_start_at, window_end_at, "
    "signal_recovered_at, status, assignee_uid, assignee_name, assignee_dept, assign_source, "
    "owner_rule_id, backup_assignee_uid, backup_assignee_name, claimed_at, handle_due_at, "
    "return_count, last_return_at, rw_no, dispatched_by, dispatched_at, close_type, "
    "close_reason_code, close_note, closed_by_uid, closed_by_name, closed_at, is_legacy, "
    "suppressed_silence_id, suppressed_at, payload, version, created_at, updated_at"
)

__all__ = [
    "CONFIG_FILE",
    "SYSTEM_ACTOR",
    "TICKET_STATUSES",
    "TICKET_COLS",
    "config",
    "text",
    "clip",
    "json_obj",
    "now_dt",
    "fmt_dt",
    "parse_dt",
    "dt_from_ms",
    "dt_to_ms",
    "ticket_no_for",
    "rw_no_for",
    "actor_from_user",
    "has_perm",
    "user_by_uid",
    "user_by_name",
    "resolve_area",
    "resolve_device_name",
]

CONFIG_FILE = Path(__file__).resolve().parents[1] / "conf" / "warning_disposition.json"

TICKET_STATUSES = ("待处理", "处理中", "已派单", "已闭环")

SYSTEM_ACTOR: dict[str, Any] = {
    "uid": "system",
    "name": "系统",
    "role": "sysadmin",
    "permissions": [],
}


@lru_cache(maxsize=1)
def config() -> dict[str, Any]:
    try:
        with CONFIG_FILE.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def text(value: Any) -> str:
    value = nn(value)
    if value is None:
        return ""
    return value.strip() if isinstance(value, str) else str(value).strip()


def clip(value: Any, limit: int) -> str:
    return text(value)[: int(limit)]


def json_obj(value: Any, default: Any = None) -> Any:
    if value is None or value == "":
        return {} if default is None else default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return {} if default is None else default


def now_dt():
    return now()


def fmt_dt(value: Any) -> str | None:
    return fmt_time(value)


def parse_dt(value: Any):
    if value is None or value == "":
        return None
    if hasattr(value, "replace") and hasattr(value, "hour"):
        return value.replace(tzinfo=None) if getattr(value, "tzinfo", None) else value
    return parse_time(value)


def dt_from_ms(value: Any):
    try:
        ms = float(value)
    except (TypeError, ValueError):
        return None
    if ms != ms or ms <= 0:
        return None
    from datetime import datetime

    return datetime.fromtimestamp(ms / 1000.0, TZ).replace(tzinfo=None)


def dt_to_ms(value: Any):
    dt = parse_dt(value)
    if not dt:
        return None
    return int(dt.replace(tzinfo=TZ).timestamp() * 1000)


def ticket_no_for(alarm_id: str) -> str:
    digest = hashlib.sha1(
        f"warning-ticket|{text(alarm_id)}".encode("utf-8"), usedforsecurity=False
    ).hexdigest()[:10].upper()
    return f"WT-{digest}"


def rw_no_for(ticket_no: str) -> str:
    digest = hashlib.sha1(
        f"warning-rectify|{text(ticket_no)}".encode("utf-8"), usedforsecurity=False
    ).hexdigest()[:8].upper()
    return f"RW-WT-{digest}"


def actor_from_user(user: Mapping[str, Any] | None) -> dict[str, Any]:
    """把登录态 user 归一成动作操作人；兼容测试里直接传的 actor dict。"""
    if not isinstance(user, Mapping):
        return {"uid": "anonymous", "name": "未知", "role": "supplier",
                "permissions": []}
    if "permissions" in user and "role" in user and "uid" in user:
        return {
            "uid": text(user.get("uid")) or "anonymous",
            "name": text(user.get("name")) or text(user.get("displayName")) or "未知",
            "role": normalize_role(user.get("role")),
            "permissions": sorted({str(p) for p in (user.get("permissions") or [])}),
        }
    uid = text(
        user.get("userUid") or user.get("user_uid") or user.get("uid")
        or user.get("id") or user.get("username")
    ) or "anonymous"
    name = text(user.get("displayName") or user.get("display_name")
                or user.get("username") or user.get("name")) or uid
    role = normalize_role(user.get("role"))
    return {
        "uid": uid,
        "name": name,
        "role": role,
        "permissions": sorted(user_permissions(user)),
    }


def has_perm(actor: Mapping[str, Any] | None, permission: str) -> bool:
    if not isinstance(actor, Mapping):
        return False
    perms = actor.get("permissions")
    if perms is None:
        perms = user_permissions(actor)
    return permission in set(perms or [])


def user_by_uid(uid: str) -> dict[str, Any] | None:
    key = text(uid)
    if not key:
        return None
    row = dao_base.query_one(
        "SELECT user_uid, username, display_name, role, status, email, phone, "
        "feishu_open_id, dept_name FROM jac_user WHERE user_uid=%s",
        [key],
    )
    if not row or int(row.get("status") or 0) != 1:
        return None
    return {
        "uid": text(row.get("user_uid")),
        "username": text(row.get("username")),
        "name": text(row.get("display_name") or row.get("username")) or key,
        "role": normalize_role(row.get("role")),
        "email": text(row.get("email")),
        "phone": text(row.get("phone")),
        "openId": text(row.get("feishu_open_id")),
        "dept": text(row.get("dept_name")),
    }


def user_by_name(name: str) -> dict[str, Any] | None:
    """按显示名/用户名找启用账号（旧接口只有 person 文本时的兼容解析）。"""
    key = text(name)
    if not key:
        return None
    row = dao_base.query_one(
        "SELECT user_uid, username, display_name, role, status, email, phone "
        "FROM jac_user WHERE (display_name=%s OR username=%s) AND status=1 "
        "ORDER BY id ASC LIMIT 1",
        [key, key],
    )
    if not row:
        return None
    return {
        "uid": text(row.get("user_uid")),
        "username": text(row.get("username")),
        "name": text(row.get("display_name") or row.get("username")) or key,
        "role": normalize_role(row.get("role")),
        "email": text(row.get("email")),
        "phone": text(row.get("phone")),
    }


def _equipment_meta() -> dict[str, dict[str, Any]]:
    try:
        from services import equipment as equipment_service

        return equipment_service._equipment_meta()  # noqa: SLF001 - 复用同一份 MES 台账读取
    except Exception:  # noqa: BLE001 - 台账不可用不阻塞建单
        return {}


def resolve_device_name(device_code: str) -> str:
    code = text(device_code)
    if not code:
        return ""
    meta = _equipment_meta().get(code) or {}
    return text(meta.get("name"))


def resolve_area(device_code: str, payload: Mapping[str, Any] | None = None) -> str:
    p = dict(payload or {})
    area = text(p.get("area") or p.get("areaName") or p.get("area_name"))
    if area:
        return area
    code = text(device_code)
    if code:
        all_meta = _equipment_meta()
        meta = all_meta.get(code) or {}
        area = text(meta.get("station"))
        if area:
            return area
        # TS 告警的 deviceCode 常是设备号短码，而台账 equipment_id 是完整路径。
        # 后缀命中多个区域时，用 entity 前缀（如 d_spmt02_ → SPMT02）消歧；
        # 仍消歧不了就留空，宁可不让它参与区域静默，也不错误屏蔽真实告警。
        hits = [
            (key, text(item.get("station")))
            for key, item in all_meta.items()
            if text(item.get("station"))
            and (key == code or key.endswith("/" + code) or key.endswith(code))
        ]
        if len(hits) == 1:
            return hits[0][1]
        if len(hits) > 1:
            entity = text(p.get("entity"))
            prefix = ""
            if entity:
                body = entity[2:] if entity.lower().startswith("d_") else entity
                prefix = body.split("_", 1)[0].upper()
            narrowed = [
                area_name for key, area_name in hits
                if prefix and key.upper().startswith(prefix + "/")
            ]
            if len(set(narrowed)) == 1:
                return narrowed[0]
    # SPC 点位台账的 station_code 是最接近区域的字段，兜底使用但不冒充设备主数据。
    try:
        from services import points as points_service

        point = points_service.get_point(code) or {}
        return text(point.get("station"))
    except Exception:  # noqa: BLE001
        return ""
