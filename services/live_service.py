# -*- coding: utf-8 -*-
"""产线实时快照 —— 工位 / 设备 / 工序流水 / 事件流。

## 一句话

给「产线实时」与「数据底座 · 工位设备」提供**一次拿全**的快照：12 个工位、
24 台设备、近 N 小时的工序流水与事件，全部来自 ``HSMES_FengMei_SH_MP`` 的
**只读**查询（经 ``skills/_shared/dbkit.py`` 守卫）。

## 双锚时钟：为什么「现在」不等于 NOW()

本库是一个**冻结的确定性 mock**（``docs/sqlserver-mock-setup.md``：
``--seed 20261123 --as-of 2026-11-23``）。``GETDATE()`` 每天都在往前走，但业务表
里最新的一行永远停在 ``2026-11-22 23:54:00``。如果按 ``GETDATE()`` 算「近 5 分钟」，
页面永远空 —— 这不是 bug，是数据本来就没动。

所以本模块引入**双锚时钟**：

* ``anchor = max(五张表各自的最新时刻)``（默认 ``anchor=auto``）；
  窗口是 ``[anchor - N 分钟, anchor]``，**永远取得到数据**；
* ``db_now`` 是数据库真实时钟，``latest_data_at`` 是数据真实最新时刻；
* ``data_lag_seconds = db_now - latest_data_at``，超过 :data:`STALE_AFTER_SECONDS`
  即 ``is_stale=True``，前端**必须**显示「数据锚点 + 落后时长」，不能假装实时。

``anchor=now`` 则用 ``db_now`` 当锚点 —— 真实库上这就是正确行为；在 mock 上它会
返回一屏 0 和 ``is_stale=True``，前端照样要能正常渲染（这也是验收项之一）。

## 口径（与 :mod:`services.dashboard_service` 一致，勿各自发明）

工序 —— ``Pack_RouteProcessLifeCycle``
    取 ``StepLevel=0``（顶层工序）+ ``Status=2``（已完成）+ ``Result<>3``
    （排除「跳过」：跳过行的 ``CycleSeconds`` 是等待时间不是节拍）。
    ``Status`` 1=进行中 / 2=已完成 / 3=已取消；``Result`` 1=OK / 2=NG /
    4=超时 / NULL=进行中；``ExecutionType`` 0=正常 / 1=返修 / 2=复测 / 3=重做。

节拍
    ``CycleSeconds``（秒），AVG 与 P90 都在 Python 侧算。

下线
    ``Pack_BatteryPackInfo.EndTime`` 落在窗口内。**不能用 ``PackStatus=1``** ——
    实测本库 ``PackStatus`` 只有 0/2/3/NULL（156/430/286/33），**没有一行等于 1**，
    拿它当「已下线」会永远是 0。

在制
    ``PackStatus = 0``。全局量，不随时间窗变化。

过站
    ``Pack_StationCrossInfo.InBoundTime`` 只做**计数与最近时刻**。实测 1000 行
    / 1000 个包 = 一包一行，且 ``InBoundTime == OutBoundTime`` 910/910，
    **算不出停留时长**，因此本模块不提供 dwell 指标（``dashboard_service`` 的
    「一包两行」注释与实测不符，以实测为准）。

设备
    ``Pack_EquipmentStatus`` 每台设备取 ``CreateTime`` 最新的一行
    （``ROW_NUMBER() OVER (PARTITION BY EquipmentCode ...)``）作为「当前状态」。
    实测 917 行 / 24 台设备 / 12 个工位，每台设备恰好落在**一个**工位上
    （ST006×5、ST010×4、ST012×3 …），其中 4 台 ``IsOutLine=1``。
    ``IsOutLine`` 才是离线标记；``OnlineMode`` 实测 0..9 均匀分布 + NULL，
    **不是状态枚举**，不展示；``EquipmentStatus`` 列的值等于 ``EquipmentCode``，
    也不是状态枚举。

工位名
    ``Pack_StationParam.StationName`` 实测恒等于 ``StationCode``，
    ``WorkStationName`` 同样；``Pack_StationParam`` 里的 ``ProductNo`` /
    ``WipOrder`` / ``RecipeID`` / ``OprSequenceNo`` 全是 ``MOCK-Pack_S-000xxx``
    占位串，配上 68~92 行/工位的历史噪声。因此**本模块完全不读
    ``Pack_StationParam``** —— 工位清单由「设备表 ∪ 过站表 ∪ 工序表」的
    ``StationCode`` 并集得到，显示名一律用 ``StationCode`` 本身
    （中文工位名在库里不存在，编不出来）。

## 为什么不用 ``core.cache.ttl_cache``

那份缓存是「整函数、无 key 淘汰」的秒级缓存；这里需要的是 1.5 秒的**单飞**
（single-flight）：前端 5 秒轮询、切页面时可能 3 个请求同时进来，必须合并成
一次查询。见 :func:`_cached`。
"""
from __future__ import annotations

import datetime as dt
import re
import threading
import time
from typing import Any, Callable, Iterable, Sequence

from core.api_errors import ApiError, ErrorCode
from services import data_service

__all__ = [
    "WINDOW_MINUTES",
    "DEFAULT_WINDOW_MIN",
    "CACHE_SECONDS",
    "STALE_AFTER_SECONDS",
    "ANCHOR_MODES",
    "PARTS",
    "pct",
    "p90",
    "avg",
    "level_of",
    "normalize_window",
    "normalize_parts",
    "normalize_anchor_mode",
    "anchor_of",
    "window_of",
    "bucket_labels",
    "sections_sql",
    "snapshot",
    "station_detail",
    "cache_clear",
]

