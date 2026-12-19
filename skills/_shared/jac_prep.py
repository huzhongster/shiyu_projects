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
    from . import jac_dict
except ImportError:  # 技能脚本平铺导入
    import jac_dict  # type: ignore[no-redef]

__all__ = [
    "SHIFT_WINDOWS", "shift_of", "is_production_day", "production_day_count",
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
    "sunday": "周日停产，不计入分母",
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


def is_production_day(d: date | datetime | str | None) -> bool:
    """是否生产日（周日停产）。"""
    if d is None:
        return False
    if isinstance(d, str):
        try:
            d = date.fromisoformat(d[:10])
        except ValueError:
            return False
    if isinstance(d, datetime):
        d = d.date()
    return d.weekday() != 6


def production_day_count(start: date | str, end: date | str) -> int:
    """区间内生产日数（含两端，剔除周日）。"""
    if isinstance(start, str):
        start = date.fromisoformat(start[:10])
    if isinstance(end, str):
        end = date.fromisoformat(end[:10])
    if start > end:
        return 0
    days = 0
    cur = start
    while cur <= end:
        if cur.weekday() != 6:
            days += 1
        cur += timedelta(days=1)
    return days


def is_idle_sample(ts: datetime | time | str | None) -> bool:
    """是否空转样本（不在任何班次窗口内）。"""
    return shift_of(ts) == "off"


def filter_production_samples(
    rows: Sequence[dict[str, Any]],
    time_key: str = "_time",
    *,
    shift: str | None = None,
) -> list[dict[str, Any]]:
    """剔除空转样本与周日样本，可选再按班次过滤。

    这是算极值/波动/Cpk **之前必须调用**的一步。
    """
    out: list[dict[str, Any]] = []
    for row in rows:
        ts = row.get(time_key)
        if ts is None:
            continue
        if isinstance(ts, str):
            try:
                ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            except ValueError:
                continue
        if not isinstance(ts, datetime):
            continue
        if not is_production_day(ts):
            continue
        sh = shift_of(ts)
        if sh == "off":
            continue
        if shift and sh != shift.upper():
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


def rate_over_production_days(count: int | float, start: date | str,
                               end: date | str, *, per: int = 1) -> dict[str, Any]:
    """按**生产日**算日均速率（不是日历日）。

    Returns:
        ``{count, production_days, per_day, denominator_note}``
    """
    days = production_day_count(start, end)
    return {
        "count": count,
        "production_days": days,
        "per_day": round(count / days / per, 3) if days else None,
        "denominator_note": "分母为生产日数（剔除周日），非日历天数",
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
