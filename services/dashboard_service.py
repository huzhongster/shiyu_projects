# -*- coding: utf-8 -*-
"""平台总览看板服务 —— 把 MES 事实表折成一组**可解释**的制造 KPI。

## 这一层为什么存在

``/api/v1/meta`` 只能回答「我有 92 张表、54 个工具」这类**能力**数字，回答不了
「今天下线多少包、良率多少」。看板需要的是**业务事实**，所以这里新增一层
「取数 + 折成指标」的服务，路由只负责参数校验与信封包装。

## 口径原则：宁可说「算不出来」，也不编一个数

1. **不合成 OEE 总分**。真实 OEE 需要计划生产时间、班次日历、标准理想节拍，
   本库没有这三张表（``Pack_EquipmentAlarmConfig`` 已弃用、``Pack_StationParam``
   没有 ``ProcessCode``、事实表没有 ``ShiftCode``/``LineCode``）。所以 OEE 面板
   拆成三段展示：质量段（精确）、时间段（**代理**）、性能段（``not_available``）。
2. **每个代理指标都带 ``proxy: true`` 与一句人话解释**，前端必须把「代理」二字
   显示出来，不允许让用户以为是实测值。
3. 样本量不足的工站不参与排行（``HAVING COUNT(*) >= MIN_SAMPLE``），否则
   「NG TOP1」很容易是「只测了 2 次、全都 NG」的工站。

## 关键列的事实（来自 ``tools/probe_dashboard_data.py`` 实测，勿凭字典猜）

* ``Pack_BatteryPackInfo.[EndTime]`` 是**完成时间**，``[CreateTime]``/``[ModifyTime]``
  只是同步时间戳，不能当生产时间用。
* ``Pack_BatteryPackInfo.[PackStatus]``：0=生产中 1=完成下线 2=NG 3=返修上线；
  在制/卡站用 ``= 0``。
* ``Pack_StationCrossInfo.[Type]``：1=入站 2=出站 —— 一次过站**两行**，不是一行
  带进/出两个时间；且本库该表进出时间同值，所以**不用它算停留时长**，
  在制停留改用 ``Pack_BatteryPackInfo.[StartTime]``。
* ``Pack_RouteProcessLifeCycle.[Status]``：1=进行中 2=已完成 3=已取消；
  ``[Result]``：1=OK 2=NG 3=跳过 4=超时；``[CycleSeconds]`` 单位已是秒。
* ``[AttemptNo]``：首次为 1，返修/复测/重做时递增 —— 返修率用它，不要用
  ``[ReworkId] IS NOT NULL``（该列在多数行都有值，会把 100% 的包判成返修）。
* ``Pack_TestOCV`` 缺 ``TestResult``/``StartTime``/``EndTime``，**不能**并进六表
  UNION；其余六张测试表同构。
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Callable, Iterable

from core.api_errors import ApiError, ErrorCode
from core.cache import ttl_cache
from services import data_service

__all__ = ["WINDOW_DAYS", "DEFAULT_DAYS", "overview", "sections_sql"]

#: 允许的时间窗（天）。1 = 今日（按自然日），7 / 30 = 含今天在内滚动 N 个自然日。
WINDOW_DAYS = (1, 7, 30)
DEFAULT_DAYS = 7

#: 概览类接口缓存秒数；``bust=1`` 绕过缓存。
CACHE_SECONDS = 60

#: 六张同构的测试表。``Pack_TestOCV`` 结构不同，**故意不在其中**。
TEST_TABLES: tuple[str, ...] = (
    "Pack_TestEOL",
    "Pack_TestBoxAir",
    "Pack_TestDCR",
    "Pack_TestCapacity",
    "Pack_TestProcessInsulate",
    "Pack_TestSoftFlashing",
)

#: 判定「测试不良」的取值。真实系统里可能有中文/英文多种写法，统一大写去空格后比对。
NG_VERDICTS: tuple[str, ...] = ("NG", "FAIL", "FAILED", "不合格", "不良")

#: 工站 NG 排行最小样本量；低于此值不进榜（否则小样本噪声会占据 TOP1）。
MIN_SAMPLE = 20

#: 工站空档排行最小样本量（相邻节拍间隔个数）。
MIN_GAPS = 3

#: 空档统计的班次区间（本库无班次表，按工厂作息硬编码；改成配置也不会更准）。
SHIFT_START_HOUR = 8
SHIFT_END_HOUR = 20

#: 空档有效区间（分钟）：太短是正常节拍，太长是跨班/停线，都不算「工站空档」。
GAP_MIN_MINUTES = 5
GAP_MAX_MINUTES = 240

#: 活跃率用多粗的时间槽统计（分钟）。
ACTIVITY_SLOT_MINUTES = 15

#: 各段最多返回多少行。
TOP_N = 8


# --------------------------------------------------------------------- 纯函数
# 这些函数不碰数据库，``tests/test_dashboard_math.py`` 直接对它们做边界测试。

def pct(part: Any, whole: Any) -> float | None:
    """百分比（0~100，保留 1 位）。分母为 0 / None 时返回 ``None`` 而不是 0。

    返回 ``None`` 而不是 0 是关键：良率「0%」和「没有下线所以算不出」在车间是
    完全不同的两件事，前端要能分别显示 ``0%`` 与 ``—``。
    """
    if part is None or whole in (None, 0):
        return None
    try:
        value = float(part) / float(whole) * 100.0
    except (TypeError, ValueError):
        return None
    return round(value, 1)


def uph(packs: Any, first: Any, last: Any) -> float | None:
    """实际 UPH = 下线包数 × 60 / 区间跨度（分钟）。

    跨度必须是**首件到末件**的时间跨度，而不是「窗口长度」：窗口是 7 天但实际
    只生产了 3 小时，用 7 天做分母会把 UPH 稀释成 0.2，毫无意义。
    """
    if not packs or first is None or last is None:
        return None
    if not isinstance(first, dt.datetime) or not isinstance(last, dt.datetime):
        return None
    span_minutes = (last - first).total_seconds() / 60.0
    if span_minutes <= 0:
        return None
    return round(float(packs) * 60.0 / span_minutes, 1)


def delta(current: Any, previous: Any) -> dict[str, Any] | None:
    """环比增量。任一侧缺失则返回 ``None``（前端显示「无对比」而不是 +100%）。"""
    if current is None or previous is None:
        return None
    try:
        diff = float(current) - float(previous)
    except (TypeError, ValueError):
        return None
    base = float(previous)
    ratio = round(diff / base * 100.0, 1) if base else None
    return {"diff": round(diff, 1), "ratio": ratio}


def bucket_of(minutes: Any) -> str:
    """在制停留分档。``None`` → ``unknown``（前端可隐藏该档）。"""
    if minutes is None:
        return "unknown"
    try:
        value = float(minutes)
    except (TypeError, ValueError):
        return "unknown"
    if value < 120:
        return "0-2h"
    if value < 480:
        return "2-8h"
    if value < 1440:
        return "8-24h"
    return "over24h"


def shift_slots(start: dt.datetime, end: dt.datetime) -> int:
    """``[start, end)`` 内落在班次区间（08:00-20:00）的 15 分钟槽总数。

    活跃率的分母。跨天必须逐日累加，否则夜班时间会被算进分母，让活跃率虚低。
    """
    if end <= start:
        return 0
    total = 0
    day = start.date()
    while day <= end.date():
        win_start = max(dt.datetime.combine(day, dt.time(SHIFT_START_HOUR)), start)
        win_end = min(dt.datetime.combine(day, dt.time(SHIFT_END_HOUR)), end)
        if win_end > win_start:
            total += int((win_end - win_start).total_seconds() // (ACTIVITY_SLOT_MINUTES * 60))
        day += dt.timedelta(days=1)
    return total


# --------------------------------------------------------------------- SQL 片段

def _time_bounds(days: int, *, previous: bool = False) -> tuple[str, str]:
    """返回 ``(start, end)`` 两个 **SQL 表达式**（以 ``GETDATE()`` 为锚）。

    以库内时间为锚而不是 Python 时间：MES 写入的是数据库本地时间，用应用服务器
    的时钟做窗口会整体偏移（本机就是 UTC 数据 + 本地时钟）。表达式都写成
    ``DATEADD(...)`` 而不是字面量，避免时区与手工拼字符串两类错误。

    * ``days=1``：今日 ``[今天 00:00, now)``，对比期 ``[昨天 00:00, 昨天同刻)``。
    * ``days=N``：``[N-1 天前 00:00, now)``，对比期整体前移 N 天（等长）。
    """
    start = f"DATEADD(DAY, -{days - 1}, CAST(GETDATE() AS date))"
    end = "GETDATE()"
    if previous:
        return f"DATEADD(DAY, -{days}, {start})", f"DATEADD(DAY, -{days}, {end})"
    return start, end


def _ng_list() -> str:
    return ", ".join("'" + v.replace("'", "''") + "'" for v in NG_VERDICTS)


def _test_union(start: str, end: str) -> str:
    """六张测试表并成 ``{Pack, Station, Verdict, TestTime}`` 的等宽事件流。

    每张表都带 ``IsDeleted = 0``（它们是业务表，不是 ``LOG_*`` 日志表）与时间边界，
    这样 UNION 之后外层再 GROUP BY 不会全表扫。

    边界必须**与窗口完全一致**，不能给宽宽松的下界：早先给 90 天回看，导致
    「今日」和「近 30 天」的工站 NG 排行返回了同一批 3101 条测试 —— 窗口形同虚设。
    """
    parts = []
    for table in TEST_TABLES:
        parts.append(
            f"""    SELECT [BatteryPackCode] AS Pack, [StationCode] AS Station,
           UPPER(LTRIM(RTRIM([TestResult]))) AS Verdict, [StartTime] AS TestTime
    FROM [{table}]
    WHERE [IsDeleted] = 0
      AND [StartTime] >= {start}
      AND [StartTime] < {end}
      AND [StationCode] IS NOT NULL
      AND [TestResult] IS NOT NULL"""
        )
    return "\n    UNION ALL\n".join(parts)


def _sql_db_now() -> str:
    return "SELECT GETDATE() AS DbNow"


def _sql_data_span() -> str:
    """全库下线数据的时间跨度：用来告诉用户「这个区间的数据其实只有 N 天」。"""
    return """
