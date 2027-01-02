# -*- coding: utf-8 -*-
"""技能层统一生产日历解析（只读，供 jac_prep / 各分析技能共用）。

优先级与 Web 服务层 ``services.production_mask`` 保持一致：

    jac_area_silence / jac_equipment_nonprod_window（时间区间）
      > jac_production_calendar_override（设备 > 区域 > 产线 > 全厂）
      > 工作日规则（默认：周一至周五生产、周六周日非生产）
      > mes_work_order（仅 calendar.source=mes 时启用，有效状态 + 班次窗口）
      > 工作日 fallback（仅 DB/配置不可用时，带 caveat）

本模块只在函数调用时懒连接数据库，import 时不访问任何库；查询均通过
``jac_archive`` / ``jac_db`` 的只读入口完成。
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

try:
    from . import jac_archive
except ImportError:  # 技能脚本平铺导入
    import jac_archive  # type: ignore[no-redef]

__all__ = [
    "DEFAULT_LINE",
    "CalendarContext",
    "load_calendar",
    "clear_cache",
    "fallback_production_day",
    "rules_path",
]

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LINE = "涂装车间"
RULES_PATH = ROOT / "conf" / "nonprod_mask_rules.json"
_DAY_CACHE: dict[tuple, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SECONDS = 300.0

_DEFAULT_RULES: dict[str, Any] = {
    "calendar": {
        "enabled": True,
        "source": "weekday",
        "valid_work_order_statuses": ["已完成", "进行中", "已排产", "生产中", "执行中"],
        "use_shift_windows": True,
        "shift_windows": {
            "A": {"start": "06:00", "end": "14:00"},
            "B": {"start": "14:00", "end": "22:30"},
        },
    },
}


def rules_path() -> Path:
    return RULES_PATH


def _load_rules() -> dict[str, Any]:
    try:
        import json

        raw = json.loads(RULES_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, Mapping):
            out = dict(_DEFAULT_RULES)
            cal = dict(_DEFAULT_RULES["calendar"])
            extra = raw.get("calendar")
            if isinstance(extra, Mapping):
                cal.update(dict(extra))
            out["calendar"] = cal
            return out
    except Exception:  # noqa: BLE001 - 配置缺失时用保守默认
        pass
    return dict(_DEFAULT_RULES)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value)[:10]
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _as_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, date):
        return datetime.combine(value, time.min)
    text = _text(value)
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        return None


def fallback_production_day(d: date | datetime | str | None) -> bool:
    """工作日口径：周一至周五生产，周六周日非生产；仅用于兜底。"""
    day = _as_date(d)
    return bool(day is not None and day.weekday() < 5)


def clear_cache() -> None:
    _DAY_CACHE.clear()


def _scope_rank(scope: str) -> int:
    return {"global": 1, "line": 2, "area": 3, "device": 4}.get(scope, 0)


class CalendarContext:
    """一次批量加载的日历上下文；day_info / in_window 均为纯内存判断。"""

    def __init__(
        self,
        start: date,
        end: date,
        *,
        line_name: str = DEFAULT_LINE,
        area_name: str = "",
        equipment_id: str = "",
        device_code: str = "",
        rules: Mapping[str, Any] | None = None,
        overrides: Sequence[Mapping[str, Any]] | None = None,
        silences: Sequence[Mapping[str, Any]] | None = None,
        windows: Sequence[Mapping[str, Any]] | None = None,
        work_orders: Sequence[Mapping[str, Any]] | None = None,
        mes_known: bool = True,
        weekday_mode: bool = False,
        fallback: bool = False,
        caveats: Sequence[str] | None = None,
    ) -> None:
        self.start = start
        self.end = end
        self.line_name = line_name
        self.area_name = area_name
        self.equipment_id = equipment_id
        self.device_code = device_code
        self.rules = dict(rules or _load_rules())
        self.overrides = [dict(r) for r in (overrides or [])]
        self.silences = [dict(r) for r in (silences or [])]
        self.windows = [dict(r) for r in (windows or [])]
        self.work_orders = [dict(r) for r in (work_orders or [])]
        self.mes_known = bool(mes_known)
        self.weekday_mode = bool(weekday_mode)
        self.fallback = bool(fallback)
        self.caveats = list(caveats or [])
        self._day_cache: dict[date, dict[str, Any]] = {}

    # ── 覆盖匹配 ────────────────────────────────────────────
    def _device_aliases(self) -> set[str]:
        return {x for x in (self.equipment_id, self.device_code) if _text(x)}

    def _matches_override(self, row: Mapping[str, Any], *,
                          area_name: str = "", equipment_id: str = "",
                          device_code: str = "", line_name: str = "") -> bool:
        scope = _text(row.get("scope")) or "global"
        if scope == "global":
            return True
        if scope == "line":
            line = _text(row.get("line_name")) or _text(row.get("target_key"))
            ctx_line = _text(line_name or self.line_name)
            return bool(line and ctx_line and line == ctx_line)
        if scope == "area":
            area = _text(row.get("area_name")) or _text(row.get("target_key"))
            ctx_area = _text(area_name or self.area_name)
            return bool(area and ctx_area and area == ctx_area)
        if scope == "device":
            eq = _text(row.get("equipment_id")) or _text(row.get("target_key"))
            passed = {x for x in (equipment_id, device_code) if _text(x)}
            if not passed:
                passed = {x for x in (self.equipment_id, self.device_code) if _text(x)}
            return bool(eq and passed and eq in passed)
        return False

    def _resolve_override(
        self, day: date, *, area_name: str = "", equipment_id: str = "",
        device_code: str = "", line_name: str = "",
    ) -> dict[str, Any] | None:
        key = day.isoformat()
        best: tuple[int, int, Mapping[str, Any]] | None = None
        for row in self.overrides:
            if _text(row.get("status") or "active") != "active":
                continue
            row_day = _as_date(row.get("day"))
            if row_day is not None and row_day.isoformat() != key:
                continue
            if not self._matches_override(
                row, area_name=area_name, equipment_id=equipment_id,
                device_code=device_code, line_name=line_name,
            ):
                continue
            scope = _text(row.get("scope")) or "global"
            rank = _scope_rank(scope)
            if rank <= 0:
                continue
            cand = (rank, int(row.get("id") or 0))
            if best is None or cand > best[:2]:
                best = (rank, cand[1], row)
        if not best:
            return None
        row = best[2]
        return {
            "id": row.get("id"),
            "day": _as_date(row.get("day")).isoformat() if _as_date(row.get("day")) else key,
            "scope": _text(row.get("scope")) or "global",
            "targetKey": _text(row.get("target_key")),
            "lineName": _text(row.get("line_name")),
            "areaName": _text(row.get("area_name")),
            "equipmentId": _text(row.get("equipment_id")),
            "productionDay": bool(row.get("production_day")),
            "reasonCode": _text(row.get("reason_code")) or "manual_adjust",
            "note": _text(row.get("note")) or None,
            "updatedBy": _text(row.get("updated_by_name")) or None,
        }

    # ── MES 工作日历 ────────────────────────────────────────
    def _mes_day_rows(self, day: date, *, line_name: str = "") -> list[Mapping[str, Any]]:
        if not self.mes_known:
            return []
        cal_cfg = self.rules.get("calendar") if isinstance(self.rules.get("calendar"), Mapping) else {}
        valid = {_text(s) for s in (cal_cfg.get("valid_work_order_statuses") or []) if _text(s)}
        target = day.isoformat()
        context_line = _text(line_name or self.line_name)
        out: list[Mapping[str, Any]] = []
        for row in self.work_orders:
            if _as_date(row.get("plan_date")) != day:
                continue
            status = _text(row.get("status"))
            if valid and status not in valid:
                continue
            row_line = _text(row.get("line_name"))
            if context_line and row_line and row_line != context_line:
                continue
            out.append(row)
        return out

    def day_info(self, d: date | datetime | str, *, line_name: str | None = None,
                 area_name: str | None = None, equipment_id: str | None = None,
                 device_code: str | None = None) -> dict[str, Any]:
        day = _as_date(d)
        if day is None:
            return {
                "date": None, "production_day": False, "known": False,
                "calendar_source": "invalid_date", "mask_reason": "invalid_date",
                "shifts": [], "override": None, "fallback": True,
            }
        if day in self._day_cache and not any(
            x is not None for x in (line_name, area_name, equipment_id, device_code)
        ):
            return dict(self._day_cache[day])
        override = self._resolve_override(
            day,
            area_name="" if area_name is None else _text(area_name),
            equipment_id="" if equipment_id is None else _text(equipment_id),
            device_code="" if device_code is None else _text(device_code),
            line_name="" if line_name is None else _text(line_name),
        )
        if override:
            production = bool(override["productionDay"])
            info = {
                "date": day.isoformat(),
                "production_day": production,
                "known": True,
                "calendar_source": "manual_override",
                "mask_reason": None if production else "manual_nonprod",
                "shifts": [],
                "override": override,
                "fallback": False,
            }
        elif self.weekday_mode:
            production = day.weekday() < 5
            info = {
                "date": day.isoformat(),
                "production_day": production,
                "known": True,
                "calendar_source": "weekday_rule",
                "mask_reason": None if production else "scheduled_nonprod",
                "shifts": [],
                "override": None,
                "fallback": False,
            }
        elif self.mes_known:
            rows = self._mes_day_rows(day, line_name=line_name or "")
            production = bool(rows)
            shifts = sorted({_text(r.get("shift")).upper() for r in rows if _text(r.get("shift"))})
            info = {
                "date": day.isoformat(),
                "production_day": production,
                "known": True,
                "calendar_source": "mes_calendar",
                "mask_reason": None if production else "scheduled_nonprod",
                "shifts": shifts,
                "override": None,
                "fallback": False,
            }
        else:
            production = fallback_production_day(day)
            info = {
                "date": day.isoformat(),
                "production_day": production,
                "known": False,
                "calendar_source": "fallback_weekday",
                "mask_reason": None if production else "scheduled_nonprod",
                "shifts": [],
                "override": None,
                "fallback": True,
            }
        if not any(x is not None for x in (line_name, area_name, equipment_id, device_code)):
            self._day_cache[day] = dict(info)
        return info

    # ── 时间窗口匹配 ────────────────────────────────────────
    def _matches_area(self, area: str, row: Mapping[str, Any]) -> bool:
        ctx_area = _text(area or self.area_name)
        return bool(ctx_area and _text(row.get("area_name")) == ctx_area)

    def _matches_window(self, row: Mapping[str, Any], *, area_name: str = "",
                        equipment_id: str = "", device_code: str = "",
                        line_name: str = "") -> bool:
        scope = _text(row.get("scope")) or ("area" if row.get("area_name") and not row.get("equipment_id") else "device")
        if scope == "device":
            eq = _text(row.get("equipment_id"))
            passed = {x for x in (equipment_id, device_code) if _text(x)}
            if not passed:
                passed = {x for x in (self.equipment_id, self.device_code) if _text(x)}
            return bool(eq and passed and eq in passed)
        if scope == "area":
            area = _text(row.get("area_name"))
            ctx_area = _text(area_name or self.area_name)
            return bool(area and ctx_area and area == ctx_area)
        if scope == "line":
            line = _text(row.get("line_name"))
            ctx_line = _text(line_name or self.line_name)
            return bool(line and ctx_line and line == ctx_line)
        return False

    def in_window(self, ts: datetime | str | None, *, area_name: str = "",
                  equipment_id: str = "", device_code: str = "",
                  line_name: str = "") -> dict[str, Any] | None:
        """返回命中的区域静默/设备窗口；未命中返回 None。"""
        dt = _as_dt(ts)
        if dt is None:
            return None
        for row in self.silences:
            if _text(row.get("status") or "active") != "active":
                continue
            if not self._matches_area(area_name, row):
                continue
            start = _as_dt(row.get("start_at"))
            end = _as_dt(row.get("end_at"))
            if start and end and start <= dt <= end:
                return {
                    "type": "area_silence",
                    "id": row.get("id"),
                    "reason_code": _text(row.get("reason_code")) or "planned_stop",
                    "source": _text(row.get("source")) or "manual",
                    "start": start.isoformat(), "end": end.isoformat(),
                }
        for row in self.windows:
            if _text(row.get("status") or "confirmed") != "confirmed":
                continue
            if not self._matches_window(
                row, area_name=area_name, equipment_id=equipment_id,
                device_code=device_code, line_name=line_name,
            ):
                continue
            start = _as_dt(row.get("window_start_at"))
            end = _as_dt(row.get("window_end_at"))
            if start and end and start <= dt <= end:
                return {
                    "type": "device_window" if (_text(row.get("scope")) != "area") else "area_window",
                    "id": row.get("id"),
                    "reason_code": _text(row.get("reason_code")) or "non_production",
                    "source": _text(row.get("source")) or "manual",
                    "start": start.isoformat(), "end": end.isoformat(),
                }
        return None

    def meta(self, *, days: Sequence[date] | None = None) -> dict[str, Any]:
        effective_days = list(days or [self.start + timedelta(days=i)
                                       for i in range((self.end - self.start).days + 1)])
        overridden: list[dict[str, Any]] = []
        source_counts: dict[str, int] = {}
        for day in effective_days:
            info = self.day_info(day)
            src = info["calendar_source"]
            source_counts[src] = source_counts.get(src, 0) + 1
            if info.get("override"):
                overridden.append({
                    "date": day.isoformat(),
                    "productionDay": info["production_day"],
                    "scope": info["override"]["scope"],
                    "reasonCode": info["override"]["reasonCode"],
                })
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "lineName": self.line_name,
            "calendarSource": "manual_override" if overridden else (
                "weekday_rule" if self.weekday_mode else (
                    "mes_calendar" if self.mes_known else "fallback_weekday"
                )
            ),
            "sourceCounts": source_counts,
            "overriddenDays": overridden,
            "fallback": self.fallback,
            "windowCount": len(self.windows) + len(self.silences),
            "caveats": list(self.caveats),
        }


def _query_or_none(
    fn: Callable[..., list[dict[str, Any]]],
    sql: str,
    params: Sequence[Any],
    caveats: list[str],
    label: str,
) -> list[dict[str, Any]] | None:
    try:
        return list(fn(sql, params) or [])
    except Exception:  # noqa: BLE001 - DB 不可用时按 fail-open 降级
        caveats.append(f"{label} 不可用，已降级/跳过")
        return None


def load_calendar(
    start: date | str,
    end: date | str,
    *,
    line_name: str | None = DEFAULT_LINE,
    area_name: str = "",
    equipment_id: str = "",
    device_code: str = "",
    use_db: bool = True,
    archive_query: Callable[..., list[dict[str, Any]]] | None = None,
    mes_query: Callable[..., list[dict[str, Any]]] | None = None,
    rules: Mapping[str, Any] | None = None,
) -> CalendarContext:
    """批量加载一个日期区间的统一生产日历上下文。"""
    start_day = _as_date(start) or date.today()
    end_day = _as_date(end) or start_day
    if end_day < start_day:
        start_day, end_day = end_day, start_day
    cfg = dict(rules or _load_rules())
    cal_cfg = cfg.get("calendar") if isinstance(cfg.get("calendar"), Mapping) else {}
    source_mode = _text(cal_cfg.get("source") or "weekday").lower()
    weekday_mode = source_mode != "mes" and mes_query is None
    if not bool(cal_cfg.get("enabled", True)):
        return CalendarContext(
            start_day, end_day, line_name=line_name or "",
            area_name=area_name, equipment_id=equipment_id, device_code=device_code,
            rules=cfg, mes_known=False, weekday_mode=weekday_mode, fallback=True,
            caveats=["日历配置已关闭，按工作日规则 fallback"],
        )
    line = line_name if line_name is not None else DEFAULT_LINE
    caveats: list[str] = []
    overrides: list[dict[str, Any]] = []
    silences: list[dict[str, Any]] = []
    windows: list[dict[str, Any]] = []
    work_orders: list[dict[str, Any]] = []
    fallback = False
    if not use_db:
        return CalendarContext(
            start_day, end_day, line_name=line, area_name=area_name,
            equipment_id=equipment_id, device_code=device_code, rules=cfg,
            mes_known=False, weekday_mode=weekday_mode, fallback=True,
            caveats=["未启用数据库日历，按工作日规则 fallback"],
        )
    arch_q = archive_query or jac_archive.readonly_query
    start_s = start_day.isoformat()
    end_s = end_day.isoformat()
    start_dt = datetime.combine(start_day, time.min)
    end_dt = datetime.combine(end_day, time.max)

    rows = _query_or_none(
        arch_q,
        "SELECT id, day, scope, target_key, line_name, area_name, equipment_id, "
        "production_day, reason_code, note, status, updated_by_name, updated_at "
        "FROM jac_production_calendar_override "
        "WHERE status='active' AND day >= %s AND day <= %s ORDER BY day, id",
        (start_s, end_s), caveats, "生产日历覆盖表",
    )
    if rows is None:
        caveats.append("生产日历覆盖不可用：跳过手动覆盖")
    else:
        overrides = rows

    rows = _query_or_none(
        arch_q,
        "SELECT id, area_name, start_at, end_at, reason_code, source, status "
        "FROM jac_area_silence WHERE domain='paint' AND status='active' "
        "AND start_at <= %s AND end_at >= %s",
        (end_dt, start_dt), caveats, "区域静默表",
    )
    if rows:
        silences = rows
    rows = _query_or_none(
        arch_q,
        "SELECT id, scope, equipment_id, area_name, line_name, window_start_at, "
        "window_end_at, reason_code, source, status "
        "FROM jac_equipment_nonprod_window WHERE status='confirmed' "
        "AND window_start_at <= %s AND window_end_at >= %s",
        (end_dt, start_dt), caveats, "设备非生产窗口表",
    )
    if rows:
        windows = rows

    mes_known = False
    if not weekday_mode:
        mes_q = mes_query
        if mes_q is None:
            try:
                from . import jac_db  # noqa: PLC0415
            except ImportError:  # 技能脚本平铺导入
                import jac_db  # type: ignore[no-redef]  # noqa: PLC0415
            mes_q = jac_db.query
        rows = _query_or_none(
            mes_q,
            "SELECT plan_date, shift, line_name, status FROM mes_work_order "
            "WHERE plan_date >= %s AND plan_date <= %s",
            (start_s, end_s), caveats, "MES 排产工单",
        )
        mes_known = rows is not None
        if not mes_known:
            fallback = True
            caveats.append("MES 排产日历不可用：按工作日规则 fallback")
        else:
            work_orders = rows

    return CalendarContext(
        start_day, end_day, line_name=line, area_name=area_name,
        equipment_id=equipment_id, device_code=device_code, rules=cfg,
        overrides=overrides, silences=silences, windows=windows,
        work_orders=work_orders, mes_known=mes_known, weekday_mode=weekday_mode,
        fallback=fallback, caveats=caveats,
    )


def day_info_cached(
    d: date | datetime | str,
    *,
    line_name: str | None = DEFAULT_LINE,
    area_name: str = "",
    equipment_id: str = "",
    device_code: str = "",
    use_db: bool = True,
) -> dict[str, Any]:
    """单日缓存查询（供 jac_prep.is_production_day 等按行调用时复用）。"""
    day = _as_date(d)
    if day is None:
        return {
            "date": None, "production_day": False, "known": False,
            "calendar_source": "invalid_date", "mask_reason": "invalid_date",
            "shifts": [], "override": None, "fallback": True,
        }
    key = (day.isoformat(), line_name or "", area_name or "", equipment_id or "", device_code or "", bool(use_db))
    now_ts = datetime.now().timestamp()
    cached = _DAY_CACHE.get(key)
    if cached and now_ts - cached[0] < _CACHE_TTL_SECONDS:
        return dict(cached[1])
    ctx = load_calendar(
        day, day, line_name=line_name, area_name=area_name,
        equipment_id=equipment_id, device_code=device_code, use_db=use_db,
    )
    info = ctx.day_info(day)
    _DAY_CACHE[key] = (now_ts, info)
    return dict(info)
