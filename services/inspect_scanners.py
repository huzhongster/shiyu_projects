# -*- coding: utf-8 -*-
"""例行化巡检的 6 个扫描器 —— 纯读、纯算、只吐 findings。

每个 ``scan_*`` 的签名统一是 ``(params: dict, *, run_id: str = "") -> dict``，
返回 ::

    {
      "findings": [Finding, ...],   # 命中项，空列表 = 本次巡检结论「正常」
      "scanned":  int,              # 本次实际看了多少行/多少个点
      "watermark": str,             # 数据截止时刻（页面据此说明「扫到哪一刻」）
      "note": str,                  # 降级说明：某个目标算不出来时写在这里
    }

``Finding`` 的键见 :func:`_finding`。**扫描器不写任何东西** —— 落库、去重、
状态机全在 :mod:`services.inspect_service`；通知在 :mod:`services.notify_service`。
这条边界让扫描器可以单独跑、单独测，也不会因为某次写入失败而重复跑一遍 MES 查询。

## 三个针对本数据集的口径

**(1) 桶（bucket）一律取「数据日期」，不取墙钟日期。**
MES 是冻结仿真集（最新时刻 2026-11-25 22:43，而库时钟已经走到次日上午），
若用墙钟日期做桶，同一份没变过的数据每过一个自然日就会开出一批**新**告警号。
取 ``anchor.at[:10]`` 之后，重复巡检只会让 ``occur_count`` 增长。

**(2) 计划停机不计入停机阈值和重复报警。**
``MET_CHANGEOVER`` / ``MET_FIRST_ARTICLE`` / ``MEA_CALIB`` / ``MAN_SHIFT_HANDOVER``
是换型、首件、校准、交接班，属于**计划内**停机（与 ``plan_service`` 同一份声明，
不重复维护）。把它们算进「单次停机超阈值」只会让告警变成噪音。
``params.include_planned = true`` 可以改回含计划停机。

**(3) 报警等级由 ``AlarmCode`` 前缀派生。**
``Pack_EquipmentAlarmLog.AlarmLevel`` / ``AlarmMessage`` 是 varchar 存中文，
读出来全是 ``??``（见 ``plan_service`` docstring），不可用。前缀 → 中文组的
映射复用 ``plan_service.ALARM_GROUP``。
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable

from core.api_errors import ApiError, ErrorCode
from services import data_service, plan_service, quality_service, spec_store

__all__ = [
    "SCANNERS",
    "DEFAULT_TARGETS",
    "CRITICAL_COLUMNS",
    "scan_spc",
    "scan_cpk",
    "scan_plan",
    "scan_downtime",
    "scan_alarm_repeat",
    "scan_spec_gap",
]

#: SPC / CPK 默认巡检对象 —— 与 ``conf/spec_limits.json`` 里已配规格限的三列对齐。
DEFAULT_TARGETS: tuple[dict[str, str], ...] = (
    {"table": "Pack_BatteryScrew", "column": "Torque"},
    {"table": "Pack_GlueData", "column": "GlueWidth"},
    {"table": "Pack_Welding", "column": "WeldDefocus"},
)

#: 数据治理巡检的「关键控制列」清单：这些是工艺/质量必须盯的数值列，
#: 没有规格限就意味着能力分析算不出来（见 ``spec_store.coverage`` 的设计意图）。
#: 只列**实测存在**的列（``catalog_service.table_detail`` 验证过），
#: 表名或列名写错会让巡检每轮报「未知列」，比漏检更糟。
CRITICAL_COLUMNS: tuple[dict[str, str], ...] = (
    {"table": "Pack_RouteProcessLifeCycle", "column": "CycleSeconds", "name": "单工序节拍", "unit": "s"},
    {"table": "Pack_BatteryScrew", "column": "Torque", "name": "拧紧扭矩", "unit": "N·m"},
    {"table": "Pack_BatteryScrew", "column": "Angle", "name": "拧紧角度", "unit": "°"},
    {"table": "Pack_BatteryScrew", "column": "Electric", "name": "电动力矩曲线值", "unit": "N·m"},
    {"table": "Pack_GlueData", "column": "GlueWidth", "name": "涂胶宽度", "unit": "mm"},
    {"table": "Pack_GlueData", "column": "GlueRatio", "name": "涂胶胶型比", "unit": ""},
    {"table": "Pack_GlueData", "column": "GlueVolume", "name": "涂胶量", "unit": "mm³"},
    {"table": "Pack_GlueData", "column": "GluePressureA", "name": "A 胶压力", "unit": "bar"},
    {"table": "Pack_Welding", "column": "WeldDefocus", "name": "焊接离焦量", "unit": "mm"},
    {"table": "Pack_Welding", "column": "WeldOuterPower", "name": "外环激光功率", "unit": "W"},
    {"table": "Pack_Welding", "column": "WeldShieldGasFlow", "name": "保护气流量", "unit": "L/min"},
)

#: 班次切分：与生产日 ``dayAnchorHour=8`` 一致 —— 08:00~20:00 白班，其余夜班。
SHIFT_DAY_START = 8
SHIFT_DAY_END = 20

#: 单次巡检最多返回多少条 findings（超出的丢弃并写进 note，避免一次炸出上千条）。
MAX_FINDINGS = 300

_TEMPLATE_KEYS = (
    "level",
    "source",
    "subject",
    "title",
    "detail",
    "metric",
    "value",
    "threshold",
    "unit",
    "rule_code",
    "rule_name",
    "bucket",
    "occurred_at",
    "payload",
)


# --------------------------------------------------------------------- 小工具
def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _clamp(value: Any, low: int, high: int, default: int) -> int:
    number = _int(value, default)
    return max(low, min(high, number))


def _params(params: Any) -> dict[str, Any]:
    return params if isinstance(params, dict) else {}


def _query(sql: str, limit: int = 20000) -> list[dict[str, Any]]:
    """唯一 SQL 出口 —— 先过只读守卫，与 ``plan_service._query`` 同一套规矩。"""
    try:
        kernel = data_service.kernel()
    except Exception as exc:  # noqa: BLE001
        raise ApiError(
            ErrorCode.STORE_UNAVAILABLE,
            "MES 数据库不可用，巡检无法读取业务数据",
            hint="检查 config/db_config.json 与 /health?deep=1 的 db 段",
            detail=f"{type(exc).__name__}: {exc}",
        ) from None
    check = kernel.guard(sql)
    if not getattr(check, "ok", False):
        raise ApiError(
            ErrorCode.SQL_FORBIDDEN,
            "巡检 SQL 未通过只读守卫",
            detail="; ".join(getattr(check, "errors", []) or []),
        )
    result = kernel.query(sql, max_rows=limit)
    if not result.ok:
        raise ApiError(ErrorCode.INTERNAL, "巡检取数失败", detail=result.message)
    return result.as_dicts()


def _anchor() -> dict[str, Any]:
    """双锚时钟（``auto``）—— 与生产看板同一套，页面上的时间才自洽。"""
    return plan_service.anchor_of("auto")


def _window(params: dict[str, Any], default_hours: int = 24) -> tuple[str, str, dict[str, Any], int]:
    """按 ``window_hours`` 贴着 **数据锚点** 回推窗口。"""
    anchor = _anchor()
    hours = _clamp(params.get("window_hours"), 1, 2160, default_hours)
    end = dt.datetime.strptime(anchor["at"], "%Y-%m-%d %H:%M:%S")
    begin = end - dt.timedelta(hours=hours)
    return (
        begin.strftime("%Y-%m-%d %H:%M:%S"),
        end.strftime("%Y-%m-%d %H:%M:%S"),
        anchor,
        hours,
    )


def _finding(**kwargs: Any) -> dict[str, Any]:
    """统一口径的命中项。缺的键补空串，落库时不用到处 ``.get``。"""
    item: dict[str, Any] = {key: kwargs.get(key, "") for key in _TEMPLATE_KEYS}
    item["payload"] = kwargs.get("payload") or {}
    return item


def _trim(findings: list[dict[str, Any]], note: list[str]) -> list[dict[str, Any]]:
    if len(findings) > MAX_FINDINGS:
        note.append(f"命中 {len(findings)} 条，仅保留前 {MAX_FINDINGS} 条")
        return findings[:MAX_FINDINGS]
    return findings


def _targets(params: dict[str, Any]) -> list[dict[str, str]]:
    raw = params.get("targets")
    if not isinstance(raw, list) or not raw:
        return [dict(item) for item in DEFAULT_TARGETS]
    items: list[dict[str, str]] = []
    for entry in raw:
        if isinstance(entry, dict):
            table = _text(entry.get("table")).strip()
            column = _text(entry.get("column")).strip()
        elif isinstance(entry, str) and "." in entry:
            table, column = (part.strip() for part in entry.split(".", 1))
        else:
            continue
        if table and column:
            items.append({"table": table, "column": column})
    return items or [dict(item) for item in DEFAULT_TARGETS]


def _call_quality(fn: Callable[..., dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    """调 ``quality_service``；表没有时间列时退化成全表（并让调用方记 note）。"""
    try:
        return fn(**kwargs)
    except ApiError as exc:
        if "没有时间列" not in _text(exc.message):
            raise
        kwargs.pop("start_time", None)
        kwargs.pop("end_time", None)
        return fn(**kwargs)


def _shift_of(moment: dt.datetime) -> str:
    """时刻 → 班次标签（``2026-11-25-白班``）。生产日 08:00 起算。"""
    hour = moment.hour
    if SHIFT_DAY_START <= hour < SHIFT_DAY_END:
        return f"{moment:%Y-%m-%d}-白班"
    day = moment.date() if hour >= SHIFT_DAY_END else (moment - dt.timedelta(days=1)).date()
    return f"{day:%Y-%m-%d}-夜班"


def _as_dt(value: Any) -> dt.datetime | None:
    return value if isinstance(value, dt.datetime) else None


# -------------------------------------------------------------- 1) SPC 判异
def scan_spc(params: Any, *, run_id: str = "") -> dict[str, Any]:
    """I-MR 控制图判异。

    **一个目标 × 一条规则 × 一个数据日 = 一条告警**。不是「一个越界点一条告警」：
    实测 24h 窗口内 ``Pack_BatteryScrew.Torque`` 有 261 个越界点，逐点开单会
    瞬间把台账刷成垃圾。同一天内反复巡检只累加 ``occur_count``。
    """
    cfg = _params(params)
    start, stop, anchor, hours = _window(cfg, 24)
    day = _text(anchor.get("at"))[:10]
    min_points = _clamp(cfg.get("min_points"), 2, 5000, 15)
    max_points = _clamp(cfg.get("max_points"), 20, 20000, 400)
    sigma_k = _num(cfg.get("sigma_k"), 3.0)
    targets = _targets(cfg)[: _clamp(cfg.get("max_targets"), 1, 50, 12)]

    findings: list[dict[str, Any]] = []
    note: list[str] = []
    scanned = 0
    evaluated = 0
    for target in targets:
        subject = f"{target['table']}.{target['column']}"
        try:
            result = _call_quality(
                quality_service.spc,
                table=target["table"],
                column=target["column"],
                start_time=start,
                end_time=stop,
                max_rows=max_points,
            )
        except ApiError as exc:
            note.append(f"{subject}：{exc.message}")
            continue
        status = _text(result.get("status"))
        points = _int(result.get("n"), 0)
        scanned += points
        if status != "ok":
            note.append(f"{subject}：{_text(result.get('message')) or status}（{points} 点）")
            continue
        if points < min_points:
            note.append(f"{subject}：样本 {points} 点 < 下限 {min_points} 点，跳过")
            continue
        buckets: dict[str, list[dict[str, Any]]] = {}
        for violation in result.get("violations") or []:
            buckets.setdefault(_text(violation.get("rule")), []).append(violation)
        if not buckets:
            continue
        for rule, hits in buckets.items():
            is_rule1 = rule == "rule1_beyond_3sigma"
            level = "红灯" if (is_rule1 and len(hits) >= 5) else ("判异" if is_rule1 else "预警")
            worst = max(hits, key=lambda item: abs(_num(item.get("value")) - _num(result.get("center"))))
            findings.append(
                _finding(
                    level=level,
                    source=f"{target['table']}.{target['column']}",
                    subject=subject,
                    title=(
                        f"{subject} 控制图判异：{len(hits)} 点超出 {sigma_k:g}σ 控制限"
                        if is_rule1
                        else f"{subject} 控制图判异：连续 7 点同侧"
                    ),
                    detail=(
                        f"窗口 {start} → {stop}，{points} 个点，控制限 {_num(result.get('lcl')):.4f} ~ "
                        f"{_num(result.get('ucl')):.4f}（中心线 {_num(result.get('center')):.4f}，"
                        f"σ={_num(result.get('sigma')):.4f}），最严重一点 {worst.get('value')}"
                        f"（{worst.get('ts') or '无时间列'}）"
                        if is_rule1
                        else f"窗口 {start} → {stop}，{points} 个点，连续 7 点落在中心线同一侧，过程存在系统性偏移"
                    ),
                    metric="violationCount",
                    value=str(len(hits)),
                    threshold=str(sigma_k),
                    unit="点",
                    rule_code="RULE1_3SIGMA" if is_rule1 else "RULE2_7SAME_SIDE",
                    rule_name="准则 1：超出 3σ 控制限" if is_rule1 else "准则 2：连续 7 点同侧",
                    bucket=day,
                    occurred_at=_text(worst.get("ts")) or stop,
                    payload={
                        "table": target["table"],
                        "column": target["column"],
                        "ucl": result.get("ucl"),
                        "lcl": result.get("lcl"),
                        "center": result.get("center"),
                        "sigma": result.get("sigma"),
                        "points": points,
                        "worst": worst,
                        "windowStart": start,
                        "windowStop": stop,
                        "windowHours": hours,
                    },
                )
            )
    return {
        "findings": _trim(findings, note),
        "scanned": scanned,
        "watermark": stop,
        "note": "；".join(note),
    }


# ------------------------------------------------------------ 2) 过程能力
def scan_cpk(params: Any, *, run_id: str = "") -> dict[str, Any]:
    """Cpk 分级。``warn_below`` / ``alarm_below`` 都是**绝对 Cpk 值**（1.33 / 1.00）。"""
    cfg = _params(params)
    start, stop, anchor, hours = _window(cfg, 168)
    day = _text(anchor.get("at"))[:10]
    warn_below = _num(cfg.get("warn_below"), 1.33)
    alarm_below = _num(cfg.get("alarm_below"), 1.0)
    min_samples = _clamp(cfg.get("min_samples"), 5, 100000, 30)
    max_rows = _clamp(cfg.get("max_rows"), 100, 200000, 8000)
    targets = _targets(cfg)[: _clamp(cfg.get("max_targets"), 1, 50, 12)]

    findings: list[dict[str, Any]] = []
    note: list[str] = []
    scanned = 0
    for target in targets:
        subject = f"{target['table']}.{target['column']}"
        try:
            result = _call_quality(
                quality_service.capability,
                table=target["table"],
                column=target["column"],
                start_time=start,
                end_time=stop,
                max_rows=max_rows,
                persist=False,  # 巡检不往 quality_store 落快照，那是能力分析页的职责
            )
        except ApiError as exc:
            note.append(f"{subject}：{exc.message}")
            continue
        status = _text(result.get("status"))
        overall = result.get("overall") or {}
        scanned += _int(overall.get("n"), 0)
        if status != "ok":
            note.append(f"{subject}：{_text(result.get('message')) or status}")
            continue
        samples = _int(overall.get("n"), 0)
        if samples < min_samples:
            note.append(f"{subject}：样本 {samples} < 下限 {min_samples}，跳过")
            continue
        cpk = overall.get("cpk")
        if cpk is None:
            note.append(f"{subject}：Cpk 无定义（{_text(overall.get('status'))}）")
            continue
        evaluated += 1
        value = _num(cpk)
        if value >= warn_below:
            continue
        spec = result.get("spec") or {}
        level = "红灯" if value < alarm_below else "预警"
        rule_code = "CPK_BELOW_ALARM" if value < alarm_below else "CPK_BELOW_WARN"
        floor = alarm_below if value < alarm_below else warn_below
        findings.append(
            _finding(
                level=level,
                source=f"{target['table']}.{target['column']}",
                subject=subject,
                title=f"{subject} 过程能力不足：Cpk {value:.2f} < {floor:.2f}",
                detail=(
                    f"窗口 {start} → {stop}（{hours} h），样本 {samples}，"
                    f"均值 {_num(overall.get('mean')):.4f}，σ {_num(overall.get('stdev')):.4f}，"
                    f"规格 {spec.get('lsl')} ~ {spec.get('usl')} {_text(spec.get('unit'))}"
                    f"（来源 {_text(spec.get('source'))}，修订 {spec.get('revision')}），"
                    f"预期不良 {_num(overall.get('ooc_ppm')):.0f} ppm"
                ),
                metric="cpk",
                value=f"{value:.4f}",
                threshold=f"{floor:.2f}",
                unit="",
                rule_code=rule_code,
                rule_name=f"Cpk 低于 {floor:.2f}（{'严重' if level == '红灯' else '预警'}线）",
                bucket=day,
                occurred_at=stop,
                payload={
                    "table": target["table"],
                    "column": target["column"],
                    "cpk": value,
                    "ppk": overall.get("ppk"),
                    "samples": samples,
                    "spec": spec,
                    "grade": overall.get("grade"),
                    "windowStart": start,
                    "windowStop": stop,
                    "windowHours": hours,
                },
            )
        )
    return {
        "findings": _trim(findings, note),
        "scanned": scanned,
        # 没有一条目标真正算出 Cpk（缺规范限/恒定列/样本不足）时，
        # 不能把「没命中」当成「存量告警已解决」。
        "complete": evaluated > 0,
        "watermark": stop,
        "note": "；".join(note),
    }


# ------------------------------------------------------------ 3) 计划达成
def scan_plan(params: Any, *, run_id: str = "") -> dict[str, Any]:
    """工单级欠产 / 未关闭。

    达成率用 **已生产数 ÷ 计划量**：优先 ``Factory_WorkOrder.ProducedQty``，
    ERP 为 0 时回退对应 MES 源表记录数；按 ``OrderType`` 区分电芯/模组/Pack。
    Pack 良品/NG 另列，不再用 Pack 表去算模组工单的达成率。
    """
    cfg = _params(params)
    start, stop, anchor, hours = _window(cfg, 168)
    day = _text(anchor.get("at"))[:10]
    warn = _num(cfg.get("shortfall_warn"), 0.02)
    alarm = _num(cfg.get("shortfall_alarm"), 0.08)
    max_orders = _clamp(cfg.get("max_orders"), 1, 2000, 200)
    if alarm < warn:
        alarm, warn = warn, alarm  # 写反了就按「严的当红线」处理，不报错

    # 与 plan_service 同一口径：OrderType 1=电芯 / 2/3=模组 / 4=Pack。
    # 原来只查 Pack_BatteryPackInfo 的 PackStatus=1，模组工单永远 good=0，
    # 于是 GD26112000009-9 这类模组单会被巡检误报成「欠产 475、达成 0%」。
    rows = _query(
        f"""
        SELECT w.WorkOrderCode AS wo, w.OrderType AS order_type,
               w.CustomerPartNo AS customer_part_no,
               w.RequiredQty AS required_qty, w.ProducedQty AS produced_qty,
               w.OrderStatus AS order_status,
               w.PlanStart AS plan_start, w.PlanEnd AS plan_end,
               ISNULL(p.pack_qty, 0) AS pack_qty,
               ISNULL(p.good_qty, 0) AS good_qty,
               ISNULL(m.module_qty, 0) AS module_qty,
               ISNULL(c.cell_qty, 0) AS cell_qty
        FROM dbo.Factory_WorkOrder w
        LEFT JOIN (
            SELECT WorkOrderCode, COUNT(*) AS pack_qty,
                   SUM(CASE WHEN PackStatus = {plan_service.GOOD_STATUS} THEN 1 ELSE 0 END) AS good_qty
            FROM dbo.Pack_BatteryPackInfo WHERE IsDeleted = 0 GROUP BY WorkOrderCode
        ) p ON p.WorkOrderCode = w.WorkOrderCode
        LEFT JOIN (
            SELECT WorkOrderNo, COUNT(*) AS module_qty
            FROM dbo.Module_ModuleInfo WHERE IsDeleted = 0 GROUP BY WorkOrderNo
        ) m ON m.WorkOrderNo = w.WorkOrderCode
        LEFT JOIN (
            SELECT work_order_no, COUNT(*) AS cell_qty
            FROM dbo.Module_CellIncomingData WHERE IsDeleted = 0 GROUP BY work_order_no
        ) c ON c.work_order_no = w.WorkOrderCode
        WHERE w.PlanEnd < '{stop}' AND w.PlanEnd >= '{start}'
        ORDER BY w.PlanEnd DESC
        """,
        limit=max_orders,
    )
    findings: list[dict[str, Any]] = []
    note: list[str] = []
    for row in rows:
        wo = _text(row.get("wo"))
        order_type = _int(row.get("order_type"), 0)
        required = _int(row.get("required_qty"), 0)
        produced = _int(row.get("produced_qty"), 0)
        if not wo or required <= 0:
            continue
        # 按工单类型取 MES 记录数：1 电芯 / 2、3 模组 / 4 Pack。
        if order_type == 1:
            mes_qty = _int(row.get("cell_qty"), 0)
        elif order_type in (2, 3):
            mes_qty = _int(row.get("module_qty"), 0)
        elif order_type == 4:
            mes_qty = _int(row.get("pack_qty"), 0)
        else:
            mes_qty = 0
        production_qty = produced if produced > 0 else mes_qty
        quality_known = order_type == 4
        good = _int(row.get("good_qty"), 0) if quality_known else None
        rate = production_qty / required
        shortfall = required - production_qty
        plan_end = _as_dt(row.get("plan_end"))
        level = ""
        rule_code = ""
        rule_name = ""
        if shortfall > 0 and 1.0 - rate >= alarm:
            level, rule_code = "红灯", "PLAN_SHORTFALL_ALARM"
            rule_name = f"计划达成率低于 {(1 - alarm) * 100:.0f}%"
        elif shortfall > 0 and 1.0 - rate >= warn:
            level, rule_code = "预警", "PLAN_SHORTFALL_WARN"
            rule_name = f"计划达成率低于 {(1 - warn) * 100:.0f}%"
        elif _int(row.get("order_status"), 0) != 3 and production_qty >= required:
            # 数量已经够了但工单没关 —— 数据治理问题，不影响交付但会污染后续统计
            level, rule_code = "预警", "PLAN_NOT_CLOSED"
            rule_name = "数量已达成但工单未关闭"
        if not level:
            continue
        good_text = f"{good} 台" if good is not None else "—（该工单类型无 Pack 良品口径）"
        findings.append(
            _finding(
                level=level,
                source="Factory_WorkOrder",
                subject=wo,
                title=(
                    f"{wo} 欠产 {shortfall} 台（达成率 {rate * 100:.1f}%）"
                    if rule_code != "PLAN_NOT_CLOSED"
                    else f"{wo} 数量已达成但工单仍为「生产中」"
                ),
                detail=(
                    f"计划 {required} 台，已生产 {production_qty} 台"
                    f"（ERP {produced} / MES {mes_qty}），良品 {good_text}；"
                    f"计划区间 {row.get('plan_start')} → {row.get('plan_end')}，"
                    f"工单状态 {row.get('order_status')}（3=已关闭）"
                ),
                metric="achievementRate" if rule_code != "PLAN_NOT_CLOSED" else "productionQty",
                value=f"{rate:.4f}" if rule_code != "PLAN_NOT_CLOSED" else str(production_qty),
                threshold=f"{1 - alarm:.2f}" if rule_code == "PLAN_SHORTFALL_ALARM"
                else (f"{1 - warn:.2f}" if rule_code == "PLAN_SHORTFALL_WARN" else str(required)),
                unit="",
                rule_code=rule_code,
                rule_name=rule_name,
                bucket=(plan_end.strftime("%Y-%m-%d") if plan_end else day),
                occurred_at=(plan_end.strftime("%Y-%m-%d %H:%M:%S") if plan_end else stop),
                payload={
                    "workOrder": wo,
                    "orderType": order_type,
                    "customerPartNo": _text(row.get("customer_part_no")),
                    "requiredQty": required,
                    "producedQty": produced,
                    "mesQty": mes_qty,
                    "productionQty": production_qty,
                    "goodQty": good,
                    "qualityKnown": quality_known,
                    "shortfallQty": shortfall,
                    "achievementRate": round(rate, 4),
                    "orderStatus": _int(row.get("order_status"), 0),
                    "planStart": _text(row.get("plan_start")),
                    "planEnd": _text(row.get("plan_end")),
                    "windowStart": start,
                    "windowStop": stop,
                    "windowHours": hours,
                },
            )
        )
    return {
        "findings": _trim(findings, note),
        "scanned": len(rows),
        "watermark": stop,
        "note": "；".join(note),
    }


# ------------------------------------------------------------ 4) 停机阈值
def scan_downtime(params: Any, *, run_id: str = "") -> dict[str, Any]:
    """停机阈值。两条规则：**单次事件**超长、**同站同班**累计超长。

    时长用 ``DATEDIFF(SECOND, StartTime, EndTime)`` 原样算，不做窗口裁剪 ——
    这里看的是「这次停机到底多久」，裁到窗口里会把跨零点的长停机说短。
    """
    cfg = _params(params)
    start, stop, anchor, hours = _window(cfg, 24)
    day = _text(anchor.get("at"))[:10]
    event_warn = _num(cfg.get("event_warn_minutes"), 30) * 60
    event_alarm = _num(cfg.get("event_alarm_minutes"), 120) * 60
    shift_warn = _num(cfg.get("shift_warn_minutes"), 60) * 60
    shift_alarm = _num(cfg.get("shift_alarm_minutes"), 240) * 60
    include_planned = bool(cfg.get("include_planned", False))
    max_events = _clamp(cfg.get("max_events"), 1, 20000, 2000)

    planned = ", ".join(f"'{code}'" for code in plan_service.PLANNED_ALARM_CODES)
    planned_filter = "" if include_planned else f" AND a.AlarmCode NOT IN ({planned})"

    events = _query(
        f"""
        SELECT a.ZoneCode AS station, a.AlarmCode AS alarm_code, a.StartTime AS began_at,
               a.EndTime AS ended_at, DATEDIFF(SECOND, a.StartTime, a.EndTime) AS seconds
        FROM dbo.Pack_EquipmentAlarmLog a
        WHERE a.StartTime >= '{start}' AND a.StartTime < '{stop}'
          AND a.EndTime IS NOT NULL{planned_filter}
        ORDER BY seconds DESC
        """,
        limit=max_events,
    )
    findings: list[dict[str, Any]] = []
    note: list[str] = []
    shift_totals: dict[tuple[str, str], dict[str, Any]] = {}
    for row in events:
        station = _text(row.get("station"))
        code = _text(row.get("alarm_code"))
        began = _as_dt(row.get("began_at"))
        seconds = _int(row.get("seconds"), 0)
        if not station or seconds <= 0:
            continue
        group = plan_service.ALARM_GROUP.get(code.split("_")[0], ("其它", "Other"))[0]
        event_day = began.strftime("%Y-%m-%d") if began else day
        shift = _shift_of(began) if began else f"{day}-白班"
        bucket = shift_totals.setdefault(
            (station, shift),
            {"station": station, "shift": shift, "seconds": 0, "events": 0, "codes": []},
        )
        bucket["seconds"] += seconds
        bucket["events"] += 1
        if code not in bucket["codes"]:
            bucket["codes"].append(code)

        if seconds < event_warn:
            continue
        level = "红灯" if seconds >= event_alarm else "预警"
        rule_code = "DT_EVENT_ALARM" if level == "红灯" else "DT_EVENT_WARN"
        floor = event_alarm if level == "红灯" else event_warn
        findings.append(
            _finding(
                level=level,
                source="Pack_EquipmentAlarmLog",
                subject=station,
                title=f"{station} 单次停机 {seconds / 60:.1f} 分钟，超{'红线' if level == '红灯' else '预警'}阈值",
                detail=(
                    f"{code}（{group}）{began} → {row.get('ended_at')}，"
                    f"持续 {seconds} s = {seconds / 60:.1f} min，阈值 {floor / 60:.0f} min"
                    + ("" if include_planned else "；计划停机已排除")
                ),
                metric="eventMinutes",
                value=f"{seconds / 60:.1f}",
                threshold=f"{floor / 60:.0f}",
                unit="min",
                rule_code=rule_code,
                rule_name=f"单次停机超过 {floor / 60:.0f} 分钟",
                bucket=event_day,
                occurred_at=(began.strftime("%Y-%m-%d %H:%M:%S") if began else stop),
                payload={
                    "station": station,
                    "alarmCode": code,
                    "group": group,
                    "seconds": seconds,
                    "beganAt": _text(began),
                    "endedAt": _text(row.get("ended_at")),
                    "shift": shift,
                    "windowStart": start,
                    "windowStop": stop,
                    "windowHours": hours,
                },
            )
        )

    for (station, shift), bucket in sorted(shift_totals.items(), key=lambda item: -item[1]["seconds"]):
        seconds = bucket["seconds"]
        if seconds < shift_warn:
            continue
        level = "红灯" if seconds >= shift_alarm else "预警"
        floor = shift_alarm if level == "红灯" else shift_warn
        rule_code = "DT_SHIFT_ALARM" if level == "红灯" else "DT_SHIFT_WARN"
        findings.append(
            _finding(
                level=level,
                source="Pack_EquipmentAlarmLog",
                subject=station,
                title=f"{station} {shift} 累计停机 {seconds / 60:.1f} 分钟，超班次阈值",
                detail=(
                    f"{bucket['events']} 次停机合计 {seconds} s = {seconds / 60:.1f} min，"
                    f"阈值 {floor / 60:.0f} min；涉及 {', '.join(bucket['codes'][:6])}"
                ),
                metric="shiftMinutes",
                value=f"{seconds / 60:.1f}",
                threshold=f"{floor / 60:.0f}",
                unit="min",
                rule_code=rule_code,
                rule_name=f"同站同班累计停机超过 {floor / 60:.0f} 分钟",
                bucket=shift,
                occurred_at=stop,
                payload={
                    "station": station,
                    "shift": shift,
                    "seconds": seconds,
                    "events": bucket["events"],
                    "codes": bucket["codes"],
                    "includePlanned": include_planned,
                    "windowStart": start,
                    "windowStop": stop,
                    "windowHours": hours,
                },
            )
        )
    if not include_planned:
        note.append(f"已排除计划停机码：{', '.join(plan_service.PLANNED_ALARM_CODES)}")
    return {
        "findings": _trim(findings, note),
        "scanned": len(events),
        "watermark": stop,
        "note": "；".join(note),
    }


# -------------------------------------------------------- 5) 设备报警重复
def scan_alarm_repeat(params: Any, *, run_id: str = "") -> dict[str, Any]:
    """同站同码反复报警 —— 典型的「修了但没修好」。

    计划停机码默认排除（换型/首件一天来两次是正常的）。``critical_groups``
    里的组（默认 MAC 设备 / MET 方法）一旦达到 ``repeat_warn`` 直接判红灯：
    设备类故障重复出现说明上次维修没找到根因。
    """
    cfg = _params(params)
    start, stop, anchor, hours = _window(cfg, 72)
    day = _text(anchor.get("at"))[:10]
    repeat_warn = _clamp(cfg.get("repeat_warn"), 2, 1000, 2)
    repeat_alarm = _clamp(cfg.get("repeat_alarm"), 2, 1000, 3)
    if repeat_alarm < repeat_warn:
        repeat_alarm = repeat_warn
    critical = cfg.get("critical_groups")
    critical_groups = {
        _text(item).upper() for item in (critical if isinstance(critical, list) else ["MAC", "MET"])
    }
    include_planned = bool(cfg.get("include_planned", False))
    max_groups = _clamp(cfg.get("max_groups"), 1, 5000, 200)

    planned = ", ".join(f"'{code}'" for code in plan_service.PLANNED_ALARM_CODES)
    planned_filter = "" if include_planned else f" AND a.AlarmCode NOT IN ({planned})"
    rows = _query(
        f"""
        SELECT a.ZoneCode AS station, a.AlarmCode AS alarm_code, COUNT(*) AS times,
               MIN(a.StartTime) AS first_at, MAX(a.StartTime) AS last_at,
               SUM(DATEDIFF(SECOND, a.StartTime, a.EndTime)) AS seconds
        FROM dbo.Pack_EquipmentAlarmLog a
        WHERE a.StartTime >= '{start}' AND a.StartTime < '{stop}'
          AND a.EndTime IS NOT NULL{planned_filter}
        GROUP BY a.ZoneCode, a.AlarmCode
        HAVING COUNT(*) >= {repeat_warn}
        ORDER BY times DESC, last_at DESC
        """,
        limit=max_groups,
    )
    findings: list[dict[str, Any]] = []
    note: list[str] = []
    for row in rows:
        station = _text(row.get("station"))
        code = _text(row.get("alarm_code"))
        times = _int(row.get("times"), 0)
        if not station or times < repeat_warn:
            continue
        prefix = code.split("_")[0]
        group = plan_service.ALARM_GROUP.get(prefix, ("其它", "Other"))[0]
        level = "红灯" if (times >= repeat_alarm or prefix.upper() in critical_groups) else "预警"
        floor = repeat_alarm if times >= repeat_alarm else repeat_warn
        rule_code = "ALM_REPEAT_ALARM" if level == "红灯" else "ALM_REPEAT_WARN"
        seconds = _int(row.get("seconds"), 0)
        findings.append(
            _finding(
                level=level,
                source="Pack_EquipmentAlarmLog",
                subject=f"{station}/{code}",
                title=f"{station} 的 {code} 在 {hours} 小时内重复 {times} 次",
                detail=(
                    f"{group}类报警，重复 {times} 次（阈值 {floor} 次），"
                    f"累计 {seconds / 60:.1f} min，首次 {row.get('first_at')}，最近 {row.get('last_at')}"
                    + ("；属重点组，达预警线即判红灯" if prefix.upper() in critical_groups else "")
                ),
                metric="repeatTimes",
                value=str(times),
                threshold=str(floor),
                unit="次",
                rule_code=rule_code,
                rule_name=f"{hours} 小时内重复报警 ≥ {floor} 次",
                bucket=day,
                occurred_at=_text(row.get("last_at")),
                payload={
                    "station": station,
                    "alarmCode": code,
                    "group": group,
                    "times": times,
                    "seconds": seconds,
                    "firstAt": _text(row.get("first_at")),
                    "lastAt": _text(row.get("last_at")),
                    "criticalGroup": prefix.upper() in critical_groups,
                    "windowStart": start,
                    "windowStop": stop,
                    "windowHours": hours,
                },
            )
        )
    if not include_planned:
        note.append("已排除计划停机码（换型/首件/校准/交接班）")
    return {
        "findings": _trim(findings, note),
        "scanned": len(rows),
        "watermark": stop,
        "note": "；".join(note),
    }


# ---------------------------------------------------------- 6) 规格限治理
def scan_spec_gap(params: Any, *, run_id: str = "") -> dict[str, Any]:
    """关键控制列缺规格限 / 规格限过期。

    桶固定为 ``ledger``：这类问题在**修好之前**是同一件事，不该每轮巡检开出新单。
    补齐规格限之后下一轮自动闭环（``spec_gap`` 在自动闭环白名单里）。
    """
    cfg = _params(params)
    stale_days = _clamp(cfg.get("stale_days"), 1, 3650, 180)
    max_items = _clamp(cfg.get("max_items"), 1, 2000, 200)
    wanted = cfg.get("tables")
    tables = {_text(item) for item in wanted} if isinstance(wanted, list) and wanted else set()
    lowered = {item.lower() for item in tables}
    today = _text(_anchor().get("at"))[:10]

    candidates = [
        item
        for item in CRITICAL_COLUMNS
        if not tables or item["table"] in tables or item["table"].lower() in lowered
    ][:max_items]

    findings: list[dict[str, Any]] = []
    note: list[str] = []
    for item in candidates:
        table, column = item["table"], item["column"]
        subject = f"{table}.{column}"
        try:
            stored = spec_store.spec_for(table, column)
        except ApiError as exc:
            note.append(f"{subject}：{exc.message}")
            continue
        if not stored:
            findings.append(
                _finding(
                    level="预警",
                    source="conf/spec_limits.json",
                    subject=subject,
                    title=f"{item['name']}（{subject}）缺少规格限",
                    detail=(
                        f"{item['name']}是关键控制列（单位 {item['unit'] or '—'}），"
                        "没有 LSL/USL 就无法做 Cpk 与越限判定，相关看板会长期空白"
                    ),
                    metric="specMissing",
                    value="0",
                    threshold="1",
                    unit="",
                    rule_code="SPEC_MISSING",
                    rule_name="关键控制列未配置规格限",
                    bucket="ledger",
                    occurred_at=today,
                    payload={"table": table, "column": column, "name": item["name"], "unit": item["unit"]},
                )
            )
            continue
        updated = _text(stored.get("updated_at") or stored.get("revision_at"))[:10]
        age = None
        if updated:
            try:
                age = (dt.date.fromisoformat(today) - dt.date.fromisoformat(updated)).days
            except ValueError:
                age = None
        if age is not None and age > stale_days:
            findings.append(
                _finding(
                    level="预警",
                    source="conf/spec_limits.json",
                    subject=subject,
                    title=f"{subject} 的规格限已 {age} 天未复核",
                    detail=(
                        f"当前 {stored.get('lsl')} ~ {stored.get('usl')} {stored.get('unit') or ''}，"
                        f"最后更新 {updated}（阈值 {stale_days} 天），来源 {stored.get('source')}"
                    ),
                    metric="specAgeDays",
                    value=str(age),
                    threshold=str(stale_days),
                    unit="天",
                    rule_code="SPEC_STALE",
                    rule_name=f"规格限超过 {stale_days} 天未复核",
                    bucket="ledger",
                    occurred_at=today,
                    payload={"table": table, "column": column, "updatedAt": updated, "ageDays": age},
                )
            )
    return {
        "findings": _trim(findings, note),
        "scanned": len(candidates),
        "watermark": today,
        "note": "；".join(note),
    }


#: kind → 扫描器。``inspect_service._scanner_of`` 是唯一取用点。
SCANNERS: dict[str, Callable[..., dict[str, Any]]] = {
    "spc": scan_spc,
    "cpk": scan_cpk,
    "plan": scan_plan,
    "downtime": scan_downtime,
    "alarm_repeat": scan_alarm_repeat,
    "spec_gap": scan_spec_gap,
}