SELECT MIN([EndTime]) AS FirstOut,
       MAX([EndTime]) AS LastOut,
       COUNT(DISTINCT [BatteryPackCode]) AS Packs
FROM [Pack_BatteryPackInfo]
WHERE [IsDeleted] = 0 AND [EndTime] IS NOT NULL
""".strip()


def _sql_kpi(days: int, *, previous: bool = False) -> str:
    """单个时间窗的核心 KPI：下线量 / 测试次数与 NG 次数 / 返修包数 / 首末下线时刻。

    一次查询拿全，避免前端为 4 个数字发 4 次请求；也避免多次扫描之间的时间漂移。

    良率按**测试记录**统计（``Tests`` / ``NgTests``）而不是按包统计：同一块包在同
    一张测试表上可能留有十几条记录，只要其中一条 NG，「该包有 NG」就恒为真 ——
    实测本库按包统计的良率会掉到 1.2%，那是「几乎必然发生」的统计假象，不是质量
    事实。按测试次数统计对「一包多测」的数据形态稳健，且与工站 NG 排行同源。
    """
    start, end = _time_bounds(days, previous=previous)
    return f"""
WITH packs AS (
    SELECT DISTINCT [BatteryPackCode] AS Pack, [EndTime] AS EndTime
    FROM [Pack_BatteryPackInfo]
    WHERE [IsDeleted] = 0 AND [EndTime] >= {start} AND [EndTime] < {end}
),
tests AS (
{_test_union(start, end)}
),
rework AS (
    SELECT DISTINCT p.[Pack] AS Pack
    FROM packs p
    JOIN [Pack_RouteProcessLifeCycle] l ON l.[BatteryPackCode] = p.[Pack]
    WHERE l.[IsDeleted] = 0 AND l.[AttemptNo] > 1
)
SELECT (SELECT COUNT(*) FROM packs) AS Packs,
       (SELECT COUNT(*) FROM tests) AS Tests,
       (SELECT COUNT(*) FROM tests t WHERE t.[Verdict] IN ({_ng_list()})) AS NgTests,
       (SELECT COUNT(*) FROM rework) AS ReworkPacks,
       (SELECT MIN([EndTime]) FROM packs) AS FirstOut,
       (SELECT MAX([EndTime]) FROM packs) AS LastOut
