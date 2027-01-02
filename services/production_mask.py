# -*- coding: utf-8 -*-
"""services.production_mask —— 涂装设备非生产时段统一判定（PF-01 规则层）。

设计原则（对应 PF-01 评审修订）：
* 生产日历只做**非生产日/非排产班次**的粗粒度判定，绝不按车身喷涂起止时刻硬裁剪；
* 班次边界前后可配置“工艺缓冲”（预热/保温/吹扫/收尾降温），缓冲内**只降置信度/
  打标，不硬排除**；
* `run_state=0` 显式停机 + 多信号 `stop_like`（用于历史/实时 NULL 状态行）为强规则；
  弱证据只标 `suspected_non_production`，不自动屏蔽；
* 人工/已确认静默窗口：区域级读 `jac_area_silence`，设备级读
  `jac_equipment_nonprod_window`，两者都只按实际窗口范围生效；
* 规则不可用/设备→产线映射缺失时 **fail-open**（按生产处理），宁可漏排不可误排；
* 提供 `mode=off|shadow|enforce` 与设备/区域/类型灰度，支持回滚与离线对比。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, time as dt_time, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from zoneinfo import ZoneInfo

logger = logging.getLogger("jac_s800.production_mask")

ROOT = Path(__file__).resolve().parents[1]
RULES_PATH = ROOT / "conf" / "nonprod_mask_rules.json"
TZ = ZoneInfo("Asia/Shanghai")
MASK_VERSION_FALLBACK = "nonprod-mask-v1"

_RULES_CACHE: dict[str, Any] = {"key": None, "rules": None}
_DEVICE_MAP_CACHE: dict[str, Any] = {"at": 0.0, "map": {}}
_CALENDAR_CACHE: dict[tuple, tuple[float, dict[str, Any]]] = {}
_OVERRIDE_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}


# ===========================================================================
# 配置与开关
# ===========================================================================
def _default_rules() -> dict[str, Any]:
    return {
        "enabled": True,
        "mode": "enforce",
        "scope": {"devices": [], "areas": [], "classes": []},
        "dwell_minutes": 5,
        "exceeded_dwell_minutes": 10,
        "exceedance_gap_minutes": 3,
        "transition_confidence_cap": 0.75,
        "stop_like": {
            "dwell_minutes": 5,
            "min_signals": 2,
            "max_gap_minutes": 3,
            "speed_rpm_max": 1.0,
            "current_a_max": 1.5,
            "vib_mm_s_max": 0.5,
            "temp_ambient_c": 40.0,
            "temp_ambient_margin_c": 1.5,
        },
        "calendar": {
            "enabled": True,
            "fail_open": True,
            "cache_seconds": 300,
            "valid_work_order_statuses": ["已完成", "进行中", "已排产", "生产中", "执行中"],
            "use_shift_windows": True,
            "shift_windows": {
                "A": {"start": "06:00", "end": "14:00"},
                "B": {"start": "14:00", "end": "22:30"},
            },
        },
        "transition_buffer_minutes": {
            "default": {"pre": 0, "post": 0},
            "OVEN": {"pre": 30, "post": 30},
            "EXHAUST": {"pre": 15, "post": 15},
            "SUPPLY": {"pre": 15, "post": 15},
            "PRETREAT": {"pre": 20, "post": 20},
            "TREAT": {"pre": 20, "post": 20},
            "PAINT": {"pre": 15, "post": 15},
        },
    }


def _deep_merge(base: Mapping[str, Any], extra: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in (extra or {}).items():
        if isinstance(value, Mapping) and isinstance(out.get(key), Mapping):
            out[key] = _deep_merge(out[key], value)  # type: ignore[arg-type]
        else:
            out[key] = value
    return out


def load_rules(*, refresh: bool = False) -> dict[str, Any]:
    """读取 `conf/nonprod_mask_rules.json`（文件缺失/损坏时用内置保守默认）。"""
    try:
        stat = RULES_PATH.stat()
        key = (str(RULES_PATH), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = None
    if not refresh and _RULES_CACHE.get("rules") is not None and _RULES_CACHE.get("key") == key:
        return _RULES_CACHE["rules"]  # type: ignore[return-value]
    rules = _default_rules()
    if key is not None:
        try:
            raw = json.loads(RULES_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                rules = _deep_merge(rules, raw)
        except Exception as exc:  # noqa: BLE001
            logger.warning("非生产掩码配置读取失败，使用内置默认 | %s", exc)
    # 确保 _meta/version 可读
    meta = dict(rules.get("_meta") or {})
    rules.setdefault("version", meta.get("version") or MASK_VERSION_FALLBACK)
    _RULES_CACHE["key"] = key
    _RULES_CACHE["rules"] = rules
    return rules


def mask_version(rules: Mapping[str, Any] | None = None) -> str:
    cfg = rules if rules is not None else load_rules()
    meta = cfg.get("_meta") if isinstance(cfg.get("_meta"), Mapping) else {}
    return str(cfg.get("version") or meta.get("version") or MASK_VERSION_FALLBACK)


def clear_cache() -> None:
    _RULES_CACHE["key"] = None
    _RULES_CACHE["rules"] = None
    _DEVICE_MAP_CACHE["at"] = 0.0
    _DEVICE_MAP_CACHE["map"] = {}
    _CALENDAR_CACHE.clear()
    _OVERRIDE_CACHE.clear()


# ===========================================================================
# 时间与设备标识
# ===========================================================================
def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_int(value: Any) -> int | None:
    try:
        if value is None or value == "":
            return None
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        num = float(value)
        return num if num == num and abs(num) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _ms_to_local(ms: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000.0, TZ)
    except (TypeError, ValueError, OSError):
        return None


def _local_to_ms(dt: datetime) -> int:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return int(dt.timestamp() * 1000)


def _local_dt(value: Any) -> datetime | None:
    """DB naive datetime / ISO 字符串 → 本地 aware datetime。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=TZ) if value.tzinfo is None else value.astimezone(TZ)
    text = str(value).strip().replace("Z", "+00:00")
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace(" ", "T"))
    except ValueError:
        return None
    return dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ)


