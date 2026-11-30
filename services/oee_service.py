# -*- coding: utf-8 -*-
"""OEE 与停机分析（``/api/oee/*``，照长城的 7 个 GET 接口同形）。

**与长城的根本差别**：长城那边产量计数、废品数、理想节拍在库里完全不存在，
所以后端把整值永久锁死（``oee.value`` 恒 ``null``、``allowed`` 恒 ``false``）。
华翔的模拟数据里这三样都有出处：

===========  ==========================================================
要素         数据源
===========  ==========================================================
可用率       ``Pack_EquipmentAlarmLog`` 的停机起止（MES 停机事件流）
性能率       ``Pack_RouteProcessLifeCycle`` 的工序完成数 + 近 30 天 P5 循环节拍
质量率       业务表的末次合格判定（螺丝/涂胶/视觉/EOL 等）；生命周期 Result 仅兜底
===========  ==========================================================

真实 MES 数据的 ``Pack_RouteProcessLifeCycle.Result`` 已完成记录几乎全是 2，
``NGCount`` 全为 0，和业务表的 OK/NG 判定对不上 —— 不能再按 1=OK / 2=NG
直接算质量。质量率优先取 ``QUALITY_SOURCES`` 里业务表的末次判定；找不到质量表
时才按生命周期「完成即通过」兜底。

所以这里**真的算**，``allowed=true``。但口径必须写在 ``caveats`` 里，不能
让用户以为拿到的是标准 OEE —— 三点差异都要说清楚：

1. 产量是「工序完成条数」，不是计数器模次；
2. 理想节拍优先取该工位近 30 天「整包汇总循环时间」的 P5；样本不足或 P5
   低于 30 s 时回退到 ``line.taktSeconds`` 配置值；
3. 可用率分母是**日历时间**（``dayAnchorHour`` 起算的 24 h 双班），不是
   「首个到末个读数」的跨度 —— 老 ``/api/v1/dashboard`` 用后者算出了 158.6%
   的开动率，这套口径不会再犯。

六大损失的 ``quantified`` 区分「能不能算量」和「知不知道原因」，算不出来的
（启动损失）宁可留空，也不拿中位循环时间折算一个数字出来。
"""
from __future__ import annotations

import datetime as dt
import json
import statistics
import threading
import time
from typing import Any

from core import device_map, ts_source
from core.api_errors import ApiError, ErrorCode
from services import data_service

# --------------------------------------------------------------------------- #
# 常量                                                                         #
# --------------------------------------------------------------------------- #
#: 停机分档：秒数下限从大到小，取第一个命中的。
BUCKETS: tuple[tuple[int, str, str], ...] = (
    (1800, "long", "长停（≥30 min）"),
    (600, "mid", "中停（10~30 min）"),
    (180, "short", "短停（3~10 min）"),
    (0, "micro", "瞬时停（<3 min）"),
)
BUCKET_COUNTED = ("long", "mid")  #: 进入 MTBF 统计的分档

#: 六大损失：``(序号, 名称, 归属要素)``。
LOSS_DEFS: tuple[tuple[int, str, str], ...] = (
    (1, "计划停机与换型", "availability"),
    (2, "设备故障停机", "availability"),
    (3, "小停机与空转", "performance"),
    (4, "速度降低", "performance"),
    (5, "不良与返工", "quality"),
    (6, "启动与爬坡损失", "quality"),
)
ELEMENT_NAME = {"availability": "可用率", "performance": "性能率", "quality": "质量率"}
ELEMENT_ID = {
    "availability": "oee.availability",
    "performance": "oee.performance",
    "quality": "oee.quality",
}

#: 报警码 → 六大损失序号。前缀兜底：``MAC_*`` 设备、``PWR_*`` 能源、
#: ``MAT_*`` 物料、``MAN_*`` 人员、``MET_*`` 工艺、``MEA_*`` 计量。
ALARM_LOSS: dict[str, int] = {
    "MET_CHANGEOVER": 1,
    "MET_FIRST_ARTICLE": 1,
    "MET_PARAM_ADJUST": 2,
    "MAN_SHIFT_HANDOVER": 1,
    "MAN_ABSENT": 1,
    "MAN_OP_ERR": 2,
    "MAT_WAIT_CELL": 1,
    "MAT_WAIT_BOX": 1,
    "MAT_WAIT_GLUE": 1,
    "MAT_NG_MATERIAL": 5,
    "MEA_CALIB": 1,
    "MEA_GAUGE_DRIFT": 1,
    "PWR_OUTAGE": 2,
    "PWR_WATER": 2,
    "PWR_AIR": 2,
    "ENV_TEMP": 2,
    "ENV_HUMID": 2,
    "ENV_CLEAN": 2,
}
ALARM_LOSS_PREFIX = (("MAC_", 2), ("PWR_", 2), ("ENV_", 2), ("MAT_", 1), ("MAN_", 1), ("MEA_", 1), ("MET_", 2))

#: ``Pack_RouteProcessLifeCycle.Result`` —— 见 ``tools/line_rows.py`` 的表头注释。
RESULT_OK = 1
RESULT_NG = 2
RESULT_SKIP = 3
RESULT_TIMEOUT = 4
RESULT_LABEL = {RESULT_OK: "OK", RESULT_NG: "NG", RESULT_SKIP: "跳过", RESULT_TIMEOUT: "超时"}

#: 真实 MES 数据的 ``Pack_RouteProcessLifeCycle.Result`` 实测：499,760 条已完成
#: 记录全是 2，且 ``NGCount`` 全为 0；同一批电池包里既有螺丝 OK 也有 NG。
#: 说明这个字段在当前数据源里表示「工步完成」，不是质量判定。不能再把它硬当
#: 1=OK / 2=NG，否则质量率会永远 0%。
LIFECYCLE_COMPLETED_OK = 2

#: 质量率的优先数据源：业务表里的最终判定。同一颗螺丝/同一道胶可能重试多次，
#: 所以按 ``keys`` 取**末次**记录，不能把历史失败尝试算成整包 NG。
#: ``result_kind``：
#:   bit             -> 1 OK / 0 NG
#:   int_1ok_2ng     -> 1 OK / 2 NG / 0 未判定
#:   int_1ok_0ng     -> 1 OK / 0 NG
#:   text            -> OK/合格/TRUE/1 为 OK，NG/不合格/FALSE/2 为 NG
QUALITY_SOURCES: tuple[dict[str, Any], ...] = (
    {
        "table": "Pack_BatteryScrew",
        "time": "FinishTime",
        "result": "Result",
        "keys": ("BatteryPackCode", "TightenPositionId"),
        "result_kind": "bit",
        "label": "Pack_BatteryScrew.Result（同一拧紧点取末次）",
    },
    {
        "table": "Pack_GlueData",
        "time": "GlueEndTime",
        "result": "Result",
        "keys": ("BatteryPackCode", "Position"),
        "result_kind": "int_1ok_0ng",
        "label": "Pack_GlueData.Result（同一胶道取末次）",
    },
    {
        "table": "Pack_BatteryCamera",
        "time": "CreateTime",
        "result": "Result",
        "keys": ("BatteryPackCode", "Position"),
        "result_kind": "int_1ok_2ng",
        "label": "Pack_BatteryCamera.Result（同一视角取末次）",
    },
    {
        "table": "Pack_TestEOL",
        "time": "EndTime",
        "result": "TestResult",
        "keys": ("BatteryPackCode",),
        "result_kind": "text",
        "label": "Pack_TestEOL.TestResult（整包取末次）",
    },
    {
        "table": "Pack_TestBoxAir",
        "time": "EndTime",
        "result": "TestResult",
        "keys": ("BatteryPackCode",),
        "result_kind": "text",
        "label": "Pack_TestBoxAir.TestResult（整包取末次）",
    },
    {
        "table": "Pack_TestProcessInsulate",
        "time": "EndTime",
        "result": "TestResult",
        "keys": ("BatteryPackCode",),
        "result_kind": "text",
        "label": "Pack_TestProcessInsulate.TestResult（整包取末次）",
    },
    {
        "table": "Pack_TestSoftFlashing",
        "time": "EndTime",
        "result": "TestResult",
        "keys": ("BatteryPackCode",),
        "result_kind": "text",
        "label": "Pack_TestSoftFlashing.TestResult（整包取末次）",
    },
    {
        "table": "Pack_BatteryWeigh",
        "time": "CreateTime",
        "result": "MesResult",
        "keys": ("BatteryPackCode",),
        "result_kind": "text",
        "label": "Pack_BatteryWeigh.MesResult（整包取末次）",
    },
    {
        "table": "Pack_PoleAddressing",
        "time": "CreateTime",
        "result": "MesResult",
        "keys": ("BatteryPackCode",),
        "result_kind": "text",
        "label": "Pack_PoleAddressing.MesResult（整包取末次）",
    },
    {
        "table": "Pack_PoleCleaning",
        "time": "CreateTime",
        "result": "MesResult",
        "keys": ("BatteryPackCode",),
        "result_kind": "text",
        "label": "Pack_PoleCleaning.MesResult（整包取末次）",
    },
    {
        "table": "Pack_AppearanceTesting",
        "time": "CreateTime",
        "result": "Result",
        "keys": ("BatteryPackCode",),
        "result_kind": "text",
        "label": "Pack_AppearanceTesting.Result（整包取末次）",
    },
    {
        "table": "Pack_WaterCleaningData",
        "time": "CreateTime",
        "result": "CleanResult",
        "keys": ("BatteryPackCode",),
        "result_kind": "text",
        "label": "Pack_WaterCleaningData.CleanResult（整包取末次）",
    },
    {
        "table": "Pack_WeldingTest",
        "time": "CreateTime",
        "result": "Result",
        "keys": ("BatteryPackCode", "Position"),
        "result_kind": "int_1ok_2ng",
        "label": "Pack_WeldingTest.Result（同一焊点取末次）",
    },
)