""".strip()


def _sql_trend(days: int) -> str:
    """按自然日的下线量与测试通过率 —— 趋势图（柱=下线量，线=良率）。

    日期轴以**下线日期**为准（谁下线了才算产量），良率取该自然日的测试记录，
    两者口径不同但同比可读；没有下线数据的那天直接不出现，不补 0 柱。
    """
    start, end = _time_bounds(days)
    return f"""
WITH packs AS (
    SELECT [BatteryPackCode] AS Pack, CAST([EndTime] AS date) AS D
    FROM [Pack_BatteryPackInfo]
    WHERE [IsDeleted] = 0 AND [EndTime] >= {start} AND [EndTime] < {end}
),
tests AS (
{_test_union(start, end)}
),
pd AS (
    SELECT [D] AS D, COUNT(DISTINCT [Pack]) AS Packs
    FROM packs GROUP BY [D]
),
td AS (
    SELECT CAST([TestTime] AS date) AS D,
           COUNT(*) AS Tests,
           SUM(CASE WHEN [Verdict] IN ({_ng_list()}) THEN 1 ELSE 0 END) AS NgTests
    FROM tests GROUP BY CAST([TestTime] AS date)
)
SELECT CONVERT(varchar(10), pd.[D], 23) AS Day,
       pd.[Packs] AS Packs,
       ISNULL(td.[Tests], 0) AS Tests,
       ISNULL(td.[NgTests], 0) AS NgTests