def _hm(value: Any, default: dt_time) -> dt_time:
    text = _text(value)
    if not text:
        return default
    try:
        hh, mm = text.split(":", 1)
        return dt_time(int(hh) % 24, int(mm) % 60)
    except (ValueError, TypeError):
        return default


def _day_bounds_ms(day: date) -> tuple[int, int]:
    start = datetime.combine(day, dt_time.min, tzinfo=TZ)
    end = start + timedelta(days=1) - timedelta(milliseconds=1)
    return _local_to_ms(start), _local_to_ms(end)


def _day_shift_windows(day: date, shift: str, cal_cfg: Mapping[str, Any]) -> list[tuple[int, int]]:
    """把 (业务日期, 班次) 转成绝对时间窗口；支持跨零点班次。"""
    cfg_shift = (cal_cfg.get("shift_windows") or {}).get(str(shift).strip().upper())
    if not isinstance(cfg_shift, Mapping):
        return []
    start_t = _hm(cfg_shift.get("start"), dt_time(6, 0))
    end_t = _hm(cfg_shift.get("end"), dt_time(14, 0))
    start_dt = datetime.combine(day, start_t, tzinfo=TZ)
    end_dt = datetime.combine(day, end_t, tzinfo=TZ)
    if end_dt <= start_dt:
        end_dt += timedelta(days=1)
    return [(_local_to_ms(start_dt), _local_to_ms(end_dt))]


def _mes_query_default(sql: str, params: Sequence[Any] | None = None) -> list[dict[str, Any]]:
    from skills._shared import jac_db  # noqa: PLC0415

    return jac_db.query(sql, params)


def _device_lookup(*, mes_query: Callable[..., list[dict[str, Any]]] | None = None,
                   refresh: bool = False) -> dict[str, dict[str, Any]]:
    """`mes_equipment` 的设备主数据映射（uid/device_code → line_name/area_name）。"""
    now_ts = time.monotonic()
    ttl = float((load_rules().get("calendar") or {}).get("cache_seconds") or 300)
    if (
        mes_query is None
        and not refresh
        and _DEVICE_MAP_CACHE.get("map")
        and now_ts - float(_DEVICE_MAP_CACHE.get("at") or 0) < ttl
    ):
        return _DEVICE_MAP_CACHE["map"]  # type: ignore[return-value]
    query = mes_query or _mes_query_default
    out: dict[str, dict[str, Any]] = {}
    try:
        rows = query(
            "SELECT equipment_id, device_code, line_name, area_name, "
            "system_kind, device_class FROM mes_equipment",
            None,
        ) or []
        for row in rows:
            uid = _text(row.get("equipment_id"))
            if not uid:
                continue
            item = {
                "uid": uid,
                "device_code": _text(row.get("device_code")),
                "line_name": _text(row.get("line_name")),
                "area_name": _text(row.get("area_name")),
                "system_kind": _text(row.get("system_kind")),
                "device_class": _text(row.get("device_class")),
            }
            out[uid] = item
            if item["device_code"]:
                out.setdefault(f"code:{item['device_code']}", item)
    except Exception as exc:  # noqa: BLE001 - 台账不可用则 fail-open
        logger.debug("生产掩码读取设备台账失败（fail-open）| %s", exc)
        out = {}
    if mes_query is None:
        _DEVICE_MAP_CACHE["at"] = now_ts
        _DEVICE_MAP_CACHE["map"] = out
    return out