# --------------------------------------------------------------------- 常量

#: 允许的时间窗（分钟）。**没有 60/120** —— 实测 24 小时窗口内严格口径只有 65 条
#: 顶层已完成工序（3~10 条/工位），1 小时窗口必然是空的，给出来只会误导。
WINDOW_MINUTES: tuple[int, ...] = (480, 1440, 4320, 10080)
DEFAULT_WINDOW_MIN = 1440

#: 锚点模式：``auto`` = 用数据最新时刻；``now`` = 用数据库真实时钟。
ANCHOR_MODES: tuple[str, ...] = ("auto", "now")

#: 快照可选的段。前端按需取（``/overview`` 的实时带只要 ``kpis``）。
PARTS: tuple[str, ...] = ("kpis", "stations", "series", "events", "devices")
_ALL_PARTS = frozenset(PARTS)

#: 快照微缓存秒数。前端默认 5 秒轮询，1.5 秒足以合并并发请求而不拖慢手动刷新。
CACHE_SECONDS = 1.5

#: 数据落后超过 15 分钟即视为「不新鲜」，前端必须显示锚点与落后时长。
STALE_AFTER_SECONDS = 900

#: 序列固定分多少桶（8h → 20min/桶，24h → 60min，3d → 180min，7d → 420min）。
BUCKETS = 24

#: 工位状态灯的日均工序门槛。实测全库约 33 条/天、12 个工位摊下来单工位
#: 3~10 条/天，所以「正常」起步 3 条/天、「繁忙」起步 10 条/天。门槛按**日均**
#: 表达，8 小时窗口的 1 条和 7 天窗口的 21 条同样是 3 条/天。
SPARSE_STEPS_PER_DAY = 3
BUSY_STEPS_PER_DAY = 10

#: 事件流 / 明细最多返回多少条。
TOP_EVENTS = 60
TOP_RECENT = 50

#: 单次拉取工序流水的行数上限。7 天窗口实测约 250 行，6000 已经很宽松。
SNAPSHOT_ROW_CAP = 6000

#: 工位明细单独取数的行数上限。
DETAIL_ROW_CAP = 2000

PROC = "Pack_RouteProcessLifeCycle"
CROSS = "Pack_StationCrossInfo"
EQUIP = "Pack_EquipmentStatus"
PACK = "Pack_BatteryPackInfo"
CALL = "Pack_ButtonCallRecord"

#: 五个候选锚点（顺序即前端展示顺序）。
ANCHOR_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("process", "LastProcess"),
    ("cross", "LastCross"),
    ("device", "LastDevice"),
    ("pack", "LastPack"),
    ("call", "LastCall"),
)

#: 工位号白名单。**不能用 ``str.isalnum()``**：它对中文也返回 True，
#: 于是「工位一」会被当成合法工位号拼进 SQL。
_CODE_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")


# --------------------------------------------------------------------- 纯函数
# 这些函数不碰数据库，``tests/test_live_service.py`` 直接对它们做边界测试。

def pct(part: Any, whole: Any) -> float | None:
    """百分比（0~100，1 位小数）。分母为 0/None 时返回 ``None`` 而不是 0。

    和 ``dashboard_service.pct`` 同一个理由：良率「0%」与「没有样本算不出」
    在车间是两件事，前端要能分别显示 ``0.0`` 与 ``—``。
    """
    if part is None or whole in (None, 0):
        return None
    try:
        return round(float(part) / float(whole) * 100.0, 1)
    except (TypeError, ValueError):
        return None


def avg(values: Iterable[Any]) -> float | None:
    """算术平均（1 位小数），空集返回 ``None``。"""
    clean = [float(v) for v in values if v is not None]
    if not clean:
        return None
    return round(sum(clean) / len(clean), 1)


def p90(values: Iterable[Any]) -> float | None:
    """P90（1 位小数），空集返回 ``None``。

    用最近秩法而不是插值：节拍是离散的秒数，报一个 723.4 秒的「插值 P90」
    比报真实存在的 720 秒更容易让现场对不上账。
    """
    clean = sorted(float(v) for v in values if v is not None)
    if not clean:
        return None
    if len(clean) == 1:
        return round(clean[0], 1)
    index = int(round(0.9 * (len(clean) - 1)))
    return round(clean[min(index, len(clean) - 1)], 1)


def level_of(steps: Any, *, minutes: int, devices: int = 0, offline: int = 0) -> str:
    """工位状态灯：``offline`` / ``idle`` / ``sparse`` / ``normal`` / ``busy``。

    * 窗口内没有任何工序，且名下设备全部 ``IsOutLine=1`` → ``offline``；
    * 窗口内没有任何工序，但有在线设备 → ``idle``（有设备没活干）；
    * 有工序，但折合日均低于 :data:`SPARSE_STEPS_PER_DAY` → ``sparse``；
    * 折合日均达到 :data:`BUSY_STEPS_PER_DAY` → ``busy``；
    * 其余 → ``normal``。

    门槛按**日均**折算，所以 8 小时窗口的 1 条和 7 天窗口的 21 条同样算「正常」——
    否则换个窗口同一台工位的灯就会变色。
    """
    try:
        count = int(steps or 0)
    except (TypeError, ValueError):
        count = 0
    if count <= 0:
        if devices and offline >= devices:
            return "offline"
        return "idle"
    per_day = count * 1440.0 / max(1, int(minutes or 0))
    if per_day >= BUSY_STEPS_PER_DAY:
        return "busy"
    if per_day >= SPARSE_STEPS_PER_DAY:
        return "normal"
    return "sparse"