FROM pd
LEFT JOIN td ON td.[D] = pd.[D]
ORDER BY pd.[D]
""".strip()


def _sql_stations_ng(days: int) -> str:
    """工站 NG 排行：六表 UNION 后按工站聚不合格数，样本不足的工站剔除。"""
    start, end = _time_bounds(days)
    return f"""
WITH tests AS (
{_test_union(start, end)}
)
SELECT TOP {TOP_N} t.[Station] AS Station,
       COUNT(*) AS Tests,
       SUM(CASE WHEN t.[Verdict] IN ({_ng_list()}) THEN 1 ELSE 0 END) AS Ng
FROM tests t
GROUP BY t.[Station]
HAVING COUNT(*) >= {MIN_SAMPLE}
ORDER BY Ng DESC, Tests DESC
""".strip()


def _sql_stations_cycle(days: int) -> str:
    """工站平均节拍（秒）排行 —— 只取顶层工序（``StepLevel=0``）已完成的行。

    ``Status=2`` 才是已完成（1=进行中、3=已取消），``Result=3`` 是「跳过」，
    跳过行的 ``CycleSeconds`` 是等待时间不是节拍，必须排除。
    """
    start, end = _time_bounds(days)
    return f"""
SELECT TOP {TOP_N} [StationCode] AS Station,
       COUNT(*) AS Steps,
       CAST(AVG(TRY_CONVERT(float, [CycleSeconds])) AS decimal(10, 1)) AS AvgCycleSeconds
FROM [Pack_RouteProcessLifeCycle]
WHERE [IsDeleted] = 0
  AND [StepLevel] = 0
  AND [Status] = 2
  AND [Result] <> 3
  AND [CycleSeconds] IS NOT NULL
  AND [StartTime] >= {start}
  AND [StartTime] < {end}
GROUP BY [StationCode]
HAVING COUNT(*) >= {MIN_GAPS}
ORDER BY AvgCycleSeconds DESC
""".strip()


def _sql_stations_gap(days: int) -> str:
    """工站空档排行 —— **停机时长的代理指标**。

    没有停机记录表（``Pack_EquipmentAlarmLog`` 已弃用），所以用「同一工站相邻
    两次节拍开始时间的间隔」当代理：间隔落在 5~240 分钟且发生在班次内，才算一次
    空档。它把换型、待料、返修、午休全都算了进去 —— 所以前端必须显示「代理」。
    """
    start, end = _time_bounds(days)
    return f"""
