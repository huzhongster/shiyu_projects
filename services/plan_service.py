# -*- coding: utf-8 -*-
"""生产计划达成 —— 工单级达成率 / 进度 / 欠产 / 按时关闭 / 节拍 / 瓶颈。

对应 ``docs/生产计划达成与停机智能分析方案.md`` 第一部分（生产计划达成看板）。
停机侧的根因分析在 :mod:`services.downtime_insight_service`，两边**共用同一套
口径常量**（见 :data:`PROCESS_FILTER` / :data:`GOOD_STATUS`）。

## 三条前提（读代码前必须知道）

**1. 数据是冻结的业务仿真集**（``tools/line_mock.py``：62 天 / 92 表 / 140 万行），
``Pack_RouteProcessLifeCycle`` 的最新时刻不再前进。所以「现在」不能用 ``GETDATE()``
—— 那样算出来的 KPI 全是 0。本模块用**双锚时钟**（与 :mod:`services.live_service`
同一套契约）：默认 ``anchor=auto`` 取业务表最新时刻，响应里回传
``anchor.{at,source,db_now,latest_data_at,lag_seconds,is_stale}``。

**2. 工位名以库为准，与方案文档有系统性错位**。实测（``conf/mock_line_config.json``
＋ ``Pack_RouteProcessLifeCycle``）：

    ==========  ==================  ==================
    代号        库内真实名          方案文档写的
    ==========  ==================  ==================
    C0200A      上料合拼工位        电芯上线
    C0700A      涂胶焊接工位        单电芯堆垛
    C1100A      装配拧紧工位        Block 合拼
    P0170A      测试下线工位        激光焊接
    ==========  ==================  ==================

    注意 **P140 极柱激光焊接实际在 C0700A**，P0170A 是 EOL 测试下线。页面一律用库内
    名，差异写进 ``caliber.stationNaming``。

**3. 计划量只有工单级**。``Factory_WorkOrder`` 里同一 ``OrderCode`` 会拆出多个
``WorkOrderCode``，并混有 4 种 ``OrderType``（1 电芯 / 2 模组 1P19S /
3 模组 1P14S / 4 Pack）；库里没有 StationCode / ShiftCode / ActualStart /
ActualEnd / CloseTime 字段，所以工位级计划量只能是派生量，且产出必须按类型取源。

## 口径（实测结论，不是推断）

工序
    ``Pack_RouteProcessLifeCycle`` + ``IsDeleted=0 AND StepLevel=0 AND Status=2
    AND Result<>3``。实测该表 213,322 行里 ``Status`` 恒为 2、``Result`` 取值
    {1: 98,230 / 2: 920 / 3: 4,667 / 4: 195}；``Result=3`` 是「跳过」，其
    ``CycleSeconds`` 记的是等待时间不是节拍，必须排除（与 ``oee_service`` 一致）。

已生产数量
    ``Factory_WorkOrder.ProducedQty`` 是主口径（ERP 回写）。按工单类型与 MES
    记录数对账：电芯 ``Module_CellIncomingData.work_order_no``；模组
    ``Module_ModuleInfo.WorkOrderNo``；Pack ``Pack_BatteryPackInfo.WorkOrderCode``。
    实测三类记录数都与 ``ProducedQty`` 一致。

Pack 良品 / NG
    仅 ``OrderType=4`` 的 Pack 工单有 ``PackStatus``：1=良品下线、2=NG。
    模组/电芯没有这个判定，API 返回 ``goodQty=null``，界面显示「—」，
    不能拿 Pack 主档的 0 当成「没有生产」。

工单归属
    Pack 用 ``Pack_BatteryPackInfo.WorkOrderCode``，模组用
    ``Module_ModuleInfo.WorkOrderNo``，电芯用 ``Module_CellIncomingData.work_order_no``。
    **不要**用时间桶反推工单；也不要把 Pack 主档当成所有工单的产出表。

停机
    当前真实库 ``Pack_EquipmentAlarmLog`` / ``Pack_ButtonCallRecord`` 均为 **0 行**；
    计划页的停机/欠产拆分在无报警数据时只显示空态，不拿 0 当业务结论。
    OEE 页的停机来源是工序间隔推断，不能写成「报警事件」。

工位节拍
    ``Σ(CycleSeconds) / COUNT(DISTINCT BatteryPackCode)``。**禁止跨工位比
    ``AVG(CycleSeconds)``** —— 四工位工序数是 4/5/5/7，直接平均没有可比性。
    实测工位节拍 651.9~702.9 s，配置定额四站各 700 s、配置节拍 720 s。

生产日
    ``dayAnchorHour=8``，即 08:00→次日 08:00。**不是** ``CAST(... AS DATE)``。

## 两个诚实的妥协

**(a) 工位级计划量是派生量。** ``plan_basis`` 两个口径：

* ``wo``（默认）—— 每包必须通过四个工位，所以每站计划产出 = 该工单计划量。
  产出差额 = 「该站本应处理的包数」− 「实际处理包数」，差额直接暴露流转损失。
* ``takt`` —— 按工序定额秒分摊：``RequiredQty × 700/2800``。实测四站定额
  **恰好都是 700 s**，所以四站分摊结果完全相同（50 → 13/13/13/13），
  信息量为零。保留它只为对齐方案文档的写法，页面必须显式标注这件事。

**(b) 欠产拆分是比例归集，不是因果归因。** 折算产能损失（停机 ÷ 节拍 = 667 包）
远大于实际欠产（231 包），因为线体节拍（~700 s）快于计划节拍（~815 s），部分损失
被产能余量吸收了。所以 ``shortfallSplit`` 按权重把**实际欠产**分摊到三类，
三项严格加总等于欠产；``capacityLoss`` 另外单列，并注明二者口径不同、不可对账。
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
from typing import Any

from core import device_map, paths, ts_source
from core.api_errors import ApiError, ErrorCode
from services import data_service

__all__ = [
    "PARTS",
    "PLAN_BASES",
    "ANCHOR_MODES",
    "CACHE_SECONDS",
    "DEFAULT_WINDOW_DAYS",
    "PROCESS_FILTER",
    "GOOD_STATUS",
    "NG_STATUS",
    "PLANNED_ALARM_CODES",
    "ALARM_GROUP",
    "caliber",
    "sections_sql",
    "board",
    "orders",
    "cache_clear",
]

# --------------------------------------------------------------------- 常量

#: 顶层已完成工序的过滤条件（三个服务共用，改这里就够）。
PROCESS_FILTER = "IsDeleted = 0 AND StepLevel = 0 AND Status = 2 AND Result <> 3"

#: ``Pack_BatteryPackInfo.PackStatus``：0 在制 / 1 良品下线 / 2 NG / 3 返修。
GOOD_STATUS = 1
NG_STATUS = 2
WIP_STATUS = 0
REWORK_STATUS = 3

#: 工单类型 → MES 产出源。真实库不是只有 Pack：
#: 1 电芯 / 2 模组 1P19S / 3 模组 1P14S / 4 Pack。
ORDER_TYPE_META: dict[int, tuple[str, str, str]] = {
    1: ("cell_incoming", "Module_CellIncomingData", "电芯来料"),
    2: ("module_info", "Module_ModuleInfo", "模组 1P19S"),
    3: ("module_info", "Module_ModuleInfo", "模组 1P14S"),
    4: ("pack_info", "Pack_BatteryPackInfo", "Pack"),
}

#: **声明式**计划停机口径（库里没有这个标记，见 ``conf/downtime_classification.json``）。
PLANNED_ALARM_CODES: tuple[str, ...] = (
    "MET_CHANGEOVER",      # 换型调机  —— 实测 229,796 s，占全部停机 30.2%
    "MET_FIRST_ARTICLE",   # 首件确认停机
    "MEA_CALIB",           # 计量校准
    "MAN_SHIFT_HANDOVER",  # 交接班未就绪
)

#: 报警码前缀 → (中文组名, 英文组名)。prefix 是 ``AlarmCode`` 的下划线前部分。
ALARM_GROUP: dict[str, tuple[str, str]] = {
    "MAN": ("人员", "Man"),
    "MAC": ("设备", "Machine"),
    "MAT": ("物料", "Material"),
    "MET": ("方法", "Method"),
    "ENV": ("环境", "Environment"),
    "MEA": ("测量", "Measurement"),
    "PWR": ("动力", "Power"),
}

#: 一屏聚合接口允许的切片。
PARTS: tuple[str, ...] = (
    "kpis", "trend", "stations", "bottleneck", "risk", "orders", "split",
)

#: 工位计划量的两种派生口径。
PLAN_BASES: tuple[str, ...] = ("wo", "takt")

ANCHOR_MODES: tuple[str, ...] = ("auto", "now")

#: 默认窗口：30 个生产日（实测数据集共 62 天）。
DEFAULT_WINDOW_DAYS = 30

#: 一屏缓存（秒）。数据是冻结快照，缓存只是省掉重复聚合，不是「实时」。
CACHE_SECONDS = 30.0

#: 工单明细返回上限。
MAX_ORDERS = 500

#: 数据就绪度门禁：**算不出来的就明说缺什么、怎么解锁**，不拿代理指标顶替。
#: 结构与 ``oee_service._elements()`` 同形，前端可以复用同一个渲染分支。
DWELL_GATE: dict[str, Any] = {
    "id": "dwell",
    "name": "在制品停留 / 等待占比（方案文档口径）",
    "status": "blocked",
    "statusText": "阻塞",
    "source": "none",
    "sourceText": "无可用数据源",
    "value": None,
    "proxyValue": None,
    "formula": "Σ(出站时刻 − 入站时刻) ÷ 在制时长；逐工位取中位数",
    "needs": "每个包在本工位的入站与出站时刻，且二者不相等",
    "have": [
        "Pack_StationCrossInfo 每站 4,979 条 Type=1（入站）与 4,979 条 Type=2（出站）记录",
        "Type=2 的 InBoundTime / OutBoundTime 都已填充",
    ],
    "missing": [
        "Type=1 的 OutBoundTime 全部为 NULL（19,799/19,799）",
        "Type1.InBoundTime 与 Type2.InBoundTime 完全相等，实测停留时长恒为 0.0 s",
    ],
    "unlock": [
        "让 Type=1（入站）记录写入真实 OutBoundTime，或在 Pack_RouteProcessLifeCycle 上补进站时刻",
        "补齐后可启用本卡，公式与阈值已经就位",
    ],
    "caveats": [
        "工位表的 idleRatio 是「非作业占比」（可运行窗口 − 主工序时长），"
        "口径与本卡不同，不能当等待占比用。",
    ],
}

_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()

_CFG_CACHE: dict[str, Any] = {"at": 0.0, "mtime": 0.0, "value": None}


# --------------------------------------------------------------------- 小工具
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


def _round(value: Any, digits: int = 2) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return round(number, digits)


def _ratio(numerator: Any, denominator: Any, digits: int = 4) -> float | None:
    """比率。分母为 0 时返回 ``None``（**不是 0**）—— 0% 和「算不出来」是两回事。"""
    den = _num(denominator, 0.0)
    if den <= 0:
        return None
    return _round(_num(numerator, 0.0) / den, digits)


def _clamp(value: Any, low: float, high: float) -> float | None:
    if value is None:
        return None
    return max(low, min(high, float(value)))


def duration_text(sec: Any) -> str:
    """秒 → 人读的时长。``None`` 给 ``—``。"""
    if sec is None:
        return "—"
    value = _num(sec, 0.0)
    if value < 60:
        return f"{value:.0f} s"
    if value < 3600:
        return f"{value / 60:.1f} min"
    return f"{value / 3600:.2f} h"


def _kit() -> Any:
    probe = data_service.available()
    if not probe.get("configured"):
        raise ApiError(
            ErrorCode.STORE_UNAVAILABLE,
            "数据库不可用",
            hint="检查 config/db_config.json 的 server/口令，以及 /health?deep=1 的 db 段",
            detail=str(probe.get("reason") or ""),
        )
    return data_service.kernel()


def _query(sql: str, limit: int = 20000) -> list[dict[str, Any]]:
    """取数前先过只读守卫。

    ``_query`` 是本模块**唯一的** SQL 出口，守卫挂在这里就没人能绕过去；
    内核只取一次，不再为了守卫多探一次 ``data_service.available()``。
    """
    kernel = _kit()
    check = kernel.guard(sql)
    if not getattr(check, "ok", False):
        raise ApiError(
            ErrorCode.SQL_FORBIDDEN,
            "计划达成 SQL 未通过只读守卫",
            detail="; ".join(getattr(check, "errors", []) or []),
        )
    result = kernel.query(sql, max_rows=limit)
    if not result.ok:
        raise ApiError(ErrorCode.INTERNAL, "计划达成取数失败", detail=result.message)
    return result.as_dicts()


def _guard(sql: str) -> None:
    """单独过一段 SQL 的只读守卫（测试逐段自检用）。"""
    check = _kit().guard(sql)
    if not getattr(check, "ok", False):
        raise ApiError(
            ErrorCode.SQL_FORBIDDEN,
            "计划达成 SQL 未通过只读守卫",
            detail="; ".join(getattr(check, "errors", []) or []),
        )


# --------------------------------------------------------------------- 配置
def _line_cfg() -> dict[str, Any]:
    """``conf/mock_line_config.json``（带 mtime 指纹缓存）。"""
    path = paths.CONF_DIR / "mock_line_config.json"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    cached = _CFG_CACHE.get("value")
    if cached is not None and _CFG_CACHE.get("mtime") == mtime:
        return cached  # type: ignore[return-value]
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    _CFG_CACHE["mtime"] = mtime
    _CFG_CACHE["value"] = payload
    _CFG_CACHE["at"] = time.time()
    return payload


def _stations_meta() -> list[dict[str, Any]]:
    """当前设备目录（21 台 P 线设备）；旧 mock 四工位不再参与。

    设备/工位以 ``conf/device_point_map.json`` 为准；``mock_line_config.json``
    只在设备号恰好匹配时提供定额秒数。没有定额的设备 ``quotaSeconds=None``，
    按 takt 分摊时明确不可比，而不是拿旧四站的 700 s 套上去。
    """
    cfg = _line_cfg()
    legacy = {
        str(item.get("code") or ""): item for item in (cfg.get("stations") or [])
    }
    rows: list[dict[str, Any]] = []
    total = 0.0
    for item in device_map.devices():
        code = str(item.get("deviceId") or "").strip()
        if not code:
            continue
        base = legacy.get(code) or {}
        processes = base.get("processes") or []
        seconds = sum(_num(p.get("seconds"), 0.0) for p in processes)
        quota = _round(seconds, 1) if seconds > 0 else None
        if quota is not None:
            total += quota
        rows.append(
            {
                "code": code,
                "name": str(item.get("deviceName") or base.get("name") or code),
                "deviceKind": item.get("deviceKind") or "",
                "quotaSeconds": quota,
                "processes": [
                    {
                        "code": str(p.get("code") or ""),
                        "name": str(p.get("name") or ""),
                        "seconds": _round(_num(p.get("seconds"), 0.0), 1),
                    }
                    for p in processes
                ],
            }
        )
    for row in rows:
        row["quotaShare"] = (
            _ratio(row["quotaSeconds"], total, 4)
            if row["quotaSeconds"] is not None and total > 0
            else None
        )
    return rows


def _takt_seconds() -> float:
    return _num(_line_cfg().get("takt", {}).get("seconds"), 720.0) or 720.0


def _work_minutes_per_day() -> float:
    """一个生产日的有效工作分钟数（``day_template.work_minutes`` 的并集长度）。"""
    template = _line_cfg().get("day_template") or {}
    total = 0.0
    for pair in template.get("work_minutes") or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            total += max(0.0, _num(pair[1]) - _num(pair[0]))
    return total or 1290.0


def _shifts() -> list[dict[str, Any]]:
    rows = []
    for item in _line_cfg().get("shifts") or []:
        rows.append(
            {
                "code": str(item.get("code") or ""),
                "name": str(item.get("name") or ""),
                "startMinute": _int(item.get("start_minute"), 0),
                "endMinute": _int(item.get("end_minute"), 1440),
            }
        )
    return rows or [
        {"code": "A", "name": "白班", "startMinute": 0, "endMinute": 720},
        {"code": "B", "name": "夜班", "startMinute": 720, "endMinute": 1440},
    ]


def _station_names() -> dict[str, str]:
    return {row["code"]: row["name"] for row in _stations_meta() if row["code"]}


def _require_station(code: str) -> str:
    """校验工位编码；空串合法（= 全线）。返回去掉首尾空白的编码。

    工位是个**封闭集合**：传一个不存在的编码，SQL 会老老实实返回 0 行，
    前端拿到的是「一片空白」而不是「你打错了」。这里在入口就拦成 40001，
    并把可选值写进 hint，让错误能自己解释自己。

    配置缺失时放行（fail-open）：这时候连什么是「对」的都不知道，
    拦下来只会把一个配置问题伪装成参数问题。
    """
    text = str(code or "").strip()
    if not text:
        return ""
    names = _station_names()
    if not names or text in names:
        return text
    raise ApiError(
        ErrorCode.BAD_PARAM,
        f"未知的工位编码：{text}",
        hint="可选：" + "、".join(f"{key}（{name}）" for key, name in names.items()),
    )


def _bottleneck_default() -> str:
    devices = [str(item.get("deviceId")) for item in device_map.devices() if item.get("deviceId")]
    return devices[0] if devices else ""


# --------------------------------------------------------------------- 时段
def _anchor_of(mode: str) -> dict[str, Any]:
    """双锚时钟。``auto`` = 业务表最新时刻；``now`` = 数据库时钟。"""
    want = str(mode or "auto").strip().lower()
    if want not in ANCHOR_MODES:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"不支持的 anchor：{mode}",
            hint="可选 auto（数据最新时刻）/ now（数据库时钟）",
        )
    db_now = ts_source.now()
    latest = db_now
    try:
        rows = _query(
            "SELECT MAX(StartTime) AS latest_at FROM dbo.Pack_RouteProcessLifeCycle WHERE IsDeleted = 0",
            limit=1,
        )
        value = rows[0].get("latest_at") if rows else None
        if isinstance(value, dt.datetime):
            latest = value
    except ApiError:
        pass
    at = latest if want == "auto" else db_now
    lag = max(0.0, (db_now - latest).total_seconds())
    return {
        "at": _sql_time(at),
        "source": want,
        "db_now": _sql_time(db_now),
        "latest_data_at": _sql_time(latest),
        "lag_seconds": int(lag),
        "lag_text": duration_text(lag),
        "is_stale": lag > 900,
    }


#: 相对跨度写法（``window=-7d``）。与 ``core.ts_source`` 的单位保持一致。
_SPAN_RE = re.compile(r"^-(\d+(?:\.\d+)?)(min|h|d|w)$", re.IGNORECASE)
_SPAN_UNIT = {"min": 60.0, "h": 3600.0, "d": 86400.0, "w": 604800.0}


def _window(start: str, stop: str, anchor: dict[str, Any]) -> dict[str, Any]:
    """显式 ``start``/``stop`` 优先；都没给就取锚点前 30 个生产日。

    ``start`` 还允许写成相对跨度（``-7d`` / ``-4w`` / ``-8h`` / ``-30min``）——
    路由把 ``window=`` 参数原样塞进 ``start``。**跨度一律贴着锚点回推**，
    不能用 wall clock：``anchor=auto`` 时锚点比库当前时间早几小时，用 now()
    回推会把窗口右端推出数据之外，指标会凭空变低。
    """
    raw_start = str(start or "").strip()
    raw_stop = str(stop or "").strip()
    span_match = _SPAN_RE.match(raw_start)
    if raw_start and not raw_stop and not span_match:
        # ``ts_source.resolve_window`` 把单个 start 当「单点查询」，begin == end，
        # 窗口宽 0 秒 —— 所有聚合都是 0，页面看起来像「这段时间真的没产量」。
        # 这是最容易被当成数据问题的一类静默错误，在入口就拦成参数错误。
        raise ApiError(
            ErrorCode.BAD_PARAM,
            "只给 start 不给 stop，时间窗宽度为 0",
            hint="补上 stop（如 stop=2026-11-25），或改用相对跨度 window=-7d。",
        )
    if span_match:
        end = dt.datetime.strptime(anchor["at"], "%Y-%m-%d %H:%M:%S")
        if raw_stop:
            end = ts_source.resolve_window(
                stop=raw_stop, default=f"-{DEFAULT_WINDOW_DAYS}d"
            )[1]
        span = float(span_match.group(1)) * _SPAN_UNIT[span_match.group(2).lower()]
        begin = end - dt.timedelta(seconds=span)
    elif not raw_start and not raw_stop:
        end = dt.datetime.strptime(anchor["at"], "%Y-%m-%d %H:%M:%S")
        begin = end - dt.timedelta(days=DEFAULT_WINDOW_DAYS)
    else:
        begin, end = ts_source.resolve_window(
            start=start, stop=stop, default=f"-{DEFAULT_WINDOW_DAYS}d"
        )
    if begin > end:  # pragma: no cover - 跨度不可能为负，显式时刻才可能反
        raise ApiError(ErrorCode.BAD_TIME_RANGE, "开始时间晚于结束时间")
    seconds = max(0.0, (end - begin).total_seconds())
    return {
        "start": _sql_time(begin),
        "stop": _sql_time(end),
        "begin": begin,
        "end": end,
        "seconds": int(seconds),
        "days": _round(seconds / 86400.0, 2),
        "hours": _round(seconds / 3600.0, 2),
        "label": f"{begin:%Y-%m-%d %H:%M} → {end:%Y-%m-%d %H:%M}",
        "defaultDays": DEFAULT_WINDOW_DAYS,
    }


# --------------------------------------------------------------------- SQL
def anchor_of(mode: str = "auto") -> dict[str, Any]:
    """公开入口：双锚时钟。停机分析复用同一套锚点，避免两个页面钟不一样。"""
    return _anchor_of(mode)


def window_of(start: str = "", stop: str = "", anchor: dict[str, Any] | None = None) -> dict[str, Any]:
    """公开入口：时间窗。未给 anchor 时自动取 ``auto`` 锚。"""
    return _window(start, stop, anchor if anchor is not None else _anchor_of("auto"))


def _clip(prefix: str, start: str, stop: str) -> tuple[str, str, str]:
    """把一段区间裁到窗口内，返回 ``(startExpr, endExpr, secondsExpr)``。"""
    begin = f"CASE WHEN {prefix}.StartTime < '{start}' THEN '{start}' ELSE {prefix}.StartTime END"
    finish = f"CASE WHEN {prefix}.EndTime > '{stop}' THEN '{stop}' ELSE {prefix}.EndTime END"
    return begin, finish, f"DATEDIFF(SECOND, {begin}, {finish})"


def sections_sql(start: str, stop: str) -> dict[str, str]:
    """一屏聚合用到的全部 SQL，逐段导出是为了让测试能逐段过只读守卫。

    ``start``/``stop`` 形如 ``2026-10-26 22:44:23``，由 :func:`_window` 在 Python
    侧算好再当字面量拼进来（``dbkit`` 不支持参数绑定，安全靠字典白名单 + 字面量）。
    """
    planned = ", ".join(f"'{code}'" for code in PLANNED_ALARM_CODES)
    a_begin, a_finish, a_sec = _clip("a", start, stop)
    return {
        # 1 → 工单 + 良品/NG 计数（Pack_BatteryPackInfo.WorkOrderCode 是权威归属字段）
        "orders": (
            "SELECT wo.WorkOrderCode AS order_code, wo.PlanStart AS plan_start, "
            "wo.PlanEnd AS plan_end, wo.RequiredQty AS required_qty, "
            "wo.ProducedQty AS produced_qty, wo.OrderType AS order_type, "
            "wo.CustomerPartNo AS customer_part_no, wo.OrderStatus AS order_status, "
            "wo.Planner AS planner, ISNULL(p.pack_qty, 0) AS pack_qty, "
            "ISNULL(p.good_qty, 0) AS good_qty, ISNULL(p.ng_qty, 0) AS ng_qty, "
            "ISNULL(m.module_qty, 0) AS module_qty, "
            "m.first_at AS module_first_at, m.last_at AS module_last_at, "
            "ISNULL(c.cell_qty, 0) AS cell_qty, "
            "c.first_at AS cell_first_at, c.last_at AS cell_last_at "
            "FROM dbo.Factory_WorkOrder wo "
            "LEFT JOIN (SELECT WorkOrderCode, COUNT(*) AS pack_qty, "
            f"SUM(CASE WHEN PackStatus = {GOOD_STATUS} THEN 1 ELSE 0 END) AS good_qty, "
            f"SUM(CASE WHEN PackStatus = {NG_STATUS} THEN 1 ELSE 0 END) AS ng_qty, "
            "MIN(StartTime) AS first_at, MAX(EndTime) AS last_at "
            "FROM dbo.Pack_BatteryPackInfo WHERE IsDeleted = 0 GROUP BY WorkOrderCode) p "
            "ON p.WorkOrderCode = wo.WorkOrderCode "
            "LEFT JOIN (SELECT WorkOrderNo, COUNT(*) AS module_qty, "
            "MIN(CreateTime) AS first_at, MAX(CreateTime) AS last_at "
            "FROM dbo.Module_ModuleInfo WHERE IsDeleted = 0 GROUP BY WorkOrderNo) m "
            "ON m.WorkOrderNo = wo.WorkOrderCode "
            "LEFT JOIN (SELECT work_order_no, COUNT(*) AS cell_qty, "
            "MIN(CreateTime) AS first_at, MAX(CreateTime) AS last_at "
            "FROM dbo.Module_CellIncomingData WHERE IsDeleted = 0 GROUP BY work_order_no) c "
            "ON c.work_order_no = wo.WorkOrderCode "
            f"WHERE wo.IsDeleted = 0 AND wo.PlanStart >= '{start}' AND wo.PlanStart < '{stop}' "
            "ORDER BY wo.PlanStart"
        ),
        # 2 → 每工单的实际首末工序时刻（按时关闭率的唯一依据）
        "order_times": (
            # 真实库 Pack_RouteProcessLifeCycle.WorkOrderNo 全为 NULL，不能直接
            # GROUP BY；必须通过 BatteryPackCode 回连 Pack 主档拿 WorkOrderCode。
            "SELECT p.WorkOrderCode AS order_code, MIN(l.StartTime) AS actual_start, "
            "MAX(l.EndTime) AS actual_end, COUNT(DISTINCT l.BatteryPackCode) AS pack_rows "
            "FROM dbo.Pack_RouteProcessLifeCycle l "
            "JOIN dbo.Pack_BatteryPackInfo p "
            "  ON p.BatteryPackCode = l.BatteryPackCode AND p.IsDeleted = 0 "
            "WHERE l.IsDeleted = 0 AND l.StepLevel = 0 AND l.Status = 2 AND l.Result <> 3 "
            f"AND l.StartTime >= '{start}' AND l.StartTime < '{stop}' "
            "GROUP BY p.WorkOrderCode"
        ),
        # 3 → 每工单 × 每工位 产出与节拍分子（瓶颈按工单判定用）
        "order_stations": (
            "SELECT p.WorkOrderCode AS order_code, l.StationCode AS station, "
            "COUNT(DISTINCT l.BatteryPackCode) AS packs, SUM(l.CycleSeconds) AS sum_sec "
            "FROM dbo.Pack_RouteProcessLifeCycle l "
            "JOIN dbo.Pack_BatteryPackInfo p "
            "  ON p.BatteryPackCode = l.BatteryPackCode AND p.IsDeleted = 0 "
            "WHERE l.IsDeleted = 0 AND l.StepLevel = 0 AND l.Status = 2 AND l.Result <> 3 "
            f"AND l.StartTime >= '{start}' AND l.StartTime < '{stop}' "
            "GROUP BY p.WorkOrderCode, l.StationCode"
        ),
        # 4a → 按报警码聚合（材料类停机秒从这里取，前缀 MAT_）
        "by_code": (
            "SELECT a.AlarmCode AS code, a.ZoneCode AS station, COUNT(*) AS events, "
            f"SUM({a_sec}) AS sec "
            "FROM dbo.Pack_EquipmentAlarmLog a "
            f"WHERE a.IsDeleted = 0 AND {a_begin} < '{stop}' AND {a_finish} > '{start}' "
            "GROUP BY a.AlarmCode, a.ZoneCode"
        ),
        # 4 → 工位汇总
        "stations": (
            "SELECT StationCode AS station, COUNT(DISTINCT BatteryPackCode) AS packs, "
            "COUNT(*) AS proc_rows, COUNT(DISTINCT ProcessCode) AS procs, "
            "SUM(CycleSeconds) AS sum_sec, MIN(StartTime) AS first_at, MAX(EndTime) AS last_at, "
            # Pack_RouteProcessLifeCycle.Result=2 在当前真实库表示「工步完成」，
            # 不是 NG；这里不伪造质量判定，返回 NULL 让页面显示「—」。
            "CAST(NULL AS int) AS ng_rows "
            "FROM dbo.Pack_RouteProcessLifeCycle "
            f"WHERE {PROCESS_FILTER} AND StartTime >= '{start}' AND StartTime < '{stop}' "
            "GROUP BY StationCode ORDER BY StationCode"
        ),
        # 5 → 工位过站配平（流转通过率）
        "cross": (
            "SELECT StationCode AS station, "
            f"COUNT(DISTINCT CASE WHEN Type = 1 THEN BatteryPackCode END) AS packs_in, "
            f"COUNT(DISTINCT CASE WHEN Type = 2 THEN BatteryPackCode END) AS packs_out "
            "FROM dbo.Pack_StationCrossInfo "
            f"WHERE IsDeleted = 0 AND InBoundTime >= '{start}' AND InBoundTime < '{stop}' "
            "GROUP BY StationCode"
        ),
        # 6 → 每日生产日汇总（趋势）
        "daily": (
            "SELECT CAST(DATEADD(HOUR, -8, wo.PlanStart) AS DATE) AS prod_day, "
            "COUNT(*) AS order_count, SUM(wo.RequiredQty) AS required_qty, "
            "SUM(wo.ProducedQty) AS produced_qty "
            "FROM dbo.Factory_WorkOrder wo "
            f"WHERE wo.IsDeleted = 0 AND wo.OrderType = 4 "
            f"AND wo.PlanStart >= '{start}' AND wo.PlanStart < '{stop}' "
            "GROUP BY CAST(DATEADD(HOUR, -8, wo.PlanStart) AS DATE) ORDER BY prod_day"
        ),
        # 7 → 每日良品 / NG
        "daily_packs": (
            "SELECT CAST(DATEADD(HOUR, -8, b.StartTime) AS DATE) AS prod_day, "
            "SUM(CASE WHEN b.PackStatus = 1 THEN 1 ELSE 0 END) AS good_qty, "
            "SUM(CASE WHEN b.PackStatus = 2 THEN 1 ELSE 0 END) AS ng_qty "
            "FROM dbo.Pack_BatteryPackInfo b "
            f"WHERE b.IsDeleted = 0 AND b.StartTime >= '{start}' AND b.StartTime < '{stop}' "
            "GROUP BY CAST(DATEADD(HOUR, -8, b.StartTime) AS DATE) ORDER BY prod_day"
        ),
        # 8 → 每日非计划停机秒（停机欠产按日归集）
        "daily_alarms": (
            "SELECT CAST(DATEADD(HOUR, -8, a.StartTime) AS DATE) AS prod_day, "
            f"SUM(CASE WHEN a.AlarmCode NOT IN ({planned}) THEN {a_sec} ELSE 0 END) AS unplanned_sec, "
            f"SUM(CASE WHEN a.AlarmCode IN ({planned}) THEN {a_sec} ELSE 0 END) AS planned_sec "
            "FROM dbo.Pack_EquipmentAlarmLog a "
            f"WHERE a.IsDeleted = 0 AND {a_begin} < '{stop}' AND {a_finish} > '{start}' "
            "GROUP BY CAST(DATEADD(HOUR, -8, a.StartTime) AS DATE) ORDER BY prod_day"
        ),
        # 9 → 工位停机汇总（分母用可运行窗口，见 _productive_sec）
        "station_alarms": (
            "SELECT a.ZoneCode AS station, COUNT(*) AS events, "
            f"SUM(CASE WHEN a.AlarmCode NOT IN ({planned}) THEN {a_sec} ELSE 0 END) AS unplanned_sec, "
            f"SUM(CASE WHEN a.AlarmCode IN ({planned}) THEN {a_sec} ELSE 0 END) AS planned_sec "
            "FROM dbo.Pack_EquipmentAlarmLog a "
            f"WHERE a.IsDeleted = 0 AND {a_begin} < '{stop}' AND {a_finish} > '{start}' "
            "GROUP BY a.ZoneCode"
        ),
        # 10 → 每日可运行窗口（首末工序跨度）。停机占比的分母；OEE 可用率
        #      用日历时间，两者不是同一分母，不能直接对账。
        "daily_span": (
            "SELECT SUM(CAST(DATEDIFF(SECOND, d.first_at, d.last_at) AS BIGINT)) AS productive_sec, "
            "COUNT(*) AS day_count FROM (SELECT MIN(StartTime) AS first_at, MAX(EndTime) AS last_at "
            "FROM dbo.Pack_RouteProcessLifeCycle "
            f"WHERE {PROCESS_FILTER} AND StartTime >= '{start}' AND StartTime < '{stop}' "
            "GROUP BY CAST(DATEADD(HOUR, -8, StartTime) AS DATE)) d"
        ),
    }


# --------------------------------------------------------------------- 取数
def _fetch(
    sql: str, *, section: str, degraded: list[dict[str, Any]], limit: int = 20000
) -> list[dict[str, Any]]:
    """单段取数；失败只降级不抛，整页仍然 200。"""
    try:
        return _query(sql, limit=limit)
    except ApiError as exc:
        degraded.append(
            {
                "section": section,
                "code": int(exc.code),
                "message": exc.message,
                "hint": exc.hint or "",
            }
        )
        return []


def _cached(key: tuple[Any, ...], builder: Any, *, bust: bool = False) -> dict[str, Any]:
    now = time.time()
    if not bust:
        with _CACHE_LOCK:
            hit = _CACHE.get(key)
            if hit and (now - hit[0]) < CACHE_SECONDS:
                payload = dict(hit[1])
                payload["cache"] = {"hit": True, "ageSeconds": round(now - hit[0], 1)}
                return payload
    payload = builder()
    with _CACHE_LOCK:
        _CACHE[key] = (now, payload)
        if len(_CACHE) > 32:
            oldest = sorted(_CACHE.items(), key=lambda kv: kv[1][0])[:8]
            for stale_key, _ in oldest:
                _CACHE.pop(stale_key, None)
    payload = dict(payload)
    payload["cache"] = {"hit": False, "ageSeconds": 0.0}
    return payload


def cache_clear() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


# --------------------------------------------------------------------- 口径文本
def caliber() -> dict[str, Any]:
    """口径卡：前端直接渲染在页脚，别在组件里重写这些句子。"""
    names = _station_names()
    return {
        "stationNaming": {
            "source": "conf/device_point_map.json（当前 21 台 P 线设备）",
            "differs": [],
            "note": "旧四工位 C0200A / C0700A / C1100A / P0170A 已废弃；页面一律用 names 中的库内真实工位名。",
            "names": names,
        },
        "items": [
            {
                "key": "attainment",
                "label": "计划达成率",
                "formula": "已生产数 ÷ 工单计划量",
                "source": "Factory_WorkOrder.ProducedQty（ERP 回写）；MES 记录数按工单类型对账",
                "note": "模组/电芯工单不读 Pack_BatteryPackInfo；Pack 良品/NG 另列，不混入已生产数。",
            },
            {
                "key": "progress",
                "label": "工单完成进度",
                "formula": "量进度 = 已生产 ÷ 计划量；时间进度 = 已过时长 ÷ 计划工期",
                "source": "含当前工单的计划起止时刻",
                "note": "两个进度并列展示，量快于时间才算健康。",
            },
            {
                "key": "shortfall",
                "label": "累计欠产数量",
                "formula": "Σ max(0, 计划量 − 已生产数)",
                "source": "逐工单求和",
                "note": "停机 / 不良 / 待料三项按权重比例归集，三项之和严格等于欠产总量。",
            },
            {
                "key": "onTimeClose",
                "label": "工单按时关闭率",
                "formula": "实际收尾时刻 ≤ 计划结束时刻的工单数 ÷ 已到期工单数",
                "source": "Pack: MAX(Pack_RouteProcessLifeCycle.EndTime)；模组: MAX(Module_ModuleInfo.CreateTime)；电芯不参与收尾率",
                "note": "电芯来料时间不是产线收尾，故不计入按时关闭率。",
            },
            {
                "key": "takt",
                "label": "节拍达成率",
                "formula": "配置节拍 720 s ÷ 工位实际节拍",
                "source": "Σ(CycleSeconds) ÷ 去重包数，逐工位",
                "note": "大于 100% 表示快于设计节拍。禁止跨工位比较 AVG(CycleSeconds)。",
            },
        ],
        "planBasis": {
            "wo": "Pack 工单每包必须通过当前工位，故每站计划产出 = Pack 工单计划量；产出差额暴露流转损失。",
            "takt": "按工位定额秒分摊；当前设备目录大多没有定额，计划量显示 —。",
        },
        "productiveWindow": (
            "停机占比的分母是「每日首个到末个主工序的跨度」之和，不是 24 h 日历时间；"
            "OEE 可用率用日历时间，两者不是同一分母，不能直接对账。"
        ),
        "shiftDefinition": {
            "shifts": _shifts(),
            "workMinutesPerDay": _work_minutes_per_day(),
            "dayAnchorHour": 8,
            "note": "生产日 08:00→次日 08:00；班次按生产日内的分钟数切分。",
        },
    }


# --------------------------------------------------------------------- 主聚合
def _alarm_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = planned = 0.0
    for row in rows:
        planned += _num(row.get("planned_sec"))
        total += _num(row.get("unplanned_sec")) + _num(row.get("planned_sec"))
    return {
        "plannedSec": _round(planned, 1),
        "unplannedSec": _round(total - planned, 1),
        "totalSec": _round(total, 1),
    }


def _station_rows(
    station_rows: list[dict[str, Any]],
    cross_rows: list[dict[str, Any]],
    alarm_rows: list[dict[str, Any]],
    *,
    productive_sec: float,
    plan_basis: str,
    required_by_station: dict[str, float | None],
    wo_packs: dict[str, int],
    flow_next: dict[str, int],
    station_filter: str,
    alarm_available: bool = True,
) -> list[dict[str, Any]]:
    """把四张表拼成工位下钻表。所有比率分母为 0 时给 ``None``。

    ``wo_packs`` 是**按工单归属**的工位去重包数（与计划量同源）；``procPacks`` 是
    **按时间窗**的去重包数（与运行时长/节拍同源）。两者差异来自窗口边界会带进上一
    张工单的尾包，两个数都展示，别只留一个 —— 只留时间窗口径会让「产出差额」变成
    负数，看起来像超产。
    """
    meta = {row["code"]: row for row in _stations_meta()}
    cross = {str(r.get("station") or ""): r for r in cross_rows}
    alarms = {str(r.get("station") or ""): r for r in alarm_rows}
    takt_theory = _takt_seconds()
    quota_total = sum(_num(m.get("quotaSeconds")) for m in meta.values()) or 1.0

    out: list[dict[str, Any]] = []
    for row in station_rows:
        code = str(row.get("station") or "")
        # 只保留设备目录里的工位；旧 mock 的 C0200A/C0700A/C1100A/P0170A
        # 即使 lifecycle 里还有历史行，也不再作为当前工位展示。
        if code not in meta:
            continue
        if station_filter and code != station_filter:
            continue
        packs = _int(row.get("packs"))
        sum_sec = _num(row.get("sum_sec"))
        takt = _ratio(sum_sec, packs, 1)
        info = meta.get(code, {})
        cross_row = cross.get(code, {})
        packs_in = _int(cross_row.get("packs_in"))
        packs_out = _int(cross_row.get("packs_out"))
        alarm = alarms.get(code, {})
        unplanned = _num(alarm.get("unplanned_sec"))
        planned = _num(alarm.get("planned_sec"))
        plan_qty = required_by_station.get(code)
        actual_packs = int(wo_packs.get(code, 0))
        downstream = flow_next.get(code)
        comparable = plan_basis == "wo" and plan_qty is not None
        if plan_basis == "takt":
            plan_formula = (
                "工单计划量合计 × 本工位定额秒占比"
                if info.get("quotaSeconds") is not None
                else "该工位没有定额秒数，不能按 takt 分摊计划量"
            )
        else:
            plan_formula = "Pack 工单计划量合计（每包必须通过本工位）"
        out.append(
            {
                "station": code,
                "stationName": str(info.get("name") or code),
                "planQty": _round(plan_qty, 0) if plan_qty is not None else None,
                "planDerived": plan_qty is not None,
                "planBasis": plan_basis,
                "planFormula": plan_formula,
                "gapComparable": comparable,
                "quotaSeconds": info.get("quotaSeconds"),
                "quotaShare": info.get("quotaShare"),
                "processCount": _int(row.get("procs")),
                "actualPacks": actual_packs,
                "procPacks": packs,
                "gapQty": _round(plan_qty - actual_packs, 0) if comparable else None,
                "loadVariance": (
                    _round(actual_packs - plan_qty, 0) if plan_qty is not None else None
                ),
                "procRows": _int(row.get("proc_rows")),
                "ngRows": (
                    None if row.get("ng_rows") is None else _int(row.get("ng_rows"))
                ),
                "ngRate": (
                    None
                    if row.get("ng_rows") is None
                    else _ratio(row.get("ng_rows"), row.get("proc_rows"), 4)
                ),
                "runSeconds": _round(sum_sec, 0),
                "runText": duration_text(sum_sec),
                "idleRatio": _ratio(max(0.0, productive_sec - sum_sec), productive_sec, 4),
                "idleText": duration_text(max(0.0, productive_sec - sum_sec)),
                "taktSeconds": takt,
                "taktTheory": _round(takt_theory, 1),
                "taktAttainment": _ratio(takt_theory, takt, 4),
                "packsIn": packs_in,
                "packsOut": packs_out,
                "crossPassRate": _ratio(packs_out, packs_in, 4),
                "flowPassRate": _ratio(downstream, actual_packs, 4) if downstream is not None else None,
                "flowNextPacks": downstream,
                "unplannedDownSec": _round(unplanned, 1) if alarm_available else None,
                "plannedDownSec": _round(planned, 1) if alarm_available else None,
                "downEvents": _int(alarm.get("events")) if alarm_available else None,
                "firstAt": str(row.get("first_at") or "")[:19],
                "lastAt": str(row.get("last_at") or "")[:19],
            }
        )
    # 配置里有、窗口内没数据的工位也要出现（给 0 与 null，而不是消失）
    seen = {row["station"] for row in out}
    if not station_filter:
        for code, info in meta.items():
            if code in seen:
                continue
            out.append(
                {
                    "station": code,
                    "stationName": str(info.get("name") or code),
                    "planQty": None,
                    "planDerived": False,
                    "planBasis": plan_basis,
                    "planFormula": "窗口内无主工序记录",
                    "quotaSeconds": info.get("quotaSeconds"),
                    "quotaShare": info.get("quotaShare"),
                    "processCount": len(info.get("processes") or []),
                    "actualPacks": 0,
                    "procPacks": 0,
                    "gapQty": None,
                    "gapComparable": False,
                    "loadVariance": None,
                    "procRows": 0,
                    "ngRows": None,
                    "ngRate": None,
                    "runSeconds": 0.0,
                    "runText": duration_text(0),
                    "idleRatio": None,
                    "idleText": "—",
                    "taktSeconds": None,
                    "taktTheory": _round(takt_theory, 1),
                    "taktAttainment": None,
                    "packsIn": 0,
                    "packsOut": 0,
                    "crossPassRate": None,
                    "flowPassRate": None,
                    "flowNextPacks": None,
                    "unplannedDownSec": None,
                    "plannedDownSec": None,
                    "downEvents": None,
                    "firstAt": "",
                    "lastAt": "",
                    "empty": True,
                }
            )
    out.sort(key=lambda r: (r["taktSeconds"] is None, -(r["taktSeconds"] or 0), r["station"]))
    return out


def _order_production(row: dict[str, Any]) -> tuple[int, str, str, str]:
    """按工单类型返回 ``(MES 记录数, 源代码, 源表, 类型标签)``。

    计划页原来只用 ``Pack_BatteryPackInfo``，于是模组/电芯工单的产出恒为 0。
    真实库的对应关系（已抽样核对）：

    * ``OrderType=1`` → ``Module_CellIncomingData.work_order_no``；
    * ``OrderType=2/3`` → ``Module_ModuleInfo.WorkOrderNo``；
    * ``OrderType=4`` → ``Pack_BatteryPackInfo.WorkOrderCode``。
    """
    order_type = _int(row.get("order_type"))
    source, table, type_label = ORDER_TYPE_META.get(
        order_type, ("unknown", "—", f"未知类型 {order_type}")
    )
    if order_type == 1:
        qty = _int(row.get("cell_qty"))
    elif order_type in (2, 3):
        qty = _int(row.get("module_qty"))
    elif order_type == 4:
        qty = _int(row.get("pack_qty"))
    else:
        qty = 0
    return qty, source, table, type_label


def _risk_of(
    order: dict[str, Any],
    actual_start: dt.datetime | None,
    actual_end: dt.datetime | None,
    anchor: dt.datetime,
    *,
    takt: float,
) -> dict[str, Any]:
    """工单延误风险。

    **只对还没到期的工单外推**（``PlanEnd > anchor``）。已到期的工单用实际收尾
    时刻判定 —— 拿三个月前那张 89/95 的工单外推「还剩 6 包要跑 30 天」是噪音，
    实测 62 张工单里 61 张已经到期，一律外推会把风险清单塞满历史单。
    """
    required = _int(order.get("required_qty"))
    # 计划达成看「已生产」，不是「Pack 良品」；优先用 production_qty，
    # 兼容旧调用方只传 produced_qty / good_qty 的情况。
    quantity = order.get("production_qty")
    if quantity is None:
        quantity = order.get("produced_qty")
    if quantity is None:
        quantity = order.get("good_qty")
    produced = _int(quantity)
    plan_begin = order.get("plan_start")
    plan_end = order.get("plan_end")
    if not isinstance(plan_begin, dt.datetime) or not isinstance(plan_end, dt.datetime):
        return {"level": "unknown", "reason": "计划起止时刻缺失", "phase": "unknown"}
    remaining = max(0, required - produced)
    plan_minutes = max(1.0, (plan_end - plan_begin).total_seconds() / 60.0)
    threshold = max(60.0, 0.1 * plan_minutes)

    # ---- 已到期：用实际收尾判定，不外推 -----------------------------
    if plan_end <= anchor:
        if remaining <= 0:
            return {
                "level": "done",
                "phase": "closed",
                "reason": "计划量已达成",
                "delayMinutes": None,
            }
        if not isinstance(actual_end, dt.datetime):
            return {
                "level": "overdue",
                "phase": "closed",
                "reason": "已过计划结束时刻且无主工序记录",
                "delayMinutes": None,
                "remainingQty": remaining,
            }
        overdue = (actual_end - plan_end).total_seconds() / 60.0
        return {
            "level": "overdue" if overdue > 0 else "onTime",
            "phase": "closed",
            "reason": (
                f"实际收尾晚于计划结束 {duration_text(overdue * 60)}"
                if overdue > 0
                else "实际收尾不晚于计划结束"
            ),
            "actualEnd": _sql_time(actual_end),
            "delayMinutes": _round(overdue, 1),
            "remainingQty": remaining,
            "ratePerHour": None,
        }

    # ---- 未到期：确定性外推 -----------------------------------------
    if remaining <= 0:
        return {"level": "done", "phase": "open", "reason": "计划量已达成", "delayMinutes": 0.0}
    begin = max(plan_begin, actual_start) if isinstance(actual_start, dt.datetime) else plan_begin
    elapsed_h = max(0.0, (anchor - begin).total_seconds() / 3600.0)
    if elapsed_h <= 0 or produced <= 0:
        return {
            "level": "unknown",
            "phase": "open",
            "reason": "工单尚未开始产出，无法外推速率",
            "elapsedHours": _round(elapsed_h, 2),
            "ratePerHour": None,
            "delayMinutes": None,
        }
    rate = produced / elapsed_h
    projected = anchor + dt.timedelta(hours=remaining / rate)
    delay = (projected - plan_end).total_seconds() / 60.0
    if delay > threshold:
        level = "high"
    elif delay > 0:
        level = "mid"
    else:
        level = "low"
    return {
        "level": level,
        "phase": "open",
        "reason": {
            "high": "按当前速率外推，将显著晚于计划结束时刻",
            "mid": "按当前速率外推，将小幅晚于计划结束时刻",
            "low": "按当前速率外推，可在计划结束前完成",
        }[level],
        "elapsedHours": _round(elapsed_h, 2),
        "ratePerHour": _round(rate, 2),
        "remainingQty": remaining,
        "projectedEnd": _sql_time(projected),
        "delayMinutes": _round(delay, 1),
        "thresholdMinutes": _round(threshold, 1),
        "taktSeconds": _round(takt, 1),
    }


def board(
    *,
    start: str = "",
    stop: str = "",
    station: str = "",
    anchor_mode: str = "auto",
    plan_basis: str = "wo",
    parts: str = "all",
    bust: bool = False,
) -> dict[str, Any]:
    """计划达成看板一屏聚合。"""
    basis = str(plan_basis or "wo").strip().lower()
    if basis not in PLAN_BASES:
        raise ApiError(
            ErrorCode.BAD_PARAM, f"不支持的 plan_basis：{plan_basis}", hint="可选 wo / takt"
        )
    wanted = _normalize_parts(parts)
    needle = _require_station(station)
    key = ("plan.board", start, stop, needle, anchor_mode, basis, ",".join(sorted(wanted)))
    return _cached(
        key,
        lambda: _board_impl(
            start=start,
            stop=stop,
            station=needle,
            anchor_mode=anchor_mode,
            plan_basis=basis,
            wanted=wanted,
        ),
        bust=bust,
    )


def _normalize_parts(parts: str) -> set[str]:
    raw = str(parts or "all").strip().lower()
    if not raw or raw in ("all", "*"):
        return set(PARTS)
    items = {piece.strip() for piece in raw.split(",") if piece.strip()}
    unknown = items - set(PARTS)
    if unknown:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"未知的 parts：{', '.join(sorted(unknown))}",
            hint=f"可选 {', '.join(PARTS)}",
        )
    return items


def _board_impl(
    *,
    start: str,
    stop: str,
    station: str,
    anchor_mode: str,
    plan_basis: str,
    wanted: set[str],
) -> dict[str, Any]:
    anchor = _anchor_of(anchor_mode)
    window = _window(start, stop, anchor)
    sql_start, sql_stop = window["start"], window["stop"]
    degraded: list[dict[str, Any]] = []
    sections = sections_sql(sql_start, sql_stop)

    order_rows = _fetch(sections["orders"], section="orders", degraded=degraded)
    time_rows = _fetch(sections["order_times"], section="orderTimes", degraded=degraded)
    order_station_rows = _fetch(sections["order_stations"], section="orderStations", degraded=degraded)
    station_rows = _fetch(sections["stations"], section="stations", degraded=degraded)
    cross_rows = _fetch(sections["cross"], section="cross", degraded=degraded)
    daily_rows = _fetch(sections["daily"], section="daily", degraded=degraded)
    pack_rows = _fetch(sections["daily_packs"], section="dailyPacks", degraded=degraded)
    daily_alarm_rows = _fetch(sections["daily_alarms"], section="dailyAlarms", degraded=degraded)
    station_alarm_rows = _fetch(sections["station_alarms"], section="stationAlarms", degraded=degraded)
    span_rows = _fetch(sections["daily_span"], section="dailySpan", degraded=degraded)
    code_rows = _fetch(sections["by_code"], section="byCode", degraded=degraded)
    alarm_available = bool(daily_alarm_rows or station_alarm_rows or code_rows)

    productive_sec = _num((span_rows[0] if span_rows else {}).get("productive_sec"))
    day_count = _int((span_rows[0] if span_rows else {}).get("day_count"))

    # ---- 工单级 -------------------------------------------------------
    times = {str(r.get("order_code") or ""): r for r in time_rows}
    station_of_order: dict[str, dict[str, dict[str, Any]]] = {}
    for row in order_station_rows:
        station_of_order.setdefault(str(row.get("order_code") or ""), {})[
            str(row.get("station") or "")
        ] = row

    anchor_at = dt.datetime.strptime(anchor["at"], "%Y-%m-%d %H:%M:%S")
    required_total = 0
    produced_total = 0
    good_total = 0
    ng_total = 0
    quality_order_count = 0
    shortfall_total = 0
    pack_required_total = 0
    pack_produced_total = 0
    pack_good_total = 0
    pack_ng_total = 0
    pack_shortfall_total = 0
    order_items: list[dict[str, Any]] = []
    for row in order_rows:
        code = str(row.get("order_code") or "")
        required = _int(row.get("required_qty"))
        order_type = _int(row.get("order_type"))
        erp_produced = _int(row.get("produced_qty"))
        mes_qty, mes_source, mes_table, type_label = _order_production(row)
        # ERP 的 ProducedQty 是「已生产」主口径；为 0 而 MES 已有记录时，
        # 退回 MES 记录数，避免 ERP 回写滞后把在制工单显示成 0。
        if erp_produced > 0:
            production_qty = erp_produced
            production_source = "erp"
            production_source_label = "ERP ProducedQty"
        else:
            production_qty = mes_qty
            production_source = mes_source
            production_source_label = mes_table
        quality_known = order_type == 4
        good = _int(row.get("good_qty")) if quality_known else None
        ng = _int(row.get("ng_qty")) if quality_known else None
        required_total += required
        produced_total += production_qty
        if good is not None:
            good_total += good
            quality_order_count += 1
        if ng is not None:
            ng_total += ng
        shortfall = max(0, required - production_qty)
        shortfall_total += shortfall
        if order_type == 4:
            pack_required_total += required
            pack_produced_total += production_qty
            pack_good_total += good or 0
            pack_ng_total += ng or 0
            pack_shortfall_total += shortfall
        plan_begin = row.get("plan_start")
        plan_end = row.get("plan_end")
        time_row = times.get(code, {})
        if order_type in (2, 3):
            actual_start = row.get("module_first_at")
            actual_end = row.get("module_last_at")
        elif order_type == 1:
            # 电芯来料时间来自导入批次，可能早于工单计划几个月，不能当产线收尾。
            actual_start = time_row.get("actual_start")
            actual_end = time_row.get("actual_end")
        else:
            # 生命周期 WorkOrderNo 可能全空；Pack 主档的 StartTime/EndTime 是
            # 更稳的兜底，避免所有 Pack 工单都显示「未收尾」。
            actual_start = time_row.get("actual_start") or row.get("pack_first_at")
            actual_end = time_row.get("actual_end") or row.get("pack_last_at")
        # 计划工期进度：分母是计划工期，分子是已过时长（按锚点）
        time_ratio = None
        if isinstance(plan_begin, dt.datetime) and isinstance(plan_end, dt.datetime):
            span = (plan_end - plan_begin).total_seconds()
            if span > 0:
                elapsed = (anchor_at - plan_begin).total_seconds()
                time_ratio = _round(_clamp(elapsed / span, 0.0, 1.0) or 0.0, 4)
        overdue_min = None
        if isinstance(actual_end, dt.datetime) and isinstance(plan_end, dt.datetime):
            overdue_min = _round((actual_end - plan_end).total_seconds() / 60.0, 1)
        station_packs = {
            code_s: _int(item.get("packs"))
            for code_s, item in (station_of_order.get(code) or {}).items()
        }
        takt = None
        if len(station_packs) >= 2:
            takt_rows = station_of_order.get(code) or {}
            takt_vals = [
                _ratio(_num(v.get("sum_sec")), _num(v.get("packs")), 1)
                for v in takt_rows.values()
            ]
            takt_vals = [v for v in takt_vals if v]
            takt = max(takt_vals) if takt_vals else None
        risk = _risk_of(
            {**row, "production_qty": production_qty},
            actual_start,
            actual_end,
            anchor_at,
            takt=_num(takt),
        )
        if order_type == 1:
            risk = {
                "level": "unknown",
                "phase": "closed",
                "reason": "电芯工单以 ERP ProducedQty 为准，MES 没有对应 Pack 主工序收尾记录",
                "remainingQty": shortfall,
            }
        order_items.append(
            {
                "orderCode": code,
                "orderType": order_type,
                "orderTypeLabel": type_label,
                "customerPartNo": str(row.get("customer_part_no") or ""),
                "planStart": _sql_time(plan_begin) if isinstance(plan_begin, dt.datetime) else "",
                "planEnd": _sql_time(plan_end) if isinstance(plan_end, dt.datetime) else "",
                "requiredQty": required,
                "producedQty": erp_produced,
                "mesQty": mes_qty,
                "productionQty": production_qty,
                "productionSource": production_source,
                "productionSourceLabel": production_source_label,
                "qualityKnown": quality_known,
                "qtyMismatch": bool(erp_produced and mes_qty and erp_produced != mes_qty),
                "goodQty": good,
                "ngQty": ng,
                "shortfallQty": shortfall,
                "attainment": _ratio(production_qty, required, 4),
                "qtyProgress": _ratio(production_qty, required, 4),
                "timeProgress": time_ratio,
                "actualStart": _sql_time(actual_start) if isinstance(actual_start, dt.datetime) else "",
                "actualEnd": _sql_time(actual_end) if isinstance(actual_end, dt.datetime) else "",
                "overdueMinutes": overdue_min,
                "onTime": (overdue_min is not None and overdue_min <= 0),
                "orderStatus": str(row.get("order_status") or ""),
                "planner": str(row.get("planner") or ""),
                "stationPacks": station_packs,
                "bottleneckTakt": takt,
                "risk": risk,
            }
        )

    # 工位实际产出：**按窗口内工单归属**汇总（与计划量同源），避免窗口边界带进
    # 上一张工单的尾包导致「实际 > 计划」的假超产。
    order_codes = {item["orderCode"] for item in order_items}
    wo_packs: dict[str, int] = {}
    for code_wo, per_station in station_of_order.items():
        if code_wo not in order_codes:
            continue
        for code_station, cell in per_station.items():
            wo_packs[code_station] = wo_packs.get(code_station, 0) + _int(cell.get("packs"))
    # 下游到达包数：按串行顺序取下一站，用于「流转通过率」
    chain = [row["code"] for row in _stations_meta()]
    flow_next: dict[str, int] = {}
    for index, code_station in enumerate(chain[:-1]):
        flow_next[code_station] = wo_packs.get(chain[index + 1], 0)

    # ---- 五 KPI -------------------------------------------------------
    # 页面主 KPI 只算 Pack 工单：电芯/模组的「件」与 Pack 的「包」不能相加。
    # 工单抽屉仍展示全部类型，模块/电芯的已生产数在那里单独看。
    attainment = _ratio(pack_produced_total, pack_required_total, 4)
    pack_items = [item for item in order_items if item["orderType"] == 4]
    current = (pack_items or order_items)[-1] if order_items else None
    due_orders = [
        item
        for item in order_items
        if item["planEnd"]
        and item["planEnd"] <= anchor["at"]
        and item["orderType"] == 4
    ]
    on_time_count = sum(1 for item in due_orders if item["onTime"])
    overdue_values = [item["overdueMinutes"] for item in order_items if item["overdueMinutes"] is not None]
    takt_theory = _takt_seconds()

    # 停机 / 不良 / 待料 三类权重 → 比例归集到实际欠产
    alarm_total = _alarm_summary(daily_alarm_rows)
    unplanned_sec = alarm_total["unplannedSec"] or 0.0
    takt_line = 0.0
    for row in station_rows:
        candidate = _ratio(_num(row.get("sum_sec")), _num(row.get("packs")), 1)
        if candidate and candidate > takt_line:
            takt_line = float(candidate)
    takt_line = takt_line or takt_theory
    material_sec = sum(
        _num(r.get("sec"))
        for r in code_rows
        if str(r.get("code") or "").upper().startswith("MAT_")
    )
    downtime_packs = (
        _round(unplanned_sec / takt_line, 0)
        if alarm_available and takt_line
        else None
    )
    capacity_loss = {
        "downtimePacks": downtime_packs,
        "scrapPacks": ng_total,
        "totalPacks": (
            _round((downtime_packs or 0) + ng_total, 0)
            if alarm_available or ng_total
            else None
        ),
        "taktSeconds": _round(takt_line, 1),
        "note": (
            "折算产能损失 = 非计划停机秒 ÷ 线体节拍。它**不等于**欠产："
            "实测线体节拍约 700 s 快于计划节拍约 815 s，部分损失被产能余量吸收。"
        ),
    }

    kpis = {
        "attainment": {
            "value": attainment,
            "scope": "Pack",
            "producedQty": pack_produced_total,
            "goodQty": pack_good_total,
            "requiredQty": pack_required_total,
            "ngQty": pack_ng_total,
            "qualityOrderCount": quality_order_count,
            "orderCount": len(pack_items),
            "text": "—" if attainment is None else f"{attainment * 100:.1f}%",
        },
        "progress": {
            "orderCode": (current or {}).get("orderCode", ""),
            "qtyProgress": (current or {}).get("qtyProgress"),
            "timeProgress": (current or {}).get("timeProgress"),
            "producedQty": (current or {}).get("productionQty", 0),
            "goodQty": (current or {}).get("goodQty"),
            "requiredQty": (current or {}).get("requiredQty", 0),
            "healthy": (
                None
                if not current
                or current.get("qtyProgress") is None
                or current.get("timeProgress") is None
                else bool(current["qtyProgress"] >= current["timeProgress"])
            ),
        },
        "shortfall": {
            "value": pack_shortfall_total,
            "unit": "包",
            "scope": "Pack",
            "orderCount": sum(1 for item in pack_items if item["shortfallQty"] > 0),
        },
        "onTimeClose": {
            "value": _ratio(on_time_count, len(due_orders), 4),
            "onTime": on_time_count,
            "due": len(due_orders),
            "avgOverdueMinutes": _round(
                sum(overdue_values) / len(overdue_values), 1
            ) if overdue_values else None,
            "text": "—" if not due_orders else f"{on_time_count}/{len(due_orders)}",
        },
        "takt": {
            "lineSeconds": _round(takt_line, 1),
            "theorySeconds": _round(takt_theory, 1),
            "attainment": _ratio(takt_theory, takt_line, 4),
            "requiredSeconds": _round(
                (productive_sec / pack_required_total) if pack_required_total else 0, 1
            ) or None,
            "text": "—" if not takt_line else f"{takt_theory / takt_line * 100:.1f}%",
        },
    }

    # 欠产按权重比例归集（三项严格加总 = 欠产总量）
    scrap_weight = ng_total * takt_line
    downtime_weight = unplanned_sec
    material_weight = material_sec or 0.0
    weight_total = downtime_weight + scrap_weight + material_weight
    split = {
        "total": pack_shortfall_total,
        "available": weight_total > 0,
        "downtime": _round(shortfall_total * downtime_weight / weight_total, 0) if weight_total else None,
        "scrap": _round(shortfall_total * scrap_weight / weight_total, 0) if weight_total else None,
        "material": _round(shortfall_total * material_weight / weight_total, 0) if weight_total else None,
        "basis": {
            "downtimeSeconds": _round(downtime_weight, 1),
            "scrapPacks": ng_total,
            "scrapSeconds": _round(scrap_weight, 1),
            "materialSeconds": _round(material_weight, 1),
        },
        "method": "按权重比例归集，三项之和严格等于欠产总量；不是因果归因。",
        "reconcile": (
            "折算产能损失远大于实际欠产，因为线体节拍快于计划节拍，"
            "部分损失被产能余量吸收。capacityLoss 与 shortfall 口径不同，不做对账。"
        ),
    }

    # ---- 趋势 ---------------------------------------------------------
    pack_map = {str(r.get("prod_day")): r for r in pack_rows}
    alarm_map = {str(r.get("prod_day")): r for r in daily_alarm_rows}
    trend = []
    for row in daily_rows:
        day = str(row.get("prod_day"))
        pack_row = pack_map.get(day, {})
        alarm_row = alarm_map.get(day, {})
        required = _int(row.get("required_qty"))
        produced = _int(row.get("produced_qty"))
        good = _int(pack_row.get("good_qty"))
        trend.append(
            {
                "day": day,
                "requiredQty": required,
                "producedQty": produced,
                "goodQty": good,
                "ngQty": _int(pack_row.get("ng_qty")),
                "attainment": _ratio(produced, required, 4),
                "shortfallQty": max(0, required - produced),
                "unplannedSec": _round(_num(alarm_row.get("unplanned_sec")), 1),
                "plannedSec": _round(_num(alarm_row.get("planned_sec")), 1),
            }
        )

    # ---- 工位表 -------------------------------------------------------
    quota = {row["code"]: row.get("quotaSeconds") for row in _stations_meta()}
    quota_total = sum(
        _num(value) for value in quota.values() if value is not None
    )
    # 工位表只统计 Pack 工单：模组/电芯不经过 Pack 工位，不能把它们的
    # 计划量摊到 P 线工位上。
    pack_required_total = sum(
        item["requiredQty"] for item in order_items if item.get("orderType") == 4
    )
    if plan_basis == "takt" and quota_total > 0:
        required_by_station = {
            code: (
                pack_required_total * _num(value) / quota_total
                if value is not None
                else None
            )
            for code, value in quota.items()
        }
    elif plan_basis == "takt":
        required_by_station = {code: None for code in quota}
    else:
        required_by_station = {code: float(pack_required_total) for code in quota}
    station_table = _station_rows(
        station_rows,
        cross_rows,
        station_alarm_rows,
        productive_sec=productive_sec,
        plan_basis=plan_basis,
        required_by_station=required_by_station,
        wo_packs=wo_packs,
        flow_next=flow_next,
        station_filter=station,
        alarm_available=alarm_available,
    )

    # ---- 瓶颈 ---------------------------------------------------------
    measured_all = [row for row in station_table if row.get("taktSeconds")]
    # 3~4 s 的扫码/标签站不能和 300+ s 的装配站比“瓶颈”；低于 30 s 的
    # 工位先排除，若全部低于 30 s 再退回全量，避免整页无瓶颈。
    measured = [
        row for row in measured_all if _num(row.get("taktSeconds")) >= 30
    ] or measured_all
    bottleneck = None
    if measured:
        worst = max(measured, key=lambda r: r["taktSeconds"])
        fastest = min(measured, key=lambda r: r["taktSeconds"])
        imbalance = _ratio(
            _num(worst["taktSeconds"]) - _num(fastest["taktSeconds"]), worst["taktSeconds"], 4
        )
        lost = None
        if imbalance is not None:
            lost = _round(good_total * imbalance, 0)
        bottleneck = {
            "station": worst["station"],
            "stationName": worst["stationName"],
            "taktSeconds": worst["taktSeconds"],
            "fastestStation": fastest["station"],
            "fastestStationName": fastest["stationName"],
            "fastestTaktSeconds": fastest["taktSeconds"],
            "imbalance": imbalance,
            "lossEstimatePacks": lost,
            "chain": [
                f"{worst['stationName']} 节拍 {worst['taktSeconds']:.0f} s/包 为参与计算的工位中最慢",
                f"下游工位按该节拍取料，线体产能上限被钉在 {worst['taktSeconds']:.0f} s/包",
                f"与最快站 {fastest['stationName']}（{fastest['taktSeconds']:.0f} s）相差 "
                f"{(imbalance or 0) * 100:.1f}%",
            ],
            "note": (
                "损失包数为「按最快工位节拍折算的理论产能上限差」，是口径折算，"
                "不是可挽回量。"
            ),
        }

    # ---- 风险清单 -----------------------------------------------------
    # 只对「还没到期」的工单外推；已到期的用实际收尾判定，分别列在 overdue 里。
    open_risks = sorted(
        [
            item
            for item in order_items
            if item["risk"].get("phase") == "open"
            and item["risk"].get("level") in ("high", "mid", "low")
        ],
        key=lambda item: -(item["risk"].get("delayMinutes") or 0),
    )
    overdue_items = sorted(
        [item for item in order_items if item["risk"].get("level") == "overdue"],
        key=lambda item: -(item["risk"].get("delayMinutes") or 0),
    )
    levels = ("high", "mid", "low", "overdue", "onTime", "done", "unknown")
    risk_block = {
        "counts": {
            level: sum(1 for item in order_items if item["risk"].get("level") == level)
            for level in levels
        },
        "openCount": len(open_risks),
        "items": [
            {
                "orderCode": item["orderCode"],
                "phase": item["risk"].get("phase"),
                "planEnd": item["planEnd"],
                "requiredQty": item["requiredQty"],
                "producedQty": item["producedQty"],
                "productionQty": item["productionQty"],
                "productionSource": item["productionSource"],
                "goodQty": item["goodQty"],
                "qualityKnown": item["qualityKnown"],
                "remainingQty": item["risk"].get("remainingQty"),
                "ratePerHour": item["risk"].get("ratePerHour"),
                "projectedEnd": item["risk"].get("projectedEnd"),
                "delayMinutes": item["risk"].get("delayMinutes"),
                "level": item["risk"].get("level"),
                "reason": item["risk"].get("reason"),
            }
            for item in open_risks[:20]
        ],
        "overdue": [
            {
                "orderCode": item["orderCode"],
                "planEnd": item["planEnd"],
                "actualEnd": item["actualEnd"],
                "overdueMinutes": item["overdueMinutes"],
                "requiredQty": item["requiredQty"],
                "producedQty": item["producedQty"],
                "productionQty": item["productionQty"],
                "productionSource": item["productionSource"],
                "goodQty": item["goodQty"],
                "qualityKnown": item["qualityKnown"],
                "remainingQty": item["risk"].get("remainingQty"),
            }
            for item in overdue_items[:20]
        ],
        "model": (
            "未到期工单：确定性外推（当前速率 → 剩余量 → 预计收尾时刻）；"
            "已到期工单：用实际收尾时刻判定。不是机器学习模型。"
        ),
        "caveats": [
            "规则外推，无置信区间；62 张工单全部为正样本，无法回测。",
            "不自动衰减跨班产能，也不考虑后续工单插单。",
            "速率为 0 或工单未开工时返回 unknown，不给猜测值。",
        ],
    }

    caveats = [
        "数据是冻结的业务仿真集，锚点取业务表最新时刻；请以页面顶部锚点时间为准。",
        "工位级计划量是派生量（planBasis 已在字段里标明），不是库里存的计划。",
        "actualPacks 按工单归属统计，procPacks 按时间窗统计，两者差额来自窗口边界的尾包。",
        "欠产拆分为比例归集，三项之和等于欠产总量，但不等同于因果归因。",
        "节拍达成率分母是工位实际节拍（ΣCycleSeconds ÷ 去重包数），禁止跨工位比 AVG。",
        "方案文档里的「等待占比」算不出来：过站记录 Type=1 的 OutBoundTime 全为 NULL，"
        "Type1.InBoundTime 与 Type2.InBoundTime 完全相等（停留时长恒为 0），该项走门禁。",
    ]

    payload: dict[str, Any] = {
        "anchor": anchor,
        "window": {k: v for k, v in window.items() if k not in ("begin", "end")},
        "scope": {
            "station": station,
            "stationName": _station_names().get(station, ""),
            "planBasis": plan_basis,
            "parts": sorted(wanted),
            "productiveSeconds": int(productive_sec),
            "productiveText": duration_text(productive_sec),
            "dayCount": day_count,
            "workMinutesPerDay": _work_minutes_per_day(),
            "orderCount": len(order_items),
            "kpiScope": "Pack（OrderType=4）",
            "woPacks": wo_packs,
            "flowNext": flow_next,
        },
        "caliber": caliber(),
        "dataSources": {
            "alarm": {
                "table": "Pack_EquipmentAlarmLog",
                "available": alarm_available,
                "events": sum(_int(row.get("events")) for row in station_alarm_rows),
                "note": (
                    "报警事件流可用"
                    if alarm_available
                    else "Pack_EquipmentAlarmLog 当前为 0 行；欠产拆分与停机列显示 —"
                ),
            },
            "pack": {
                "table": "Pack_BatteryPackInfo",
                "available": any(item.get("orderType") == 4 for item in order_items),
            },
        },
        "gates": [DWELL_GATE],
        "caveats": caveats,
        "degraded": degraded,
    }
    if "kpis" in wanted:
        payload["kpis"] = kpis
    if "trend" in wanted:
        payload["trend"] = trend
    if "stations" in wanted:
        payload["stations"] = station_table
    if "bottleneck" in wanted:
        payload["bottleneck"] = bottleneck
    if "risk" in wanted:
        payload["risk"] = risk_block
    if "orders" in wanted:
        payload["orders"] = order_items[:MAX_ORDERS]
    if "split" in wanted:
        payload["split"] = split
        payload["capacityLoss"] = capacity_loss
    return payload


def orders(
    *,
    start: str = "",
    stop: str = "",
    page: int = 1,
    size: int = 50,
    anchor_mode: str = "auto",
) -> dict[str, Any]:
    """工单明细分页（``ok_page`` 用）。"""
    payload = board(start=start, stop=stop, anchor_mode=anchor_mode, parts="orders")
    items = payload.get("orders") or []
    total = len(items)
    page = max(1, _int(page, 1))
    size = max(1, min(_int(size, 50), MAX_ORDERS))
    begin = (page - 1) * size
    return {
        "items": items[begin : begin + size],
        "total": total,
        "page": page,
        "size": size,
        "anchor": payload.get("anchor"),
        "window": payload.get("window"),
        # 复用 board 取数，降级信息必须透传，否则抽屉里的“部分失败”会被当成“就是这么少”。
        "degraded": payload.get("degraded") or [],
    }
