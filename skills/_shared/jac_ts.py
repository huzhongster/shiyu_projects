# -*- coding: utf-8 -*-
"""jac_ts —— InfluxDB（bucket=poc_ts）查询助手。

本模块把三个**踩过的坑**固化成代码，避免每个技能各踩一次：

1. ``range(start:)`` **必须用 RFC3339 字符串**。用整数纳秒在 InfluxDB 2.1.1
   上会静默返回 0 行 —— 不是报错，是空结果，最难查。
2. 真实 tag 名是 snake_case：维度叫 ``param_code``，数值 field 叫 ``value``。
   照抄教程里的 ``paramCode``/``paramValue`` 会得到空结果。
3. 采集窗口 06:00–22:30 覆盖非生产时段，极值会被空转样本污染。
   ``shift_clause()`` 提供班次过滤，算良率/极值前必须用。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

try:
    from . import jac_env
except ImportError:  # 技能脚本平铺导入
    import jac_env  # type: ignore[no-redef]

__all__ = [
    "client", "query", "to_rfc3339", "window", "SHIFTS", "shift_clause",
    "production_days", "PARAM_TAG", "VALUE_FIELD", "TIGHTENING_FIELDS",
    "measurements", "param_codes",
]

# 实测口径（见 dict/ts_dictionary.json）
PARAM_TAG = "param_code"
VALUE_FIELD = "value"
TIGHTENING_FIELDS = ("final_torque", "final_angle", "peak_torque", "ok", "vin")

# 班次时间窗（小时，半开区间 [start, end)）
SHIFTS: dict[str, tuple[int, int]] = {"A": (6, 14), "B": (14, 23)}

# 生产日历：2026-08-13 起、周日停产
_FIRST_PRODUCTION_DAY = datetime(2026, 8, 13, tzinfo=timezone.utc)


def client():
    """建立 InfluxDB 客户端（调用方负责 close()）。"""
    from influxdb_client import InfluxDBClient

    token = jac_env.require(
        "JAC_INFLUXDB_TOKEN",
        hint="从容器取: docker exec influxdb cat /etc/influxdb2/influx-configs",
    )
    return InfluxDBClient(
        url=jac_env.get("JAC_INFLUXDB_URL", "http://localhost:8086"),
        token=token,
        org=jac_env.get("JAC_INFLUXDB_ORG", "shiyu"),
        timeout=60_000,
    )


def to_rfc3339(value: datetime | str | None, default: datetime | None = None) -> str:
    """把 datetime/字符串归一成 RFC3339（UTC，``Z`` 结尾）。

    **绝不要**把 datetime 直接转成 ``int(timestamp*1000)`` 再塞进 Flux：
    InfluxDB 2.1.1 对整数纳秒 start/stop 的行为不可靠。
    """
    if value is None:
        value = default or datetime.now(timezone.utc)
    if isinstance(value, str):
        # 已是 RFC3339 形态则原样返回（允许带 Z 或 +08:00）
        if "T" in value and (value.endswith("Z") or "+" in value[10:] or "-" in value[10:]):
            return value
        try:
            value = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"无法解析时间 {value!r}，请用 2026-11-01 或 2026-11-01T08:00:00Z") from exc
    if value.tzinfo is None:  # 本地时间按 UTC 处理，避免夏令时歧义
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def window(start: datetime | str | None = None,
           end: datetime | str | None = None, *,
           days: int = 30) -> str:
    """生成 Flux 的 ``range()`` 片段（RFC3339）。

    ``start`` 为空时按 ``days`` 从 ``end`` 往前推。
    """
    end_dt = end or datetime.now(timezone.utc)
    if isinstance(end_dt, str) and "T" not in end_dt:
        end_dt = datetime.fromisoformat(end_dt).replace(tzinfo=timezone.utc)
    if isinstance(end_dt, datetime) and end_dt.tzinfo is None:
        end_dt = end_dt.replace(tzinfo=timezone.utc)
    if start is None:
        start = end_dt - timedelta(days=days)
    return f'range(start: {to_rfc3339(start)}, stop: {to_rfc3339(end_dt)})'


def shift_clause(shift: str | None = None) -> str:
    """生成按班次/生产时段过滤的 Flux 片段。

    过滤逻辑：只保留 A 班 06:00–14:00 与 B 班 14:00–23:00，
    并剔除周日（停产日）。**算极值/良率前必须拼上这段**，
    否则 22:30 之后的空转样本会把 min/max 拉偏。
    """
    parts = [
        '(hour(t: v.time) >= %d and hour(t: v.time) < %d)' % SHIFTS["A"],
        '(hour(t: v.time) >= %d and hour(t: v.time) < %d)' % SHIFTS["B"],
    ]
    clause = " and (" + " or ".join(parts) + ")"
    if shift and shift.upper() in SHIFTS:
        lo, hi = SHIFTS[shift.upper()]
        clause = f' and (hour(t: v.time) >= {lo} and hour(t: v.time) < {hi})'
    # 周日停工
    clause += ' and (date.weekDay(t: v.time) != 0)'
    return clause


def query(flux: str) -> list[dict[str, Any]]:
    """执行 Flux 并摊平成 dict 列表（容错无 ``_time`` 的 schema 查询）。"""
    c = client()
    try:
        api = c.query_api()
        tables = api.query(flux, org=jac_env.get("JAC_INFLUXDB_ORG", "shiyu"))
        rows: list[dict[str, Any]] = []
        for table in tables:
            for rec in table.records:
                item = dict(rec.values)
                try:
                    item["_time"] = rec.get_time()
                except Exception:  # noqa: BLE001 —— schema.* 查询没有时间列
                    item["_time"] = None
                rows.append(item)
        return rows
    finally:
        c.close()


def measurements() -> list[str]:
    """列出 bucket 内全部 measurement。"""
    bucket = jac_env.get("JAC_INFLUXDB_BUCKET", "poc_ts")
    rows = query(f'import "influxdata/influxdb/schema"\n'
                 f'schema.measurements(bucket: "{bucket}")')
    return sorted({str(r["_value"]) for r in rows if r.get("_value")})


def param_codes(measurement: str = "mes_tool_metric") -> list[str]:
    """列出某 measurement 下全部 ``param_code``。"""
    bucket = jac_env.get("JAC_INFLUXDB_BUCKET", "poc_ts")
    rows = query(f'import "influxdata/influxdb/schema"\n'
                 f'schema.tagValues(bucket: "{bucket}", tag: "{PARAM_TAG}", start: -400d)')
    return sorted({str(r["_value"]) for r in rows if r.get("_value")})


def production_days(start: datetime | str | None = None,
                    end: datetime | str | None = None) -> int:
    """计算区间内的**生产日数**（剔除周日）。

    ⚠ 良率/日均产出的分母必须用它，**不是**日历天数：
    92 个日历日里只有 79 个生产日，用错分母会把良率系统性低估约 14%。
    """
    end_dt = end or datetime.now(timezone.utc)
    if isinstance(end_dt, str):
        end_dt = datetime.fromisoformat(end_dt.replace("Z", "+00:00"))
    if end_dt.tzinfo is None:
        end_dt = end_dt.replace(tzinfo=timezone.utc)
    start_dt = start
    if start_dt is None:
        start_dt = _FIRST_PRODUCTION_DAY
    elif isinstance(start_dt, str):
        start_dt = datetime.fromisoformat(start_dt.replace("Z", "+00:00"))
    if isinstance(start_dt, datetime) and start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=timezone.utc)

    if start_dt > end_dt:
        return 0
    days = 0
    cur = start_dt.date()
    while cur <= end_dt.date():
        if cur.weekday() != 6:  # 6 = 周日
            days += 1
        cur += timedelta(days=1)
    return days