#: 短于 60 s 的停机是采样噪声（换刀、清料），不计入统计但计数留痕。
FLOOR_SEC = 60.0
#: 循环间隔推断时，超过中位循环的这么多倍就认为「读数缺失」，不再当成停机。
CYCLE_CAP = 10.0
#: 返回给前端的事件明细上限（总量仍按全窗口统计）。
MAX_EVENTS = 400

#: 理想节拍：取近 30 天、按整包汇总后的工位循环时间 p5。
#: 直接对生命周期明细行取 p5 会被 0 秒的扫码/出站行拉到接近 0，必须先把
#: 同一 BatteryPackCode 的各工步 CycleSeconds 汇总成「一包在该工位的总循环」。
IDEAL_CYCLE_DAYS = 30
IDEAL_CYCLE_MIN_PACKS = 30
#: 低于这个值的 p5 多半是「只统计了下线/扫码」这类短工位，回退配置节拍。
IDEAL_CYCLE_MIN_SEC = 30.0

_CACHE: dict[tuple[str, str, str, float], tuple[float, dict[str, Any]]] = {}
_CACHE_TTL = 60.0
_CACHE_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# 基础工具                                                                     #
# --------------------------------------------------------------------------- #
def _sql_time(value: dt.datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _num(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _round(value: Any, digits: int = 4) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return round(number, digits)


def _clamp01(value: float | None) -> float | None:
    if value is None:
        return None
    return max(0.0, min(1.0, value))


def duration_text(sec: float | None) -> str:
    if sec is None:
        return "—"
    if sec < 60:
        return f"{sec:.0f} s"
    if sec < 3600:
        return f"{sec / 60:.1f} min"
    return f"{sec / 3600:.2f} h"


def _public_events(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """去掉内部字段（``_idle`` / ``_start`` 等）后再给前端。"""
    return [
        {key: value for key, value in item.items() if not key.startswith("_")}
        for item in payload["events"][:MAX_EVENTS]
    ]


def _bucket(sec: float) -> tuple[str, str]:
    for floor, code, label in BUCKETS:
        if sec >= floor:
            return code, label
    return BUCKETS[-1][1], BUCKETS[-1][2]


def _alarm_loss(code: str) -> int:
    key = str(code or "").upper()
    if key in ALARM_LOSS:
        return ALARM_LOSS[key]
    for prefix, loss in ALARM_LOSS_PREFIX:
        if key.startswith(prefix):
            return loss
    return 2


def _loss_name(no: int) -> str:
    for item_no, name, _ in LOSS_DEFS:
        if item_no == no:
            return name
    return "其他损失"


def _kit() -> Any:
    if not data_service.available():
        raise ApiError(ErrorCode.STORE_UNAVAILABLE, "数据库不可用", hint="检查 config/db_config.json")
    return data_service.kernel()


def _query(sql: str, limit: int = 20000) -> list[dict[str, Any]]:
    result = _kit().query(sql, max_rows=limit)
    if not result.ok:
        raise ApiError(ErrorCode.INTERNAL, "OEE 取数失败", detail=result.message)
    return result.as_dicts()


def _quantile(values: list[float], q: float) -> float | None:
    """线性插值分位数（与 ``PERCENTILE_CONT`` 同口径）。"""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = max(0.0, min(1.0, q)) * (len(ordered) - 1)
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    fraction = pos - low
    return ordered[low] * (1.0 - fraction) + ordered[high] * fraction


def _ideal_cycle(device_id: str, window: dict[str, Any]) -> dict[str, Any] | None:
    """近 30 天、按整包汇总的工位循环 p5，作为性能率的实测理想节拍。

    为什么按包汇总：``CycleSeconds`` 是**工步**耗时；直接对明细取 p5 会被
    「扫码进站 / 完成出站」这类 0 秒行拉到 0。把同一 ``BatteryPackCode`` 在
    该工位的各工步耗时相加，才是一包在该工位的总循环，再取 p5 才是
    「最快可持续节拍」的稳健估计。
    """
    try:
        stop = dt.datetime.strptime(str(window["stop"]), "%Y-%m-%d %H:%M:%S")
    except (KeyError, TypeError, ValueError):
        return None
    start = stop - dt.timedelta(days=IDEAL_CYCLE_DAYS)
    sql = (
        "WITH per_pack AS ("
        " SELECT BatteryPackCode, SUM(CAST(CycleSeconds AS float)) AS cycle_sec"
        " FROM Pack_RouteProcessLifeCycle"
        f" WHERE IsDeleted = 0 AND StationCode = '{device_id}'"
        f" AND EndTime >= '{_sql_time(start)}' AND EndTime <= '{_sql_time(stop)}'"
        # 只取叶子工步；父工步会把子工步 CycleSeconds 重复加进来（实测 P5
        # 会从 223s 抬到 620s）。plan_service 的工位节拍同样用 StepLevel=0。
        " AND StepLevel = 0"
        " AND CycleSeconds IS NOT NULL AND CycleSeconds > 0"
        " GROUP BY BatteryPackCode"
        ") SELECT cycle_sec FROM per_pack"
    )
    try:
        rows = _query(sql, limit=20000)
    except ApiError:
        return None
    values = [value for value in (_num(row.get("cycle_sec")) for row in rows) if value > 0]
    if len(values) < IDEAL_CYCLE_MIN_PACKS:
        return None
    p5 = _quantile(values, 0.05)
    if p5 is None or p5 < IDEAL_CYCLE_MIN_SEC:
        return None
    return {
        "seconds": round(p5, 2),
        "samples": len(values),
        "start": _sql_time(start),
        "stop": _sql_time(stop),
        "days": IDEAL_CYCLE_DAYS,
        "method": "30d_p5_per_pack",
    }


# --------------------------------------------------------------------------- #
# 班次                                                                         #
# --------------------------------------------------------------------------- #
def _line() -> dict[str, Any]:
    return device_map.line()


def _shifts() -> list[dict[str, Any]]:
    return list(_line().get("shifts") or [])


def _shift_of(moment: dt.datetime) -> dict[str, Any]:
    """按 ``dayAnchorHour`` 折算到「生产日」的第几分钟，再落班次。"""
    anchor = _int(_line().get("dayAnchorHour"), 8)
    minutes = ((moment.hour - anchor) % 24) * 60 + moment.minute
    for shift in _shifts():
        if _int(shift.get("startMinute")) <= minutes < _int(shift.get("endMinute")):
            return shift
    return (_shifts() or [{"code": "", "name": "未分班", "startMinute": 0, "endMinute": 1440}])[0]


def _shift_split(start: dt.datetime, end: dt.datetime) -> list[dict[str, Any]]:
    """把一个区间按班次切开，返回 ``[{shift, label, sec}]``。"""
    out: list[dict[str, Any]] = []
    cursor = start
    guard = 0
    while cursor < end and guard < 400:
        guard += 1
        shift = _shift_of(cursor)
        anchor = _int(_line().get("dayAnchorHour"), 8)
        base = (cursor - dt.timedelta(hours=anchor)).replace(hour=0, minute=0, second=0, microsecond=0)
        base = base + dt.timedelta(hours=anchor)
        boundary = base + dt.timedelta(minutes=_int(shift.get("endMinute"), 1440))
        if boundary <= cursor:
            boundary = cursor + dt.timedelta(minutes=1)
        stop_at = min(boundary, end)
        sec = (stop_at - cursor).total_seconds()
        if sec > 0:
            code = str(shift.get("code") or "")
            for row in out:
                if row["shift"] == code:
                    row["sec"] = round(row["sec"] + sec, 1)
                    break
            else:
                out.append({"shift": code, "label": str(shift.get("name") or code), "sec": round(sec, 1)})
        cursor = stop_at
    return out


# --------------------------------------------------------------------------- #
# 窗口与设备                                                                   #
# --------------------------------------------------------------------------- #
def _window(start: str = "", stop: str = "", default: str = "-7d") -> dict[str, Any]:
    begin, end = ts_source.resolve_window(start=start, stop=stop, default=default)
    seconds = max(0.0, (end - begin).total_seconds())
    return {
        "begin": begin,
        "end": end,
        "sec": seconds,
        "hours": round(seconds / 3600.0, 3),
        "start": _sql_time(begin),
        "stop": _sql_time(end),
        "days": round(seconds / 86400.0, 2),
    }


def _default_device() -> str:
    """默认看产线里工序记录最完整的工位。

    旧实现读 ``mock_line_config`` 的 ``bottleneck_station``，再回退到设备列表
    最后一项；真实数据换线后，列表最后一项可能是只有几条记录的下线站，OEE
    会算出「0 次停机」。这里优先选点位目录里带 ``CycleSeconds``（工序循环）
    且行数最多的工位，保证默认视图有足够的工序节拍。
    """
    cycle_devices = [
        item
        for item in device_map.devices()
        if any(
            str(point.get("table")) == "Pack_RouteProcessLifeCycle"
            and str(point.get("column")) == "CycleSeconds"
            for point in item.get("points") or []
        )
    ]
    if cycle_devices:
        best = max(cycle_devices, key=lambda item: int(item.get("rowCount") or 0))
        return str(best.get("deviceId"))

    try:
        path = device_map.MAP_PATH.parent / "mock_line_config.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        # mock_line_config 里 bottleneck_station 在 takt 块下；顶层是旧口径。
        bottleneck = str(
            (payload.get("takt") or {}).get("bottleneck_station")
            or payload.get("bottleneck_station")
            or ""
        ).strip()
        if bottleneck and device_map.device(bottleneck):
            return bottleneck
    except (OSError, ValueError):
        pass
    devices = device_map.devices()
    if devices:
        return str(devices[-1].get("deviceId"))
    raise ApiError(ErrorCode.NOT_FOUND, "没有任何设备点位配置", hint="先跑 tools/gen_device_point_map.py")


def _resolve_device(device: str) -> dict[str, Any]:
    needle = str(device or "").strip()
    if not needle or needle.lower() in ("auto", "line", "all"):
        return device_map.require_device(_default_device())
    return device_map.require_device(needle)


def _last_process(device_id: str, window: dict[str, Any]) -> dict[str, Any]:
    """该工位在窗口内最靠后的工序。

    返回 ``{name, order}``。**过滤时刻用 ``ProcessOrder`` 而不是 ``ProcessName``**：
    ``ProcessName`` 是 ``varchar``（非 UTF-8 排序规则），中文等值比较会静默
    失配（实测返回 0 行），而整数没有这个问题。
    """
    sql_base = (
        "SELECT TOP 1 ProcessName, ProcessOrder FROM Pack_RouteProcessLifeCycle "
        f"WHERE IsDeleted = 0 AND StationCode = '{device_id}' "
    )
    rows = _query(
        sql_base
        + f"AND EndTime >= '{window['start']}' AND EndTime <= '{window['stop']}' "
        "ORDER BY ProcessOrder DESC",
        limit=1,
    )
    if not rows:
        rows = _query(sql_base + "ORDER BY ProcessOrder DESC", limit=1)
    if not rows:
        return {"name": "", "order": None}
    return {"name": str(rows[0].get("ProcessName") or ""), "order": rows[0].get("ProcessOrder")}


# --------------------------------------------------------------------------- #
# 产量与质量                                                                   #
# --------------------------------------------------------------------------- #
def _production(device_id: str, step: dict[str, Any], window: dict[str, Any]) -> dict[str, Any]:
    where = (
        "IsDeleted = 0 "
        f"AND StationCode = '{device_id}' "
        f"AND EndTime >= '{window['start']}' AND EndTime <= '{window['stop']}'"
    )
    if step.get("order") is not None:
        where += f" AND ProcessOrder = {_int(step['order'])}"

    groups = _query(
        "SELECT Result, COUNT(*) AS n, COUNT(DISTINCT BatteryPackCode) AS packs, "
        "SUM(ISNULL(NGCount, 0)) AS ng FROM Pack_RouteProcessLifeCycle "
        f"WHERE {where} GROUP BY Result"
    )
    counts = {_int(row.get("Result")): row for row in groups}
    output = sum(_int(row.get("n")) for row in groups)
    packs = sum(_int(row.get("packs")) for row in groups)
    good = _int((counts.get(RESULT_OK) or {}).get("n"))
    bad = _int((counts.get(RESULT_NG) or {}).get("n"))
    skip = _int((counts.get(RESULT_SKIP) or {}).get("n"))
    timeout = _int((counts.get(RESULT_TIMEOUT) or {}).get("n"))
    ng_units = sum(_int(row.get("ng")) for row in groups)

    cycle_rows = _query(
        "SELECT TOP 5000 CycleSeconds FROM Pack_RouteProcessLifeCycle "
        f"WHERE {where} AND CycleSeconds IS NOT NULL"
    )
    cycles = [_num(row.get("CycleSeconds")) for row in cycle_rows if _num(row.get("CycleSeconds")) > 0]
    median_cycle = round(statistics.median(cycles), 2) if cycles else None
    total_cycle = round(sum(cycles), 1) if cycles else 0.0

    span = _query(
        "SELECT MIN(StartTime) AS first_at, MAX(EndTime) AS last_at, COUNT(*) AS n "
        "FROM Pack_RouteProcessLifeCycle "
        f"WHERE {where}"
    )
    first_at = span[0].get("first_at") if span else None
    last_at = span[0].get("last_at") if span else None

    return {
        "process": step.get("name") or "",
        "processOrder": step.get("order"),
        "output": output,
        "units": packs,
        "good": good,
        "bad": bad,
        "skip": skip,
        "timeout": timeout,
        "ng_units": ng_units,
        "median_cycle_sec": median_cycle,
        "total_cycle_sec": total_cycle,
        "result_breakdown": [
            {"result": key, "label": RESULT_LABEL.get(key, str(key)), "count": _int((row or {}).get("n"))}
            for key, row in sorted(counts.items())
        ],
        "first_at": ts_source._fmt(first_at),
        "last_at": ts_source._fmt(last_at),
        "quality_source": "lifecycle_result",
        "quality_source_label": "工序 Result 判定",
        "quality_formula": "OK 条数 / 总产出条数",
        "quality_caveat": "跳过（抽样不检）与超时计入产出但不计入 OK",
    }


def _quality_case(result: str, kind: str) -> str:
    """把不同表的判定列统一成 ``1=OK / 0=NG / NULL=未判定``。"""
    if kind == "bit":
        return f"CASE WHEN [{result}] = 1 THEN 1 WHEN [{result}] = 0 THEN 0 ELSE NULL END"
    if kind == "int_1ok_2ng":
        return (
            f"CASE WHEN [{result}] = 1 THEN 1 WHEN [{result}] = 2 THEN 0 "
            "ELSE NULL END"
        )
    if kind == "int_1ok_0ng":
        return f"CASE WHEN [{result}] = 1 THEN 1 WHEN [{result}] = 0 THEN 0 ELSE NULL END"
    normalized = f"UPPER(LTRIM(RTRIM(CAST([{result}] AS nvarchar(20)))))"
    return (
        f"CASE WHEN {normalized} IN ('OK','合格','1','TRUE') THEN 1 "
        f"WHEN {normalized} IN ('NG','不合格','2','FALSE') THEN 0 ELSE NULL END"
    )


def _quality_source_counts(
    spec: dict[str, Any], device_id: str, window: dict[str, Any],
) -> dict[str, Any] | None:
    """按业务表统计「末次判定」的整包质量。

    同一颗螺丝/同一道胶/同一视角可能重试多次，只有**末次**才决定这颗/这道
    是否合格；否则会把返修前的失败尝试算成整包 NG。
    """
    keys = list(spec["keys"])
    key_list = ", ".join(f"[{key}]" for key in keys)
    ok_case = _quality_case(str(spec["result"]), str(spec["result_kind"]))
    sql = (
        "WITH ranked AS ("
        " SELECT BatteryPackCode, "
        f" {ok_case} AS ok_flag, "
        f" ROW_NUMBER() OVER (PARTITION BY {key_list} "
        f" ORDER BY [{spec['time']}] DESC, Id DESC) AS rn "
        f" FROM [{spec['table']}] "
        f" WHERE StationCode = '{device_id}' "
        f" AND [{spec['time']}] >= '{window['start']}' "
        f" AND [{spec['time']}] <= '{window['stop']}'"
        ") "
        "SELECT COUNT(DISTINCT BatteryPackCode) AS packs, "
        "COUNT(DISTINCT CASE WHEN ok_flag = 0 THEN BatteryPackCode END) AS ng_packs, "
        "COUNT(DISTINCT CASE WHEN ok_flag IS NULL THEN BatteryPackCode END) AS unknown_packs, "
        "COUNT(*) AS latest_rows "
        "FROM ranked WHERE rn = 1"
    )
    rows = _query(sql, limit=1)
    if not rows:
        return None
    row = rows[0]
    packs = _int(row.get("packs"))
    if packs <= 0:
        return None
    ng_packs = _int(row.get("ng_packs"))
    unknown_packs = _int(row.get("unknown_packs"))
    return {
        "packs": packs,
        "ng_packs": ng_packs,
        "unknown_packs": unknown_packs,
        "latest_rows": _int(row.get("latest_rows")),
        "label": str(spec.get("label") or spec.get("table") or ""),
    }


def _apply_quality(
    device_id: str, window: dict[str, Any], production: dict[str, Any],
) -> None:
    """用业务表的最终判定覆盖生命周期 ``Result`` 的质量口径。

    实测真实数据的 ``Pack_RouteProcessLifeCycle.Result`` 不区分 OK/NG：
    499,760 条已完成记录全是 2，``NGCount`` 全为 0。继续按 1=OK / 2=NG
    解读会把所有产出算成 NG，质量率恒为 0。优先用业务表末次判定；找不到
    质量表时，如果生命周期只有 2 且 NGCount 全为 0，按「完成即通过」处理。
    """
    output = _int(production.get("output"))
    if output <= 0:
        return

    for spec in QUALITY_SOURCES:
        try:
            counts = _quality_source_counts(spec, device_id, window)
        except ApiError:
            continue
        if not counts:
            continue
        packs = counts["packs"]
        # 质量表只覆盖了不到一半产出，说明不是这个工位的质量源，继续找。
        if packs < output * 0.5:
            continue
        # 未判定比例过高（例如称重表大量 MesResult 为空）时，不能拿它当质量结论。
        if counts["unknown_packs"] / packs > 0.30:
            continue
        bad = min(output, counts["ng_packs"])
        missing = max(0, output - packs)
        # 未判定（例如 MesResult 为空）不能算成 OK；和缺记录一样按未合格处理。
        # 一个包可能既有 NG 又有空判定，避免重复扣减。
        unknown_only = max(0, counts["unknown_packs"] - counts["ng_packs"])
        good = max(0, output - bad - missing - unknown_only)
        production.update(
            {
                "good": good,
                "bad": bad,
                "skip": 0,
                "timeout": 0,
                "quality_source": "business",
                "quality_source_label": counts["label"],
                "quality_formula": "末次合格包数 / 工序产出包数",
                "quality_caveat": (
                    "同一螺丝/胶道/视角重试时只取末次判定；"
                    f"质量表覆盖 {packs} 包，缺记录 {missing} 包、"
                    f"未判定 {counts['unknown_packs']} 包按未合格处理"
                ),
                "result_breakdown": [
                    {"result": RESULT_OK, "label": "OK", "count": good},
                    {"result": RESULT_NG, "label": "NG", "count": bad},
                ],
            }
        )
        return

    counts = {
        _int(item.get("result")): _int(item.get("count"))
        for item in production.get("result_breakdown") or []
    }
    # 真实数据：Result=2 且 NGCount=0；没有 1，也没有失败记录。
    if counts.get(RESULT_OK, 0) == 0 and counts.get(RESULT_NG, 0) > 0 and _int(
        production.get("ng_units")
    ) == 0:
        production.update(
            {
                "good": counts[RESULT_NG],
                "bad": 0,
                "quality_source": "lifecycle_completed",
                "quality_source_label": "生命周期完成状态（Result=2，未区分质量）",
                "quality_formula": "完成条数 / 总产出条数",
                "quality_caveat": "当前数据源的生命周期 Result 不区分 OK/NG，质量率按「完成即通过」估算",
                "result_breakdown": [
                    {"result": RESULT_OK, "label": "OK", "count": counts[RESULT_NG]},
                    {"result": RESULT_NG, "label": "NG", "count": 0},
                ],
            }
        )


# --------------------------------------------------------------------------- #
# 停机事件                                                                     #
# --------------------------------------------------------------------------- #
def _merge(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """同工位停机区间去重叠：一台设备不可能同时停两次。"""
    ordered = sorted(rows, key=lambda row: row["start"])
    merged: list[dict[str, Any]] = []
    deduped = 0
    for row in ordered:
        if merged and row["start"] < merged[-1]["end"]:
            deduped += 1
            if row["end"] > merged[-1]["end"]:
                merged[-1]["end"] = row["end"]
            merged[-1]["merged"] = _int(merged[-1].get("merged")) + 1
            continue
        merged.append(dict(row))
    return merged, deduped


def _mes_downtime(device_id: str, window: dict[str, Any]) -> list[dict[str, Any]]:
    rows = _query(
        "SELECT Id, ZoneCode, AlarmCode, AlarmName, AlarmLevel, StartTime, EndTime "
        "FROM Pack_EquipmentAlarmLog "
        f"WHERE IsDeleted = 0 AND ZoneCode = '{device_id}' "
        f"AND StartTime <= '{window['stop']}' AND EndTime >= '{window['start']}' "
        "ORDER BY StartTime"
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        begin = row.get("StartTime")
        end = row.get("EndTime")
        if not isinstance(begin, dt.datetime) or not isinstance(end, dt.datetime):
            continue
        out.append(
            {
                "start": begin,
                "end": end,
                "code": str(row.get("AlarmCode") or ""),
                "name": str(row.get("AlarmName") or ""),
                "source": "mes",
                "confidence": "high",
                "note": "MES 停机事件流",
                "level": str(row.get("AlarmLevel") or ""),
            }
        )
    return out


def _inferred_downtime(
    device_id: str,
    step: dict[str, Any],
    window: dict[str, Any],
    median_cycle: float | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """按相邻工序完成时刻的空档反推停机（没有 MES 停机流时的兜底）。"""
    where = (
        "IsDeleted = 0 "
        f"AND StationCode = '{device_id}' "
        f"AND EndTime >= '{window['start']}' AND EndTime <= '{window['stop']}'"
    )
    if step.get("order") is not None:
        where += f" AND ProcessOrder = {_int(step['order'])}"
    rows = _query(
        "SELECT StartTime, EndTime FROM Pack_RouteProcessLifeCycle "
        f"WHERE {where} ORDER BY EndTime",
        limit=20000,
    )
    stamps = [row["EndTime"] for row in rows if isinstance(row.get("EndTime"), dt.datetime)]
    base = median_cycle or 60.0
    floor = max(3.0 * base, 180.0)
    cap = base * CYCLE_CAP
    out: list[dict[str, Any]] = []
    capped = 0
    for index in range(1, len(stamps)):
        gap = (stamps[index] - stamps[index - 1]).total_seconds()
        if gap < floor:
            continue
        if gap > cap:
            capped += 1
            gap = cap
        out.append(
            {
                "start": stamps[index - 1],
                "end": stamps[index - 1] + dt.timedelta(seconds=gap),
                "code": "CYCLE_GAP",
                "name": "工序间隔异常",
                "source": "inferred",
                "confidence": "low",
                "note": "由相邻完成时刻的空档推断，非实测停机信号",
            }
        )
    info = {
        "rows": len(stamps),
        "median_cycle_sec": round(base, 2),
        "floor_sec": round(floor, 1),
        "cap_sec": round(cap, 1),
        "capped_by_ratio": capped,
    }
    return out, info


def _event_payload(
    raw: dict[str, Any],
    window: dict[str, Any],
    median_cycle: float | None,
) -> dict[str, Any]:
    read_sec = max(0.0, (raw["end"] - raw["start"]).total_seconds())
    idle_sec = max(0.0, read_sec - (median_cycle or 0.0)) if raw["source"] == "inferred" else read_sec
    ratio = round(read_sec / median_cycle, 2) if median_cycle else None
    code, label = _bucket(idle_sec)
    loss_no = 3 if raw["source"] == "inferred" else _alarm_loss(raw["code"])
    return {
        "startMs": ts_source._ms(raw["start"]) or 0,
        "endMs": ts_source._ms(raw["end"]) or 0,
        "start": raw["start"].strftime("%m-%d %H:%M:%S"),
        "end": raw["end"].strftime("%m-%d %H:%M:%S"),
        "readSec": round(read_sec, 1),
        "idleSec": round(idle_sec, 1),
        "idleText": duration_text(idle_sec),
        "ratioToMedian": ratio,
        "samples": 1,
        "bucket": code,
        "bucketLabel": label,
        "loss": _loss_name(loss_no),
        "counted": code in BUCKET_COUNTED,
        "bucketCounts": code in BUCKET_COUNTED,
        "shift": str(_shift_of(raw["start"]).get("code") or ""),
        "shiftSplit": _shift_split(raw["start"], raw["end"]),
        "reasonCode": raw["code"] or None,
        "reasonLabel": raw["name"] or _loss_name(loss_no),
        "source": raw["source"],
        "confidence": raw["confidence"],
        "note": raw["note"],
        "_lossNo": loss_no,
        "_idle": idle_sec,
        "_start": raw["start"],
        "_end": raw["end"],
    }


# --------------------------------------------------------------------------- #
# 汇总                                                                         #
# --------------------------------------------------------------------------- #
def _prepare(
    device: str = "",
    start: str = "",
    stop: str = "",
    takt: float = 0.0,
    source: str = "auto",
) -> dict[str, Any]:
    meta = _resolve_device(device)
    device_id = str(meta.get("deviceId"))
    window = _window(start, stop)
    manual_takt = _num(takt) > 0
    key = (
        device_id,
        window["start"],
        window["stop"],
        float(takt) if manual_takt else 0.0,
    )
    if source == "auto":
        with _CACHE_LOCK:
            hit = _CACHE.get(key)
        if hit and (time.time() - hit[0]) < _CACHE_TTL:
            return hit[1]

    ideal_cycle = None if manual_takt else _ideal_cycle(device_id, window)
    if manual_takt:
        takt_sec = float(takt)
        takt_source = "manual"
    elif ideal_cycle:
        takt_sec = float(ideal_cycle["seconds"])
        takt_source = "30d_p5"
    else:
        takt_sec = _num(_line().get("taktSeconds"), 720.0)
        takt_source = "config"

    step = _last_process(device_id, window)
    production = _production(device_id, step, window)
    _apply_quality(device_id, window, production)
    median_cycle = production["median_cycle_sec"]

    requested = str(source or "auto").lower()
    mes_rows = _query(
        "SELECT COUNT(*) AS n FROM Pack_EquipmentAlarmLog "
        f"WHERE IsDeleted = 0 AND ZoneCode = '{device_id}' "
        f"AND StartTime <= '{window['stop']}' AND EndTime >= '{window['start']}'",
        limit=1,
    )
    mes_available = _int((mes_rows[0] if mes_rows else {}).get("n")) > 0

    source_fallback: str | None = None
    if requested in ("mes", "inferred"):
        chosen = requested
    else:
        chosen = "mes" if mes_available else "inferred"
        if mes_available:
            source_fallback = None
        else:
            source_fallback = "inferred"

    if chosen == "mes":
        raw_events = _mes_downtime(device_id, window)
        inferred_info: dict[str, Any] = {}
        if not raw_events:
            chosen = "inferred"
            source_fallback = "inferred"
            raw_events, inferred_info = _inferred_downtime(device_id, step, window, median_cycle)
    else:
        raw_events, inferred_info = _inferred_downtime(device_id, step, window, median_cycle)
        source_fallback = "inferred" if not mes_available else None

    merged, deduped = _merge(raw_events)
    payloads = [_event_payload(row, window, median_cycle) for row in merged]
    dropped_zero = sum(1 for item in payloads if item["_idle"] <= 0)
    below_floor = sum(1 for item in payloads if 0 < item["_idle"] < FLOOR_SEC)
    kept = [item for item in payloads if item["_idle"] >= FLOOR_SEC]
    for seq, item in enumerate(sorted(kept, key=lambda row: row["_start"]), start=1):
        item["seq"] = seq

    down_sec = round(sum(item["_idle"] for item in kept), 1)
    window_sec = window["sec"]
    run_sec = round(max(0.0, window_sec - min(down_sec, window_sec)), 1)

    output = production["output"]
    good = production["good"]
    availability = _clamp01(run_sec / window_sec) if window_sec > 0 else None
    performance_raw = (output * takt_sec / run_sec) if run_sec > 0 and output > 0 else None
    performance = _clamp01(performance_raw)
    quality = _clamp01(good / output) if output > 0 else None
    oee = (
        availability * performance * quality
        if availability is not None and performance is not None and quality is not None
        else None
    )

    by_bucket: dict[str, dict[str, Any]] = {}
    by_shift: dict[str, dict[str, Any]] = {}
    for item in kept:
        bucket_row = by_bucket.setdefault(
            item["bucket"], {"code": item["bucket"], "label": item["bucketLabel"], "count": 0, "sec": 0.0}
        )
        bucket_row["count"] += 1
        bucket_row["sec"] = round(bucket_row["sec"] + item["_idle"], 1)
        for part in item["shiftSplit"]:
            shift_row = by_shift.setdefault(
                part["shift"], {"shift": part["shift"], "label": part["label"], "count": 0, "sec": 0.0}
            )
            shift_row["sec"] = round(shift_row["sec"] + part["sec"], 1)
        shift_row = by_shift.setdefault(
            item["shift"], {"shift": item["shift"], "label": item["shift"], "count": 0, "sec": 0.0}
        )
        shift_row["count"] += 1
        if not item["shiftSplit"]:
            shift_row["sec"] = round(shift_row["sec"] + item["_idle"], 1)

    bucket_order = {code: index for index, (_, code, _) in enumerate(BUCKETS)}
    totals_buckets = sorted(by_bucket.values(), key=lambda row: bucket_order.get(row["code"], 99))
    totals_shifts = sorted(by_shift.values(), key=lambda row: row["shift"])

    counted = [item for item in kept if item["counted"]]
    mtbf_count = len(counted)
    mtbf_down = round(sum(item["_idle"] for item in counted), 1)
    mtbf = {
        "ok": mtbf_count > 0,
        "count": mtbf_count,
        "downSec": mtbf_down,
        "runSec": run_sec,
        "windowSec": round(window_sec, 1),
        "mtbfSec": round(run_sec / mtbf_count, 1) if mtbf_count else 0.0,
        "mttrSec": round(mtbf_down / mtbf_count, 1) if mtbf_count else 0.0,
        "mtbfHours": round(run_sec / mtbf_count / 3600.0, 2) if mtbf_count else 0.0,
        "mttrMin": round(mtbf_down / mtbf_count / 60.0, 2) if mtbf_count else 0.0,
        "source": chosen,
        "confidence": "high" if chosen == "mes" else "low",
        "device": device_id,
    }

    basis_sec = median_cycle or takt_sec
    if median_cycle:
        basis_label = "中位循环"
    elif takt_source == "30d_p5":
        basis_label = "30天P5节拍"
    else:
        basis_label = "配置节拍"
    impact = {
        "basis": "median_cycle" if median_cycle else "takt",
        "basisLabel": basis_label,
        "basisSec": round(basis_sec, 2),
        "downSec": down_sec,
        "lostCycles": round(down_sec / basis_sec, 1) if basis_sec > 0 else 0.0,
        "byBucket": [
            {**row, "lostCycles": round(row["sec"] / basis_sec, 1) if basis_sec > 0 else 0.0}
            for row in totals_buckets
        ],
    }

    speed_loss_sec = round(max(0.0, run_sec - output * takt_sec), 1)
    loss_sec: dict[int, float] = {}
    loss_count: dict[int, int] = {}
    for item in kept:
        loss_sec[item["_lossNo"]] = loss_sec.get(item["_lossNo"], 0.0) + item["_idle"]
        loss_count[item["_lossNo"]] = loss_count.get(item["_lossNo"], 0) + 1
    loss_sec[4] = speed_loss_sec
    loss_sec[5] = round(production["bad"] * basis_sec, 1)
    loss_count[5] = production["bad"]
    # 报警表为空时，计划/故障停机是「不知道」，不是「0 s」；推断停机的
    # 小停机也不能说「可归因」。这两个标记必须随来源变化，否则页面会把
    # 工序间隔推断当成实测原因。
    source_is_mes = chosen == "mes"
    quantified_lookup = {
        1: source_is_mes,
        2: source_is_mes,
        3: True,
        4: True,
        5: True,
        6: False,
    }
    attributed_lookup = {
        1: source_is_mes,
        2: source_is_mes,
        3: source_is_mes,
        4: False,
        5: True,
        6: False,
    }
    # 只有「报警源可用」时才把计划/故障损失补 0；源为空时保持 NULL。
    if quantified_lookup[1]:
        loss_sec.setdefault(1, 0.0)
    if quantified_lookup[2]:
        loss_sec.setdefault(2, 0.0)
    if quantified_lookup[3]:
        loss_sec.setdefault(
            3,
            sum(row["sec"] for row in totals_buckets if row["code"] in ("short", "micro")),
        )
    nodes: list[dict[str, Any]] = []
    for no, name, element in LOSS_DEFS:
        sec = loss_sec.get(no) if quantified_lookup[no] else None
        reason = None
        if no in (1, 2) and not source_is_mes:
            reason = "报警源为空，无法区分计划停机与设备故障"
        elif no == 4:
            reason = "能算出差距，但 MES 没有速度设定值，无法归因到具体原因"
        elif no == 6:
            reason = "MES 不记录开机爬坡曲线，无法量化"
        elif no == 5:
            reason = f"NG {production['bad']} 条 × {basis_label} {basis_sec:.1f}s"
        nodes.append(
            {
                "no": no,
                "code": ["plan", "breakdown", "minor", "speed", "quality", "startup"][no - 1],
                "name": name,
                "element": ELEMENT_ID[element],
                "elementName": ELEMENT_NAME[element],
                "quantified": quantified_lookup[no],
                "attributed": attributed_lookup[no],
                "sec": round(sec, 1) if sec is not None else None,
                "hours": round(sec / 3600.0, 2) if sec is not None else None,
                "text": duration_text(sec),
                "count": loss_count.get(no) if quantified_lookup[no] else None,
                "reason": reason,
            }
        )

    groups = []
    for element, label in ELEMENT_NAME.items():
        member = [node for node in nodes if node["element"] == ELEMENT_ID[element]]
        total_sec = round(sum(node["sec"] or 0.0 for node in member), 1)
        groups.append(
            {
                "element": ELEMENT_ID[element],
                "name": label,
                "sec": total_sec,
                "hours": round(total_sec / 3600.0, 2),
                "text": duration_text(total_sec),
                "nodes": member,
            }
        )
    quantified_hours = round(sum(node["sec"] or 0.0 for node in nodes if node["quantified"]) / 3600.0, 2)
    loss_tree = {
        "ok": True,
        "nodes": nodes,
        "groups": groups,
        "quantifiedCount": sum(1 for node in nodes if node["quantified"]),
        "attributedCount": sum(1 for node in nodes if node["attributed"]),
        "quantifiedHours": quantified_hours,
        "coverage": _round((quantified_hours * 3600.0) / window_sec) if window_sec > 0 else None,
        "source": chosen,
        "caveat": "损失按「秒」计量；速度降低 = 运行秒数 − 产量 × 节拍，可能含小停机重叠。",
    }

    prepare = {
        "device": device_id,
        "deviceName": meta.get("deviceName"),
        "process": step.get("name") or "",
        "processOrder": step.get("order"),
        "taktSec": round(takt_sec, 2),
        "taktSource": takt_source,
        "idealCycle": ideal_cycle,
        "medianCycleSec": median_cycle,
        "output": output,
        "good": good,
        "bad": production["bad"],
        "window": {"start": window["start"], "stop": window["stop"], "sec": round(window_sec, 1)},
        "alarmRows": len(raw_events),
        "lifecycleRows": production["output"],
        "inferred": inferred_info,
        "performanceRaw": _round(performance_raw),
    }

    payload = {
        "device": device_id,
        "meta": meta,
        "window": window,
        "takt_sec": takt_sec,
        "takt_source": takt_source,
        "ideal_cycle": ideal_cycle,
        "process": step.get("name") or "",
        "step": step,
        "production": production,
        "availability": availability,
        "performance": performance,
        "performance_raw": performance_raw,
        "quality": quality,
        "oee": oee,
        "run_sec": run_sec,
        "down_sec": down_sec,
        "events": kept,
        "totals_buckets": totals_buckets,
        "totals_shifts": totals_shifts,
        "mtbf": mtbf,
        "impact": impact,
        "loss_tree": loss_tree,
        "source": chosen,
        "source_requested": requested,
        "source_fallback": source_fallback,
        "quality_block": {
            "rawCount": len(payloads),
            "droppedZero": dropped_zero,
            "belowFloor": below_floor,
            "dedupedFrom": deduped,
            "cappedByRatio": _int(inferred_info.get("capped_by_ratio")),
            "windowSec": round(window_sec, 1),
            "ratioNote": "短于 60 s 的停机按采样噪声剔除；停机遇重时按区间合并。",
        },
        "prepare": prepare,
        "sources": {
            "mes": {
                "available": mes_available,
                "rows": len(raw_events) if chosen == "mes" else 0,
                "label": "MES 停机事件流（Pack_EquipmentAlarmLog）",
                "confidence": "high",
                "status": "ready" if mes_available else "missing",
                "reason": "" if mes_available else "窗口内没有该工位的报警记录",
            },
            "cycle": {
                "available": production["output"] > 0,
                "rows": production["output"],
                "label": "工序完成记录（Pack_RouteProcessLifeCycle）",
                "confidence": "medium",
                "status": "ready" if production["output"] else "missing",
                "caveat": "产量按工序完成条数计，不是计数器模次；含返工复投。",
            },
            "counters": {
                "available": False,
                "label": "产量计数器 / 模次",
                "status": "missing",
                "reason": "MES 没有独立的产量计数表",
                "caveat": "性能率因此用手工计数的完成条数近似",
            },
        },
    }

    if source == "auto":
        with _CACHE_LOCK:
            if len(_CACHE) > 64:
                _CACHE.clear()
            _CACHE[key] = (time.time(), payload)
    return payload


# --------------------------------------------------------------------------- #
# 对外：三要素就绪度                                                           #
# --------------------------------------------------------------------------- #
def _gate(payload: dict[str, Any]) -> dict[str, Any]:
    allowed = payload["oee"] is not None
    blockers: list[Any] = []
    if payload["availability"] is None:
        blockers.append("可用率缺数据")
    if payload["performance"] is None:
        blockers.append("性能率缺产量或节拍")
    if payload["quality"] is None:
        blockers.append("质量率缺产出记录")

    measured = sum(
        1
        for key in ("performance", "quality")
        if payload[key] is not None
    )
    if payload["availability"] is not None and payload.get("source") == "mes":
        measured += 1
    proxy_reasons: list[str] = []
    if payload["availability"] is not None and payload.get("source") != "mes":
        proxy_reasons.append("可用率来自工序间隔推断")
    raw_perf = payload.get("performance_raw")
    if raw_perf is not None and raw_perf > 1:
        proxy_reasons.append(f"性能率原始值 {raw_perf * 100:.1f}% 超过 100%，已截断")
    return {
        "value": _round(payload["oee"]) if allowed else None,
        "text": (
            f"OEE {payload['oee'] * 100:.2f} %（可用率 {payload['availability'] * 100:.1f} % × "
            f"性能率 {payload['performance'] * 100:.1f} % × 质量率 {payload['quality'] * 100:.1f} %）"
            if allowed
            else "缺少必要数据，OEE 整值不可输出"
        ),
        "allowed": allowed,
        "proxy": bool(proxy_reasons),
        "proxyReason": "；".join(proxy_reasons),
        "reason": "" if allowed else "；".join(blockers),
        "elementsReady": sum(
            1 for key in ("availability", "performance", "quality") if payload[key] is not None
        ),
        "elementsMeasured": measured,
        "elementsProxied": 3 - measured,
        "elementsTotal": 3,
        "blockers": blockers,
    }


def _elements(payload: dict[str, Any]) -> list[dict[str, Any]]:
    production = payload["production"]
    takt_source = str(payload.get("takt_source") or "config")
    ideal = payload.get("ideal_cycle") or {}
    if takt_source == "30d_p5":
        takt_text = (
            f"理想节拍 {payload['takt_sec']:.1f} s"
            f"（近 {ideal.get('days', IDEAL_CYCLE_DAYS)} 天 P5，{ideal.get('samples', 0)} 包）"
        )
        takt_status = "ready"
        takt_status_text = "实测（30天P5节拍）"
        takt_source_text = "工序完成记录 × 30天P5循环"
        takt_missing: list[str] = []
        takt_unlock: list[str] = []
        takt_caveat = (
            "理想节拍按近 30 天「整包汇总循环时间」的 P5 计算；"
            "直接取明细行 P5 会被扫码/出站 0 秒行拉低"
        )
    elif takt_source == "manual":
        takt_text = f"理想节拍 {payload['takt_sec']:.1f} s（请求参数覆盖）"
        takt_status = "ready"
        takt_status_text = "手动节拍"
        takt_source_text = "工序完成记录 × 手动节拍"
        takt_missing = []
        takt_unlock = []
        takt_caveat = "理想节拍由请求参数 ``takt`` 覆盖，不是自动统计值"
    else:
        takt_text = f"理想节拍 {payload['takt_sec']:.0f} s（conf 配置）"
        takt_status = "partial"
        takt_status_text = "近似（配置节拍）"
        takt_source_text = "工序完成记录 × 配置节拍"
        takt_missing = ["近 30 天循环样本不足，暂用配置节拍"]
        takt_unlock = ["补 ideal_cycle 字段（按工位维护实测最佳循环）"]
        takt_caveat = "理想节拍目前是配置值，不是实测最佳循环"

    raw_performance = payload.get("performance_raw")
    if raw_performance is not None and raw_performance > 1:
        theory = (
            payload["run_sec"] / payload["takt_sec"]
            if payload["takt_sec"] > 0
            else 0
        )
        if takt_source == "30d_p5":
            performance_caveat = (
                f"按 30 天 P5 节拍 {payload['takt_sec']:.1f} s 计算，"
                f"理论产出 {theory:.0f} 包，实际记录 {production['output']} 条，"
                f"原始性能率 {raw_performance * 100:.1f}% 超过 100%，已截断；"
                "产量与运行时间口径仍需核对"
            )
        else:
            performance_caveat = (
                f"原始值 {raw_performance * 100:.1f}% 超过 100%，已截断 —— 说明节拍设小了"
            )
    else:
        performance_caveat = takt_caveat

    return [
        {
            "id": ELEMENT_ID["availability"],
            "name": "可用率 Availability",
            "status": "ready" if payload["availability"] is not None else "blocked",
            "statusText": (
                "阻塞"
                if payload["availability"] is None
                else ("实测" if payload["source"] == "mes" else "推断（工序间隔）")
            ),
            "source": "mes" if payload["source"] == "mes" else "inferred",
            "sourceText": "MES 停机事件流" if payload["source"] == "mes" else "工序间隔推断",
            "value": _round(payload["availability"]) if payload["availability"] is not None else None,
            "proxyValue": None,
            "formula": "1 − 停机秒数 / 日历秒数（24 h 双班）",
            "needs": "设备停机起止时间",
            "have": [
                f"停机事件 {len(payload['events'])} 条 / {payload['down_sec'] / 3600:.2f} h",
                f"日历窗口 {payload['window']['hours']:.1f} h（不含节假日）",
            ],
            "missing": [] if payload["source"] == "mes" else ["MES 停机流的该工位记录（当前用循环间隔推断）"],
            "unlock": [] if payload["source"] == "mes" else ["把 Pack_EquipmentAlarmLog 的 ZoneCode 补齐到该工位"],
            "caveats": ["分母是日历时间，不用「首个到末个读数」的跨度"],
        },
        {
            "id": ELEMENT_ID["performance"],
            "name": "性能率 Performance",
            "status": "blocked" if payload["performance"] is None else takt_status,
            "statusText": "阻塞" if payload["performance"] is None else takt_status_text,
            "source": "mes",
            "sourceText": takt_source_text,
            "value": _round(payload["performance"]) if payload["performance"] is not None else None,
            "proxyValue": None,
            "formula": "产量 × 理想节拍 / 运行秒数",
            "needs": "产量数 + 理想节拍",
            "have": [
                f"产量 {production['output']} 条（{payload['process'] or '—'}）",
                takt_text,
                f"运行 {payload['run_sec'] / 3600:.2f} h",
            ],
            "missing": takt_missing,
            "unlock": takt_unlock,
            "caveats": [performance_caveat],
        },
        {
            "id": ELEMENT_ID["quality"],
            "name": "质量率 Quality",
            "status": "ready" if payload["quality"] is not None else "blocked",
            "statusText": "实测" if payload["quality"] is not None else "阻塞",
            "source": "mes",
            "sourceText": production.get("quality_source_label") or "工序 Result 判定",
            "value": _round(payload["quality"]) if payload["quality"] is not None else None,
            "proxyValue": None,
            "formula": production.get("quality_formula") or "OK 条数 / 总产出条数",
            "needs": "每台的合格判定",
            "have": [
                f"OK {production['good']} / 产出 {production['output']}",
                f"NG {production['bad']} 条，跳过 {production['skip']} 条，超时 {production['timeout']} 条",
            ],
            "missing": [],
            "unlock": [],
            "caveats": [
                production.get("quality_caveat")
                or "跳过（抽样不检）与超时计入产出但不计入 OK"
            ],
        },
    ]


def readiness(
    device: str = "",
    start: str = "",
    stop: str = "",
    with_proxy: bool = True,
) -> dict[str, Any]:
    payload = _prepare(device=device, start=start, stop=stop)
    window = payload["window"]
    production = payload["production"]
    availability = {
        "value": _round(payload["availability"]),
        "runSec": payload["run_sec"],
        "downSec": payload["down_sec"],
        "windowSec": round(window["sec"], 1),
        "expr": f"{payload['run_sec']:.0f}s 运行 / {window['sec']:.0f}s 日历",
        "source": payload["source"],
        "confidence": "high" if payload["source"] == "mes" else "low",
        "note": "分母为 24 h 双班日历时间；停机按区间合并后扣除。",
    }
    ideal = payload.get("ideal_cycle") or {}
    if payload.get("takt_source") == "30d_p5":
        takt_caveat = (
            f"理想节拍取近 {ideal.get('days', IDEAL_CYCLE_DAYS)} 天整包循环 P5 "
            f"{payload['takt_sec']:.1f} s（{ideal.get('samples', 0)} 包），非配置值"
        )
    elif payload.get("takt_source") == "manual":
        takt_caveat = f"理想节拍取请求参数 {payload['takt_sec']:.1f} s"
    else:
        takt_caveat = f"理想节拍取配置值 {payload['takt_sec']:.0f} s，非实测最佳循环"
    caveats = [
        f"产量口径 = 工序完成条数（{payload['process'] or '—'}），不是计数器模次",
        takt_caveat,
        "可用率分母是日历时间，与旧 /api/v1/dashboard 的「开动率」口径不同",
    ]
    if payload["source"] != "mes":
        caveats.append("停机数据由循环间隔推断，±1 个循环的误差")
    if production["bad"]:
        caveats.append(f"窗口内有 {production['bad']} 条 NG，质量率已扣减")
    if payload.get("performance_raw") is not None and payload["performance_raw"] > 1:
        caveats.append(
            f"性能率原始值 {payload['performance_raw'] * 100:.1f}% 超过 100%，已截断；"
            "理论产出与实际记录不一致，需核对运行时间/产量口径"
        )

    stale_warning = None
    last_at = production["last_at"]
    if last_at:
        stale_warning = f"最后一条产出记录：{last_at}"

    return {
        "oee": _gate(payload),
        "elements": _elements(payload),
        "availability": availability,
        "lossTree": payload["loss_tree"],
        "downtime": {
            "source": payload["source"],
            "device": payload["device"],
            "param": None,
            "totals": {
                "count": len(payload["events"]),
                "allCount": payload["quality_block"]["rawCount"],
                "seconds": payload["down_sec"],
                "hours": round(payload["down_sec"] / 3600.0, 3),
                "text": duration_text(payload["down_sec"]),
                "byBucket": payload["totals_buckets"],
                "byShift": payload["totals_shifts"],
            },
            "quality": payload["quality_block"],
            "sources": payload["sources"],
            "events": _public_events(payload),
            "medianCycleSec": production["median_cycle_sec"],
        },
        "window": {
            "start": window["start"],
            "stop": window["stop"],
            "windowSec": round(window["sec"], 1),
            "hours": window["hours"],
        },
        "device": payload["device"],
        "source": payload["source"],
        "caveats": caveats,
        "staleWarning": stale_warning,
        "prepare": payload["prepare"],
        "production": production,
    }


def loss_tree(device: str = "", start: str = "", stop: str = "", takt: float = 0.0) -> dict[str, Any]:
    return _prepare(device=device, start=start, stop=stop, takt=takt)["loss_tree"]


# --------------------------------------------------------------------------- #
# 对外：停机                                                                   #
# --------------------------------------------------------------------------- #
def downtime_events(device: str = "", start: str = "", stop: str = "", source: str = "auto") -> dict[str, Any]:
    payload = _prepare(device=device, start=start, stop=stop, source=source or "auto")
    events = _public_events(payload)
    return {
        "source": payload["source"],
        "sourceRequested": payload["source_requested"],
        "sourceFallback": payload["source_fallback"],
        "device": payload["device"],
        "deviceName": payload["meta"].get("deviceName"),
        "param": None,
        "medianCycleSec": payload["production"]["median_cycle_sec"],
        "events": events,
        "totals": {
            "count": len(payload["events"]),
            "allCount": payload["quality_block"]["rawCount"],
            "seconds": payload["down_sec"],
            "hours": round(payload["down_sec"] / 3600.0, 3),
            "text": duration_text(payload["down_sec"]),
            "byBucket": payload["totals_buckets"],
            "byShift": payload["totals_shifts"],
        },
        "quality": payload["quality_block"],
        "prepare": payload["prepare"],
        "sources": payload["sources"],
        "truncated": len(payload["events"]) > MAX_EVENTS,
        "note": f"明细最多返回 {MAX_EVENTS} 条，统计值按全窗口计算。",
    }


def downtime_summary(device: str = "", start: str = "", stop: str = "", source: str = "auto", takt: float = 0.0) -> dict[str, Any]:
    payload = _prepare(device=device, start=start, stop=stop, takt=takt, source=source or "auto")
    return {
        "source": payload["source"],
        "sourceRequested": payload["source_requested"],
        "sourceFallback": payload["source_fallback"],
        "device": payload["device"],
        "deviceName": payload["meta"].get("deviceName"),
        "param": None,
        "medianCycleSec": payload["production"]["median_cycle_sec"],
        "totals": {
            "count": len(payload["events"]),
            "allCount": payload["quality_block"]["rawCount"],
            "seconds": payload["down_sec"],
            "hours": round(payload["down_sec"] / 3600.0, 3),
            "text": duration_text(payload["down_sec"]),
            "byBucket": payload["totals_buckets"],
            "byShift": payload["totals_shifts"],
        },
        "quality": payload["quality_block"],
        "prepare": payload["prepare"],
        "sources": payload["sources"],
        "mtbf": payload["mtbf"],
        "impact": payload["impact"],
        "lossTree": payload["loss_tree"],
        "window": {
            "start": payload["window"]["start"],
            "stop": payload["window"]["stop"],
            "windowSec": round(payload["window"]["sec"], 1),
            "hours": payload["window"]["hours"],
        },
    }


def downtime_mtbf(device: str = "", start: str = "", stop: str = "", source: str = "auto") -> dict[str, Any]:
    return _prepare(device=device, start=start, stop=stop, source=source or "auto")["mtbf"]


# --------------------------------------------------------------------------- #
# 对外：补数清单与缺口矩阵                                                     #
# --------------------------------------------------------------------------- #
def unlock() -> dict[str, Any]:
    """「补到哪些数据就能出整值」。

    华翔这边三要素都能算，所以这份清单不再是「解锁整值」，而是
    「把口径从近似升级到标准」的待办。
    """
    elements = [
        {
            "id": ELEMENT_ID["availability"],
            "name": "可用率",
            "status": "ready",
            "need": "设备停机起止",
            "missing": [],
            "unlock": [],
        },
        {
            "id": ELEMENT_ID["performance"],
            "name": "性能率",
            "status": "ready",
            "need": "近 30 天 P5 循环节拍",
            "missing": [],
            "unlock": [],
        },
        {
            "id": ELEMENT_ID["quality"],
            "name": "质量率",
            "status": "partial",
            "need": "每台一次性合格判定",
            "missing": ["返工后是否复合的追溯"],
            "unlock": ["按 BatteryPackCode 串起 AttemptNo，取末次判定"],
        },
    ]
    return {
        "oeeAllowed": True,
        "reason": "三要素均有数据来源；性能率已按近 30 天 P5 循环节拍计算，样本不足时回退配置节拍",
        "elements": elements,
        "order": [
            {"step": 1, "name": "按工位计算 30 天 P5 ideal_cycle", "gain": "性能率转为实测口径（已实现）"},
            {"step": 2, "name": "返工末次判定取数", "gain": "质量率去除复投干扰"},
            {"step": 3, "name": "接入产量计数器", "gain": "产量不再依赖工序条数"},
        ],
        "orderNote": "按「对 OEE 数值影响 × 实施成本」排序",
        "note": "长城原版因缺产量计数永久锁死 OEE；华翔用工序完成记录和 30 天 P5 循环节拍替代。",
    }


def gap(kpi: str = "oee") -> dict[str, Any]:
    prepare = _prepare()
    production = prepare["production"]
    ideal = prepare.get("ideal_cycle") or {}
    p5_ready = prepare.get("takt_source") == "30d_p5"
    perf = prepare.get("performance")
    perf_text = f"{perf * 100:.1f} %" if perf is not None else "—"
    takt_reason = (
        f"当前用近 30 天整包循环 P5 {prepare['takt_sec']:.1f} s"
        f"（{ideal.get('samples', 0)} 包），性能率 {perf_text}"
        if p5_ready
        else f"当前用配置节拍 {prepare['takt_sec']:.0f} s，性能率 {perf_text}"
    )
    requirements = [
        {
            "no": 1,
            "cat": "性能",
            "sub": "节拍",
            "name": "按工位维护实测 ideal_cycle",
            "pri": "P0",
            "status": "ready" if p5_ready else "partial",
            "readiness": "已完成" if p5_ready else "进行中",
            "severity": "low" if p5_ready else "medium",
            "reason": takt_reason,
            "action": (
                "已按 BatteryPackCode 汇总 CycleSeconds 并取近 30 天 P5"
                if p5_ready
                else "统计近 30 天 CycleSeconds 的 p5 作为 ideal_cycle"
            ),
            "freq": "月度",
            "channel": "Pack_RouteProcessLifeCycle",
        },
        {
            "no": 2,
            "cat": "质量",
            "sub": "返工",
            "name": "返工复投的末次判定",
            "pri": "P1",
            "status": "partial",
            "readiness": "进行中",
            "severity": "low",
            "reason": f"当前 NG {production['bad']} 条按条数扣减，未按整包去重",
            "action": "按 BatteryPackCode + AttemptNo 取末次 Result",
            "freq": "实时",
            "channel": "Pack_RouteProcessLifeCycle",
        },
        {
            "no": 3,
            "cat": "可用率",
            "sub": "停机",
            "name": "停机原因的标准化编码",
            "pri": "P1",
            "status": "ready",
            "readiness": "已就绪",
            "severity": "low",
            "reason": "AlarmCode 已可映射到六大损失",
            "action": "把 ALARM_LOSS 映射表补进 MES 主数据",
            "freq": "变更时",
            "channel": "Pack_EquipmentAlarmLog",
        },
        {
            "no": 4,
            "cat": "完整性",
            "sub": "报警等级",
            "name": "AlarmLevel 取值清洗",
            "pri": "P2",
            "status": "blocked",
            "readiness": "阻塞",
            "severity": "low",
            "reason": "模拟数据里 AlarmLevel 全部是 '??'，无法按等级过滤",
            "action": "回填 L1/L2/L3 枚举",
            "freq": "一次性",
            "channel": "Pack_EquipmentAlarmLog.AlarmLevel",
        },
    ]
    satisfied = [
        {"no": 1, "name": "停机起止时间", "status": "ready"},
        {"no": 2, "name": "工序合格判定（Result）", "status": "ready"},
        {"no": 3, "name": "整包追溯码（BatteryPackCode）", "status": "ready"},
        {"no": 4, "name": "循环时间（CycleSeconds）", "status": "ready"},
        {"no": 5, "name": "班次日历（dayAnchorHour + shifts）", "status": "ready"},
    ]
    return {
        "kpi": {
            "id": kpi or "oee",
            "label": "OEE 整值",
            "status": "ready",
            "source": "mes",
            "integer_output_allowed": True,
            "integer_output_reason": "产量按工序完成条数计数，可支撑整值输出",
        },
        "requirements": requirements,
        "satisfied": satisfied,
        "unlock": unlock()["order"],
        "blocking_components": {
            "ideal_cycle": "30天P5（已实现，样本不足回退配置）",
            "alarm_level": "枚举未清洗",
        },
    }