def normalize_window(minutes: Any) -> int:
    """把外部传入的 ``window_min`` 吸附到 :data:`WINDOW_MINUTES` 里最近的一档。"""
    try:
        value = int(minutes)
    except (TypeError, ValueError):
        return DEFAULT_WINDOW_MIN
    if value in WINDOW_MINUTES:
        return value
    for allowed in WINDOW_MINUTES:
        if value <= allowed:
            return allowed
    return WINDOW_MINUTES[-1]


def normalize_anchor_mode(mode: Any) -> str:
    text = str(mode or "").strip().lower()
    return text if text in ANCHOR_MODES else "auto"


def normalize_parts(parts: Any) -> frozenset[str]:
    """``"kpis,stations"`` / ``["kpis"]`` / ``None`` → 允许的段集合。"""
    if parts is None or parts == "" or parts == "all":
        return _ALL_PARTS
    if isinstance(parts, str):
        wanted = [item.strip().lower() for item in parts.split(",") if item.strip()]
    else:
        wanted = [str(item).strip().lower() for item in parts]
    picked = {item for item in wanted if item in _ALL_PARTS}
    return frozenset(picked) or _ALL_PARTS


def _as_datetime(value: Any) -> dt.datetime | None:
    if isinstance(value, dt.datetime):
        return value
    if isinstance(value, str) and value:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return dt.datetime.strptime(value[:19], fmt)
            except ValueError:
                continue
    return None


def _ts(value: dt.datetime) -> str:
    """SQL 字面量时间戳。来源是 ``datetime`` 对象，不经过用户输入，无注入面。"""
    return value.strftime("%Y-%m-%d %H:%M:%S")


def anchor_of(
    candidates: dict[str, Any],
    db_now: Any,
    mode: str = "auto",
) -> dict[str, Any]:
    """双锚时钟。``candidates`` 是 ``{key: datetime|None}``，纯函数。

    * ``mode="auto"``：``at = max(candidates)``，``source`` = 那个最大值的 key；
    * ``mode="now"``：``at = db_now``，``source = "now"``；
    * 一个候选都没有（空库）：退回 ``db_now``，``source = "db_now"``。

    ``is_stale`` 只看**数据**落后多久（``db_now - latest_data_at``），不看锚点
    落后多久 —— ``anchor=now`` 时锚点落后是 0，但数据可能停在两天前。
    """
    now_value = _as_datetime(db_now) or dt.datetime.now()
    latest: dt.datetime | None = None
    latest_key = ""
    for key, _column in ANCHOR_CANDIDATES:
        value = _as_datetime(candidates.get(key))
        if value is not None and (latest is None or value > latest):
            latest, latest_key = value, key

    if normalize_anchor_mode(mode) == "now":
        at_value, source = now_value, "now"
    elif latest is not None:
        at_value, source = latest, latest_key
    else:
        at_value, source = now_value, "db_now"

    data_lag = int((now_value - latest).total_seconds()) if latest else None
    return {
        "mode": normalize_anchor_mode(mode),
        "at": _ts(at_value),
        "source": source,
        "db_now": _ts(now_value),
        "latest_data_at": _ts(latest) if latest else None,
        "data_lag_seconds": data_lag,
        "window_lag_seconds": int((now_value - at_value).total_seconds()),
        "is_stale": data_lag is None or data_lag > STALE_AFTER_SECONDS,
        "candidates": [
            {
                "key": key,
                "at": _ts(_as_datetime(candidates.get(key))) if candidates.get(key) else None,
            }
            for key, _column in ANCHOR_CANDIDATES
        ],
    }


