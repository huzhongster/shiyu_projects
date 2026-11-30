"""停机智能分析：非计划停机时长 / 频次 / 成本 / MTBF / MTTR / Pareto / 重复故障。

> 数据源现状（2026-11-29）：真实库 ``Pack_EquipmentAlarmLog`` 与
> ``Pack_ButtonCallRecord`` 均为 **0 行**，看板会返回 ``dataSources.available=false``，
> 前端显示“当前库没有报警事件/呼叫记录”。下面文档中出现的“62 天 / 728 条”等
> 数字来自旧 mock 数据，只作为口径示例，**不再代表当前库**。

设计前提
--------
1. **报警表没有「计划 / 非计划」字段。** ``Pack_EquipmentAlarmLog`` 只有
   ``AlarmCode`` / ``AlarmName`` / ``AlarmLevel`` / ``AlarmMessage``，其中
   ``AlarmLevel`` 与 ``AlarmMessage`` 是 ``varchar``，在 ``SQL_Latin1_General_CP1_CI_AS``
   排序规则下把中文存成了 ``??`` —— 读回来全是问号，**不可用**。因此计划/非计划
   只能靠 ``conf/downtime_classification.json`` 的**声明式口径**，页面必须标注
   「声明口径，非实测」。
2. **严重度只能从报警码前缀推。** ``MAN_/MAC_/MAT_/MET_/ENV_/MEA_/PWR_`` 七大类，
   见 :data:`services.plan_service.ALARM_GROUP`。
3. **报警表与设备状态表是同一批数据的两种写法。** ``Pack_EquipmentStatus`` 里
   ``OnlineMode = 0 AND IsAuto = 0`` 的记录数恰好等于报警记录数（728 = 728），
   一一对应。**两表永远不能相加**，本模块只读报警表。
4. **测算口径。** 分母用「可运行窗口」（每日首末有效工序跨度之和），与
   ``oee_service`` 的可用率分母同源；不用 24 h 日历时间，也不用
   ``GETDATE()`` —— 数据集是冻结的，数据库时钟比数据晚 6 h。
5. **数据就绪度门禁。** 方案文档里的 5 个预测性指标（设备健康评分、剩余寿命
   RUL、预警准确率、维修工单闭环率、工艺参数漂移）在本库里都算不出来，
   一律返回 ``status = "blocked"`` 并写清 ``needs / have / missing / unlock``，
   **不拿代理指标顶替**（``null ≠ 0``）。
6. **重叠报警必须区分「累计」与「并集」。** 同一工位同时段常有并行报警
   （待料 + 离岗、输送线故障 + 测试台故障），逐条累加会把同一段时间计两次。
   30 天窗口实测：累计 353,320 s，按工位并集 349,873 s，全工位并集只有
   263,778 s —— **25 % 的秒数是重叠**。本模块同时输出两个数：

   - ``unplannedSeconds`` 累计口径：Pareto 靠它归因，各项之和等于总数
   - ``mergedUnplannedSeconds`` 并集口径：线体实际停了多久，与 OEE 页对齐
     （``oee_service._mes_downtime`` 也是合并重叠的，逐工位差 ≤ 8 s）

口径速查（默认 30 天窗口，2026-10-26 → 2026-11-25 实测）
------------------------------------------------------
- 报警 345 条，累计 353,320 s（98.1 h），可运行窗口 2,279,338 s（633.2 h）
- 非计划 226,168 s / 248 条（累计口径 9.9 %，并集口径 9.0 %）
  计划 127,152 s / 97 条（36.0 %）
- 分档：长停（≥30 min）77 条、中停（10~30 min）142 条、短停（3~10 min）25 条、
  瞬时（<3 min）101 条
- MTTR 912 s（中位数 864 s），MTBF 2.3 h，损失产能 314 包
- 帕累托首位 ``MET_CHANGEOVER`` 103,143 s（29.2 %）
- 按大类：方法 35.5 % > 设备 23.3 % > 人员 12.7 % > 物料 11.2 % > 动力 9.3 %
- 08:00 时段 50 条 / 91,620 s（占 25.9 %）—— 换班效应，全时段第一
- 重复故障 8 组，首位 C1100A × ``MAC_SCREW_FAULT`` 12 次 / 平均间隔 57 h

62 天全窗口（2026-09-25 → 2026-11-26）：报警 728 条 / 761,323 s，
非计划 468,961 s（61.6 %）/ 计划 292,362 s（38.4 %），
``MET_CHANGEOVER`` 累计 229,796 s（30.2 %），08:00 时段 25.6 %。

已知不可算项（走门禁，不估算）
------------------------------
- 在制品停留 / 等待占比：``Type=1``（入站）的 ``OutBoundTime`` 全为 NULL，
  ``Type1.InBoundTime`` 恒等于 ``Type2.InBoundTime`` → 停留时长恒为 0
- 维修工单闭环率：``Pack_ButtonCallRecord`` 只有按下时刻，没有接单/关闭字段；
  729 次呼叫与 728 条报警在 ±5 min 内只对上 11 次（±1 h 才 170 次），
  是两条独立的流，不能当维修工单用
- 工艺参数漂移：``Pack_StationParam`` / ``Pack_RouteProcessParameter`` 只有
  ``TargetValue / UpperControlLimit / LowerControlLimit`` 这类**限值配置**
  （26 + 14 行），没有任何实测值，画不出趋势
"""

from __future__ import annotations

import datetime as dt
import threading
import time
from typing import Any

from core.api_errors import ApiError, ErrorCode
from services.plan_service import (
    ALARM_GROUP,
    PROCESS_FILTER,
    _int,
    _num,
    _query,
    _ratio,
    _require_station,
    _round,
    anchor_of,
    duration_text,
    window_of,
)

# --------------------------------------------------------------------- 常量
#: 停机时长分档：``(下限秒数, key, 名称)``，从长到短匹配。
DURATION_BUCKETS: tuple[tuple[int, str, str], ...] = (
    (1800, "long", "长停（≥30 min）"),
    (600, "mid", "中停（10~30 min）"),
    (180, "short", "短停（3~10 min）"),
    (0, "micro", "瞬时停（<3 min）"),
)

