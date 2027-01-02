# -*- coding: utf-8 -*-
"""services.production_calendar —— 生产日/非生产日手动覆盖（全厂/产线/区域/设备）。

设计约束：
* 覆盖只修正“生产日历”本身，真实生产日/非生产日优先级为：
  运营静默窗口 > 手动覆盖（设备 > 区域 > 产线 > 全厂）> MES 排产日历 > fail-open；
* 同一日期同一范围只保留一条记录，重复设置更新原记录并写审计；
* 保存只更新日历规则并清缓存，不自动删除历史快照；需要时由
  :func:`recalculate_health_day` 显式重算目标日；
* 覆盖表缺失/查询失败一律 fail-open，不影响健康度页与巡检。
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Callable, Mapping, Sequence

from core import audit_log
from core.api_errors import bad_param, conflict, not_found, role_denied
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, now
from services import warning_common as wc

logger = logging.getLogger("jac_s800.production_calendar")

__all__ = [
    "SCOPES",
    "REASON_LABELS",
    "list_overrides",
    "load_active_overrides",
    "resolve_override",
    "parse_day",
    "create_or_update_override",
    "revoke_override",
    "preview_override",
    "recalculate_health_day",
    "calendar_options",
    "clear_runtime_caches",
]

_TABLE = "jac_production_calendar_override"
_COLS = (
    "id, day, scope, target_key, line_name, area_name, equipment_id, "
    "production_day, reason_code, note, status, source, request_id, "
    "created_by_uid, created_by_name, updated_by_uid, updated_by_name, "
    "created_at, updated_at, revoked_by_uid, revoked_by_name, revoked_at, "
    "revoke_reason"
)
SCOPES = ("global", "line", "area", "device")
_SCOPE_RANK = {"global": 1, "line": 2, "area": 3, "device": 4}
REASON_LABELS = {
    "planned_stop": "计划停产",
    "maintenance": "设备检修",
    "manual_adjust": "手动调整",
    "production": "手动指定生产",
    "other": "其他",
}


def _text(value: Any) -> str:
    return wc.text(value)


def _clip(value: Any, limit: int) -> str:
    return wc.clip(value, limit)


def _actor(value: Any) -> dict[str, Any]:
    return wc.actor_from_user(value)


def _need_perm(actor: Mapping[str, Any], permission: str, message: str) -> None:
    if not wc.has_perm(actor, permission):
        raise role_denied(message, detail={"required": permission,
                                          "role": actor.get("role") or "anonymous"})


def _request_id(value: Any, *, required: bool = True) -> str | None:
    req = _text(value)
    if not req:
        if required:
            raise bad_param("requestId 不能为空", detail={"field": "requestId"})
        return None
    if len(req) > 80:
        raise bad_param("requestId 过长（上限 80 字符）", detail={"field": "requestId"})
    return req


def _bool_flag(value: Any, *, field: str = "productionDay") -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    text = _text(value).lower()
    if text in ("1", "true", "yes", "on", "生产日", "生产"):
        return True
    if text in ("0", "false", "no", "off", "非生产日", "非生产"):
        return False
    raise bad_param(f"{field} 必须为布尔值", detail={"field": field})


def parse_day(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value)[:10]
    if not text:
        raise bad_param("day 不能为空", detail={"field": "day"})
    try:
        day = date.fromisoformat(text)
    except ValueError as exc:
        raise bad_param("day 必须为 YYYY-MM-DD 格式", detail={"field": "day"}) from exc
    if day.isoformat() != text:
        raise bad_param("day 必须为 YYYY-MM-DD 格式", detail={"field": "day"})
    return day


def _row_day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(_text(value)[:10])
    except ValueError:
        return None


def _override_dto(row: Mapping[str, Any]) -> dict[str, Any]:
    reason = _text(row.get("reason_code")) or "manual_adjust"
    day = _row_day(row.get("day"))
    return {
        "id": row.get("id"),
        "day": day.isoformat() if day else _text(row.get("day"))[:10],
        "scope": _text(row.get("scope")) or "global",
        "targetKey": _text(row.get("target_key")) or "*",
        "lineName": _text(row.get("line_name")),
        "areaName": _text(row.get("area_name")),
        "equipmentId": _text(row.get("equipment_id")),
        "productionDay": bool(row.get("production_day")),
        "reasonCode": reason,
        "reasonLabel": REASON_LABELS.get(reason, reason),
        "note": _text(row.get("note")) or None,
        "status": _text(row.get("status")) or "active",
        "source": _text(row.get("source")) or "manual",
        "createdBy": _text(row.get("created_by_name")) or None,
        "updatedBy": _text(row.get("updated_by_name")) or None,
        "createdAt": fmt_time(row.get("created_at")),
        "updatedAt": fmt_time(row.get("updated_at")),
        "revokedBy": _text(row.get("revoked_by_name")) or None,
        "revokedAt": fmt_time(row.get("revoked_at")),
        "revokeReason": _text(row.get("revoke_reason")) or None,
    }


def _override_meta(row: Mapping[str, Any]) -> dict[str, Any]:
    """日历判定/前端展示共用的轻量覆盖元数据（camelCase）。"""
    dto = _override_dto(row)
    return {
        "id": dto["id"],
        "day": dto["day"],
        "scope": dto["scope"],
        "targetKey": dto["targetKey"],
        "lineName": dto["lineName"],
        "areaName": dto["areaName"],
        "equipmentId": dto["equipmentId"],
        "productionDay": dto["productionDay"],
        "reasonCode": dto["reasonCode"],
        "reasonLabel": dto["reasonLabel"],
        "note": dto["note"],
        "status": dto["status"],
        "updatedBy": dto["updatedBy"] or dto["createdBy"],
        "updatedAt": dto["updatedAt"] or dto["createdAt"],
    }


def _devices() -> dict[str, dict[str, Any]]:
    """当前设备台账（canonical uid → 字段），供目标解析和影响预览。"""
    try:
        from services import production_mask as pm  # noqa: PLC0415

        raw = pm._device_lookup() or {}  # noqa: SLF001
    except Exception:  # noqa: BLE001 - 台账不可用 fail-open，后续按无设备处理
        raw = {}
    out: dict[str, dict[str, Any]] = {}
    for item in raw.values():
        if not isinstance(item, Mapping):
            continue
        uid = _text(item.get("uid"))
        if not uid or uid in out:
            continue
        out[uid] = {
            "uid": uid,
            "device_code": _text(item.get("device_code")),
            "line_name": _text(item.get("line_name")),
            "area_name": _text(item.get("area_name")),
            "system_kind": _text(item.get("system_kind")),
            "device_class": _text(item.get("device_class")),
        }
    return out


def _equipment_names() -> dict[str, str]:
    try:
        from services import equipment as equipment_service  # noqa: PLC0415

        meta = equipment_service._equipment_meta() or {}  # noqa: SLF001
        return {
            _text(uid): _text(item.get("name"))
            for uid, item in meta.items()
            if isinstance(item, Mapping) and _text(item.get("name"))
        }
    except Exception:  # noqa: BLE001
        return {}


def _resolve_target(
    scope_value: Any,
    payload: Mapping[str, Any],
    *,
    devices: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, str]:
    scope = _text(scope_value).lower()
    if scope not in SCOPES:
        raise bad_param("scope 不合法", detail={"field": "scope", "known": list(SCOPES)})
    devs = devices if devices is not None else _devices()
    if scope == "global":
        return {"scope": "global", "target_key": "*", "line_name": "", "area_name": "",
                "equipment_id": ""}
    if scope == "line":
        line = _text(payload.get("lineName") or payload.get("line_name")
                     or payload.get("target"))
        if not line:
            raise bad_param("产线覆盖必须填写 lineName", detail={"field": "lineName"})
        if len(line) > 64:
            raise bad_param("lineName 过长（上限 64 字符）", detail={"field": "lineName"})
        known_lines = sorted({d.get("line_name") for d in devs.values() if d.get("line_name")})
        if known_lines and line not in known_lines:
            raise bad_param(f"未知产线 {line}", detail={"field": "lineName", "known": known_lines})
        return {"scope": "line", "target_key": line, "line_name": line,
                "area_name": "", "equipment_id": ""}
    if scope == "area":
        area = _text(payload.get("areaName") or payload.get("area_name")
                     or payload.get("target"))
        if not area:
            raise bad_param("区域覆盖必须填写 areaName", detail={"field": "areaName"})
        if len(area) > 128:
            raise bad_param("areaName 过长（上限 128 字符）", detail={"field": "areaName"})
        known_areas = sorted({d.get("area_name") for d in devs.values() if d.get("area_name")})
        if known_areas and area not in known_areas:
            raise bad_param(f"未知区域 {area}", detail={"field": "areaName", "known": known_areas})
        lines = sorted({d.get("line_name") for d in devs.values()
                        if d.get("area_name") == area and d.get("line_name")})
        return {"scope": "area", "target_key": area,
                "line_name": lines[0] if len(lines) == 1 else "",
                "area_name": area, "equipment_id": ""}
    # device
    wanted = _text(payload.get("equipmentId") or payload.get("equipment_id")
                   or payload.get("equipment") or payload.get("uid")
                   or payload.get("deviceCode") or payload.get("device_code")
                   or payload.get("target"))
    if not wanted:
        raise bad_param("设备覆盖必须填写 equipmentId", detail={"field": "equipmentId"})
    hit: Mapping[str, Any] | None = devs.get(wanted)
    if hit is None:
        for item in devs.values():
            if _text(item.get("device_code")) == wanted:
                hit = item
                break
    if hit is None:
        raise bad_param(f"设备不存在：{wanted}", detail={"field": "equipmentId"})
    uid = _text(hit.get("uid"))
    if not uid:
        raise bad_param("设备缺少规范 equipment_id", detail={"field": "equipmentId"})
    return {
        "scope": "device", "target_key": uid, "line_name": _text(hit.get("line_name")),
        "area_name": _text(hit.get("area_name")), "equipment_id": uid,
    }


def load_active_overrides(
    start_day: Any = None,
    end_day: Any = None,
    *,
    query: Callable[..., list[dict[str, Any]]] | None = None,
    status: str = "active",
) -> list[dict[str, Any]]:
    """读取日期范围内的日历覆盖；查询失败/表不存在时 fail-open 返回 []。"""
    q = query or dao_base.query
    where: list[str] = []
    args: list[Any] = []
    try:
        if start_day is not None:
            where.append("day >= %s")
            args.append(parse_day(start_day).isoformat())
        if end_day is not None:
            where.append("day <= %s")
            args.append(parse_day(end_day).isoformat())
    except Exception:
        return []
    st = _text(status) or "active"
    if st != "all":
        where.append("status=%s")
        args.append(st)
    sql = f"SELECT {_COLS} FROM {_TABLE}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY day ASC, id ASC"
    try:
        rows = q(sql, args) or []
    except Exception:  # noqa: BLE001
        return []
    return [dict(r) for r in rows if isinstance(r, Mapping)]


def _matches_device(device: Mapping[str, Any], row: Mapping[str, Any]) -> bool:
    scope = _text(row.get("scope")) or "global"
    if scope == "global":
        return True
    if scope == "device":
        eq = _text(row.get("equipment_id")) or _text(row.get("target_key"))
        if not eq:
            return False
        uid = _text(device.get("uid") or device.get("equipment")
                    or device.get("equipment_id") or device.get("physical_key")).replace("|", "/")
        code = _text(device.get("device_code"))
        alt = _text(device.get("equipment_id") or device.get("equipment"))
        return eq in {x for x in (uid, uid.replace("/", "|"), code, alt) if x}
    if scope == "area":
        area = _text(row.get("area_name")) or _text(row.get("target_key"))
        dev_area = _text(device.get("area_name") or device.get("station"))
        return bool(area and dev_area and area == dev_area)
    if scope == "line":
        line = _text(row.get("line_name")) or _text(row.get("target_key"))
        dev_line = _text(device.get("line_name") or device.get("line"))
        return bool(line and dev_line and line == dev_line)
    return False


def resolve_override(
    device: Mapping[str, Any] | None,
    day: date | str,
    overrides: Sequence[Mapping[str, Any]] | None,
) -> dict[str, Any] | None:
    """按设备 > 区域 > 产线 > 全厂选最具体的手动覆盖。"""
    if not overrides:
        return None
    target_day = parse_day(day)
    dev = dict(device or {})
    best: tuple[int, int, Mapping[str, Any]] | None = None
    for row in overrides:
        if not isinstance(row, Mapping):
            continue
        if _text(row.get("status") or "active") != "active":
            continue
        row_day = _row_day(row.get("day"))
        if row_day is not None and row_day != target_day:
            continue
        scope = _text(row.get("scope")) or "global"
        if not _matches_device(dev, row):
            continue
        rank = _SCOPE_RANK.get(scope, 0)
        if rank <= 0:
            continue
        key = (rank, int(row.get("id") or 0))
        if best is None or key > best[:2]:
            best = (rank, key[1], row)
    return _override_meta(best[2]) if best else None


def list_overrides(
    *,
    start: Any = None,
    end: Any = None,
    status: str = "active",
    scope: str = "",
    target: str = "",
    limit: int = 200,
) -> list[dict[str, Any]]:
    where: list[str] = []
    args: list[Any] = []
    if start is not None:
        where.append("day >= %s")
        args.append(parse_day(start).isoformat())
    if end is not None:
        where.append("day <= %s")
        args.append(parse_day(end).isoformat())
    st = _text(status) or "active"
    if st != "all":
        if st not in ("active", "revoked"):
            raise bad_param("status 不合法", detail={"field": "status",
                                                       "known": ["active", "revoked", "all"]})
        where.append("status=%s")
        args.append(st)
    sc = _text(scope).lower()
    if sc:
        if sc not in SCOPES:
            raise bad_param("scope 不合法", detail={"field": "scope", "known": list(SCOPES)})
        where.append("scope=%s")
        args.append(sc)
    tgt = _text(target)
    if tgt:
        where.append(
            "(target_key=%s OR equipment_id=%s OR line_name=%s OR area_name=%s)"
        )
        args.extend([tgt, tgt, tgt, tgt])
    sql = f"SELECT {_COLS} FROM {_TABLE}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY day DESC, id DESC"
    try:
        rows = dao_base.query(sql, args, limit=max(1, min(int(limit or 200), 500))) or []
    except Exception:  # noqa: BLE001 - 表未初始化时 UI 空列表，不阻断
        return []
    return [_override_dto(r) for r in rows if isinstance(r, Mapping)]


def calendar_options() -> dict[str, Any]:
    """覆盖弹窗选项：产线 / 区域 / 设备（来自设备台账）。"""
    devs = _devices()
    names = _equipment_names()
    lines = sorted({d["line_name"] for d in devs.values() if d.get("line_name")})
    areas = sorted({d["area_name"] for d in devs.values() if d.get("area_name")})
    out_devices = []
    for uid in sorted(devs):
        d = devs[uid]
        out_devices.append({
            "equipmentId": uid,
            "equipmentCode": d.get("device_code") or "",
            "name": names.get(uid) or d.get("device_code") or uid,
            "lineName": d.get("line_name") or "",
            "areaName": d.get("area_name") or "",
        })
    out_devices.sort(key=lambda x: (x["lineName"], x["areaName"], x["name"]))
    return {"lines": lines, "areas": areas, "devices": out_devices}


def _clear_runtime_caches() -> None:
    try:
        from services import production_mask as pm  # noqa: PLC0415

        pm.clear_cache()
    except Exception:  # noqa: BLE001
        pass
    try:
        from core.cache import clear_prefix  # noqa: PLC0415

        clear_prefix("services.equipment")
        clear_prefix("services.pdm")
        clear_prefix("services.inspection")
    except Exception:  # noqa: BLE001
        pass


def _mes_rows_for_day(day: date) -> list[str]:
    try:
        from skills._shared import jac_db  # noqa: PLC0415

        rows = jac_db.query(
            "SELECT equipment_id FROM mes_equipment_health WHERE snapshot_date=%s",
            [day.isoformat()],
            limit=10000,
        ) or []
        return [_text(r.get("equipment_id")) for r in rows if isinstance(r, Mapping)
                and _text(r.get("equipment_id"))]
    except Exception:  # noqa: BLE001
        return []


def _archive_rows_for_day(day: date) -> list[str]:
    try:
        rows = dao_base.query(
            "SELECT equipment_id FROM jac_health_score_snapshot WHERE snapshot_date=%s",
            [day.isoformat()],
            limit=10000,
        ) or []
        return [_text(r.get("equipment_id")) for r in rows if isinstance(r, Mapping)
                and _text(r.get("equipment_id"))]
    except Exception:  # noqa: BLE001
        return []


def _affected_devices(
    scope: str,
    target: Mapping[str, str],
    devices: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    if scope == "global":
        return list(devices.values())
    if scope == "line":
        return [d for d in devices.values() if d.get("line_name") == target["line_name"]]
    if scope == "area":
        return [d for d in devices.values() if d.get("area_name") == target["area_name"]]
    uid = target["equipment_id"]
    return [devices[uid]] if uid in devices else []


def _representative_device(devices: Sequence[Mapping[str, Any]],
                           target: Mapping[str, str]) -> dict[str, Any]:
    if target.get("scope") == "device" and devices:
        d = devices[0]
        return {"uid": d.get("uid"), "device_code": d.get("device_code"),
                "line_name": d.get("line_name"), "area_name": d.get("area_name")}
    if target.get("line_name"):
        return {"line_name": target["line_name"]}
    if target.get("area_name"):
        for d in devices:
            if d.get("area_name") == target["area_name"]:
                return {"line_name": d.get("line_name"), "area_name": d.get("area_name")}
        return {"line_name": "", "area_name": target["area_name"]}
    for d in devices:
        if d.get("line_name"):
            return {"line_name": d.get("line_name")}
    return {}


def preview_override(
    payload: Mapping[str, Any],
    *,
    today: date | None = None,
    devices: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """覆盖影响预览：受影响设备数、已有快照行数、是否需立即重算。"""
    body = dict(payload or {})
    devs = devices if devices is not None else _devices()
    target = _resolve_target(body.get("scope"), body, devices=devs)
    day = parse_day(body.get("day"))
    scope = target["scope"]
    prod_raw = body.get("productionDay", body.get("production_day"))
    production_day = _bool_flag(prod_raw) if prod_raw is not None else True
    affected = _affected_devices(scope, target, devs)
    affected_ids = set()
    for d in affected:
        for key in (d.get("uid"), d.get("device_code")):
            if _text(key):
                affected_ids.add(_text(key))
    mes_ids = _mes_rows_for_day(day)
    archive_ids = _archive_rows_for_day(day)
    mes_affected = [x for x in mes_ids if x in affected_ids]
    archive_affected = [x for x in archive_ids if x in affected_ids]
    today_day = today or wc.now_dt().date()
    needs_recalc = bool(day <= today_day and (mes_ids or archive_ids))
    would_clear_empty = bool(
        not production_day and mes_ids and len(mes_affected) >= len(set(mes_ids))
    )
    names = _equipment_names()
    sample = []
    for d in affected[:10]:
        uid = _text(d.get("uid"))
        sample.append({
            "equipmentId": uid,
            "equipmentCode": d.get("device_code") or "",
            "name": names.get(uid) or d.get("device_code") or uid,
            "lineName": d.get("line_name") or "",
            "areaName": d.get("area_name") or "",
        })
    before = None
    try:
        from services import production_mask as pm  # noqa: PLC0415

        rep = _representative_device(affected, target)
        view = pm.calendar_view(
            rep, day, rules=pm.load_rules(), use_override=False, use_cache=False,
        )
        before = {
            "known": bool(view.get("known")),
            "productionDay": bool(view.get("production_day")) if view.get("known") else None,
            "shifts": list(view.get("shifts") or []),
            "calendarSource": "mes_calendar" if view.get("known") else "fail_open",
        }
    except Exception:  # noqa: BLE001
        before = None
    return {
        "day": day.isoformat(),
        "scope": scope,
        "targetKey": target["target_key"],
        "lineName": target["line_name"],
        "areaName": target["area_name"],
        "equipmentId": target["equipment_id"],
        "productionDay": production_day,
        "affectedDeviceCount": len(affected),
        "sampleDevices": sample,
        "existingRows": len(mes_ids),
        "existingArchiveRows": len(archive_ids),
        "existingRowsAffected": len(mes_affected),
        "existingArchiveRowsAffected": len(archive_affected),
        "needsRecalc": needs_recalc,
        "wouldClearEmpty": would_clear_empty,
        "calendarBefore": before,
        "calendarAfter": {
            "known": True,
            "productionDay": production_day,
            "shifts": [],
            "calendarSource": "manual_override",
            "reasonCode": _text(body.get("reasonCode") or body.get("reason_code"))
            or ("production" if production_day else "manual_adjust"),
        },
    }


def _select_by_id(cur: Any, override_id: int) -> Mapping[str, Any] | None:
    cur.execute(f"SELECT {_COLS} FROM {_TABLE} WHERE id=%s", (int(override_id),))
    row = cur.fetchone()
    return row if isinstance(row, Mapping) else None


def create_or_update_override(
    actor: Any,
    payload: Mapping[str, Any],
    *,
    request_id: Any = None,
    now_at: datetime | None = None,
    devices: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """创建或更新同一日期/范围的覆盖；相同 requestId 幂等。"""
    actor_n = _actor(actor)
    _need_perm(actor_n, "warning:silence", "当前账号无修改生产日历权限")
    body = dict(payload or {})
    req_id = _request_id(request_id if request_id is not None else body.get("requestId"))
    devs = devices if devices is not None else _devices()
    target = _resolve_target(body.get("scope"), body, devices=devs)
    day = parse_day(body.get("day"))
    if body.get("productionDay", body.get("production_day")) is None:
        raise bad_param("productionDay 不能为空", detail={"field": "productionDay"})
    production_day = _bool_flag(body.get("productionDay", body.get("production_day")))
    reason = _text(body.get("reasonCode") or body.get("reason_code"))
    if not reason:
        reason = "production" if production_day else "manual_adjust"
    if reason not in REASON_LABELS:
        raise bad_param("reasonCode 不合法", detail={"field": "reasonCode",
                                                       "known": sorted(REASON_LABELS)})
    note = _clip(body.get("note"), 500) or None
    now_dt = now_at or wc.now_dt()
    changed: list[str] = []
    with dao_base.transaction() as cur:
        cur.execute(
            f"SELECT {_COLS} FROM {_TABLE} WHERE request_id=%s ORDER BY id DESC LIMIT 1",
            (req_id,),
        )
        prior = cur.fetchone()
        if isinstance(prior, Mapping):
            same = (
                _row_day(prior.get("day")) == day
                and _text(prior.get("scope")) == target["scope"]
                and _text(prior.get("target_key")) == target["target_key"]
                and bool(prior.get("production_day")) == production_day
            )
            if same:
                return {
                    "override": _override_dto(prior),
                    "idempotent": True,
                    "changed": [],
                    "impact": preview_override(
                        {**body, "day": day.isoformat(), **target}, devices=devs,
                    ),
                }
            raise conflict("requestId 已被其他日历覆盖操作使用",
                           detail={"field": "requestId"})
        cur.execute(
            f"SELECT {_COLS} FROM {_TABLE} WHERE day=%s AND scope=%s AND target_key=%s "
            "FOR UPDATE",
            (day.isoformat(), target["scope"], target["target_key"]),
        )
        existing = cur.fetchone()
        if isinstance(existing, Mapping):
            oid = int(existing.get("id"))
            old_prod = bool(existing.get("production_day"))
            old_status = _text(existing.get("status"))
            old_reason = _text(existing.get("reason_code"))
            old_note = _text(existing.get("note"))
            if old_prod != production_day:
                changed.append("productionDay")
            if old_status != "active":
                changed.append("status")
            if old_reason != reason:
                changed.append("reasonCode")
            if old_note != (note or ""):
                changed.append("note")
            cur.execute(
                f"UPDATE {_TABLE} SET production_day=%s, reason_code=%s, note=%s, "
                "status='active', source='manual', request_id=%s, "
                "updated_by_uid=%s, updated_by_name=%s, updated_at=%s, "
                "revoked_by_uid=NULL, revoked_by_name=NULL, revoked_at=NULL, "
                "revoke_reason=NULL "
                "WHERE id=%s",
                (
                    1 if production_day else 0, reason, note, req_id,
                    _text(actor_n.get("uid")) or None,
                    _clip(actor_n.get("name"), 64) or None, now_dt, oid,
                ),
            )
            row = _select_by_id(cur, oid)
        else:
            from core import db_driver  # noqa: PLC0415

            oid = int(db_driver.insert_id(
                cur,
                f"INSERT INTO {_TABLE} "
                "(day, scope, target_key, line_name, area_name, equipment_id, "
                "production_day, reason_code, note, status, source, request_id, "
                "created_by_uid, created_by_name, updated_by_uid, updated_by_name, "
                "created_at, updated_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'active','manual',%s,%s,%s,%s,%s,%s,%s)",
                (
                    day.isoformat(), target["scope"], target["target_key"],
                    target["line_name"], target["area_name"], target["equipment_id"],
                    1 if production_day else 0, reason, note, req_id,
                    _text(actor_n.get("uid")) or None,
                    _clip(actor_n.get("name"), 64) or None,
                    _text(actor_n.get("uid")) or None,
                    _clip(actor_n.get("name"), 64) or None,
                    now_dt, now_dt,
                ),
                dialect=getattr(cur, "dialect", None),
            ))
            row = _select_by_id(cur, oid)
            changed = ["created"]
    if not row:
        raise not_found("日历覆盖记录不存在")
    _clear_runtime_caches()
    dto = _override_dto(row)
    audit_log.emit(
        "equipment.production_calendar.override_saved",
        actor=_text(actor_n.get("uid")) or None,
        target=f"production_calendar_override:{dto['id']}",
        details={
            "operation": "upsert",
            "targetType": "production_calendar_override",
            "result": "active",
            "changed": changed or ["unchanged"],
        },
    )
    return {
        "override": dto,
        "idempotent": False,
        "changed": changed,
        "impact": preview_override(
            {**body, "day": day.isoformat(), **target}, devices=devs,
        ),
    }


def revoke_override(
    override_id: int,
    actor: Any,
    *,
    reason: str = "",
    request_id: Any = None,
    now_at: datetime | None = None,
) -> dict[str, Any]:
    actor_n = _actor(actor)
    _need_perm(actor_n, "warning:silence", "当前账号无撤销生产日历权限")
    if request_id is not None:
        _request_id(request_id, required=False)
    now_dt = now_at or wc.now_dt()
    revoke_reason = _clip(reason, 300) or None
    with dao_base.transaction() as cur:
        cur.execute(f"SELECT {_COLS} FROM {_TABLE} WHERE id=%s FOR UPDATE",
                    (int(override_id),))
        row = cur.fetchone()
        if not isinstance(row, Mapping):
            raise not_found(f"生产日历覆盖 {override_id} 不存在")
        if _text(row.get("status")) == "revoked":
            return {
                "override": _override_dto(row),
                "idempotent": True,
                "changed": [],
                "impact": preview_override({
                    "day": _row_day(row.get("day")).isoformat()
                    if _row_day(row.get("day")) else _text(row.get("day"))[:10],
                    "scope": _text(row.get("scope")) or "global",
                    "lineName": _text(row.get("line_name")),
                    "areaName": _text(row.get("area_name")),
                    "equipmentId": _text(row.get("equipment_id")),
                    "productionDay": bool(row.get("production_day")),
                }),
            }
        cur.execute(
            f"UPDATE {_TABLE} SET status='revoked', revoked_by_uid=%s, "
            "revoked_by_name=%s, revoked_at=%s, revoke_reason=%s, "
            "updated_by_uid=%s, updated_by_name=%s, updated_at=%s WHERE id=%s",
            (
                _text(actor_n.get("uid")) or None,
                _clip(actor_n.get("name"), 64) or None, now_dt, revoke_reason,
                _text(actor_n.get("uid")) or None,
                _clip(actor_n.get("name"), 64) or None, now_dt, int(override_id),
            ),
        )
        updated = _select_by_id(cur, int(override_id))
    if not updated:
        raise not_found("日历覆盖记录不存在")
    _clear_runtime_caches()
    dto = _override_dto(updated)
    audit_log.emit(
        "equipment.production_calendar.override_revoked",
        actor=_text(actor_n.get("uid")) or None,
        target=f"production_calendar_override:{dto['id']}",
        details={
            "operation": "revoke",
            "targetType": "production_calendar_override",
            "result": "revoked",
            "changed": ["status"],
        },
    )
    return {
        "override": dto,
        "idempotent": False,
        "changed": ["status"],
        "impact": preview_override({
            "day": dto["day"],
            "scope": dto["scope"],
            "lineName": dto["lineName"],
            "areaName": dto["areaName"],
            "equipmentId": dto["equipmentId"],
            "productionDay": dto["productionDay"],
        }),
    }


def recalculate_health_day(
    actor: Any,
    payload: Mapping[str, Any],
    *,
    request_id: Any = None,
    now_at: datetime | None = None,
) -> dict[str, Any]:
    """显式重算目标日健康快照（MES + 归档）；不自动由保存触发。"""
    actor_n = _actor(actor)
    _need_perm(actor_n, "warning:silence", "当前账号无重算健康快照权限")
    body = dict(payload or {})
    req_id = _request_id(request_id if request_id is not None else body.get("requestId"))
    day = parse_day(body.get("day"))
    now_dt = now_at or wc.now_dt()
    today_day = now_dt.date() if isinstance(now_dt, datetime) else wc.now_dt().date()
    if day > today_day:
        raise bad_param("未来日期无需重算，保存覆盖后将在后续日任务生效",
                        detail={"field": "day"})
    confirm_empty = _bool_flag(
        body.get("confirmEmptyClear", body.get("confirm_empty_clear", False)),
        field="confirmEmptyClear",
    )
    existing_mes = _mes_rows_for_day(day)
    existing_archive = _archive_rows_for_day(day)
    from services import health_daily_etl as etl  # noqa: PLC0415
    from services import health_snapshot as health_snapshot  # noqa: PLC0415

    planned = etl.plan({"target_date": day.isoformat()})
    rows = list(planned.get("rows") or [])
    skipped = list(planned.get("skipped") or [])
    if not rows and (existing_mes or existing_archive) and not confirm_empty:
        return {
            "needsConfirmEmptyClear": True,
            "targetDate": day.isoformat(),
            "existingRows": len(existing_mes),
            "existingArchiveRows": len(existing_archive),
            "plannedRows": 0,
            "skippedCount": len(skipped),
            "nonProductionCount": int(planned.get("nonProductionCount") or 0),
            "runId": None,
        }
    persist_meta = etl.persist(
        rows, target_date=day,
        allow_empty_clear=bool(confirm_empty or not (existing_mes or existing_archive)),
        allow_shrink=True,
    )
    archive_meta: dict[str, Any]
    archive_written = 0
    archive_deleted = 0
    if rows:
        archive_meta = etl.archive(day, mask_rows=rows, replace=True)
        archive_written = int(archive_meta.get("written") or 0)
        archive_deleted = int(archive_meta.get("deleted") or 0)
    else:
        archive_meta = health_snapshot.clear_date(day)
        archive_deleted = int(archive_meta.get("deleted") or 0)
    _clear_runtime_caches()
    summary = {
        "needsConfirmEmptyClear": False,
        "targetDate": day.isoformat(),
        "plannedRows": len(rows),
        "written": int(persist_meta.get("written") or 0),
        "deleted": int(persist_meta.get("deleted") or 0),
        "skipped": bool(persist_meta.get("skipped")),
        "skipReason": persist_meta.get("reason"),
        "archiveWritten": archive_written,
        "archiveDeleted": archive_deleted,
        "nonProductionCount": int(planned.get("nonProductionCount") or 0),
        "wouldExcludeCount": int(planned.get("wouldExcludeCount") or 0),
        "skippedCount": len(skipped),
        "skipReasonCounts": planned.get("skipReasonCounts") or {},
        "maskVersion": planned.get("maskVersion"),
    }
    audit_log.emit(
        "equipment.production_calendar.recalculated",
        actor=_text(actor_n.get("uid")) or None,
        target=f"production_calendar_recalc:{day.isoformat()}",
        details={
            "operation": "recalculate",
            "targetType": "health_snapshot",
            "result": "success" if not summary["skipped"] else "skipped",
            "count": summary["written"],
        },
    )
    logger.info(
        "生产日历重算健康日完成 | day=%s rows=%s written=%s deleted=%s archive=%s req=%s",
        day, len(rows), summary["written"], summary["deleted"],
        summary["archiveWritten"], req_id,
    )
    return summary