def window_of(anchor: dict[str, Any], minutes: int) -> dict[str, Any]:
    """由锚点算出窗口 ``[start, end]``（含两端）与分桶参数。"""
    span = normalize_window(minutes)
    end_value = _as_datetime(anchor.get("at")) or dt.datetime.now()
    start_value = end_value - dt.timedelta(minutes=span)
    bucket_minutes = max(1, span // BUCKETS)
    return {
        "minutes": span,
        "start": _ts(start_value),
        "end": _ts(end_value),
        "buckets": BUCKETS,
        "bucket_minutes": bucket_minutes,
    }


def bucket_labels(start: dt.datetime, minutes: int) -> list[str]:
    """分桶的左端点标签，固定 :data:`BUCKETS` 个（不足的桶照样占位）。"""
    step = max(1, int(minutes) // BUCKETS)
    return [
        (start + dt.timedelta(minutes=step * index)).strftime("%m-%d %H:%M")
        for index in range(BUCKETS)
    ]


# --------------------------------------------------------------------- SQL
# 表名必须带 ``[]``；软删过滤统一走 ``dbkit.soft_delete_filter``，别自己写死。

def _sd(table: str) -> str:
    """业务表的软删条件；日志表（无 ``IsDeleted``）返回 ``1 = 1`` 兜底。"""
    try:
        clause = data_service.kernel().soft_delete_filter(table)
    except ApiError:
        raise
    except Exception:  # noqa: BLE001 - 字典加载失败不该让整页崩
        clause = ""
    return clause or "1 = 1"


def _sql_clocks() -> str:
    """数据库时钟 + 五张表各自的最新时刻 —— 锚点与「新鲜度」的唯一来源。"""
    return f"""
SELECT GETDATE() AS DbNow,
       (SELECT MAX([StartTime]) FROM [{PROC}] WHERE {_sd(PROC)}) AS LastProcess,
       (SELECT MAX([InBoundTime]) FROM [{CROSS}] WHERE {_sd(CROSS)}) AS LastCross,
       (SELECT MAX([CreateTime]) FROM [{EQUIP}] WHERE {_sd(EQUIP)}) AS LastDevice,
       (SELECT MAX([EndTime]) FROM [{PACK}] WHERE {_sd(PACK)} AND [EndTime] IS NOT NULL) AS LastPack,
       (SELECT MAX([CreateTime]) FROM [{CALL}] WHERE {_sd(CALL)}) AS LastCall
""".strip()


#: 工序流水列。只取 9 列 —— 整表 50 列，7 天窗口 250 行也才 2250 个单元格。
_LIFECYCLE_COLUMNS = """,
       [StationCode] AS Station,
       [ProcessCode] AS ProcessCode,
       [ProcessName] AS ProcessName,
       [BatteryPackCode] AS Pack,
       [Result] AS Result,
       [ExecutionType] AS ExecType,
       [AttemptNo] AS AttemptNo,
       [StartTime] AS At,
       [CycleSeconds] AS CycleSeconds"""


def _sql_lifecycle(start: dt.datetime, end: dt.datetime, station: str = "") -> str:
    """窗口内的**顶层已完成工序**（严格口径），按时间倒序。

    ``Result <> 3`` 会连带排除 ``Result IS NULL``（进行中），这与
    ``dashboard_service._sql_stations_cycle`` 的行为一致。
    """
    station_filter = f"\n  AND [StationCode] = '{station}'" if station else ""
    return f"""
SELECT [Id] AS Id{_LIFECYCLE_COLUMNS}
FROM [{PROC}]
WHERE {_sd(PROC)}
  AND [StepLevel] = 0
  AND [Status] = 2
  AND [Result] <> 3
  AND [StartTime] >= '{_ts(start)}'
  AND [StartTime] <= '{_ts(end)}'{station_filter}
ORDER BY [StartTime] DESC
""".strip()


def _sql_cross(start: dt.datetime, end: dt.datetime, station: str = "") -> str:
    """各工位窗口内过站次数 + **历史最近一次过站**（不带窗口条件）。

    ``MAX([InBoundTime])`` 故意不加时间过滤：窗口内没车时仍然要能告诉操作工
    「这个工位最后一次过站是 6 小时前」，这是判断「停线 vs 没干这活」的关键。
    """
    station_filter = f"\n  AND [StationCode] = '{station}'" if station else ""
    return f"""
SELECT [StationCode] AS Station,
       SUM(CASE WHEN [InBoundTime] >= '{_ts(start)}' AND [InBoundTime] <= '{_ts(end)}'
                THEN 1 ELSE 0 END) AS Crossings,
       MAX([InBoundTime]) AS LastAt,
       MIN([InBoundTime]) AS FirstAt
FROM [{CROSS}]
WHERE {_sd(CROSS)}{station_filter}
GROUP BY [StationCode]
""".strip()


def _sql_devices() -> str:
    """每台设备的**当前状态**：各自 ``CreateTime`` 最新的一行。

    这是本仓库第一次用窗口函数取「最新状态」—— ``Pack_EquipmentStatus`` 是
    状态变更流水，直接 ``SELECT`` 会得到同一台设备的十几条历史。
    """
    return f"""
SELECT t.[EquipmentCode] AS Code,
       t.[StationCode] AS Station,
       t.[WorkStationName] AS WorkStation,
       t.[IsOutLine] AS OutLine,
       t.[IsAuto] AS Auto,
       t.[IsMesControl] AS MesControl,
       t.[EquipmentModel] AS Model,
       t.[CreateTime] AS At
FROM (
    SELECT [EquipmentCode], [StationCode], [WorkStationName], [IsOutLine],
           [IsAuto], [IsMesControl], [EquipmentModel], [CreateTime],
           ROW_NUMBER() OVER (PARTITION BY [EquipmentCode] ORDER BY [CreateTime] DESC) AS rn
    FROM [{EQUIP}]
    WHERE {_sd(EQUIP)}
) t
WHERE t.rn = 1
ORDER BY t.[EquipmentCode]
""".strip()


def _sql_packs(start: dt.datetime, end: dt.datetime) -> str:
    """包级 KPI：窗口内下线 / 全局在制 / 全局返修上线 / 全局 NG。"""
    return f"""
SELECT
    (SELECT COUNT(DISTINCT [BatteryPackCode]) FROM [{PACK}]
      WHERE {_sd(PACK)} AND [EndTime] IS NOT NULL
        AND [EndTime] >= '{_ts(start)}' AND [EndTime] <= '{_ts(end)}') AS DonePacks,
    (SELECT COUNT(*) FROM [{PACK}] WHERE {_sd(PACK)} AND [PackStatus] = 0) AS WipPacks,
    (SELECT COUNT(*) FROM [{PACK}] WHERE {_sd(PACK)} AND [PackStatus] = 3) AS ReworkPacks,
    (SELECT COUNT(*) FROM [{PACK}] WHERE {_sd(PACK)} AND [PackStatus] = 2) AS NgPacks
""".strip()


def _sql_calls(start: dt.datetime, end: dt.datetime, station: str = "") -> str:
    """窗口内的按钮呼叫（``CallType`` 1..8，NULL 也算一条，前端显示「未分类」）。"""
    station_filter = f"\n  AND [StationCode] = '{station}'" if station else ""
    return f"""
SELECT TOP {TOP_EVENTS} [StationCode] AS Station,
       [CallType] AS CallType,
       [ButtonType] AS ButtonType,
       [ButtonTimes] AS ButtonTimes,
       [CreateTime] AS At,
       [CreaterName] AS Caller
FROM [{CALL}]
WHERE {_sd(CALL)}
  AND [CreateTime] >= '{_ts(start)}'
  AND [CreateTime] <= '{_ts(end)}'{station_filter}
ORDER BY [CreateTime] DESC
""".strip()


def sections_sql(
    start: dt.datetime,
    end: dt.datetime,
    *,
    station: str = "",
) -> dict[str, str]:
    """把一次取数需要的全部 SQL 一次算出来（也供测试逐条过只读守卫）。"""
    return {
        "clocks": _sql_clocks(),
        "lifecycle": _sql_lifecycle(start, end, station),
        "cross": _sql_cross(start, end, station),
        "devices": _sql_devices(),
        "packs": _sql_packs(start, end),
        "calls": _sql_calls(start, end, station),
    }


# --------------------------------------------------------------------- 执行

def _fetch(
    key: str,
    sql: str,
    *,
    max_rows: int,
    degraded: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """执行一段；失败只记账不抛（单段降级，整页仍可看）。"""
    try:
        _kit, result, _check = data_service.raw_query(sql, max_rows=max_rows)
    except ApiError as exc:
        degraded.append(
            {
                "section": key,
                "code": exc.code,
                "message": exc.message,
                "hint": exc.hint,
            }
        )
        return []
    return result.as_dicts()


def _fetch_one(
    key: str,
    sql: str,
    *,
    degraded: list[dict[str, Any]],
    fatal: bool = False,
) -> dict[str, Any]:
    """执行「单行」查询。``fatal=True`` 时失败直接抛 503（锚点取不到就无从谈起）。"""
    try:
        _kit, result, _check = data_service.raw_query(sql, max_rows=1)
    except ApiError as exc:
        degraded.append(
            {"section": key, "code": exc.code, "message": exc.message, "hint": exc.hint}
        )
        if fatal:
            raise ApiError(
                ErrorCode.STORE_UNAVAILABLE,
                "数据库不可用，产线实时无法取数",
                hint="检查 /api/v1/data/health 与 config/db_config.json 的口令",
                detail=exc.message,
            ) from exc
        return {}
    rows = result.as_dicts()
    return rows[0] if rows else {}


def _num(row: dict[str, Any] | None, key: str) -> Any:
    if not row:
        return None
    return row.get(key)


def _float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _bool(value: Any) -> bool | None:
    """``IsOutLine`` / ``IsAuto`` 在库里是 ``bit``，也可能是 ``NULL``（未采集）。"""
    if value is None:
        return None
    return bool(value)


def _age(anchor_at: Any, value: Any) -> int | None:
    """``value`` 距锚点多少秒（正数 = 早于锚点）。"""
    left = _as_datetime(anchor_at)
    right = _as_datetime(value)
    if left is None or right is None:
        return None
    return int((left - right).total_seconds())


# --------------------------------------------------------------------- 聚合

def _collect(rows: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """把工序流水按工位聚合，同时保留每道工序的小计。"""
    stations: dict[str, dict[str, Any]] = {}
    for row in rows:
        code = row.get("Station") or row.get("StationCode")
        if not code:
            continue
        bucket = stations.setdefault(
            code,
            {
                "steps": 0,
                "ng": 0,
                "packs": set(),
                "cycles": [],
                "processes": {},
                "last": None,
            },
        )
        bucket["steps"] += 1
        is_ng = _int(row.get("Result")) == 2
        if is_ng:
            bucket["ng"] += 1
        pack = row.get("Pack")
        if pack:
            bucket["packs"].add(pack)
        cycle = _float(row.get("CycleSeconds"))
        if cycle is not None:
            bucket["cycles"].append(cycle)

        process_code = row.get("ProcessCode")
        if process_code:
            process = bucket["processes"].setdefault(
                process_code,
                {
                    "code": process_code,
                    "name": row.get("ProcessName"),
                    "steps": 0,
                    "ng": 0,
                    "cycles": [],
                },
            )
            process["steps"] += 1
            if is_ng:
                process["ng"] += 1
            if cycle is not None:
                process["cycles"].append(cycle)

        at_value = _as_datetime(row.get("At"))
        if at_value and (bucket["last"] is None or at_value > bucket["last"]):
            bucket["last"] = at_value
    return stations


def _process_list(bucket: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not bucket:
        return []
    items = []
    for process in bucket["processes"].values():
        items.append(
            {
                "code": process["code"],
                "name": process["name"],
                "steps": process["steps"],
                "ng": process["ng"],
                "ng_rate": pct(process["ng"], process["steps"]),
                "avg_cycle_s": avg(process["cycles"]),
            }
        )
    items.sort(key=lambda item: (-item["steps"], item["code"]))
    return items


def _series(rows: Sequence[dict[str, Any]], window: dict[str, Any]) -> dict[str, Any]:
    """按 ``bucket_minutes`` 分桶的工序量 / NG 数 / 平均节拍。"""
    start_value = _as_datetime(window["start"]) or dt.datetime.now()
    minutes = int(window["minutes"])
    bucket_minutes = int(window["bucket_minutes"])
    steps = [0] * BUCKETS
    ng = [0] * BUCKETS
    cycles: list[list[float]] = [[] for _ in range(BUCKETS)]

    for row in rows:
        at_value = _as_datetime(row.get("At"))
        if at_value is None:
            continue
        offset = int((at_value - start_value).total_seconds() // (bucket_minutes * 60))
        index = min(max(offset, 0), BUCKETS - 1)
        steps[index] += 1
        if _int(row.get("Result")) == 2:
            ng[index] += 1
        cycle = _float(row.get("CycleSeconds"))
        if cycle is not None:
            cycles[index].append(cycle)

    return {
        "labels": bucket_labels(start_value, minutes),
        "steps": steps,
        "ng": ng,
        "avg_cycle_s": [avg(values) for values in cycles],
    }


def _station_row(
    code: str,
    bucket: dict[str, Any] | None,
    cross: dict[str, Any] | None,
    *,
    window: dict[str, Any],
    anchor: dict[str, Any],
    device_stats: dict[str, dict[str, int]],
) -> dict[str, Any]:
    """一个工位的展示行。没有数据也照样出一行 —— 空工位本身是信息。"""
    steps = int(bucket["steps"]) if bucket else 0
    ng = int(bucket["ng"]) if bucket else 0
    stats = device_stats.get(code) or {}
    devices = int(stats.get("devices", 0))
    offline = int(stats.get("offline", 0))
    last_step = bucket["last"] if bucket else None
    last_cross = _as_datetime(_num(cross, "LastAt"))
    last_activity = max(
        [value for value in (last_step, last_cross) if value is not None],
        default=None,
    )
    return {
        "code": code,
        "name": code,
        "devices": devices,
        "devices_offline": offline,
        "devices_auto": int(stats.get("auto", 0)),
        "steps": steps,
        "ng": ng,
        "ng_rate": pct(ng, steps),
        "packs": len(bucket["packs"]) if bucket else 0,
        "processes": len(bucket["processes"]) if bucket else 0,
        "avg_cycle_s": avg(bucket["cycles"]) if bucket else None,
        "p90_cycle_s": p90(bucket["cycles"]) if bucket else None,
        "crossings": _int(_num(cross, "Crossings")) or 0,
        "last_step_at": _ts(last_step) if last_step else None,
        "last_cross_at": _ts(last_cross) if last_cross else None,
        "last_step_age_s": _age(anchor.get("at"), last_step) if last_step else None,
        "last_cross_age_s": _age(anchor.get("at"), last_cross) if last_cross else None,
        "idle_minutes": (
            round(_age(anchor.get("at"), last_activity) / 60.0, 0)
            if last_activity is not None
            else None
        ),
        "level": level_of(steps, minutes=window["minutes"], devices=devices, offline=offline),
    }


def _device_row(row: dict[str, Any], anchor_at: Any) -> dict[str, Any]:
    outline = _bool(row.get("OutLine"))
    state = "unknown" if outline is None else ("offline" if outline else "online")
    at_value = _as_datetime(row.get("At"))
    return {
        "code": row.get("Code"),
        "station": row.get("Station"),
        "work_station": row.get("WorkStation"),
        "outline": outline,
        "auto": _bool(row.get("Auto")),
        "mes_control": _bool(row.get("MesControl")),
        "model": _int(row.get("Model")),
        "at": _ts(at_value) if at_value else None,
        "age_s": _age(anchor_at, at_value),
        "state": state,
    }


def _device_stats(devices: Sequence[dict[str, Any]]) -> dict[str, dict[str, int]]:
    stats: dict[str, dict[str, int]] = {}
    for device in devices:
        station = device.get("station")
        if not station:
            continue
        slot = stats.setdefault(station, {"devices": 0, "offline": 0, "auto": 0})
        slot["devices"] += 1
        if device.get("outline") is True:
            slot["offline"] += 1
        if device.get("auto") is True:
            slot["auto"] += 1
    return stats


def _events(
    rows: Sequence[dict[str, Any]],
    calls: Sequence[dict[str, Any]],
    *,
    limit: int = TOP_EVENTS,
) -> list[dict[str, Any]]:
    """工序完成 + 按钮呼叫合并成一条按时间倒序的事件流。

    工序在前（同一秒时优先展示真正干了活的），因此排序键用 ``(at, kind)`` 的
    反向：``kind='process'`` 排前。
    """
    items: list[dict[str, Any]] = []
    for row in rows:
        items.append(
            {
                "kind": "process",
                "at": _num(row, "At"),
                "station": row.get("Station"),
                "pack": row.get("Pack"),
                "code": row.get("ProcessCode"),
                "name": row.get("ProcessName"),
                "result": _int(row.get("Result")),
                "cycle_s": _int(row.get("CycleSeconds")),
                "exec": _int(row.get("ExecType")),
                "attempt": _int(row.get("AttemptNo")),
                "call_type": None,
                "caller": None,
            }
        )
    for row in calls:
        items.append(
            {
                "kind": "call",
                "at": _num(row, "At"),
                "station": row.get("Station"),
                "pack": None,
                "code": None,
                "name": None,
                "result": None,
                "cycle_s": None,
                "exec": None,
                "attempt": None,
                "call_type": _int(row.get("CallType")),
                "caller": row.get("Caller"),
            }
        )
    items.sort(
        key=lambda item: (
            _as_datetime(item["at"]) or dt.datetime.min,
            1 if item["kind"] == "process" else 0,
        ),
        reverse=True,
    )
    for item in items:
        at_value = _as_datetime(item["at"])
        item["at"] = _ts(at_value) if at_value else None
    return items[:limit]


# --------------------------------------------------------------------- 缓存

_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()


def cache_clear() -> None:
    """清空微缓存（测试用）。"""
    with _CACHE_LOCK:
        _CACHE.clear()


def _cached(
    key: str,
    builder: Callable[[], dict[str, Any]],
    *,
    bust: bool = False,
) -> dict[str, Any]:
    """1.5 秒单飞缓存：**锁内**查→算→存，把并发请求合并成一次查询。

    锁是全局的（不按 key 分片），因为这里只有两个 key（快照 / 工位明细），
    而且单次查询只有几十到几百毫秒 —— 头阻塞的代价远小于「3 个并发请求打 18 次库」。
    """
    with _CACHE_LOCK:
        now_value = time.monotonic()
        if not bust:
            hit = _CACHE.get(key)
            if hit and hit[0] > now_value:
                return hit[1]
        payload = builder()
        _CACHE[key] = (time.monotonic() + CACHE_SECONDS, payload)
        if len(_CACHE) > 32:
            for stale_key in [k for k, v in _CACHE.items() if v[0] <= now_value]:
                _CACHE.pop(stale_key, None)
        return payload


# --------------------------------------------------------------------- 组装

def _build_snapshot(anchor_mode: str, minutes: int, parts: frozenset[str]) -> dict[str, Any]:
    """真正干活：逐段执行，任何一段失败只降级该段。"""
    degraded: list[dict[str, Any]] = []

    clock = _fetch_one("clocks", _sql_clocks(), degraded=degraded, fatal=True)
    anchor = anchor_of(
        {key: clock.get(column) for key, column in ANCHOR_CANDIDATES},
        clock.get("DbNow"),
        anchor_mode,
    )
    window = window_of(anchor, minutes)
    start_value = _as_datetime(window["start"]) or dt.datetime.now()
    end_value = _as_datetime(window["end"]) or dt.datetime.now()

    want_lifecycle = bool(parts & {"kpis", "stations", "series", "events"})
    want_cross = bool(parts & {"kpis", "stations"})
    want_devices = bool(parts & {"devices", "stations"})
    want_packs = "kpis" in parts
    want_calls = "events" in parts

    rows = (
        _fetch(
            "lifecycle",
            _sql_lifecycle(start_value, end_value),
            max_rows=SNAPSHOT_ROW_CAP,
            degraded=degraded,
        )
        if want_lifecycle
        else []
    )
    cross_rows = (
        _fetch("cross", _sql_cross(start_value, end_value), max_rows=200, degraded=degraded)
        if want_cross
        else []
    )
    device_rows = (
        _fetch("devices", _sql_devices(), max_rows=200, degraded=degraded)
        if want_devices
        else []
    )
    pack_row = (
        _fetch_one("packs", _sql_packs(start_value, end_value), degraded=degraded)
        if want_packs
        else {}
    )
    call_rows = (
        _fetch("calls", _sql_calls(start_value, end_value), max_rows=TOP_EVENTS, degraded=degraded)
        if want_calls
        else []
    )

    devices = [_device_row(row, anchor["at"]) for row in device_rows]
    device_stats = _device_stats(devices)
    collected = _collect(rows)
    cross_map = {row.get("Station"): row for row in cross_rows if row.get("Station")}

    codes = sorted(set(collected) | set(cross_map) | set(device_stats))
    stations = [
        _station_row(
            code,
            collected.get(code),
            cross_map.get(code),
            window=window,
            anchor=anchor,
            device_stats=device_stats,
        )
        for code in codes
    ]

    cycles = [
        _float(row.get("CycleSeconds"))
        for row in rows
        if _float(row.get("CycleSeconds")) is not None
    ]
    ng_total = sum(1 for row in rows if _int(row.get("Result")) == 2)
    packs = {row.get("Pack") for row in rows if row.get("Pack")}
    kpis = {
        "steps": len(rows),
        "packs": len(packs),
        "ng": ng_total,
        "ng_rate": pct(ng_total, len(rows)),
        "avg_cycle_s": avg(cycles),
        "p90_cycle_s": p90(cycles),
        "crossings": sum(_int(_num(row, "Crossings")) or 0 for row in cross_rows),
        "done_packs": _int(_num(pack_row, "DonePacks")),
        "wip_packs": _int(_num(pack_row, "WipPacks")),
        "rework_packs": _int(_num(pack_row, "ReworkPacks")),
        "ng_packs": _int(_num(pack_row, "NgPacks")),
        "stations_total": len(codes),
        "stations_active": sum(1 for item in stations if item["steps"] > 0),
        # 没取设备段时必须是 ``None`` 而不是 0：0 台设备在线和「没查」是两件事，
        # 前端要能分别显示 ``0`` 与 ``—``。
        "devices_total": len(devices) if want_devices else None,
        "devices_online": (
            sum(1 for d in devices if d["state"] == "online") if want_devices else None
        ),
        "devices_offline": (
            sum(1 for d in devices if d["state"] == "offline") if want_devices else None
        ),
        "devices_auto": (
            sum(1 for d in devices if d["auto"] is True) if want_devices else None
        ),
    }

    return {
        "anchor": anchor,
        "window": window,
        "kpis": kpis,
        "stations": stations,
        "devices": devices,
        "events": _events(rows, call_rows),
        "series": _series(rows, window),
        "degraded": degraded,
    }


def snapshot(
    *,
    anchor: Any = "auto",
    window_min: Any = DEFAULT_WINDOW_MIN,
    parts: Any = None,
    bust: bool = False,
) -> dict[str, Any]:
    """产线实时快照（一次拿全）。``bust=True`` 绕过 1.5 秒微缓存。"""
    mode = normalize_anchor_mode(anchor)
    minutes = normalize_window(window_min)
    picked = normalize_parts(parts)
    key = f"snapshot|{mode}|{minutes}|{','.join(sorted(picked))}"
    payload = _cached(key, lambda: _build_snapshot(mode, minutes, picked), bust=bust)
    # 只回传前端要的段：``parts=kpis`` 时不要把 12 个工位也塞过去。
    trimmed = {k: v for k, v in payload.items() if k in ("anchor", "window", "degraded")}
    if "kpis" in picked:
        trimmed["kpis"] = payload["kpis"]
    if "stations" in picked:
        trimmed["stations"] = payload["stations"]
    if "devices" in picked:
        trimmed["devices"] = payload["devices"]
    if "events" in picked:
        trimmed["events"] = payload["events"]
    if "series" in picked:
        trimmed["series"] = payload["series"]
    trimmed["parts"] = sorted(picked)
    return trimmed


def _build_detail(code: str, anchor_mode: str, minutes: int) -> dict[str, Any]:
    degraded: list[dict[str, Any]] = []
    clock = _fetch_one("clocks", _sql_clocks(), degraded=degraded, fatal=True)
    anchor = anchor_of(
        {key: clock.get(column) for key, column in ANCHOR_CANDIDATES},
        clock.get("DbNow"),
        anchor_mode,
    )
    window = window_of(anchor, minutes)
    start_value = _as_datetime(window["start"]) or dt.datetime.now()
    end_value = _as_datetime(window["end"]) or dt.datetime.now()

    rows = _fetch(
        "lifecycle",
        _sql_lifecycle(start_value, end_value, code),
        max_rows=DETAIL_ROW_CAP,
        degraded=degraded,
    )
    cross_rows = _fetch(
        "cross",
        _sql_cross(start_value, end_value, code),
        max_rows=200,
        degraded=degraded,
    )
    device_rows = _fetch("devices", _sql_devices(), max_rows=200, degraded=degraded)

    devices = [_device_row(row, anchor["at"]) for row in device_rows]
    mine = [device for device in devices if device.get("station") == code]
    collected = _collect(rows)
    bucket = collected.get(code)
    cross = cross_rows[0] if cross_rows else None

    if not rows and not cross and not mine:
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"工位 {code} 不存在或没有任何记录",
            hint="可用 GET /api/v1/live/snapshot 的 stations[].code 取合法工位号",
        )

    station = _station_row(
        code,
        bucket,
        cross,
        window=window,
        anchor=anchor,
        device_stats=_device_stats(devices),
    )
    cycles = [
        _float(row.get("CycleSeconds"))
        for row in rows
        if _float(row.get("CycleSeconds")) is not None
    ]
    kpis = {
        "steps": station["steps"],
        "packs": station["packs"],
        "ng": station["ng"],
        "ng_rate": station["ng_rate"],
        "avg_cycle_s": station["avg_cycle_s"],
        "p90_cycle_s": p90(cycles),
        "crossings": station["crossings"],
        "processes": station["processes"],
        "last_cross_age_s": station["last_cross_age_s"],
        "devices": station["devices"],
        "devices_offline": station["devices_offline"],
    }

    recent = []
    for row in rows[:TOP_RECENT]:
        at_value = _as_datetime(row.get("At"))
        recent.append(
            {
                "at": _ts(at_value) if at_value else None,
                "pack": row.get("Pack"),
                "code": row.get("ProcessCode"),
                "name": row.get("ProcessName"),
                "result": _int(row.get("Result")),
                "cycle_s": _int(row.get("CycleSeconds")),
                "exec": _int(row.get("ExecType")),
                "attempt": _int(row.get("AttemptNo")),
            }
        )

    return {
        "anchor": anchor,
        "window": window,
        "station": station,
        "kpis": kpis,
        "devices": mine,
        "processes": _process_list(bucket),
        "series": _series(rows, window),
        "recent": recent,
        "degraded": degraded,
    }


def station_detail(
    code: Any,
    *,
    anchor: Any = "auto",
    window_min: Any = DEFAULT_WINDOW_MIN,
    bust: bool = False,
) -> dict[str, Any]:
    """单个工位的明细（``/data/devices`` 的详情页）。

    ``code`` 只允许 ``[A-Za-z0-9_-]``：它会拼进 SQL 字面量，虽然本模块对外只
    暴露只读查询，但**不做白名单校验就把用户输入拼进 SQL 是不可接受的**。
    """
    text = str(code or "").strip().upper()
    if not _CODE_RE.fullmatch(text):
        raise ApiError(
            ErrorCode.BAD_PARAM,
            "工位号不合法",
            hint="工位号只允许字母、数字、``-`` 与 ``_``，长度 ≤ 32",
        )
    mode = normalize_anchor_mode(anchor)
    minutes = normalize_window(window_min)
    return _cached(
        f"station|{text}|{mode}|{minutes}",
        lambda: _build_detail(text, mode, minutes),
        bust=bust,
    )