WITH ev AS (
    SELECT [StationCode] AS Station,
           [StartTime] AS StartTime,
           LAG([StartTime]) OVER (
               PARTITION BY [StationCode] ORDER BY [StartTime]
           ) AS PrevTime
    FROM [Pack_RouteProcessLifeCycle]
    WHERE [IsDeleted] = 0
      AND [StepLevel] = 0
      AND [Status] = 2
      AND [StartTime] >= {start}
      AND [StartTime] < {end}
),
gap AS (
    SELECT [Station] AS Station, DATEDIFF(SECOND, [PrevTime], [StartTime]) AS GapSeconds
    FROM ev
    WHERE [PrevTime] IS NOT NULL
      AND CAST([StartTime] AS time) >= CAST('{SHIFT_START_HOUR:02d}:00:00' AS time)
      AND CAST([StartTime] AS time) < CAST('{SHIFT_END_HOUR:02d}:00:00' AS time)
)
SELECT TOP {TOP_N} [Station] AS Station,
       COUNT(*) AS Gaps,
       CAST(SUM([GapSeconds]) / 60.0 AS decimal(10, 0)) AS GapMinutes,
       CAST(AVG([GapSeconds]) / 60.0 AS decimal(10, 1)) AS AvgGapMinutes
FROM gap
WHERE [GapSeconds] >= {GAP_MIN_MINUTES * 60} AND [GapSeconds] <= {GAP_MAX_MINUTES * 60}
GROUP BY [Station]
HAVING COUNT(*) >= {MIN_GAPS}
ORDER BY GapMinutes DESC
""".strip()


def _sql_wip() -> str:
    """在制与卡站分档 —— 用 ``PackStatus = 0`` 的在制包与其投产时刻。

    不用 ``Pack_StationCrossInfo.OutBoundTime IS NULL``：那张表是一次过站两行
    （Type=1 入站 / Type=2 出站），拿单行的出站时间判「还没出站」会把所有入站行
    都算成滞留。
    """
    case = """CASE
            WHEN [StartTime] IS NULL THEN 'unknown'
            WHEN DATEDIFF(MINUTE, [StartTime], GETDATE()) < 120 THEN '0-2h'
            WHEN DATEDIFF(MINUTE, [StartTime], GETDATE()) < 480 THEN '2-8h'
            WHEN DATEDIFF(MINUTE, [StartTime], GETDATE()) < 1440 THEN '8-24h'
            ELSE 'over24h'
        END"""
    return f"""
SELECT {case} AS Bucket,
       COUNT(*) AS Packs
FROM [Pack_BatteryPackInfo]
WHERE [IsDeleted] = 0 AND [PackStatus] = 0
GROUP BY {case}
""".strip()


def _sql_activity(days: int) -> str:
    """活跃时间槽数 —— 时间段（可用率）的代理。

    统计窗口内「至少有一条已完成工序」的 15 分钟槽数量；分母由
    :func:`shift_slots` 在 Python 侧按班次区间算出。它衡量「产线有没有在动」，
    不是设备开机率，所以叫活跃率而不是可用率。
    """
    start, end = _time_bounds(days)
    return f"""
SELECT COUNT(DISTINCT DATEADD(
           MINUTE,
           (DATEDIFF(MINUTE, CAST('2000-01-01' AS datetime), [StartTime]) / {ACTIVITY_SLOT_MINUTES})
               * {ACTIVITY_SLOT_MINUTES},
           CAST('2000-01-01' AS datetime)
       )) AS Slots
FROM [Pack_RouteProcessLifeCycle]
WHERE [IsDeleted] = 0
  AND [StepLevel] = 0
  AND [Status] = 2
  AND [StartTime] >= {start}
  AND [StartTime] < {end}
  -- 分母 shift_slots() 只算 08:00-20:00 班次；分子必须同区间，
  -- 否则会出现活跃率 154.2% 这种超过 100% 的代理指标。
  AND CAST([StartTime] AS time) >= '08:00:00'
  AND CAST([StartTime] AS time) < '20:00:00'