def normalize_device(
    device: Mapping[str, Any] | None = None,
    *,
    rules: Mapping[str, Any] | None = None,
    device_map: Mapping[str, Mapping[str, Any]] | None = None,
    mes_query: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """把 ETL/TS/scanner 传入的设备信息补齐成统一结构。"""
    raw = dict(device or {})
    uid = _text(raw.get("uid") or raw.get("equipment") or raw.get("equipment_id")
               or raw.get("physical_key")).replace("|", "/")
    sub = _text(raw.get("subtable") or raw.get("subtable_name") or raw.get("entity"))
    dmap = device_map if device_map is not None else _device_lookup(mes_query=mes_query)
    lookup = (
        dmap.get(uid)
        or dmap.get(uid.replace("/", "|"))
        or dmap.get(f"code:{_text(raw.get('device_code'))}")
        or dmap.get(f"code:{uid}")
    )
    if lookup is None:
        # 某些调用方只传 area/subtable；尽量按子表对应 uid 再找一次
        if sub:
            from services import ts_tdengine  # noqa: PLC0415

            try:
                item = (ts_tdengine.registry().get("items") or {}).get(sub) or {}
                alt_uid = _text(item.get("physical_key")).replace("|", "/")
                lookup = dmap.get(alt_uid)
                if lookup:
                    uid = uid or alt_uid
            except Exception:  # noqa: BLE001
                pass
    lookup = lookup or {}
    return {
        "uid": uid or _text(lookup.get("uid")),
        "device_code": _text(raw.get("device_code") or lookup.get("device_code")),
        "subtable": sub,
        "area_name": _text(raw.get("area_name") or lookup.get("area_name")),
        "line_name": _text(raw.get("line_name") or lookup.get("line_name")),
        "system_kind": _text(raw.get("system_kind") or lookup.get("system_kind")),
        "device_class": _text(raw.get("device_class") or lookup.get("device_class")),
    }


def in_scope(device: Mapping[str, Any] | None, rules: Mapping[str, Any] | None = None) -> bool:
    cfg = rules if rules is not None else load_rules()
    scope = cfg.get("scope") if isinstance(cfg.get("scope"), Mapping) else {}
    devices = {_text(x) for x in (scope.get("devices") or []) if _text(x)}
    areas = {_text(x) for x in (scope.get("areas") or []) if _text(x)}
    classes = {_text(x) for x in (scope.get("classes") or []) if _text(x)}
    if not (devices or areas or classes):
        return True
    d = dict(device or {})
    if devices and (
        _text(d.get("uid")) in devices
        or _text(d.get("equipment")) in devices
        or _text(d.get("device_code")) in devices
        or _text(d.get("equipment_id")) in devices
    ):
        return True
    if areas and _text(d.get("area_name") or d.get("station")) in areas:
        return True
    if classes and (
        _text(d.get("device_class")) in classes or _text(d.get("system_kind")) in classes
    ):
        return True
    return False


def resolve_mode(
    device: Mapping[str, Any] | None = None,
    rules: Mapping[str, Any] | None = None,
    mode_override: str | None = None,
) -> str:
    cfg = rules if rules is not None else load_rules()
    if mode_override:
        m = _text(mode_override).lower()
        if m in ("off", "shadow", "enforce"):
            return m
    if not bool(cfg.get("enabled", True)):
        return "off"
    m = _text(cfg.get("mode") or "enforce").lower()
    if m not in ("off", "shadow", "enforce"):
        m = "enforce"
    if m == "off":
        return "off"
    if not in_scope(device, cfg):
        return "off"
    return m


# ===========================================================================
# 生产日历（只做日/班次粗粒度判定，不使用车身喷涂时刻硬裁剪）
# ===========================================================================
def _calendar_query(
    day: date,
    line_name: str,
    cal_cfg: Mapping[str, Any],
    mes_query: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    query = mes_query or _mes_query_default
    prev_day = day - timedelta(days=1)
    valid_statuses = {
        _text(s) for s in (cal_cfg.get("valid_work_order_statuses") or []) if _text(s)
    }
    try:
        rows = query(
            "SELECT plan_date, shift, line_name, status FROM mes_work_order "
            "WHERE plan_date >= %s AND plan_date <= %s",
            (prev_day.isoformat(), day.isoformat()),
        ) or []
    except Exception as exc:  # noqa: BLE001 - MES 不可用/查询失败 fail-open
        logger.debug("生产日历查询失败（fail-open）| day=%s line=%s err=%s", day, line_name, exc)
        return {
            "known": False, "reason": "mes_query_failed",
            "production_day": False, "shifts": [], "windows": [],
            "line_name": line_name, "date": day.isoformat(),
        }
    line_key = _text(line_name)
    wanted_day = day.isoformat()
    prev_key = prev_day.isoformat()

    def _rows_for(target_day: str) -> list[dict[str, Any]]:
        out = []
        for row in rows:
            status = _text(row.get("status"))
            if valid_statuses and status not in valid_statuses:
                continue
            row_line = _text(row.get("line_name"))
            # 产线缺失/设备产线未知由调用方 fail-open；有明确产线时不匹配则忽略
            if line_key and row_line and row_line != line_key:
                continue
            if _text(row.get("plan_date"))[:10] != target_day:
                continue
            out.append(row)
        return out

    day_rows = _rows_for(wanted_day)
    prev_rows = _rows_for(prev_key)
    shifts = sorted({_text(r.get("shift")).upper() for r in day_rows if _text(r.get("shift"))})
    prev_shifts = sorted({_text(r.get("shift")).upper() for r in prev_rows if _text(r.get("shift"))})
    production_day = bool(day_rows)
    windows: list[dict[str, Any]] = []
    if bool(cal_cfg.get("use_shift_windows", True)) and production_day:
        unknown_shift = False
        for shift in shifts:
            ranges = _day_shift_windows(day, shift, cal_cfg)
            if not ranges:
                unknown_shift = True
                continue
            for start_ms, end_ms in ranges:
                windows.append({"start_ms": start_ms, "end_ms": end_ms, "shift": shift})
        # 前一天跨零点班次（夜班）可能延伸到当天凌晨
        for shift in prev_shifts:
            ranges = _day_shift_windows(prev_day, shift, cal_cfg)
            for start_ms, end_ms in ranges:
                if end_ms > _day_bounds_ms(day)[0]:
                    windows.append({"start_ms": start_ms, "end_ms": end_ms, "shift": f"{prev_key}:{shift}"})
        if unknown_shift:
            # 班次标签未知时不做班次窗口裁剪（fail-open 保留全天生产）
            windows = []
    return {
        "known": True,
        "reason": None,
        "production_day": production_day,
        "shifts": shifts,
        "windows": windows,
        "use_shift_windows": bool(cal_cfg.get("use_shift_windows", True)) and bool(windows),
        "line_name": line_key,
        "date": day.isoformat(),
    }


def _day_overrides(day: date, cfg: Mapping[str, Any], *, use_cache: bool = True) -> list[dict[str, Any]]:
    """按自然日加载手动覆盖（短缓存；写操作后 clear_cache 立即失效）。"""
    key = day.isoformat()
    ttl = float((cfg.get("calendar") or {}).get("cache_seconds") or 300)
    now_ts = time.monotonic()
    if use_cache and key in _OVERRIDE_CACHE:
        at, cached = _OVERRIDE_CACHE[key]
        if now_ts - at < ttl:
            return cached
    try:
        from services import production_calendar as pc  # noqa: PLC0415

        rows = pc.load_active_overrides(day, day)
    except Exception:  # noqa: BLE001 - 覆盖表缺失/DB 异常 fail-open
        rows = []
    if use_cache:
        _OVERRIDE_CACHE[key] = (now_ts, rows)
    return rows


def _calendar_weekday(day: date) -> dict[str, Any]:
    """工作日规则：周一至周五生产，周六周日非生产；全天生产，不切班次窗口。"""
    production = day.weekday() < 5
    return {
        "known": True,
        "reason": None,
        "production_day": production,
        "shifts": [],
        "windows": [],
        "use_shift_windows": False,
        "line_name": "",
        "date": day.isoformat(),
    }


def _calendar_from_override(dev: Mapping[str, Any], day: date,
                            override: Mapping[str, Any]) -> dict[str, Any]:
    production = bool(override.get("productionDay"))
    return {
        "known": True,
        "reason": None,
        "production_day": production,
        "shifts": [],
        "windows": [],
        "use_shift_windows": False,
        "line_name": _text(dev.get("line_name") or override.get("lineName")),
        "date": day.isoformat(),
        "calendar_source": "manual_override",
        "override": dict(override),
        "device": dict(dev),
    }


def calendar_view(
    device: Mapping[str, Any] | None,
    target_date: date | str,
    *,
    rules: Mapping[str, Any] | None = None,
    mes_query: Callable[..., list[dict[str, Any]]] | None = None,
    device_map: Mapping[str, Mapping[str, Any]] | None = None,
    use_cache: bool = True,
    use_override: bool = True,
    overrides: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """返回某设备在某业务日的生产日历视图；不可判定时 `known=False`（fail-open）。

    优先级：手动覆盖（设备 > 区域 > 产线 > 全厂）> 日历来源规则。
    日历来源由 ``calendar.source`` 控制：默认 ``weekday``（周一至周五生产、
    周六周日非生产）；配置为 ``mes`` 时仍读取 ``mes_work_order``。
    手动覆盖直接返回 ``calendar_source='manual_override'``，不依赖日历来源。
    """
    cfg = rules if rules is not None else load_rules()
    cal_cfg = cfg.get("calendar") if isinstance(cfg.get("calendar"), Mapping) else {}
    if not bool(cal_cfg.get("enabled", True)):
        return {
            "known": False, "reason": "calendar_disabled", "production_day": True,
            "shifts": [], "windows": [], "line_name": "", "date": str(target_date)[:10],
        }
    dev = normalize_device(
        device, rules=cfg, device_map=device_map, mes_query=mes_query,
    )
    line_name = dev.get("line_name") or ""
    try:
        day = target_date if isinstance(target_date, date) else date.fromisoformat(str(target_date)[:10])
    except ValueError:
        return {
            "known": False, "reason": "bad_date", "production_day": True,
            "shifts": [], "windows": [], "line_name": line_name, "date": str(target_date)[:10],
        }
    if use_override:
        if overrides is not None:
            ovs: Sequence[Mapping[str, Any]] = overrides
        elif mes_query is None:
            ovs = _day_overrides(day, cfg, use_cache=use_cache)
        else:
            ovs = []
        try:
            from services import production_calendar as pc  # noqa: PLC0415

            matched = pc.resolve_override(dev, day, ovs)
        except Exception:  # noqa: BLE001
            matched = None
        if matched:
            return _calendar_from_override(dev, day, matched)
    source_mode = _text(cal_cfg.get("source") or "weekday").lower()
    if source_mode != "mes" and mes_query is None:
        view = _calendar_weekday(day)
        view["device"] = dev
        view["line_name"] = line_name
        view["calendar_source"] = "weekday_rule"
        return view
    if not line_name:
        return {
            "known": False, "reason": "device_line_unknown", "production_day": True,
            "shifts": [], "windows": [], "line_name": "", "date": str(target_date)[:10],
        }
    cache_key = (
        day.isoformat(), line_name, _text(dev.get("area_name")),
        _text(dev.get("uid")), mask_version(cfg),
        bool(cal_cfg.get("use_shift_windows", True)),
    )
    ttl = float(cal_cfg.get("cache_seconds") or 300)
    now_ts = time.monotonic()
    if use_cache and mes_query is None and cache_key in _CALENDAR_CACHE:
        at, cached = _CALENDAR_CACHE[cache_key]
        if now_ts - at < ttl:
            return cached
    view = _calendar_query(day, line_name, cal_cfg, mes_query=mes_query)
    view["device"] = dev
    view["calendar_source"] = "mes_calendar" if view.get("known") else "fail_open"
    if use_cache and mes_query is None and view.get("known"):
        _CALENDAR_CACHE[cache_key] = (now_ts, view)
    return view


# ===========================================================================
# 静默 / 设备窗口
# ===========================================================================
def _row_window(row: Mapping[str, Any], *, scope: str, source_table: str) -> dict[str, Any] | None:
    start = _local_dt(row.get("start_at") or row.get("window_start_at"))
    end = _local_dt(row.get("end_at") or row.get("window_end_at"))
    if start is None or end is None or end <= start:
        return None
    return {
        "id": row.get("id"),
        "scope": scope,
        "table": source_table,
        "area_name": _text(row.get("area_name")),
        "equipment_id": _text(row.get("equipment_id")),
        "line_name": _text(row.get("line_name")),
        "start_ms": _local_to_ms(start),
        "end_ms": _local_to_ms(end),
        "reason_code": _text(row.get("reason_code")) or "non_production",
        "source": _text(row.get("source")) or "manual",
        "status": _text(row.get("status")) or "active",
    }


def load_windows_in_range(
    start_ms: int,
    end_ms: int,
    *,
    query: Callable[..., list[dict[str, Any]]] | None = None,
    domain: str = "paint",
) -> list[dict[str, Any]]:
    """读取与时间窗重叠的区域静默 + 已确认设备窗口；查询失败 fail-open 返回 []。"""
    q = query
    if q is None:
        from dao import base as dao_base  # noqa: PLC0415

        q = dao_base.query
    start_dt = datetime.fromtimestamp(int(start_ms) / 1000, TZ).replace(tzinfo=None)
    end_dt = datetime.fromtimestamp(int(end_ms) / 1000, TZ).replace(tzinfo=None)
    out: list[dict[str, Any]] = []
    try:
        rows = q(
            "SELECT id, area_name, start_at, end_at, reason_code, source, status "
            "FROM jac_area_silence WHERE domain=%s AND status='active' "
            "AND start_at <= %s AND end_at >= %s",
            (domain, end_dt, start_dt),
        ) or []
        for row in rows:
            item = _row_window(row, scope="area", source_table="jac_area_silence")
            if item:
                out.append(item)
    except Exception as exc:  # noqa: BLE001 - 表不存在/库不可用不影响主流程
        logger.debug("读取区域静默窗口失败（忽略）| %s", exc)
    try:
        rows = q(
            "SELECT id, scope, equipment_id, area_name, line_name, "
            "window_start_at, window_end_at, reason_code, source, status "
            "FROM jac_equipment_nonprod_window "
            "WHERE status='confirmed' AND window_start_at <= %s AND window_end_at >= %s",
            (end_dt, start_dt),
        ) or []
        for row in rows:
            scope = _text(row.get("scope")) or "device"
            item = _row_window(row, scope=scope, source_table="jac_equipment_nonprod_window")
            if item:
                out.append(item)
    except Exception as exc:  # noqa: BLE001 - 新表尚未建时按无窗口处理
        logger.debug("读取设备非生产窗口失败（忽略）| %s", exc)
    return out


def _window_matches_device(window: Mapping[str, Any], device: Mapping[str, Any]) -> bool:
    scope = _text(window.get("scope")) or "area"
    if scope == "area":
        area = _text(window.get("area_name"))
        return bool(area and area == _text(device.get("area_name")))
    eq = _text(window.get("equipment_id"))
    return bool(
        eq and (
            eq == _text(device.get("uid"))
            or eq == _text(device.get("equipment"))
            or eq == _text(device.get("equipment_id"))
        )
    )


def _matching_windows(
    windows: Sequence[Mapping[str, Any]],
    device: Mapping[str, Any],
) -> list[dict[str, Any]]:
    return [dict(w) for w in windows if _window_matches_device(w, device)]


# ===========================================================================
# 工艺缓冲
# ===========================================================================
def transition_buffers(
    device: Mapping[str, Any] | None,
    rules: Mapping[str, Any] | None = None,
) -> tuple[int, int]:
    """返回该设备类型的 `(pre_ms, post_ms)` 工艺缓冲。"""
    cfg = rules if rules is not None else load_rules()
    table = cfg.get("transition_buffer_minutes")
    if not isinstance(table, Mapping):
        return 0, 0
    d = dict(device or {})
    keys = [
        _text(d.get("system_kind")).upper(),
        _text(d.get("device_class")).upper(),
        "DEFAULT",
        "default",
    ]
    entry: Mapping[str, Any] | None = None
    for key in keys:
        if key and isinstance(table.get(key), Mapping):
            entry = table[key]  # type: ignore[assignment]
            break
    if not isinstance(entry, Mapping):
        return 0, 0
    try:
        pre = max(0, int(float(entry.get("pre") or 0))) * 60000
        post = max(0, int(float(entry.get("post") or 0))) * 60000
    except (TypeError, ValueError):
        return 0, 0
    return pre, post


# ===========================================================================
# 时间点判定
# ===========================================================================
def _decision(
    *,
    is_production: bool,
    status: str,
    mask_reason: str | None = None,
    mask_source: str | None = None,
    mask_confidence: float | None = None,
    transition_buffer: bool = False,
    calendar_known: bool | None = None,
    calendar_source: str | None = None,
    override: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    out = {
        "is_production": bool(is_production),
        "status": status,
        "mask_reason": mask_reason,
        "mask_source": mask_source,
        "mask_confidence": round(mask_confidence, 4) if mask_confidence is not None else None,
        "transition_buffer": bool(transition_buffer),
        "calendar_known": calendar_known,
        "calendar_source": calendar_source,
    }
    if override is not None:
        out["override"] = dict(override)
    return out


def _calendar_decision(
    ts_ms: int,
    device: Mapping[str, Any],
    rules: Mapping[str, Any],
    calendar: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if not isinstance(calendar, Mapping) or not calendar.get("known"):
        return _decision(
            is_production=True, status="production", calendar_known=False,
            calendar_source="fail_open",
        )
    cal_source = _text(calendar.get("calendar_source")) or "mes_calendar"
    override = calendar.get("override") if isinstance(calendar.get("override"), Mapping) else None
    if cal_source == "manual_override":
        if not calendar.get("production_day"):
            return _decision(
                is_production=False, status="non_production",
                mask_reason="manual_nonprod", mask_source="manual_override",
                mask_confidence=1.0, calendar_known=True,
                calendar_source=cal_source, override=override,
            )
        return _decision(
            is_production=True, status="production", calendar_known=True,
            calendar_source=cal_source, override=override,
        )
    if not calendar.get("production_day"):
        return _decision(
            is_production=False, status="non_production",
            mask_reason="scheduled_nonprod", mask_source="calendar",
            mask_confidence=0.95, calendar_known=True,
            calendar_source=cal_source,
        )
    windows = list(calendar.get("windows") or [])
    if not calendar.get("use_shift_windows") or not windows:
        # 生产日但班次窗口不可用/未启用：全天按生产（fail-open）
        return _decision(
            is_production=True, status="production", calendar_known=True,
            calendar_source=cal_source,
        )
    pre_ms, post_ms = transition_buffers(device, rules)
    in_core = False
    in_buffer = False
    for win in windows:
        start = _as_int(win.get("start_ms"))
        end = _as_int(win.get("end_ms"))
        if start is None or end is None or end <= start:
            continue
        if start <= ts_ms <= end:
            in_core = True
            if (ts_ms - start) < pre_ms or (end - ts_ms) < post_ms:
                in_buffer = True
            break
        if (start - pre_ms) <= ts_ms <= (end + post_ms):
            in_buffer = True
    if in_core:
        if in_buffer:
            return _decision(
                is_production=True, status="transition_buffer",
                mask_reason="transition_buffer", mask_source="calendar",
                mask_confidence=float(rules.get("transition_confidence_cap") or 0.75),
                transition_buffer=True, calendar_known=True,
                calendar_source=cal_source,
            )
        return _decision(is_production=True, status="production", calendar_known=True,
                         calendar_source=cal_source)
    if in_buffer:
        # 工艺缓冲内只降置信度/打标，不硬排除（烘干/吹扫/降温可能仍在运行）
        return _decision(
            is_production=True, status="transition_buffer",
            mask_reason="transition_buffer", mask_source="calendar",
            mask_confidence=float(rules.get("transition_confidence_cap") or 0.75),
            transition_buffer=True, calendar_known=True,
            calendar_source=cal_source,
        )
    return _decision(
        is_production=False, status="non_production",
        mask_reason="scheduled_nonprod", mask_source="calendar",
        mask_confidence=0.95, calendar_known=True,
        calendar_source=cal_source,
    )


def evaluate_timestamp(
    ts_ms: int,
    device: Mapping[str, Any] | None = None,
    *,
    rules: Mapping[str, Any] | None = None,
    calendar: Mapping[str, Any] | None = None,
    windows: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """判断单个时间点；优先级：显式静默/设备窗口 > 生产日历 > 生产（fail-open）。"""
    cfg = rules if rules is not None else load_rules()
    dev = normalize_device(device, rules=cfg) if device else {}
    for win in _matching_windows(windows, dev):
        start = _as_int(win.get("start_ms"))
        end = _as_int(win.get("end_ms"))
        if start is not None and end is not None and start <= ts_ms <= end:
            source = _text(win.get("source")) or "manual"
            reason = "area_silence" if win.get("scope") == "area" else "device_window"
            return _decision(
                is_production=False, status="non_production",
                mask_reason=reason, mask_source=source, mask_confidence=1.0,
                calendar_known=bool(isinstance(calendar, Mapping) and calendar.get("known")),
            )
    return _calendar_decision(ts_ms, dev, cfg, calendar)


# ===========================================================================
# stop_like / run_state
# ===========================================================================
_STOP_SIGNAL_KEYS = (
    ("speed_rpm", "speed_rpm_max"),
    ("current_a", "current_a_max"),
    ("vib_mm_s", "vib_mm_s_max"),
)


def stop_like_classification(
    ctx: Mapping[str, Any] | None,
    rules: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """基于状态位/多信号的停机判定（仅用于历史 NULL 状态行与兜底）。"""
    cfg = rules if rules is not None else load_rules()
    stop_cfg = cfg.get("stop_like") if isinstance(cfg.get("stop_like"), Mapping) else {}
    c = dict(ctx or {})
    run_state = _as_int(c.get("run_state"))
    if run_state == 1:
        return {"stop_like": False, "explicit": True, "suspected": False,
                "signals": 0, "signal_names": [], "run_state": 1}
    if run_state == 0:
        return {"stop_like": True, "explicit": True, "suspected": False,
                "signals": 0, "signal_names": [], "run_state": 0}
    signals: list[str] = []
    for key, cfg_key in _STOP_SIGNAL_KEYS:
        val = _as_float(c.get(key))
        limit = _as_float(stop_cfg.get(cfg_key))
        if val is not None and limit is not None and val <= limit:
            signals.append(key)
    temp = _as_float(c.get("temp_c"))
    if temp is not None:
        ambient = _as_float(stop_cfg.get("temp_ambient_c"))
        margin = _as_float(stop_cfg.get("temp_ambient_margin_c")) or 1.5
        if ambient is not None and temp <= ambient + margin:
            signals.append("temp_c")
    min_signals = max(1, int(float(stop_cfg.get("min_signals") or 2)))
    stop_like = len(signals) >= min_signals
    return {
        "stop_like": stop_like,
        "explicit": False,
        "suspected": bool(not stop_like and signals),
        "signals": len(signals),
        "signal_names": signals,
        "run_state": None,
    }


def _point_ctx(point: Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(point.get("ctx"), Mapping):
        ctx = dict(point["ctx"])
    else:
        ctx = {}
    for key in ("run_state", "speed_rpm", "current_a", "vib_mm_s", "temp_c",
                "bearing_temp_c"):
        if key in point and key not in ctx:
            ctx[key] = point.get(key)
    return ctx


def _mark_stop_runs(
    points: Sequence[Mapping[str, Any]],
    decisions: Sequence[dict[str, Any]],
    stop_info: Sequence[dict[str, Any]],
    rules: Mapping[str, Any],
) -> None:
    """把满足 dwell 的连续停机/stop_like 段标记为排除（原地修改 decisions）。"""
    stop_cfg = rules.get("stop_like") if isinstance(rules.get("stop_like"), Mapping) else {}
    dwell_ms = max(0, int(float(stop_cfg.get("dwell_minutes") or rules.get("dwell_minutes") or 5))) * 60000
    gap_ms = max(1, int(float(stop_cfg.get("max_gap_minutes") or 3))) * 60000
    n = len(points)
    i = 0
    while i < n:
        if not stop_info[i].get("stop_like"):
            i += 1
            continue
        j = i
        last_ts = _as_int(points[i].get("tsMs"))
        while j + 1 < n:
            nxt_ts = _as_int(points[j + 1].get("tsMs"))
            if not stop_info[j + 1].get("stop_like") or nxt_ts is None or last_ts is None:
                break
            if nxt_ts - last_ts > gap_ms:
                break
            j += 1
            last_ts = nxt_ts
        first_ts = _as_int(points[i].get("tsMs"))
        span = (last_ts - first_ts) if first_ts is not None and last_ts is not None else 0
        if span >= dwell_ms:
            explicit = any(stop_info[k].get("explicit") for k in range(i, j + 1))
            reason = "run_state_stop" if explicit else "legacy_null_stop_like"
            source = "run_state" if explicit else "stop_like"
            for k in range(i, j + 1):
                d = decisions[k]
                # 人工静默/生产日历排除优先，但同样排除；保留更明确原因
                if d.get("is_production") is False and d.get("mask_reason") in (
                    "area_silence", "device_window", "scheduled_nonprod",
                    "manual_nonprod",
                ):
                    continue
                decisions[k] = _decision(
                    is_production=False,
                    status="non_production",
                    mask_reason=reason,
                    mask_source=source,
                    mask_confidence=0.9 if explicit else 0.8,
                    calendar_known=d.get("calendar_known"),
                )
        else:
            # 未达到 dwell 的短停机/弱证据：保留样本，只标疑似（不硬排除）
            for k in range(i, j + 1):
                if decisions[k].get("status") == "production":
                    decisions[k]["suspected_non_production"] = True
                    decisions[k]["suspected_reason"] = "short_stop_like"
        i = j + 1


def evaluate_series(
    rows: Sequence[Mapping[str, Any]],
    device: Mapping[str, Any] | None = None,
    *,
    metric: str = "",
    rules: Mapping[str, Any] | None = None,
    calendar: Mapping[str, Any] | None = None,
    windows: Sequence[Mapping[str, Any]] = (),
    mode_override: str | None = None,
) -> dict[str, Any]:
    """对一条时序做统一掩码；返回 kept/excluded/decisions 与可观测 meta。"""
    cfg = rules if rules is not None else load_rules()
    dev = normalize_device(device, rules=cfg) if device else {}
    mode = resolve_mode(dev, cfg, mode_override)
    points = [dict(r) for r in rows]
    meta_base = {
        "maskVersion": mask_version(cfg),
        "metric": metric,
        "mode": mode,
        "total": len(points),
    }
    if mode == "off" or not points:
        return {
            "mode": mode,
            "kept": points,
            "excluded": [],
            "decisions": [dict(_decision(is_production=True, status="production")) for _ in points],
            "meta": {**meta_base, "kept": len(points), "excluded": 0,
                     "maskReasonCounts": {}, "transitionBufferSamples": 0,
                     "suspectedCount": 0},
        }

    decisions: list[dict[str, Any]] = []
    stop_infos: list[dict[str, Any]] = []
    cal_cache: dict[date, Mapping[str, Any] | None] = {}
    for point in points:
        ts_ms = _as_int(point.get("tsMs"))
        if ts_ms is None:
            decisions.append(_decision(is_production=False, status="non_production",
                                       mask_reason="invalid_ts", mask_source="rule"))
            stop_infos.append({"stop_like": False})
            continue
        cal = calendar
        if callable(calendar):
            local = _ms_to_local(ts_ms)
            day = local.date() if local else None
            if day is not None:
                if day not in cal_cache:
                    cal_cache[day] = calendar(dev, day)
                cal = cal_cache[day]
        d = evaluate_timestamp(ts_ms, dev, rules=cfg, calendar=cal, windows=windows)
        decisions.append(d)
        stop_infos.append(stop_like_classification(_point_ctx(point), cfg))

    _mark_stop_runs(points, decisions, stop_infos, cfg)

    # 汇总（shadow 模式只记录 would-exclude，不真正剔除）
    reason_counts: dict[str, int] = {}
    excluded_indices: list[int] = []
    for idx, d in enumerate(decisions):
        if not d.get("is_production"):
            reason = _text(d.get("mask_reason")) or "other"
            reason_counts[reason] = reason_counts.get(reason, 0) + 1
            excluded_indices.append(idx)
    if mode == "shadow":
        kept = points
        excluded: list[dict[str, Any]] = []
    else:
        excluded = [
            {**points[idx], "mask": decisions[idx]} for idx in excluded_indices
        ]
        kept = [p for idx, p in enumerate(points) if idx not in set(excluded_indices)]
    transition = sum(1 for d in decisions if d.get("transition_buffer"))
    suspected = sum(1 for d in decisions if d.get("suspected_non_production"))
    overrides: dict[Any, dict[str, Any]] = {}
    for d in decisions:
        ov = d.get("override")
        if isinstance(ov, Mapping) and ov.get("id") is not None:
            overrides[ov.get("id")] = dict(ov)
    return {
        "mode": mode,
        "kept": kept,
        "excluded": excluded,
        "decisions": decisions,
        "meta": {
            **meta_base,
            "kept": len(kept),
            "excluded": len(excluded_indices),
            "wouldExclude": len(excluded_indices),
            "maskReasonCounts": reason_counts,
            "transitionBufferSamples": transition,
            "suspectedCount": suspected,
            "manualOverrides": list(overrides.values()),
        },
    }


# ===========================================================================
# 持续超阈值（按时间跨度而非样本数）
# ===========================================================================
def sustained_exceedance(
    points: Sequence[Mapping[str, Any]],
    threshold: float | None,
    *,
    dwell_minutes: float = 10,
    gap_minutes: float = 3,
) -> dict[str, Any]:
    """判断是否持续超过阈值：按时间戳跨度与最大允许断流间隔，不数样本个数。"""
    th = _as_float(threshold)
    if th is None:
        return {
            "exceeded": False, "duration_ms": 0, "max_duration_ms": 0,
            "segment_count": 0, "exceeded_samples": 0,
            "threshold": None,
        }
    clean: list[tuple[int, float]] = []
    for p in points:
        ts = _as_int(p.get("tsMs"))
        val = _as_float(p.get("value"))
        if ts is not None and val is not None:
            clean.append((ts, val))
    clean.sort(key=lambda x: x[0])
    dwell_ms = max(0, int(float(dwell_minutes) * 60000))
    gap_ms = max(1, int(float(gap_minutes) * 60000))
    segments: list[list[tuple[int, float]]] = []
    cur: list[tuple[int, float]] = []
    for ts, val in clean:
        if val <= th:
            if cur:
                segments.append(cur)
                cur = []
            continue
        if cur and ts - cur[-1][0] > gap_ms:
            segments.append(cur)
            cur = []
        cur.append((ts, val))
    if cur:
        segments.append(cur)
    durations = [seg[-1][0] - seg[0][0] for seg in segments if seg]
    max_dur = max(durations) if durations else 0
    exceeded_samples = sum(len(seg) for seg in segments)
    return {
        "exceeded": bool(max_dur >= dwell_ms and exceeded_samples > 0),
        "duration_ms": max_dur,
        "duration_minutes": round(max_dur / 60000.0, 2),
        "max_duration_ms": max_dur,
        "segment_count": len(segments),
        "exceeded_samples": exceeded_samples,
        "threshold": th,
    }


# ===========================================================================
# 日级判定（供健康 ETL / 巡检使用）
# ===========================================================================
def day_decision(
    device: Mapping[str, Any] | None,
    target_date: date | str,
    *,
    rules: Mapping[str, Any] | None = None,
    calendar: Mapping[str, Any] | None = None,
    windows: Sequence[Mapping[str, Any]] = (),
    mes_query: Callable[..., list[dict[str, Any]]] | None = None,
    device_map: Mapping[str, Mapping[str, Any]] | None = None,
    mode_override: str | None = None,
) -> dict[str, Any]:
    """设备×自然日的掩码判定（整日有效窗口、非生产日历、生产日）。"""
    cfg = rules if rules is not None else load_rules()
    dev = normalize_device(
        device, rules=cfg, device_map=device_map, mes_query=mes_query,
    )
    mode = resolve_mode(dev, cfg, mode_override)
    if mode == "off":
        return {
            "mode": mode, "is_production": True, "status": "production",
            "mask_reason": None, "mask_source": None, "mask_confidence": None,
            "calendar_known": None, "would_exclude": False,
        }
    try:
        day = target_date if isinstance(target_date, date) else date.fromisoformat(str(target_date)[:10])
    except ValueError:
        day = None
    if day is None:
        return {
            "mode": mode, "is_production": True, "status": "production",
            "mask_reason": None, "mask_source": None, "mask_confidence": None,
            "calendar_known": None, "would_exclude": False,
        }
    day_start, day_end = _day_bounds_ms(day)
    # 区域/设备窗口覆盖整日 → 强排除
    for win in _matching_windows(windows, dev):
        start = _as_int(win.get("start_ms"))
        end = _as_int(win.get("end_ms"))
        # 前端日期选择器常把结束存成 23:59:59（少 999ms），容忍 1s 边界误差
        if start is not None and end is not None and start <= day_start and end + 1000 >= day_end:
            reason = "area_silence" if win.get("scope") == "area" else "device_window"
            d = _decision(
                is_production=False, status="non_production",
                mask_reason=reason, mask_source=_text(win.get("source")) or "manual",
                mask_confidence=1.0,
            )
            return _finalize_day(d, mode)
    cal = calendar if calendar is not None else calendar_view(
        dev, day, rules=cfg, mes_query=mes_query, device_map=device_map,
    )
    if isinstance(cal, Mapping) and cal.get("known"):
        cal_source = _text(cal.get("calendar_source")) or "mes_calendar"
        override = cal.get("override") if isinstance(cal.get("override"), Mapping) else None
        if not cal.get("production_day"):
            manual = cal_source == "manual_override"
            d = _decision(
                is_production=False, status="non_production",
                mask_reason="manual_nonprod" if manual else "scheduled_nonprod",
                mask_source="manual_override" if manual else "calendar",
                mask_confidence=1.0 if manual else 0.95,
                calendar_known=True, calendar_source=cal_source, override=override,
            )
        else:
            # 日级只判“生产日/非生产日”，不能拿 00:00 去套班次窗口
            # （否则所有生产日都会被误判成非生产）。
            d = _decision(
                is_production=True, status="production", calendar_known=True,
                calendar_source=cal_source, override=override,
            )
    else:
        d = _decision(
            is_production=True, status="production", calendar_known=False,
            calendar_source="fail_open",
        )
    return _finalize_day(d, mode)


def _finalize_day(decision: Mapping[str, Any], mode: str) -> dict[str, Any]:
    would_exclude = not bool(decision.get("is_production"))
    if mode == "shadow" and would_exclude:
        out = dict(decision)
        out.update({
            "mode": mode,
            "is_production": True,
            "status": "production",
            "would_exclude": True,
            "shadow_mask_reason": decision.get("mask_reason"),
            "shadow_mask_source": decision.get("mask_source"),
        })
        return out
    out = dict(decision)
    out.update({"mode": mode, "would_exclude": would_exclude})
    return out


def decision_fields(decision: Mapping[str, Any] | None) -> dict[str, Any]:
    """供 API / breakdown 透出的标准字段。"""
    d = dict(decision or {})
    return {
        "productionStatus": d.get("status") or "production",
        "maskReason": d.get("mask_reason"),
        "maskSource": d.get("mask_source"),
        "maskConfidence": d.get("mask_confidence"),
        "transitionBuffer": bool(d.get("transition_buffer")),
        "calendarKnown": d.get("calendar_known"),
        "calendarSource": d.get("calendar_source"),
        "manualOverride": d.get("override") if isinstance(d.get("override"), Mapping) else None,
        "suspectedNonProduction": bool(d.get("suspected_non_production")),
    }