#: 报警码前缀 → 严重度。**只从前缀推，绝不读 ``AlarmLevel``（已损坏）。**
SEVERITY: dict[str, str] = {
    "PWR": "critical",
    "MAC": "high",
    "MAT": "high",
    "MAN": "mid",
    "MET": "mid",
    "MEA": "low",
    "ENV": "low",
}

SEVERITY_TEXT: dict[str, str] = {
    "critical": "严重",
    "high": "高",
    "mid": "中",
    "low": "低",
    "unknown": "未知",
}

#: 重复故障判定：同一 ``(工位, 报警码)`` 在窗口内出现 ≥ N 次，且平均间隔 ≤ M 小时。
REPEAT_MIN_COUNT = 3
REPEAT_MAX_GAP_HOURS = 72.0

#: 报警 → 工单归属容差（秒）。见模块文档「两条独立的流」。
CALL_ALIGN_SECONDS = 300

#: 可选的返回片段。
PARTS = (
    "kpis",
    "classification",
    "buckets",
    "pareto",
    "stations",
    "repeat",
    "trend",
    "events",
    "gates",
)

DEFAULT_WINDOW_DAYS = 30
CACHE_SECONDS = 30.0
MAX_EVENTS = 500

_CACHE: dict[tuple, tuple[float, dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()

#: 预测性维护门禁 —— 方案文档要的 5 项，本库全部算不出来。
_MAINT_GATES: tuple[dict[str, Any], ...] = (
    {
        "id": "health_score",
        "name": "设备健康评分",
        "status": "blocked",
        "statusText": "阻塞",
        "source": "none",
        "sourceText": "无振动/温度/电流时序",
        "value": None,
        "proxyValue": None,
        "formula": "多源特征加权（方案文档未给权重）",
        "needs": "主轴振动、轴承温度、伺服电流等连续时序，且采样间隔 < 1 min",
        "have": [
            "Pack_EquipmentAlarmLog 报警事件（只有起止时刻，无过程量）",
            "Pack_StationParam 参数限值（TargetValue / LCL / UCL，无实测值）",
        ],
        "missing": [
            "设备过程量时序表（振动 / 温度 / 电流）",
            "健康分权重与分级阈值（方案文档也只是一句「加权评分」）",
        ],
        "unlock": [
            "接入设备侧过程量采集（建议 1 min 一采样、按工位 × 特征存窄表）",
            "先定 3 档阈值（正常 / 关注 / 预警），再谈加权",
        ],
        "caveats": ["没有时序就谈不上健康分；用报警次数冒充健康分是错的。"],
    },
    {
        "id": "rul",
        "name": "剩余使用寿命 RUL",
        "status": "blocked",
        "statusText": "阻塞",
        "source": "none",
        "sourceText": "无寿命台账",
        "value": None,
        "proxyValue": None,
        "formula": "寿命里程 − 已用里程（按部件）",
        "needs": "关键部件的设计寿命、累计动作次数、更换记录",
        "have": ["Pack_EquipmentParam 只有设备静态参数，没有累计动作次数"],
        "missing": [
            "部件级寿命台账（设计寿命 / 已用次数）",
            "备件更换记录（何时换、换了哪个部件）",
        ],
        "unlock": [
            "建「部件寿命台账」：设备 × 部件 × 设计寿命 × 累计用量 × 上次更换",
            "从 Pack_RouteProcessLifeCycle 的 CycleSeconds 反推累计动作次数起步",
        ],
        "caveats": ["RUL 必须有寿命基准，否则任何数字都是拍的。"],
    },
    {
        "id": "alert_precision",
        "name": "预警准确率",
        "status": "blocked",
        "statusText": "阻塞",
        "source": "none",
        "sourceText": "无预警记录",
        "value": None,
        "proxyValue": None,
        "formula": "命中的预警 / 全部预警",
        "needs": "系统曾经发出的预警记录 + 事后是否真的故障",
        "have": ["只有事后报警，没有任何「提前预警」记录"],
        "missing": ["预警流水（发出时刻 / 对象 / 等级）", "预警与实际故障的关联字段"],
        "unlock": [
            "先把预警落库（复用 Pack_EquipmentAlarmLog 结构，加 AlertType 区分事前/事后）",
            "累计 3 个月后才有分母算准确率",
        ],
        "caveats": ["没有预警就没有准确率；拿报警充预警会得到恒等于 1 的假指标。"],
    },
    {
        "id": "repair_close",
        "name": "维修工单闭环率",
        "status": "blocked",
        "statusText": "阻塞",
        "source": "none",
        "sourceText": "呼叫记录无处理字段",
        "value": None,
        "proxyValue": None,
        "formula": "已关闭维修工单 / 全部维修工单",
        "needs": "维修工单的接单时刻、处理人、关闭时刻、关闭结论",
        "have": [
            "Pack_ButtonCallRecord 呼叫记录（只有 ButtonType / CallType / StationCode / CreateTime）",
            "Pack_EquipmentAlarmLog 报警事件（EndTime 非空，但不是维修工单）",
        ],
        "missing": [
            "接单人 / 处理人字段",
            "关闭时刻与关闭结论字段",
            "呼叫与报警的关联键（两条独立流，需按当前数据复核）",
        ],
        "unlock": [
            "给 Pack_ButtonCallRecord 加 HandleBy / HandleTime / CloseResult 三个字段",
            "或在 MES 侧建独立维修工单表，用 AlarmId 外键关联",
        ],
        "caveats": [
            "别用「报警 EndTime 非空比例」冒充闭环率 —— 那是报警自动结束，不是有人去修。",
        ],
    },
    {
        "id": "param_drift",
        "name": "工艺参数漂移预警",
        "status": "blocked",
        "statusText": "阻塞",
        "source": "none",
        "sourceText": "只有限值，没有实测值",
        "value": None,
        "proxyValue": None,
        "formula": "参数实测值相对 TargetValue 的偏移 / 控制限带宽",
        "needs": "每个包的工艺参数实测值（涂胶重量、焊接功率等）",
        "have": [
            "Pack_RouteProcessParameter 14 行（glue_weight 1.8~3.0 g、glue_width 9~15 mm 等限值）",
            "Pack_StationParam 26 行节拍参数（TargetValue / LCL / UCL）",
            "conf/spec_limits.json 已同步这 14 条限值，SPC 页在用",
        ],
        "missing": ["参数实测值流水（只有 UCL/LCL，没有实际测到的值）"],
        "unlock": [
            "让设备把每个包的参数实测值写入流水表（包码 × 参数码 × 实测值 × 时刻）",
            "补齐后可直接复用现有 SPC 控制图能力做漂移判定",
        ],
        "caveats": ["限值不是实测值；用限值中值冒充实测会得到一条水平直线。"],
    },
)


# --------------------------------------------------------------------- 小工具
def _kit() -> Any:
    """数据库内核。未配置时与 ``plan_service._kit`` 抛同一个错误码。

    两个模块共用同一套降级/重试语义，前端不该为了「库里没密码」分两种处理。
    """
    from services import data_service

    probe = data_service.available()
    if not probe.get("configured"):
        raise ApiError(
            ErrorCode.STORE_UNAVAILABLE,
            "数据库不可用",
            hint="检查 config/db_config.json 的 server/口令，以及 /health?deep=1 的 db 段",
            detail=str(probe.get("reason") or ""),
        )
    return data_service.kernel()


def _guard(sql: str) -> None:
    result = _kit().guard(sql)
    if not getattr(result, "ok", False):
        raise ApiError(
            ErrorCode.SQL_FORBIDDEN,
            "停机分析 SQL 未通过只读守卫",
            detail="; ".join(getattr(result, "errors", []) or []),
        )


def _fetch(sql: str, *, section: str, degraded: list[dict[str, Any]], limit: int = 20000):
    """单段取数；失败只降级不抛，整页仍然 200。

    ``degraded`` 条目的形状必须与 ``plan_service._fetch`` 完全一致
    （``section/code/message/hint``，且 ``code`` 是 int），前端才能用同一套渲染。
    """
    try:
        _guard(sql)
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


def _bucket_of(sec: float) -> str:
    for floor, key, _name in DURATION_BUCKETS:
        if sec >= floor:
            return key
    return "micro"


def _bucket_name(key: str) -> str:
    for _floor, item, name in DURATION_BUCKETS:
        if item == key:
            return name
    return key


def _prefix(code: str) -> str:
    text = str(code or "").strip().upper()
    return text.split("_", 1)[0] if "_" in text else text[:3]


def _severity(code: str) -> str:
    return SEVERITY.get(_prefix(code), "unknown")


def _group_of(code: str) -> str:
    return _prefix(code) if _prefix(code) in ALARM_GROUP else "OTHER"


def _group_name(code: str) -> str:
    item = ALARM_GROUP.get(_group_of(code))
    return item[0] if item else "其他"


#: 报警大类的封闭集合。``OTHER`` 是 ``_group_of`` 的兵底值（前缀不认识时落到这）。
GROUPS: tuple[str, ...] = tuple(ALARM_GROUP) + ("OTHER",)


def _require_group(group: str) -> str:
    """校验报警大类；空串合法（= 全部）。

    与 :func:`_require_station` 同一套理由：过滤集合是封闭的，
    传个不在集合里的值会让明细表安静地变成0 条，看起来像「这段时间真的没停机」——
    这是停机分析里最危险的误读，必须报错而不是给空集。
    """
    text = str(group or "").strip().upper()
    if not text or text in GROUPS:
        return text
    raise ApiError(
        ErrorCode.BAD_PARAM,
        f"未知的报警大类：{group}",
        hint="可选：" + " / ".join(GROUPS),
    )


def _ts(value: Any) -> dt.datetime | None:
    return value if isinstance(value, dt.datetime) else None


def _text(value: Any) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S") if isinstance(value, dt.datetime) else ""


def _prod_day(value: dt.datetime) -> str:
    """生产日：08:00 切日（与 ``plan_service`` / OEE 页一致）。"""
    return (value - dt.timedelta(hours=8)).strftime("%Y-%m-%d")


def _table_count(table: str) -> int:
    """表级总行数（不受时间窗影响），用于区分「窗口内没事件」和「整表为空」。"""
    try:
        rows = _query(f"SELECT COUNT(*) AS n FROM dbo.[{table}]", limit=1)
        return _int(rows[0].get("n")) if rows else 0
    except Exception:  # noqa: BLE001 - 数据源计数失败不能拖垮看板
        return 0


def _classification_cfg() -> dict[str, Any]:
    """读 ``conf/downtime_classification.json``（按 mtime 缓存，改完即生效）。"""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    path = root / "conf" / "downtime_classification.json"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {"planned": [], "version": 0, "source": "fallback"}
    cache = _CLS_CACHE
    if cache["value"] is not None and cache["mtime"] == mtime:
        return cache["value"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except (OSError, ValueError):
        data = {"planned": []}
    planned = []
    for item in data.get("planned") or []:
        if isinstance(item, dict) and item.get("code"):
            planned.append(
                {
                    "code": str(item["code"]),
                    "name": str(item.get("name") or ""),
                    "reason": str(item.get("reason") or ""),
                    "owner": str(item.get("owner") or ""),
                }
            )
    value = {
        "version": _int(data.get("version"), 0),
        "planned": planned,
        "plannedCodes": [item["code"] for item in planned],
        "disclaimer": str(data.get("_disclaimer") or ""),
        "measured": str(data.get("_measured") or ""),
        "unplannedHint": str(data.get("unplanned_hint") or ""),
        "notes": [str(x) for x in (data.get("notes") or [])],
        "source": "conf/downtime_classification.json" if planned else "fallback",
    }
    if not value["plannedCodes"]:
        # 配置缺失时的兜底：只保换型与交接班两条最没争议的
        value["plannedCodes"] = ["MET_CHANGEOVER", "MAN_SHIFT_HANDOVER"]
        value["source"] = "fallback"
    cache["at"] = time.time()
    cache["mtime"] = mtime
    cache["value"] = value
    return value


_CLS_CACHE: dict[str, Any] = {"at": 0.0, "mtime": 0.0, "value": None}


def cache_clear() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()
    _CLS_CACHE["value"] = None


# --------------------------------------------------------------------- SQL
def sections_sql(start: str, stop: str) -> dict[str, str]:
    """各段 SQL；逐段导出是为了让测试能逐段过只读守卫。"""
    begin = f"CASE WHEN a.StartTime < '{start}' THEN '{start}' ELSE a.StartTime END"
    finish = f"CASE WHEN a.EndTime > '{stop}' THEN '{stop}' ELSE a.EndTime END"
    sec = f"DATEDIFF(SECOND, {begin}, {finish})"
    return {
        # 1 → 报警事件明细（含裁剪后的有效秒数）
        "events": (
            "SELECT a.StartTime AS start_at, a.EndTime AS end_at, a.ZoneCode AS station, "
            "a.AlarmCode AS code, a.AlarmName AS name, "
            f"{sec} AS sec, DATEDIFF(SECOND, a.StartTime, a.EndTime) AS raw_sec "
            "FROM dbo.Pack_EquipmentAlarmLog a "
            f"WHERE a.IsDeleted = 0 AND {begin} < '{stop}' AND {finish} > '{start}' "
            "ORDER BY a.StartTime"
        ),
        # 2 → 工位产出与节拍（每站停机损失折算成包数要用）
        "station_span": (
            "SELECT StationCode AS station, COUNT(DISTINCT BatteryPackCode) AS packs, "
            "SUM(CycleSeconds) AS sum_sec "
            "FROM dbo.Pack_RouteProcessLifeCycle "
            f"WHERE {PROCESS_FILTER} AND StartTime >= '{start}' AND StartTime < '{stop}' "
            "GROUP BY StationCode"
        ),
        # 3 → 可运行窗口（占比/MTBF 的分母，与 OEE 可用率同源）
        "span": (
            "SELECT SUM(CAST(DATEDIFF(SECOND, d.first_at, d.last_at) AS BIGINT)) AS productive_sec, "
            "COUNT(*) AS day_count FROM (SELECT MIN(StartTime) AS first_at, MAX(EndTime) AS last_at "
            "FROM dbo.Pack_RouteProcessLifeCycle "
            f"WHERE {PROCESS_FILTER} AND StartTime >= '{start}' AND StartTime < '{stop}' "
            "GROUP BY CAST(DATEADD(HOUR, -8, StartTime) AS DATE)) d"
        ),
        # 4 → 呼叫按钮（独立流，只作为旁证，不当维修工单用）
        "calls": (
            "SELECT StationCode AS station, COUNT(*) AS calls "
            "FROM dbo.Pack_ButtonCallRecord "
            f"WHERE IsDeleted = 0 AND CreateTime >= '{start}' AND CreateTime < '{stop}' "
            "GROUP BY StationCode"
        ),
        # 5 → 报警与呼叫的时间对齐度（证明「不是同一条流」，别拿来算闭环率）
        "call_alignment": (
            "SELECT "
            "(SELECT COUNT(*) FROM dbo.Pack_ButtonCallRecord c "
            f"WHERE c.IsDeleted = 0 AND c.CreateTime >= '{start}' AND c.CreateTime < '{stop}') AS calls, "
            "(SELECT COUNT(*) FROM dbo.Pack_ButtonCallRecord c "
            f"WHERE c.IsDeleted = 0 AND c.CreateTime >= '{start}' AND c.CreateTime < '{stop}' "
            "AND EXISTS (SELECT 1 FROM dbo.Pack_EquipmentAlarmLog al "
            "WHERE al.IsDeleted = 0 AND al.ZoneCode = c.StationCode "
            f"AND ABS(DATEDIFF(SECOND, al.StartTime, c.CreateTime)) <= {CALL_ALIGN_SECONDS})) AS aligned"
        ),
    }


# --------------------------------------------------------------------- 统计
def _events_of(rows: list[dict[str, Any]], planned: set[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        start = _ts(row.get("start_at"))
        end = _ts(row.get("end_at"))
        sec = max(0.0, _num(row.get("sec")))
        code = str(row.get("code") or "")
        out.append(
            {
                "startAt": _text(start),
                "endAt": _text(end),
                "station": str(row.get("station") or ""),
                "code": code,
                "name": str(row.get("name") or code),
                "sec": sec,
                "secText": duration_text(sec),
                "rawSec": _num(row.get("raw_sec")),
                "planned": code in planned,
                "kind": "planned" if code in planned else "unplanned",
                "group": _group_of(code),
                "groupName": _group_name(code),
                "severity": _severity(code),
                "severityText": SEVERITY_TEXT[_severity(code)],
                "bucket": _bucket_of(sec),
                "bucketName": _bucket_name(_bucket_of(sec)),
                "prodDay": _prod_day(start) if start else "",
                "hour": start.hour if start else 0,
                "_start": start,
            }
        )
    return out


def _pareto(
    items: list[dict[str, Any]], key_fn, label_fn, *, limit: int = 0, order: str = "value"
) -> list[dict[str, Any]]:
    """按维度做 Pareto。``order="label"`` 时按 key 升序（小时轴用），累计值随序累计。"""
    buckets: dict[str, dict[str, Any]] = {}
    total = sum(item["sec"] for item in items)
    for item in items:
        key = key_fn(item)
        slot = buckets.setdefault(
            key, {"key": key, "name": label_fn(item), "events": 0, "sec": 0.0}
        )
        slot["events"] += 1
        slot["sec"] += item["sec"]
    if order == "label":
        rows = sorted(buckets.values(), key=lambda row: row["key"])
    else:
        rows = sorted(buckets.values(), key=lambda row: -row["sec"])
    if limit:
        rows = rows[:limit]
    running = 0.0
    for row in rows:
        row["sec"] = _round(row["sec"] or 0.0)
        row["secText"] = duration_text(row["sec"] or 0.0)
        row["share"] = _ratio(row["sec"] or 0.0, total)
        running += row["sec"] or 0.0
        row["cumulative"] = _ratio(running, total)
    return rows


def _sum(rows: list[dict[str, Any]], *, planned: bool | None = None, key: str = "sec") -> float:
    if planned is None:
        return sum(item[key] for item in rows)
    want = "planned" if planned else "unplanned"
    return sum(item[key] for item in rows if item["kind"] == want)


def _count(rows: list[dict[str, Any]], *, planned: bool | None = None) -> int:
    if planned is None:
        return len(rows)
    want = "planned" if planned else "unplanned"
    return sum(1 for item in rows if item["kind"] == want)


def _repeat_faults(
    items: list[dict[str, Any]], names: dict[str, str]
) -> list[dict[str, Any]]:
    """重复故障：同一 ``(工位, 报警码)`` ≥ 3 次且平均间隔 ≤ 72 h。"""
    groups: dict[tuple[str, str], list[dt.datetime]] = {}
    for item in items:
        if item["kind"] != "unplanned" or item["_start"] is None:
            continue
        groups.setdefault((item["station"], item["code"]), []).append(item["_start"])
    out = []
    for (station, code), stamps in groups.items():
        if len(stamps) < REPEAT_MIN_COUNT:
            continue
        stamps.sort()
        gaps = [
            (stamps[i + 1] - stamps[i]).total_seconds() / 3600.0
            for i in range(len(stamps) - 1)
        ]
        avg_gap = sum(gaps) / len(gaps) if gaps else 0.0
        if gaps and avg_gap > REPEAT_MAX_GAP_HOURS:
            continue
        sec = sum(item["sec"] for item in items if item["station"] == station and item["code"] == code and item["kind"] == "unplanned")
        out.append(
            {
                "station": station,
                "code": code,
                "name": names.get(code, code),
                "group": _group_of(code),
                "groupName": _group_name(code),
                "severity": _severity(code),
                "severityText": SEVERITY_TEXT[_severity(code)],
                "count": len(stamps),
                "sec": _round(sec),
                "secText": duration_text(sec),
                "avgGapHours": _round(avg_gap, 2),
                "minGapHours": _round(min(gaps), 2) if gaps else None,
                "firstAt": stamps[0].strftime("%Y-%m-%d %H:%M:%S"),
                "lastAt": stamps[-1].strftime("%Y-%m-%d %H:%M:%S"),
                "rule": f"同一工位同一报警码 ≥ {REPEAT_MIN_COUNT} 次且平均间隔 ≤ {REPEAT_MAX_GAP_HOURS:.0f} h",
            }
        )
    return sorted(out, key=lambda row: (-row["count"], -(row["sec"] or 0)))


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _union_seconds(items: list[dict[str, Any]]) -> float:
    """区间并集秒数。

    ``oee_service._mes_downtime`` 会把同一台设备上**重叠**的报警合并成一段，
    本模块的 Pareto 需要按事件逐条归因，不能合并。这里额外算一个并集值，
    专门用来和 OEE 页对齐 —— 两者差多少，就是重叠重复计了多少。
    """
    spans = sorted(
        (item["_start"], item["_start"] + dt.timedelta(seconds=item["sec"]))
        for item in items
        if item.get("_start") is not None and item["sec"] > 0
    )
    if not spans:
        return 0.0
    total = 0.0
    cur_begin, cur_end = spans[0]
    for begin, end in spans[1:]:
        if begin <= cur_end:
            if end > cur_end:
                cur_end = end
            continue
        total += (cur_end - cur_begin).total_seconds()
        cur_begin, cur_end = begin, end
    total += (cur_end - cur_begin).total_seconds()
    return total


def _station_rows(
    items: list[dict[str, Any]],
    span_rows: list[dict[str, Any]],
    names: dict[str, str],
    *,
    product_sec: float,
    day_count: int,
) -> list[dict[str, Any]]:
    takt: dict[str, float] = {}
    for row in span_rows:
        station = str(row.get("station") or "")
        packs = _num(row.get("packs"))
        if station and packs > 0:
            takt[station] = _num(row.get("sum_sec")) / packs

    codes = sorted({item["station"] for item in items} | set(takt))
    out = []
    total_unplanned = sum(item["sec"] for item in items if item["kind"] == "unplanned")
    for code in codes:
        mine = [item for item in items if item["station"] == code]
        unplanned = [item for item in mine if item["kind"] == "unplanned"]
        planned = [item for item in mine if item["kind"] == "planned"]
        u_sec = sum(item["sec"] for item in unplanned)
        p_sec = sum(item["sec"] for item in planned)
        per_code: dict[str, dict[str, Any]] = {}
        for item in unplanned:
            slot = per_code.setdefault(
                item["code"], {"sec": 0.0, "events": 0, "name": item.get("name", "")}
            )
            slot["sec"] += item["sec"]
            slot["events"] += 1
        top = max(per_code.items(), key=lambda kv: kv[1]["sec"]) if per_code else None
        takt_sec = takt.get(code)
        out.append(
            {
                "station": code,
                "stationName": names.get(code, ""),
                "events": len(mine),
                "unplannedEvents": len(unplanned),
                "plannedEvents": len(planned),
                "sec": _round(u_sec + p_sec),
                "secText": duration_text(u_sec + p_sec),
                "mergedSec": _round(_union_seconds(mine)),
                "unplannedSec": _round(u_sec),
                "unplannedText": duration_text(u_sec),
                "plannedSec": _round(p_sec),
                "plannedText": duration_text(p_sec),
                "share": _ratio(u_sec, total_unplanned),
                "shareOfWindow": _ratio(u_sec + p_sec, product_sec),
                "perDaySec": _round((u_sec + p_sec) / day_count) if day_count else None,
                "mttrSeconds": _round(u_sec / len(unplanned), 1) if unplanned else None,
                "mttrText": duration_text(u_sec / len(unplanned)) if unplanned else "—",
                "taktSeconds": _round(takt_sec, 1) if takt_sec else None,
                "lossPacks": (
                    _round(u_sec / takt_sec) if takt_sec and takt_sec > 0 else None
                ),
                "topCode": top[0] if top else "",
                # 报警**码**的中文名取自事件本身；不能用 names（那是工位名映射）
                "topCodeName": (top[1].get("name") or top[0]) if top else "",
                "topCodeSec": _round(top[1]["sec"]) if top else None,
                "topCodeShare": _ratio(top[1]["sec"], u_sec) if top else None,
                "empty": not mine,
            }
        )
    return sorted(out, key=lambda row: -(row["unplannedSec"] or 0))


def _trend(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    days: dict[str, dict[str, Any]] = {}
    for item in items:
        key = item["prodDay"]
        if not key:
            continue
        slot = days.setdefault(
            key, {"date": key, "events": 0, "unplannedSec": 0.0, "plannedSec": 0.0}
        )
        if item["kind"] == "unplanned":
            slot["unplannedSec"] += item["sec"]
            slot["events"] += 1
        else:
            slot["plannedSec"] += item["sec"]
    out = []
    for key in sorted(days):
        slot = days[key]
        out.append(
            {
                "date": key,
                "events": slot["events"],
                "unplannedSec": _round(slot["unplannedSec"]),
                "unplannedText": duration_text(slot["unplannedSec"]),
                "plannedSec": _round(slot["plannedSec"]),
                "plannedText": duration_text(slot["plannedSec"]),
            }
        )
    return out


# --------------------------------------------------------------------- 组装
def _normalize_parts(parts: Any) -> set[str]:
    if parts is None or parts == "":
        return set(PARTS)
    if isinstance(parts, str):
        raw = parts
        items = ["all"] if raw.strip() in ("all", "*") else raw.split(",")
    else:
        items = list(parts)
    wanted: set[str] = set()
    for item in items:
        key = str(item).strip().lower()
        if key in ("all", "*"):
            return set(PARTS)
        if key not in PARTS:
            raise ApiError(
                ErrorCode.BAD_PARAM,
                f"未知的片段：{item}",
                hint="可选 " + " / ".join(PARTS),
            )
        wanted.add(key)
    return wanted or set(PARTS)


def board(
    *,
    start: str = "",
    stop: str = "",
    station: str = "",
    anchor_mode: str = "auto",
    parts: Any = "all",
    bust: bool = False,
) -> dict[str, Any]:
    """停机智能分析主视图。任一段取数失败只降级，整页仍 200。"""
    wanted = _normalize_parts(parts)
    needle = _require_station(station)
    key = ("board", start, stop, needle, anchor_mode, ",".join(sorted(wanted)))
    return _cached(
        key, lambda: _board_impl(start, stop, needle, anchor_mode, wanted), bust=bust
    )


def _cached(key: tuple, builder, *, bust: bool) -> dict[str, Any]:
    now = time.time()
    if not bust:
        with _CACHE_LOCK:
            hit = _CACHE.get(key)
            if hit and now - hit[0] < CACHE_SECONDS:
                payload = dict(hit[1])
                payload["cache"] = {"hit": True, "ageSeconds": round(now - hit[0], 1)}
                return payload
    payload = builder()
    if len(_CACHE) > 32:
        _CACHE.clear()
    with _CACHE_LOCK:
        _CACHE[key] = (now, payload)
    payload["cache"] = {"hit": False, "ageSeconds": 0.0}
    return payload


def _board_impl(
    start: str, stop: str, station: str, anchor_mode: str, wanted: set[str]
) -> dict[str, Any]:
    anchor = anchor_of(anchor_mode)
    window = window_of(start, stop, anchor)
    begin, end = window["start"], window["stop"]
    degraded: list[dict[str, Any]] = []
    sql = sections_sql(begin, end)
    alarm_table_rows = _table_count("Pack_EquipmentAlarmLog")
    call_table_rows = _table_count("Pack_ButtonCallRecord")

    cls = _classification_cfg()
    planned_codes = set(cls["plannedCodes"])

    raw_events = _fetch(sql["events"], section="events", degraded=degraded, limit=20000)
    items = _events_of(raw_events, planned_codes)
    names = {item["code"]: item["name"] for item in items if item["name"]}
    if station:
        items = [item for item in items if item["station"] == station]

    span_rows = _fetch(sql["station_span"], section="station_span", degraded=degraded)
    try:
        from services.plan_service import _station_names

        station_names = _station_names()
    except Exception:  # pragma: no cover - 配置缺失不该影响主流程
        station_names = {}
    for row in span_rows:
        code = str(row.get("station") or "")
        if code and code not in station_names:
            station_names[code] = code

    span = _fetch(sql["span"], section="span", degraded=degraded, limit=1)
    product_sec = _num(span[0].get("productive_sec")) if span else 0.0
    day_count = _int(span[0].get("day_count")) if span else 0

    call_rows = _fetch(sql["calls"], section="calls", degraded=degraded)
    align = _fetch(sql["call_alignment"], section="call_alignment", degraded=degraded, limit=1)
    call_total = _int(align[0].get("calls")) if align else sum(_int(r.get("calls")) for r in call_rows)
    call_aligned = _int(align[0].get("aligned")) if align else 0
    if station:
        call_total = sum(_int(r.get("calls")) for r in call_rows if str(r.get("station")) == station)

    unplanned = [item for item in items if item["kind"] == "unplanned"]
    planned = [item for item in items if item["kind"] == "planned"]
    u_sec = sum(item["sec"] for item in unplanned)
    p_sec = sum(item["sec"] for item in planned)
    total_sec = u_sec + p_sec
    takt_line = 720.0
    try:
        from services.plan_service import _takt_seconds

        takt_line = _takt_seconds()
    except Exception:  # pragma: no cover
        pass
    # 有实测工序时优先用实测线体节拍（与计划页同一口径），配置 720s 只在
    # 没有工序数据时兜底，避免损失包数被高估/低估约 2 倍。
    measured_takts = [
        _num(row.get("sum_sec")) / _num(row.get("packs"))
        for row in span_rows
        if _num(row.get("packs")) > 0 and _num(row.get("sum_sec")) > 0
    ]
    if measured_takts:
        takt_line = max(measured_takts)

    run_sec = max(0.0, product_sec - u_sec)
    merged_all = _union_seconds(items)
    merged_unplanned = _union_seconds(unplanned)
    kpis: dict[str, Any] = {
        "unplannedSeconds": _round(u_sec),
        "unplannedText": duration_text(u_sec),
        "unplannedEvents": len(unplanned),
        "plannedSeconds": _round(p_sec),
        "plannedText": duration_text(p_sec),
        "plannedEvents": len(planned),
        "totalSeconds": _round(total_sec),
        "totalText": duration_text(total_sec),
        "totalEvents": len(items),
        "mergedSeconds": _round(merged_all),
        "mergedText": duration_text(merged_all),
        "mergedUnplannedSeconds": _round(merged_unplanned),
        "mergedUnplannedText": duration_text(merged_unplanned),
        "mergedUnplannedShare": _ratio(merged_unplanned, product_sec),
        "overlapSeconds": _round(max(0.0, total_sec - merged_all)),
        "overlapShare": _ratio(max(0.0, total_sec - merged_all), total_sec),
        "unplannedShare": _ratio(u_sec, product_sec),
        "plannedShare": _ratio(p_sec, product_sec),
        "shareOfWindow": _ratio(total_sec, product_sec),
        "runSeconds": _round(run_sec),
        "runText": duration_text(run_sec),
        "productiveSeconds": _round(product_sec),
        "productiveText": duration_text(product_sec),
        "taktSeconds": _round(takt_line, 1),
        "lossPacks": _round(u_sec / takt_line) if takt_line > 0 else None,
        "mttrSeconds": _round(u_sec / len(unplanned), 1) if unplanned else None,
        "mttrText": duration_text(u_sec / len(unplanned)) if unplanned else "—",
        "mttrMedianSeconds": _round(_median([i["sec"] for i in unplanned]), 1),
        "mttrMedianText": duration_text(_median([i["sec"] for i in unplanned]) or 0.0)
        if unplanned
        else "—",
        "mtbfSeconds": _round(run_sec / len(unplanned), 1) if unplanned else None,
        "mtbfText": duration_text(run_sec / len(unplanned)) if unplanned else "—",
        "mtbfHours": _round(run_sec / len(unplanned) / 3600.0, 2) if unplanned else None,
        "eventsPerDay": _round(len(items) / day_count, 2) if day_count else None,
        "unplannedPerDayText": duration_text(u_sec / day_count) if day_count else "—",
        "callCount": call_total,
        "callPerKPack": (
            # 各工位的 packs 是同一批包在不同工位的去重数，不能相加（会把
            # 1,660 包放大成 23,248）。取单工位最大覆盖包数作分母。
            _round(
                call_total
                / (max(_num(r.get("packs")) for r in span_rows) / 1000.0),
                1,
            )
            if span_rows and max(_num(r.get("packs")) for r in span_rows) > 0
            else None
        ),
        "callAlignedRate": _ratio(call_aligned, call_total),
        "dayCount": day_count,
    }

    buckets = []
    for _floor, key, name in DURATION_BUCKETS:
        hit = [item for item in items if item["bucket"] == key]
        sec = sum(item["sec"] for item in hit)
        buckets.append(
            {
                "key": key,
                "name": name,
                "count": len(hit),
                "sec": _round(sec),
                "secText": duration_text(sec),
                "share": _ratio(sec, total_sec),
            }
        )

    pareto = {
        "byCode": _pareto(items, lambda i: i["code"], lambda i: i["name"]),
        "byGroup": _pareto(items, lambda i: i["group"], lambda i: i["groupName"]),
        "byStation": _pareto(
            items, lambda i: i["station"], lambda i: station_names.get(i["station"], i["station"])
        ),
        "byHour": _pareto(
            items, lambda i: f"{i['hour']:02d}", lambda i: f"{i['hour']:02d}:00", order="label"
        ),
    }
    pareto["byKind"] = _pareto(
        items,
        lambda i: i["kind"],
        lambda i: "计划停机" if i["kind"] == "planned" else "非计划停机",
    )
    pareto["bySeverity"] = _pareto(
        items, lambda i: i["severity"], lambda i: SEVERITY_TEXT.get(i["severity"], "未知")
    )

    station_table = _station_rows(
        items, span_rows, station_names, product_sec=product_sec, day_count=day_count
    )
    repeat = _repeat_faults(items, names)
    trend = _trend(items)

    payload: dict[str, Any] = {
        "anchor": anchor,
        "window": {k: v for k, v in window.items() if k not in ("begin", "end")},
        "scope": {
            "station": station,
            "stationName": station_names.get(station, "") if station else "",
            "parts": sorted(wanted),
            "eventCount": len(items),
            "unplannedEvents": len(unplanned),
            "plannedEvents": len(planned),
            "productiveSeconds": _round(product_sec),
            "productiveText": duration_text(product_sec),
            "dayCount": day_count,
            "callCount": call_total,
        },
        "dataSources": {
            "alarmTable": "Pack_EquipmentAlarmLog",
            "alarmRows": alarm_table_rows,
            "callTable": "Pack_ButtonCallRecord",
            "callRows": call_table_rows,
            "available": bool(alarm_table_rows or call_table_rows),
            "note": (
                "整表行数，不受时间窗影响；为 0 时页面显示数据源空状态，"
                "不是「所选窗口内没有停机事件」。"
            ),
        },
        "caliber": {
            "classification": {
                "source": cls["source"],
                "version": cls["version"],
                "plannedCodes": cls["plannedCodes"],
                "planned": cls["planned"],
                "disclaimer": cls["disclaimer"],
                "measured": cls["measured"],
                "unplannedHint": cls["unplannedHint"],
                "notes": cls["notes"],
            },
            "items": [
                {
                    "key": "unplanned",
                    "label": "非计划停机时长",
                    "formula": "Σ(EndTime − StartTime)，按窗口裁剪；排除声明为计划的报警码",
                    "source": "dbo.Pack_EquipmentAlarmLog",
                    "note": "计划/非计划是声明口径，库里没有这个字段",
                },
                {
                    "key": "share",
                    "label": "停机占比",
                    "formula": "停机秒数 ÷ 可运行窗口秒数（每日首末有效工序跨度之和）",
                    "source": "Pack_RouteProcessLifeCycle",
                    "note": "分母不是 24 h 日历时间；与 OEE 可用率分母同源。"
                    "累计口径用 unplannedShare，线体实际停机用 mergedUnplannedShare",
                },
                {
                    "key": "lossPacks",
                    "label": "停机损失产能",
                    "formula": "停机秒数 ÷ 线体实际节拍",
                    "source": "conf/mock_line_config.json + 工序记录",
                    "note": "折算成等效整车包数，不是真实少产的数量",
                },
                {
                    "key": "mtbf",
                    "label": "MTBF / 平均无故障间隔",
                    "formula": "(可运行窗口 − 非计划停机秒) ÷ 非计划停机次数",
                    "source": "同上",
                    "note": "分母是运行时间，不是日历时间",
                },
                {
                    "key": "mttr",
                    "label": "MTTR / 平均修复时间",
                    "formula": "非计划停机秒数 ÷ 非计划停机次数",
                    "source": "dbo.Pack_EquipmentAlarmLog",
                    "note": "同时给中位数，避免被个别长停拉偏",
                },
                {
                    "key": "severity",
                    "label": "严重度",
                    "formula": "按报警码前缀映射（PWR→严重 / MAC·MAT→高 / MAN·MET→中 / MEA·ENV→低）",
                    "source": "AlarmCode",
                    "note": "AlarmLevel 是 varchar，中文已被存成 ??，不可用",
                },
                {
                    "key": "dedupe",
                    "label": "报警表与设备状态表",
                    "formula": "只读报警表，绝不与状态表相加",
                    "source": "Pack_EquipmentAlarmLog / Pack_EquipmentStatus",
                    "note": "状态表 OnlineMode=0 的记录数与报警数 1:1（728 = 728），是同一批数据",
                },
                {
                    "key": "overlap",
                    "label": "重叠报警",
                    "formula": "停机秒数按事件逐条累加；mergedSeconds 为区间并集",
                    "source": "dbo.Pack_EquipmentAlarmLog",
                    "note": (
                        "逐条累加会把同工位同时段的并行报警重复计入，Pareto 需要逐条归因所以保留；"
                        "页面同时给 mergedSeconds，与 OEE 页（合并重叠）对齐"
                    ),
                },
            ],
        },
        "gates": [dict(item) for item in _MAINT_GATES],
        "caveats": [
            "计划/非计划是按报警码声明的口径，不是库里实测的分类；换口径会等比例改变非计划时长与占比。",
            "停机秒数按事件逐条累加，同一工位同时段的多条报警会重复计入；与 OEE 页对比请用 mergedSeconds（区间并集）。",
            "MTTR / MTBF 由报警起止时刻推算，不是维修工单时长；并行报警会重复计入，"
            "故不能与工单口径直接对照（维修工单闭环率在本库算不出来，见门禁）。",
            "呼叫按钮（Pack_ButtonCallRecord）与报警是两条独立的流，只作旁证，不当维修工单用。",
            "停机损失产能是「秒数 ÷ 节拍」的折算值，不等于真实少产数量。",
            "预测性维护 5 项指标（健康分 / RUL / 预警准确率 / 工单闭环率 / 参数漂移）在本库都算不出来，走门禁，不估算。",
        ],
        "degraded": degraded,
    }
    if "kpis" in wanted:
        payload["kpis"] = kpis
    if "classification" in wanted:
        payload["classification"] = cls
    if "buckets" in wanted:
        payload["buckets"] = buckets
    if "pareto" in wanted:
        payload["pareto"] = pareto
    if "stations" in wanted:
        payload["stations"] = station_table
    if "repeat" in wanted:
        payload["repeat"] = {
            "items": repeat,
            "count": len(repeat),
            "rule": f"同一工位同一报警码 ≥ {REPEAT_MIN_COUNT} 次且平均间隔 ≤ {REPEAT_MAX_GAP_HOURS:.0f} h",
        }
    if "trend" in wanted:
        payload["trend"] = trend
    if "events" in wanted:
        payload["eventsPreview"] = [
            {k: v for k, v in item.items() if not k.startswith("_")}
            for item in sorted(items, key=lambda i: -i["sec"])[:MAX_EVENTS]
        ]
    if "gates" in wanted:
        payload["gates"] = [dict(item) for item in _MAINT_GATES]
    else:
        payload.pop("gates", None)
    return payload


# --------------------------------------------------------------------- 明细
def events(
    *,
    start: str = "",
    stop: str = "",
    station: str = "",
    group: str = "",
    code: str = "",
    kind: str = "",
    severity: str = "",
    page: int = 1,
    size: int = 50,
    anchor_mode: str = "auto",
) -> dict[str, Any]:
    """报警明细分页。过滤在 Python 侧做（窗口内最多几百条，无需多次取数）。"""
    wanted_kind = str(kind or "").strip().lower()
    if wanted_kind and wanted_kind not in ("planned", "unplanned"):
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"不支持的 kind：{kind}",
            hint="可选 planned / unplanned，留空表示全部",
        )
    wanted_sev = str(severity or "").strip().lower()
    if wanted_sev and wanted_sev not in SEVERITY_TEXT:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"不支持的 severity：{severity}",
            hint="可选 critical / high / mid / low / unknown",
        )
    size = max(1, min(int(size or 50), 500))
    page = max(1, int(page or 1))
    wanted_group = _require_group(group)

    payload = board(
        start=start,
        stop=stop,
        station=station,
        anchor_mode=anchor_mode,
        parts="events",
    )
    items = payload.get("eventsPreview") or []
    if wanted_group:
        items = [item for item in items if item["group"] == wanted_group]
    if code:
        items = [item for item in items if item["code"] == code]
    if wanted_kind:
        items = [item for item in items if item["kind"] == wanted_kind]
    if wanted_sev:
        items = [item for item in items if item["severity"] == wanted_sev]
    items = sorted(items, key=lambda item: (-(item["sec"] or 0), item["startAt"]))
    total = len(items)
    offset = (page - 1) * size
    return {
        "items": items[offset : offset + size],
        "total": total,
        "page": page,
        "size": size,
        "anchor": payload.get("anchor"),
        "window": payload.get("window"),
        # 复用 board 取数，降级信息必须透传，否则抽屉里的“部分失败”会被当成“就是这么少”。
        "degraded": payload.get("degraded") or [],
    }