""".strip()


def sections_sql(days: int) -> dict[str, str]:
    """把某个时间窗需要的全部 SQL 一次算出来（也供测试逐条过守卫）。"""
    return {
        "db_now": _sql_db_now(),
        "data_span": _sql_data_span(),
        "kpi": _sql_kpi(days),
        "kpi_prev": _sql_kpi(days, previous=True),
        "trend": _sql_trend(days),
        "stations_ng": _sql_stations_ng(days),
        "stations_cycle": _sql_stations_cycle(days),
        "stations_gap": _sql_stations_gap(days),
        "wip": _sql_wip(),
        "activity": _sql_activity(days),
    }


# --------------------------------------------------------------------- 执行

def _run(key: str, sql: str, *, max_rows: int = 200) -> dict[str, Any]:
    """执行一段并只保留看板需要的字段（不要把整条 SQL 回传给前端）。

    走 :func:`data_service.raw_query` 而不是 :func:`data_service.query`：后者为
    了给前端出 CSV/表格会把 ``datetime`` 序列化成 ISO 字符串，而本模块要拿
    ``FirstOut``/``LastOut`` 做时间差运算，必须是原生的 ``datetime``。
    """
    _, result, check = data_service.raw_query(sql, max_rows=max_rows)
    return {
        "rows": result.as_dicts(),
        "row_count": result.n,
        "latency_ms": result.latency_ms,
        "warnings": check.warnings,
    }


def _first(key: str, sql: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """执行「单行」查询，返回 ``(行, 错误)``；失败不抛，交给上层降级。"""
    try:
        result = _run(key, sql, max_rows=1)
    except ApiError as exc:
        return None, {"section": key, "code": exc.code, "message": exc.message, "hint": exc.hint}
    rows = result.get("rows") or []
    return (rows[0] if rows else {}), None


def _many(key: str, sql: str, *, max_rows: int = 200) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    try:
        return _run(key, sql, max_rows=max_rows), None
    except ApiError as exc:
        return None, {"section": key, "code": exc.code, "message": exc.message, "hint": exc.hint}


def _platform() -> dict[str, Any]:
    """能力条：表/工具/子代理/技能数。取不到时返回 ``None`` 而不是编数字。"""
    numbers: dict[str, Any] = {}
    try:
        from subagents.core import dictionary

        numbers["tables"] = len(dictionary.table_map())
    except Exception:  # noqa: BLE001 - 字典加载失败不该拖垮看板
        numbers["tables"] = None
    try:
        from services import tool_service

        numbers["tools"] = len(tool_service.tool_catalog())
    except Exception:  # noqa: BLE001
        numbers["tools"] = None
    try:
        from subagents.registry import load_subagents

        numbers["subagents"] = len(load_subagents())
    except Exception:  # noqa: BLE001
        numbers["subagents"] = None
    try:
        from core import skill_bridge

        numbers["skills"] = len(skill_bridge.discover_skills())
    except Exception:  # noqa: BLE001
        numbers["skills"] = None
    return numbers


def _num(row: dict[str, Any] | None, key: str) -> Any:
    if not row:
        return None
    return row.get(key)


def _plain(value: Any) -> Any:
    """把 ``Decimal`` / ``datetime`` 换成 JSON 友好的原生类型。

    ``raw_query`` 为了精度保留 ``Decimal``，但看板只做展示，统一转 float；
    时间统一输出 ``YYYY-MM-DD HH:MM:SS``，因为前端要把它原样拼进「数据截至」文案。
    """
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, dt.date):
        return value.isoformat()
    return value


def _plain_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: _plain(value) for key, value in row.items()} for row in rows]


def _round(value: Any, digits: int = 1) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _tone(value: Any, *, good_above: float | None = None, bad_below: float | None = None) -> str:
    """卡片配色提示（前端可覆盖）：只给 ``''/good/warn/bad`` 三种。"""
    if value is None:
        return ""
    number = float(value)
    if good_above is not None and number >= good_above:
        return "good"
    if bad_below is not None and number < bad_below:
        return "bad"
    return ""


def normalize_days(days: Any) -> int:
    """把外部传入的 ``days`` 收敛到 :data:`WINDOW_DAYS` 内。"""
    try:
        value = int(days)
    except (TypeError, ValueError):
        return DEFAULT_DAYS
    return value if value in WINDOW_DAYS else DEFAULT_DAYS


def _build(days: int) -> dict[str, Any]:
    """真正干活：逐段执行，任何一段失败只降级该段。"""
    sqls = sections_sql(days)
    degraded: list[dict[str, Any]] = []

    db_now, err = _first("db_now", sqls["db_now"])
    if err:
        degraded.append(err)
        raise ApiError(
            ErrorCode.STORE_UNAVAILABLE,
            "数据库不可用，看板无法取数",
            hint="检查 /health?deep=1 的 db 段，或确认 config/db_config.json 的口令",
            detail=err.get("message"),
        )

    now_value = (db_now or {}).get("DbNow")
    if not isinstance(now_value, dt.datetime):
        now_value = dt.datetime.now()

    start_sql, end_sql = _time_bounds(days)
    if days == 1:
        window_start = now_value.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        window_start = (now_value - dt.timedelta(days=days - 1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    window_end = now_value

    # ---- KPI（当前窗 + 对比窗）
    current, err = _first("kpi", sqls["kpi"])
    if err:
        degraded.append(err)
    previous, err = _first("kpi_prev", sqls["kpi_prev"])
    if err:
        degraded.append(err)

    packs = _num(current, "Packs")
    tests = _num(current, "Tests")
    ng_tests = _num(current, "NgTests")
    rework_packs = _num(current, "ReworkPacks")
    first_out = _num(current, "FirstOut")
    last_out = _num(current, "LastOut")

    yield_rate = pct((tests or 0) - (ng_tests or 0), tests) if tests else None
    rework_rate = pct(rework_packs, packs)
    uph_value = uph(packs, first_out, last_out)

    prev_packs = _num(previous, "Packs")
    prev_tests = _num(previous, "Tests")
    prev_ng = _num(previous, "NgTests")
    prev_rework = _num(previous, "ReworkPacks")
    prev_yield = pct((prev_tests or 0) - (prev_ng or 0), prev_tests) if prev_tests else None
    prev_rework_rate = pct(prev_rework, prev_packs)
    prev_uph = uph(prev_packs, _num(previous, "FirstOut"), _num(previous, "LastOut"))

    kpis = [
        {
            "key": "output",
            "value": packs,
            "unit": "packs",
            "prev": prev_packs,
            "delta": delta(packs, prev_packs),
            "better": "up",
            "note": "已写入完成时间（EndTime）的电池包数，按条码去重",
        },
        {
            "key": "uph",
            "value": uph_value,
            "unit": "packs/h",
            "prev": prev_uph,
            "delta": delta(uph_value, prev_uph),
            "better": "up",
            "note": "下线数 × 60 ÷ 首末下线时间跨度；跨度不足 1 分钟时不给值",
        },
        {
            "key": "yield",
            "value": yield_rate,
            "unit": "%",
            "prev": prev_yield,
            "delta": delta(yield_rate, prev_yield),
            "better": "up",
            "tone": _tone(yield_rate, good_above=97, bad_below=90),
            "note": "六张测试表 OK 记录 ÷ (OK+NG) 记录；按测试次数统计，含复测",
        },
        {
            "key": "rework",
            "value": rework_rate,
            "unit": "%",
            "prev": prev_rework_rate,
            "delta": delta(rework_rate, prev_rework_rate),
            "better": "down",
            "tone": _tone(rework_rate, good_above=None, bad_below=None),
            "note": "下线包中「生命周期存在 AttemptNo > 1」的占比；AttemptNo 首次为 1，返修/复测/重做递增",
        },
    ]

    # ---- 趋势
    trend, err = _many("trend", sqls["trend"], max_rows=WINDOW_DAYS[-1] + 2)
    if err:
        degraded.append(err)

    # ---- 排行段
    stations_ng, err = _many("stations_ng", sqls["stations_ng"])
    if err:
        degraded.append(err)
    stations_cycle, err = _many("stations_cycle", sqls["stations_cycle"])
    if err:
        degraded.append(err)
    stations_gap, err = _many("stations_gap", sqls["stations_gap"])
    if err:
        degraded.append(err)
    wip, err = _many("wip", sqls["wip"])
    if err:
        degraded.append(err)

    # ---- 活跃率（OEE 时间段代理）
    activity, err = _first("activity", sqls["activity"])
    if err:
        degraded.append(err)
    slots_used = _num(activity, "Slots")
    slots_total = shift_slots(window_start, window_end)
    activity_rate = pct(slots_used, slots_total) if slots_total else None

    # ---- 全库数据跨度：判断「这个窗口里到底有没有数据」
    span, err = _first("data_span", sqls["data_span"])
    if err:
        degraded.append(err)
    span_first = _num(span, "FirstOut")
    span_last = _num(span, "LastOut")
    span_days: int | None = None
    if isinstance(span_first, dt.datetime) and isinstance(span_last, dt.datetime):
        span_days = max(1, (span_last.date() - span_first.date()).days + 1)

    # 对比窗是否落在有数据的区间内；否则 "+2824%" 这种倍数只是「之前碰不到数据」，
    # 不是业务变化，前端必须不显示环比。
    previous_start = window_start - dt.timedelta(days=days)
    comparable = True
    if isinstance(span_first, dt.datetime) and previous_start < span_first:
        comparable = False
    for item in kpis:
        item["comparable"] = comparable and item["prev"] not in (None, 0)

    # 窗口里一天数据都没有时，图表该说的是「无数据」而不是画一条 0 线
    has_data = bool((trend or {}).get("rows"))

    sections = {
        "trend": {
            "status": "ok" if trend else "error",
            "rows": _plain_rows((trend or {}).get("rows", [])),
            "latency_ms": (trend or {}).get("latency_ms", 0),
            "has_data": has_data,
        },
        "stations_ng": {
            "status": "ok" if stations_ng else "error",
            "rows": _plain_rows((stations_ng or {}).get("rows", [])),
            "min_sample": MIN_SAMPLE,
        },
        "stations_cycle": {
            "status": "ok" if stations_cycle else "error",
            "rows": _plain_rows((stations_cycle or {}).get("rows", [])),
        },
        "stations_gap": {
            "status": "ok" if stations_gap else "error",
            "rows": _plain_rows((stations_gap or {}).get("rows", [])),
            "proxy": True,
            "window_minutes": [GAP_MIN_MINUTES, GAP_MAX_MINUTES],
            "shift_hours": [SHIFT_START_HOUR, SHIFT_END_HOUR],
        },
        "wip": {
            "status": "ok" if wip else "error",
            "rows": _plain_rows((wip or {}).get("rows", [])),
        },
    }

    oee = {
        "quality": {
            "status": "ok" if yield_rate is not None else "not_available",
            "value": yield_rate,
            "proxy": False,
            "reason": "" if yield_rate is not None else "该窗口没有下线数据，良率无法计算",
        },
        "time": {
            "status": "ok" if activity_rate is not None else "not_available",
            "value": activity_rate,
            "proxy": True,
            "note": "班次内（{}-{} 点）有已完成工序的 {}-min 时间槽占比".format(
                SHIFT_START_HOUR, SHIFT_END_HOUR, ACTIVITY_SLOT_MINUTES
            ),
            "slots_used": slots_used,
            "slots_total": slots_total,
            "reason": "" if activity_rate is not None else "窗口内没有已完成工序记录",
        },
        "performance": {
            "status": "not_available",
            "value": None,
            "proxy": False,
            "reason": "缺少标准理想节拍（Pack_StationParam 无 ProcessCode）与班次日历，无法计算性能开动率",
        },
        "composite": {
            "status": "not_available",
            "value": None,
            "reason": "三段口径不齐（性能段不可得），本看板不输出合成 OEE 总分",
        },
    }

    return {
        "generated_at": now_value.strftime("%Y-%m-%d %H:%M:%S"),
        "window": {
            "days": days,
            "start": window_start.strftime("%Y-%m-%d %H:%M:%S"),
            "end": window_end.strftime("%Y-%m-%d %H:%M:%S"),
            "previous": previous_start.strftime("%Y-%m-%d %H:%M:%S"),
            "comparable": comparable,
        },
        "data_span": {"first": _plain(span_first), "last": _plain(span_last), "days": span_days},
        "kpis": kpis,
        "oee": oee,
        "sections": sections,
        "platform": _platform(),
        "degraded": degraded,
    }


@ttl_cache(CACHE_SECONDS)
def _cached(days: int) -> dict[str, Any]:
    return _build(days)


def overview(days: Any = DEFAULT_DAYS, *, bust: bool = False) -> dict[str, Any]:
    """看板总入口。``bust=True`` 绕过 60s 缓存（前端「刷新」按钮用）。"""
    window = normalize_days(days)
    if bust:
        return _build(window)
    return _cached(window)
