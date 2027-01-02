# -*- coding: utf-8 -*-
"""jac_prep —— 数据准备层（把**口径陷阱**变成可调用的函数）。

每个函数都对应一个真实踩过的坑。技能里凡是涉及"算比率""取最新""算极值"
的地方，都应先过这一层，否则结果会系统性偏掉，而且偏得很隐蔽。

坑一览
------
1. **空转样本**：采集窗口 06:00–22:30，但班次只到 22:30，其余时段设备空转。
   算 min/max/波动率前必须剔除，否则极值全是空转噪声。
2. **周日停产**：日历天 92 天里只有 79 个生产日。用 92 当天会把良率低估 ~14%。
3. **快照表无唯一键**：``mes_supplier_profile`` / ``mes_equipment_health``
   每次生成都追加一行，直接聚合会把同一个供应商算成好几份。
4. **曲线特征抽样偏置**：``mes_curve_feature`` 只保留 20% 的 OK 曲线、
   100% 的 NOK 曲线。**任何从它算出来的 NOK 率都是错的**（偏高约 4 倍）。
5. **单号跨班复用**：``order_no`` 在 A/B 班之间重用，
   ``COUNT(DISTINCT order_no)`` 得到的是"单号数"不是"天数"。
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any, Iterable, Sequence

try:
    from . import jac_dict, jac_production_calendar as jpc
except ImportError:  # 技能脚本平铺导入
    import jac_dict  # type: ignore[no-redef]
    import jac_production_calendar as jpc  # type: ignore[no-redef]

__all__ = [
    "SHIFT_WINDOWS", "shift_of", "is_production_day", "production_day_count",
    "explain_production_day", "calendar_meta", "load_calendar",
    "is_idle_sample", "filter_production_samples", "dedupe_snapshots",
    "latest_snapshot", "CURVE_FEATURE_OK_RATIO", "curve_feature_is_biased",
    "rate_over_production_days", "WARNINGS",
]

# 班次窗口（含端点语义：A=[06:00,14:00) B=[14:00,22:30]）
SHIFT_WINDOWS: dict[str, tuple[time, time]] = {
    "A": (time(6, 0), time(14, 0)),
    "B": (time(14, 0), time(22, 30)),
}

# mes_curve_feature 的抽样比例（已核实 = 20%）
CURVE_FEATURE_OK_RATIO = 0.20

WARNINGS: dict[str, str] = {
    "idle": "采集窗口含空转时段（22:30 之后 / 06:00 之前），已剔除",
    "sunday": "默认生产日历中周日停产；如存在手动生产日/非生产日覆盖，以 calendar_meta 为准",
    "calendar_override": "生产日口径已优先采用手动日历覆盖（设备 > 区域 > 产线 > 全厂），其次 MES 排产日历",
    "calendar_fallback": "归档日历/MES 排产不可用，已回退周日停产规则；结论需注明降级口径",
    "calendar_windows": "样本过滤已叠加区域静默/设备非生产窗口；无设备/区域上下文的样本只按日期级日历过滤",
    "snapshot": "快照表无唯一键，已按业务键去重取最新",
    "curve_feature": (
        f"mes_curve_feature 仅保留 {int(CURVE_FEATURE_OK_RATIO * 100)}% 的 OK 曲线"
        "与 100% 的 NOK 曲线，不能用于计算 NOK 率/良率"
    ),
    "order_no": "order_no 在 A/B 班之间复用，DISTINCT 得到的是单号数而非天数",
    "ts_row_vs_readings": (
        "TDengine 宽表 paint_ts.st_equip_metric 是 100 台设备的分钟级宽表（× 8 个测点列）；"
        "行数与测点读数是两个维度的量，具体数值以实时查询为准，**禁止相加**"
    ),
    "ts_local_wall_clock": (
        "TDengine REST 把 ts 渲染成 UTC（带 Z）；用 jac_ts.td_local()/td_parse_ts() "
        "转本地，不要切字符串；数据覆盖范围以实时查询为准"
    ),
}


# ── 班次与生产日历 ────────────────────────────────────────────────────────
def shift_of(ts: datetime | time | str | None, *, strict: bool = False) -> str:
    """判断某时刻属于哪个班次。

    Args:
        strict: True 时把窗口外的时刻直接抛错；False 返回 ``"off"``。

    Returns:
        ``"A"`` / ``"B"`` / ``"off"``
    """
    if ts is None:
        return "off"
    if isinstance(ts, str):
        try:
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            return "off"
    t = ts.time() if isinstance(ts, datetime) else ts
    for name, (lo, hi) in SHIFT_WINDOWS.items():
        if lo <= t < hi or (name == "B" and t == hi):
            return name
    if strict:
        raise ValueError(f"{t} 不在任何班次窗口内（A 06:00-14:00 / B 14:00-22:30）")
    return "off"


def load_calendar(start, end, **kwargs):
    """加载统一生产日历上下文（设备 > 区域 > 产线 > 全厂 > MES > fallback）。"""
    return jpc.load_calendar(start, end, **kwargs)


def explain_production_day(
    d: date | datetime | str | None,
    *,
    line_name: str | None = None,
    area_name: str = "",
    equipment_id: str = "",
    device_code: str = "",
    calendar=None,
    use_db: bool = True,
) -> dict[str, Any]:
    """返回单日生产日判定明细（含 calendar_source/override/fallback）。"""
    if calendar is not None and hasattr(calendar, "day_info"):
        return calendar.day_info(
            d, line_name=line_name, area_name=area_name,
            equipment_id=equipment_id, device_code=device_code,
        )
    return jpc.day_info_cached(
        d, line_name=line_name, area_name=area_name or "",
        equipment_id=equipment_id or "", device_code=device_code or "",
        use_db=use_db,
    )


def is_production_day(
    d: date | datetime | str | None,
    *,
    line_name: str | None = None,
    area_name: str = "",
    equipment_id: str = "",
    device_code: str = "",
    calendar=None,
    use_db: bool = True,
) -> bool:
    """是否生产日（统一生产日历：手动覆盖 > MES 排产 > 周日 fallback）。"""
    info = explain_production_day(
        d, line_name=line_name, area_name=area_name,
        equipment_id=equipment_id, device_code=device_code,
        calendar=calendar, use_db=use_db,
    )
    return bool(info.get("production_day"))


def production_day_count(
    start: date | str,
    end: date | str,
    *,
    line_name: str | None = None,
    area_name: str = "",
    equipment_id: str = "",
    device_code: str = "",
    calendar=None,
    use_db: bool = True,
) -> int:
    """区间内生产日数（含两端；按统一生产日历判定）。"""
    if isinstance(start, str):
        start = date.fromisoformat(start[:10])
    if isinstance(end, str):
        end = date.fromisoformat(end[:10])
    if not isinstance(start, date) or not isinstance(end, date) or start > end:
        return 0
    ctx = calendar
    if ctx is None:
        ctx = jpc.load_calendar(
            start, end, line_name=line_name, area_name=area_name or "",
            equipment_id=equipment_id or "", device_code=device_code or "",
            use_db=use_db,
        )
    days = 0
    cur = start
    while cur <= end:
        if ctx.day_info(
            cur, line_name=line_name, area_name=area_name or "",
            equipment_id=equipment_id or "", device_code=device_code or "",
        ).get("production_day"):
            days += 1
        cur += timedelta(days=1)
    return days


def calendar_meta(
    start: date | str,
    end: date | str,
    *,
    line_name: str | None = None,
    area_name: str = "",
    equipment_id: str = "",
    device_code: str = "",
    use_db: bool = True,
) -> dict[str, Any]:
    """返回区间日历摘要（calendarSource/overriddenDays/caveats），供技能附在输出上。"""
    ctx = jpc.load_calendar(
        start, end, line_name=line_name, area_name=area_name or "",
        equipment_id=equipment_id or "", device_code=device_code or "",
        use_db=use_db,
    )
    return ctx.meta()


def is_idle_sample(ts: datetime | time | str | None) -> bool:
    """是否空转样本（不在任何班次窗口内）。"""
    return shift_of(ts) == "off"


def _row_context(row: dict[str, Any]) -> tuple[str, str, str, str]:
    line = str(row.get("line_name") or row.get("line") or "").strip()
    area = str(row.get("area_name") or row.get("area") or row.get("station") or "").strip()
    eq = str(row.get("equipment_id") or row.get("equipment") or "").strip()
    code = str(row.get("device_code") or "").strip()
    return line, area, eq, code


def _parse_ts(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt.replace(tzinfo=None) if dt.tzinfo else dt
        except ValueError:
            return None
    return None


def filter_production_samples(
    rows: Sequence[dict[str, Any]],
    time_key: str = "_time",
    *,
    shift: str | None = None,
    line_name: str | None = None,
    area_name: str = "",
    equipment_id: str = "",
    device_code: str = "",
    calendar=None,
    use_db: bool = True,
) -> list[dict[str, Any]]:
    """按统一生产日历剔除非生产日/空转样本，并尽量叠加静默/非生产窗口。

    没有设备/区域上下文的 MES 参数样本只能应用日期级日历（手动覆盖 + MES 排产），
    无法匹配区域静默/设备窗口；调用方应在输出 caveats 中说明。
    """
    parsed: list[tuple[dict[str, Any], datetime]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        ts = _parse_ts(row.get(time_key))
        if ts is None:
            continue
        parsed.append((row, ts))
    if not parsed:
        return []
    dates = [ts.date() for _row, ts in parsed]
    ctx = calendar
    if ctx is None:
        ctx = jpc.load_calendar(
            min(dates), max(dates),
            line_name=line_name, area_name=area_name or "",
            equipment_id=equipment_id or "", device_code=device_code or "",
            use_db=use_db,
        )
    out: list[dict[str, Any]] = []
    for row, ts in parsed:
        rline, rarea, req, rcode = _row_context(row)
        eff_line = rline or line_name
        eff_area = rarea or area_name
        eff_eq = req or equipment_id
        eff_code = rcode or device_code
        if not ctx.day_info(
            ts.date(), line_name=eff_line, area_name=eff_area or "",
            equipment_id=eff_eq or "", device_code=eff_code or "",
        ).get("production_day"):
            continue
        sh = shift_of(ts)
        if sh == "off":
            continue
        if shift and sh != shift.upper():
            continue
        if eff_area or eff_eq or eff_code:
            if ctx.in_window(
                ts, area_name=eff_area or "", equipment_id=eff_eq or "",
                device_code=eff_code or "", line_name=eff_line or "",
            ):
                continue
        out.append(row)
    return out


# ── 快照去重 ──────────────────────────────────────────────────────────────
def dedupe_snapshots(
    rows: Iterable[dict[str, Any]],
    key_fields: Sequence[str],
    order_field: str = "snapshot_date",
) -> list[dict[str, Any]]:
    """按业务键去重，每个键保留 ``order_field`` 最大（最新）的那一行。

    ``mes_supplier_profile`` / ``mes_equipment_health`` 没有唯一键，
    每次数据生成都追加一整批快照。不去重会把同一个供应商算成 N 份，
    任何平均值都被同权重重复计入。

    Raises:
        KeyError: 行里缺少任一 ``key_fields``。
    """
    best: dict[tuple, dict[str, Any]] = {}
    for row in rows:
        try:
            key = tuple(row[k] for k in key_fields)
        except KeyError as exc:
            raise KeyError(
                f"去重字段 {exc.args[0]!r} 不存在；"
                f"实际字段: {sorted(row)[:12]}"
            ) from exc
        cur = best.get(key)
        if cur is None:
            best[key] = row
            continue
        if row.get(order_field) is not None and (
            cur.get(order_field) is None
            or row[order_field] > cur[order_field]
        ):
            best[key] = row
    return list(best.values())


def latest_snapshot(
    rows: Iterable[dict[str, Any]],
    order_field: str = "snapshot_date",
) -> list[dict[str, Any]]:
    """只保留最新一期快照（所有行共用同一 ``order_field`` 最大值）。"""
    rows = list(rows)
    if not rows:
        return []
    latest = max((r.get(order_field) for r in rows if r.get(order_field) is not None),
                 default=None)
    if latest is None:
        return rows
    return [r for r in rows if r.get(order_field) == latest]


# ── 抽样偏置守卫 ──────────────────────────────────────────────────────────
def curve_feature_is_biased(table: str) -> bool:
    """判断某表是否是抽样偏置表（用于在报告里挂警告）。"""
    return table.strip().lower() == "mes_curve_feature"


def rate_over_production_days(
    count: int | float, start: date | str, end: date | str,
    *, per: int = 1, line_name: str | None = None, area_name: str = "",
    equipment_id: str = "", device_code: str = "", calendar=None,
    use_db: bool = True,
) -> dict[str, Any]:
    """按**统一生产日历的生产日**算日均速率（不是日历日）。

    Returns:
        ``{count, production_days, per_day, denominator_note}``
    """
    days = production_day_count(
        start, end, line_name=line_name, area_name=area_name,
        equipment_id=equipment_id, device_code=device_code,
        calendar=calendar, use_db=use_db,
    )
    return {
        "count": count,
        "production_days": days,
        "per_day": round(count / days / per, 3) if days else None,
        "denominator_note": (
            "分母为生产日数（统一生产日历：手动覆盖优先于 MES 排产日历；"
            "DB 不可用时按周日 fallback），非日历天数"
        ),
    }


def attach_warnings(payload: dict[str, Any], *keys: str) -> dict[str, Any]:
    """把口径警告挂到结果信封上，让模型在结论里带上限定条件。"""
    notes = [WARNINGS[k] for k in keys if k in WARNINGS]
    if notes:
        payload = dict(payload)
        payload["caveats"] = list(payload.get("caveats", [])) + notes
    return payload


def defect_codes() -> list[str]:
    """6 个真实缺陷码（**没有 D-SLIP**，别凭印象写）。

    从 ``dict/enum_dictionary.json`` 生成，避免手敲遗漏。
    """
    for key in ("defect_code", "defect_type", "mes_defect_event.defect_code"):
        vals = jac_dict.enum_values(key)
        if vals:
            return vals
    return []
