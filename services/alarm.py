# -*- coding: utf-8 -*-
"""services.alarm —— 报警中心（``/alarm/*`` 的 ``data``）。

## 两类报警，来源完全不同

| 类别 | 编号 | 来源 | 数量 |
|---|---|---|---|
| 故事型 | ``ALM-S1..S5`` | ``poc_ground_truth`` GT-01..05 + 锚定记录 | 5 |
| 刷屏型 | ``ALM-B001..B030`` | ``mes_spc_event`` 逐行 | 30 |

``ALM-S*`` 是验收剧本（"面漆膜厚/色差超限 → 色漆黏度超标 → 二级供应商"这类
可追问的完整链路），库里**没有**对应的告警表，所以 ``id / level / source /
title`` 由本模块的 :data:`STORY_META` 常量给出，其余字段全部从数据推导：

* ``point`` / ``equipment`` / ``batch`` / ``time`` ← ``poc_ground_truth.rel_record``
  里那串 ``R203849,R203850,…`` **真记录号**回查 ``mes_paint_param_result``。
  这一步是整个模块的关键：真值表从"关键词猜"升级成"记录级锚定"。
* ``affected`` ← 用锚定出来的 ``(批次, 日期, 点位集合)`` 重新
  ``COUNT(DISTINCT vin)``。**不能**直接数 ``rel_record`` 里的记录号 ——
  GT-01 那串被截断成"…等72条"，直接数只有 12 条。
* ``rootCause`` ← ``truth_dim / truth_cause / certainty / evidence / resp_supplier``
  （字段名改成 ``dim / cause / certainty / evidence / supplier``，
  见 :mod:`routes.api_v1._leak_guard` 的泄漏约定）。
* ``action`` ← ``mes_rectify_order`` 里对应工单（:data:`STORY_META` 的 ``rw`` 列）。
* ``trace.chain`` ← ``mes_trace_link`` 按 ``(rel_equipment, material_lot)``
  精确命中，**不需要**人工映射表。
* ``trace.conclusion`` ← ``mes_trace_link.conclusion``，
  由路由层交给 ``_leak_guard.redact()`` 置空。

## ``GT-05`` 是设备故事，没有参数记录

它的 ``rel_record`` 是 ``"TS: SPMT02/.../EAU102FAN061_MA1 轴承温度"`` 而不是记录号，
所以走 :func:`_equipment_story`：从 ``mes_equipment_health`` 找出 EAU102
越过阈值的**首个快照日**，再从 ``mes_paint_param_result`` 数该设备
此后的车辆数。``point`` 填设备 uid（前端「报警点位」一栏照样显示，
且能一眼看出不是参数点问题）。

## 未做（Phase C/D）

``jac_alarm_ack`` 是空的（确认/派单落库表），所以 ``status`` 直接由
``mes_rectify_order.status`` 推导，接口仍收 ``status`` 过滤参数。
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

from core.api_errors import not_found
from routes.api_v1.envelope import (
    as_float,
    clamp_int,
    fmt_time,
    nn,
    now,
    parse_time,
    resolve_window,
    round_or_none,
)
from services import points as points_service

from core.cache import ttl_cache
from skills._shared import jac_db

__all__ = [
    "STORY_IDS",
    "LEVELS",
    "all_alarms",
    "detail",
    "listing",
    "stats",
]

#: 报警等级三档（与 ``overview.SPC_LEVELS`` / ``spc.SPC_LEVELS`` 同源）
LEVELS = ("红灯", "判异", "预警")

#: 状态取值：闭环看工单，未挂工单的一律"待处理"
STATUS_CLOSED = "已闭环"
STATUS_OPEN = "进行中"
STATUS_NEW = "待处理"

#: 故事型报警的**人工标签**（库里没有告警表，这四列只能写死）
#:
#: 每条都注明了锚点，改动前先跑 ``services.alarm.all_alarms()`` 看是否还对得上。
#: ``spc`` 是触发时点的 SPC 事件号（决定 ``time``），``None`` 表示用首个
#: 异常涂装参数记录的时间；``rw`` 是关联整改工单，决定 ``status`` 和 ``action``。
STORY_META: tuple[dict[str, Any], ...] = (
    {
        "id": "ALM-S1",
        "gt": "GT-01",
        "level": "红灯",
        "source": "SPC判异",
        "title": "面漆膜厚/色差连续超上限",
        # SPC-001 = MQ-01 连续7点同侧（2026-11-03 10:05），紧跟的 SPC-004..015 是红灯
        "spc": "SPC-001",
        "rw": ("RW001", "RW008"),
    },
    {
        "id": "ALM-S2",
        "gt": "GT-02",
        "level": "判异",
        "source": "缺陷",
        "title": "面漆桔皮，断面风速不足",
        # 无对应 SPC 事件（桔皮走的是缺陷事件，不是判异规则）
        "spc": None,
        "rw": ("RW005",),
    },
    {
        "id": "ALM-S3",
        "gt": "GT-03",
        "level": "判异",
        "source": "SPC判异",
        "title": "中涂 PMT 连续偏高，疑似 EW101 轴承磨损",
        # SPC-016 = ZT-08 连续7点上升（2026-11-07 09:40）
        "spc": "SPC-016",
        "rw": ("RW004",),
    },
    {
        "id": "ALM-S4",
        "gt": "GT-04",
        "level": "预警",
        "source": "缺陷",
        "title": "面漆光泽/色差异常（闪干与清线不当）",
        "spc": None,
        "rw": ("RW006",),
    },
    {
        "id": "ALM-S5",
        "gt": "GT-05",
        "level": "预警",
        "source": "预测维护",
        "title": "EAU102 轴承温度缓升越过阈值",
        "spc": None,
        "rw": ("RW007",),
    },
)

#: 故事型报警编号（前端"故事线"筛选按此判断）
STORY_IDS: tuple[str, ...] = tuple(m["id"] for m in STORY_META)

_RECORD_RE = re.compile(r"R\d{6}")

#: GT-05 设备故事锚定的设备 uid（注册表 physical_key：区域/系统/设备）
GT05_EQUIPMENT = "SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1"


# ============================================================
# 原始表读取
# ============================================================
def _ground_truth() -> dict[str, dict[str, Any]]:
    """``poc_ground_truth`` → ``{gt_id: row}``（5 行，无需缓存）。"""
    rows = jac_db.query("SELECT * FROM poc_ground_truth ORDER BY gt_id", limit=20)
    return {nn(r.get("gt_id")) or "": r for r in rows}


def _rectify_orders() -> dict[str, dict[str, Any]]:
    """``mes_rectify_order`` → ``{rw_no: row}``（8 行）。"""
    rows = jac_db.query("SELECT * FROM mes_rectify_order ORDER BY rw_no", limit=50)
    return {nn(r.get("rw_no")) or "": r for r in rows}


def _trace_links() -> list[dict[str, Any]]:
    """``mes_trace_link``（5 行）—— 注意 ``t1/t2/t3_supplier`` 有前导空格。"""
    return jac_db.query("SELECT * FROM mes_trace_link ORDER BY trace_id", limit=20)


def _spc_event_row(spc_id: str) -> dict[str, Any] | None:
    return jac_db.query_one(
        "SELECT spc_id, point_id, trigger_time, alarm_level, rule_name "
        "FROM mes_spc_event WHERE spc_id = %s",
        [spc_id],
    )


# ============================================================
# 记录级锚定
# ============================================================
def _anchor(gt_row: dict[str, Any]) -> dict[str, Any] | None:
    """把 ``rel_record`` 里的记录号回查成 ``(点位, 设备, 批次, 时间, 受影响车辆)``。

    Returns:
        ``None`` 表示该真值行没有记录号（GT-05 是时序故事）。
    """
    record_ids = _RECORD_RE.findall(str(gt_row.get("rel_record") or ""))
    if not record_ids:
        return None

    marks = ",".join(["%s"] * len(record_ids))
    rows = jac_db.query(
        "SELECT point_id, equipment_id, batch_no, status_code, ts "
        f"FROM mes_paint_param_result WHERE record_id IN ({marks})",
        record_ids,
        limit=len(record_ids) + 10,
    )
    if not rows:
        return None

    # 按时间排序后再统计：计数相同时取**最早出现**的点位作主点位
    ordered = sorted(rows, key=lambda r: r["ts"])
    points = sorted({str(r["point_id"]) for r in ordered})
    seen: list[str] = []
    counts: Counter[str] = Counter()
    for r in ordered:
        pid = str(r["point_id"])
        if pid not in counts:
            seen.append(pid)
        counts[pid] += 1
    primary = max(counts, key=lambda p: (counts[p], -seen.index(p))) if counts else None

    tools = Counter(str(r["equipment_id"]) for r in ordered)
    lots = Counter(str(r["batch_no"]) for r in ordered if nn(r.get("batch_no")))
    first_ts = ordered[0]["ts"]

    return {
        "points": points,
        "primary": primary,
        "equipment": tools.most_common(1)[0][0] if tools else None,
        "batch": lots.most_common(1)[0][0] if lots else None,
        "time": fmt_time(first_ts),
        "date": str(first_ts)[:10],
        "recordCount": len(record_ids),
    }


def _affected(anchor: dict[str, Any]) -> int:
    """锚定后重算受影响车辆数（``rel_record`` 被截断，不能直接数）。"""
    points = anchor.get("points") or []
    batch = nn(anchor.get("batch"))
    date = nn(anchor.get("date"))
    if not points or not batch or not date:
        return 0
    marks = ",".join(["%s"] * len(points))
    row = jac_db.query_one(
        "SELECT COUNT(DISTINCT vin) AS v FROM mes_paint_param_result "
        f"WHERE status_code = 'NOK' AND batch_no = %s AND DATE(ts) = %s "
        f"AND point_id IN ({marks})",
        [batch, date] + points,
    )
    return int((row or {}).get("v") or 0)


# ============================================================
# 子对象组装
# ============================================================
def _root_cause(gt_row: dict[str, Any]) -> dict[str, Any]:
    return {
        "dim": nn(gt_row.get("truth_dim")),
        "cause": nn(gt_row.get("truth_cause")),
        "certainty": nn(gt_row.get("certainty")),
        "evidence": nn(gt_row.get("evidence")),
        "supplier": nn(gt_row.get("resp_supplier")),
        "level": nn(gt_row.get("level_code")),
        "abnormal": nn(gt_row.get("abnormal_desc")),
    }


def _chain_of_link(link: dict[str, Any]) -> list[str]:
    """``mes_trace_link`` 一行 → 弹窗里的追溯链（字符串数组）。"""
    def _t(key: str) -> str:
        return str(nn(link.get(key)) or "").strip()

    chain = [
        f"{_t('part_name')} · 批次 {_t('material_lot')}",
        f"一级供应商 {_t('t1_supplier')}",
        f"二级供应商 {_t('t2_supplier')}",
        f"T3 供应商 {_t('t3_supplier')}",
    ]
    abnormal = _t("rel_abnormal")
    if abnormal:
        chain.append(abnormal)
    return chain


def _trace_of(anchor: dict[str, Any], links: list[dict[str, Any]]) -> dict[str, Any]:
    """按 ``(设备, 批次)`` 精确命中追溯链（5 行一手工映射都不需要）。"""
    equipment = nn(anchor.get("equipment"))
    batch = nn(anchor.get("batch"))
    link = next(
        (
            x
            for x in links
            if str(nn(x.get("rel_equipment")) or "").strip() == equipment
            and str(nn(x.get("material_lot")) or "").strip() == batch
        ),
        None,
    )
    chain = _chain_of_link(link) if link else [f"设备 {equipment} · 批次 {batch}"]
    return {
        "batch": batch,
        "chain": chain,
        "equipment": equipment,
        "affected": _affected(anchor),
        # 结论字段，路由层会过 _leak_guard.redact() → 默认 null
        "conclusion": nn(link.get("conclusion")) if link else None,
        "linkId": nn(link.get("trace_id")) if link else None,
        "direction": nn(link.get("direction")) if link else None,
    }


def _action_of(orders: dict[str, dict[str, Any]], rw_nos: tuple[str, ...]) -> tuple[dict[str, Any] | None, str]:
    """``mes_rectify_order`` → 弹窗"处置"块 + 报警状态。"""
    rows = [orders[x] for x in rw_nos if x in orders]
    if not rows:
        return None, STATUS_NEW

    closed = all(str(nn(r.get("status")) or "") == STATUS_CLOSED for r in rows)
    action = {
        "rw": "/".join(str(nn(r.get("rw_no"))) for r in rows),
        "dept": nn(rows[0].get("resp_dept")),
        "person": nn(rows[0].get("resp_person")),
        "measure": "；".join(str(nn(r.get("measure")) or "") for r in rows if nn(r.get("measure"))),
        "result": "；".join(
            str(nn(r.get("verify_result")) or "") for r in rows if nn(r.get("verify_result"))
        ) or None,
        "plan": fmt_time(rows[0].get("plan_finish")),
        "actual": fmt_time(rows[0].get("actual_finish")),
        "closed": closed,
    }
    status = STATUS_CLOSED if closed else (
        STATUS_OPEN if any(str(nn(r.get("status")) or "") == STATUS_OPEN for r in rows) else STATUS_NEW
    )
    return action, status


def _equipment_story(gt_row: dict[str, Any], orders: dict[str, dict[str, Any]],
                     rw_nos: tuple[str, ...]) -> dict[str, Any]:
    """GT-05 专用：设备时序故事，无参数记录号可锚定。"""
    tool = GT05_EQUIPMENT

    info = jac_db.query_one(
        "SELECT equipment_id, device_name, line_name, area_name "
        "FROM mes_equipment WHERE equipment_id = %s",
        [tool],
    ) or {}
    # 首个越过阈值的快照 → 报警起点
    first = jac_db.query_one(
        "SELECT snapshot_date, current_value, threshold_value, degrade_metric, health_score "
        "FROM mes_equipment_health WHERE equipment_id = %s AND current_value > threshold_value "
        "ORDER BY snapshot_date LIMIT 1",
        [tool],
    )
    since = first["snapshot_date"] if first else None
    affected = 0
    if since:
        row = jac_db.query_one(
            "SELECT COUNT(DISTINCT vin) AS v FROM mes_paint_param_result "
            "WHERE equipment_id = %s AND DATE(ts) >= %s",
            [tool, str(since)[:10]],
        )
        affected = int((row or {}).get("v") or 0)

    name = str(nn(info.get("device_name")) or tool).strip()
    line = str(nn(info.get("line_name")) or "").strip()
    metric = str(nn(first.get("degrade_metric")) if first else "" or "").strip()
    chain = [f"{tool} {name} · {line}".strip()]
    if first:
        chain.append(
            f"{metric} {round_or_none(as_float(first.get('current_value')), 1)}"
            f" / 阈值 {round_or_none(as_float(first.get('threshold_value')), 1)}"
            f"（{fmt_time(first.get('snapshot_date'))} 起越限）"
        )
    action, status = _action_of(orders, rw_nos)
    if action:
        chain.append(f"整改工单 {action['rw']}：{action.get('measure') or ''}".strip())

    # 报警时间取**整改工单创建时间**（预测维护的触发点），
    # 温度越限起点（10-24）只写进链路，否则这条报警会被埋进两个月前的历史。
    rw_row = orders.get(rw_nos[0]) if rw_nos else None
    alarm_time = fmt_time((rw_row or {}).get("create_time")) or (
        fmt_time(first.get("snapshot_date")) if first else None
    )
    return {
        "id": None,  # 由调用方填
        "level": None,
        "source": None,
        "title": None,
        "time": alarm_time,
        "point": tool,
        "status": status,
        "rootCause": _root_cause(gt_row),
        "trace": {
            "batch": None,
            "chain": chain,
            "equipment": tool,
            "affected": affected,
            "conclusion": None,
            "linkId": None,
            "direction": None,
        },
        "action": action,
    }


def _story_alarms() -> list[dict[str, Any]]:
    gts = _ground_truth()
    orders = _rectify_orders()
    links = _trace_links()

    out: list[dict[str, Any]] = []
    for meta in STORY_META:
        gt_row = gts.get(meta["gt"])
        if not gt_row:
            continue

        anchor = _anchor(gt_row)
        if anchor is None:
            item = _equipment_story(gt_row, orders, meta["rw"])
            if item["time"] is None:
                item["time"] = fmt_time((orders.get(meta["rw"][0]) or {}).get("create_time"))
        else:
            action, status = _action_of(orders, meta["rw"])
            time_value = None
            point_value = anchor.get("primary")
            if meta["spc"]:
                ev = _spc_event_row(meta["spc"])
                time_value = fmt_time((ev or {}).get("trigger_time"))
                # 有 SPC 锚点时以事件点位为准（判异规则盯的就是那一个点）
                point_value = nn((ev or {}).get("point_id")) or point_value
            item = {
                "time": time_value or anchor["time"],
                "point": point_value,
                "status": status,
                "rootCause": _root_cause(gt_row),
                "trace": _trace_of(anchor, links),
                "action": action,
            }

        item.update(
            {
                "id": meta["id"],
                "level": meta["level"],
                "source": meta["source"],
                "title": meta["title"],
                "kind": "story",
                # 顶层 rw 供列表「关联工单」列直接渲染；故事型报警的工单号
                # 在 action.rw 里（RW001/RW008 这种多单合并用 / 连接）
                "rw": (item.get("action") or {}).get("rw"),
                "points": (anchor or {}).get("points") or [],
                "gtId": meta["gt"],
            }
        )
        out.append(item)
    return out


def _batch_alarms() -> list[dict[str, Any]]:
    """``mes_spc_event`` 30 行 → ``ALM-B001..B030``，三个子对象一律 null。

    这些是规则引擎逐条刷出来的单点判异，本来就没有根因/追溯/整改，
    前端弹窗按 ``v-if`` 留空即可（契约检查也允许 null）。
    """
    rows = jac_db.query(
        "SELECT spc_id, point_id, rule_name, trigger_time, actual_value, "
        "       lcl, cl, ucl, alarm_level, vin, disposition "
        "FROM mes_spc_event ORDER BY trigger_time DESC, spc_id DESC",
        limit=200,
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        spc_id = str(nn(row.get("spc_id")) or "")
        suffix = spc_id.split("-")[-1]
        point = str(nn(row.get("point_id")) or "")
        meta = points_service.get_point(point) or {}
        out.append(
            {
                "id": f"ALM-B{suffix}",
                "eventId": spc_id,
                "kind": "event",
                "level": nn(row.get("alarm_level")) or "预警",
                "source": "SPC判异",
                "title": f"{point} {nn(row.get('rule_name')) or '判异'}",
                "time": fmt_time(row.get("trigger_time")),
                "point": point,
                "part": meta.get("part"),
                "station": meta.get("station"),
                "equipment": meta.get("equipment"),
                "value": round_or_none(as_float(row.get("actual_value")), 3),
                "lcl": round_or_none(as_float(row.get("lcl")), 3),
                "cl": round_or_none(as_float(row.get("cl")), 3),
                "ucl": round_or_none(as_float(row.get("ucl")), 3),
                "vin": nn(row.get("vin")),
                "disposition": nn(row.get("disposition")),
                "status": STATUS_NEW,
                "rootCause": None,
                "trace": None,
                "action": None,
            }
        )
    return out


# ============================================================
# 运行期实例池（巡检产出，``jac_paint_agent.jac_alarm_event``）
# ============================================================
def _inspect_alarms() -> list[dict[str, Any]]:
    """巡检产出的告警实例 → 报警中心同构行（``kind="inspect"``）。

    两个池必须同构：前端 ``AlarmCenter.vue`` / ``AlarmModal.vue`` 只有一套渲染分支，
    字段少一个就是 ``undefined``。

    为什么要合并：改造前报警中心只看 ``mes_spc_event`` + 真值剧本，那些行是
    **只读推导**的，既不能确认也不能派单；巡检实例才是可闭环的那一份。
    默认 ``pool="mes"`` 保持旧视图不变（否则 100+ 实例会把剧本挤出第一页），
    要统一视图显式传 ``pool="all"``。
    """
    try:
        from services import inspect as inspect_service

        rows = inspect_service.all_alarm_rows()
    except Exception:  # pragma: no cover - 归档库不可用时退化为只看剧本池
        return []
    out: list[dict[str, Any]] = []
    for a in rows:
        out.append(
            {
                "id": a.get("alarmId"),
                "alarmId": a.get("alarmId"),
                "kind": "inspect",
                "pool": "inspect",
                "inspectKind": a.get("kind"),
                "level": a.get("level"),
                "source": a.get("source"),
                "title": a.get("title"),
                "time": a.get("time"),
                # 点位列对设备/工单/供应商类没有意义，用 subject 兼顾
                "point": a.get("point") or a.get("subject"),
                "part": a.get("part"),
                "station": a.get("station"),
                "equipment": a.get("equipment") or a.get("tool"),
                "detail": a.get("detail"),
                "metric": a.get("metric"),
                "value": a.get("value"),
                "threshold": a.get("threshold"),
                "ruleCode": a.get("ruleCode"),
                "ruleName": a.get("ruleName"),
                "status": a.get("status"),
                "occurCount": a.get("occurCount"),
                "muteUntil": a.get("muteUntil"),
                "ackBy": a.get("ackBy"),
                "ackNote": a.get("ackNote"),
                "rw": a.get("rw"),
                "runId": a.get("runId"),
                "rootCause": a.get("rootCause"),
                "trace": None,
                "action": a.get("action"),
            }
        )
    return out


# ============================================================
# 对外接口
# ============================================================
@ttl_cache(120, name="services.alarm.all_alarms")
def all_alarms() -> list[dict[str, Any]]:
    """全部报警（剧本 5 + 事件 30 + 巡检实例 N），按时间倒序。

    同一 ``alarm_id`` 同时存在于两池时（历史报警被 ``adopt_alarm`` 收养后
    就是这种情况）**合成一条**：时间/根因/追溯用剧本那份（故事时序不能被
    巡检的 ``last_seen`` 改成今天），处置状态用实例那份（否则确认了也不显示）。
    """
    items = _story_alarms() + _batch_alarms()
    for x in items:
        x["pool"] = "mes"
    by_id = {str(x.get("id")): x for x in items}
    for ev in _inspect_alarms():
        aid = str(ev.get("id") or "")
        base = by_id.get(aid)
        if base is None:
            items.append(ev)
            by_id[aid] = ev
            continue
        base["pool"] = "mes+inspect"
        for key in (
            "status",
            "occurCount",
            "ackBy",
            "ackNote",
            "muteUntil",
            "alarmId",
            "runId",
        ):
            if ev.get(key) not in (None, ""):
                base[key] = ev[key]
        if ev.get("rw"):
            base["rw"] = ev["rw"]
            if isinstance(base.get("action"), dict):
                base["action"]["rw"] = ev["rw"]
    items.sort(key=lambda x: str(x.get("time") or ""), reverse=True)
    return items


def _csv(value: str | None) -> set[str]:
    """``"红灯,判异"`` → ``{"红灯", "判异"}``（空集 = 不作过滤）。

    接口文档一直写着「可逗号分隔」，但早期实现只做了 ``==`` 比较，
    传两个值就恒空。这里统一收敛，``level`` / ``status`` / ``source`` / ``point``
    四个过滤参数都走同一套。
    """
    text = (nn(value) or "").strip()
    if not text:
        return set()
    return {p.strip() for p in re.split(r"[,，|]", text) if p.strip()}


def _match(
    item: dict[str, Any],
    *,
    level: str | None,
    status: str | None,
    point: str | None,
    source: str | None,
    kind: str | None = None,
    inspect_kind: str | None = None,
    start: Any,
    end: Any,
    keyword: str | None,
    pool: str | None = None,
) -> bool:
    levels = _csv(level)
    if levels and item.get("level") not in levels:
        return False
    statuses = _csv(status)
    if statuses and item.get("status") not in statuses:
        return False
    points = _csv(point)
    if points:
        own = {str(item.get("point") or "")} | {str(p) for p in item.get("points") or []}
        if not (own & points):
            return False
    sources = _csv(source)
    if sources and item.get("source") not in sources:
        return False
    kinds = _csv(kind)
    if kinds and item.get("kind") not in kinds:
        return False
    inspect_kinds = _csv(inspect_kind)
    if inspect_kinds and item.get("inspectKind") not in inspect_kinds:
        return False
    want_pool = (nn(pool) or "all").strip().lower()
    if want_pool != "all":
        has = str(item.get("pool") or "")
        # 合成行（mes+inspect）在两个池里都该出现
        if want_pool not in has.split("+"):
            return False
    if start or end:
        t = str(item.get("time") or "")
        if start and t < start:
            return False
        if end and t > end:
            return False
    kw = (nn(keyword) or "").strip()
    if kw:
        # 工单号（RW001 / RW008 / RW-INS-…）必须可搜：前端搜索框的占位符
        # 写的就是「点位 / 设备 / 工单 / 供应商 / 标题」，而 story 报警的
        # 工单号只存在于 ``action.rw``（可能是一组，用 / 连接），顶层 rw 为空。
        blob = (
            f"{item.get('title') or ''}{item.get('point') or ''}"
            f"{item.get('source') or ''}{item.get('id') or ''}"
            f"{item.get('subject') or ''}{item.get('rw') or ''}"
            f"{(item.get('action') or {}).get('rw') or ''}"
            f"{(item.get('rootCause') or {}).get('supplier') or ''}"
            f"{(item.get('rootCause') or {}).get('cause') or ''}"
            f"{(item.get('trace') or {}).get('batch') or ''}"
            f"{(item.get('trace') or {}).get('equipment') or ''}"
            f"{''.join(str(p) for p in item.get('points') or [])}"
        )
        if kw.lower() not in blob.lower():
            return False
    return True


def listing(
    *,
    level: str | None = None,
    status: str | None = None,
    point: str | None = None,
    source: str | None = None,
    kind: str | None = None,
    inspect_kind: str | None = None,
    start: str | None = None,
    end: str | None = None,
    days: int = 30,
    keyword: str | None = None,
    pool: str | None = "mes",
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    """过滤 + 分页，返回 ``(当前页, 命中总数)``。

    ``days`` 只在没给 ``start`` 时生效；``0`` 表示不按时间截断。
    ``pool``：``all``（两池合并）/ ``mes``（剧本+事件池，**默认**）/ ``inspect``（巡检实例池）。
    默认保持 ``mes``：100+ 实例的 ``last_seen`` 是今天，按时间倒序会把 5 条剧本
    挤出第一页（弹窗的根因/追溯/处置三块面板就全空了）。
    """
    window = resolve_window(start, end, clamp_int(days, 30, lo=0, hi=365), default_days=0)
    start_bound = fmt_time(window.start)
    end_bound = fmt_time(window.stop)

    items = [
        x
        for x in all_alarms()
        if _match(
            x,
            level=nn(level),
            status=nn(status),
            point=nn(point),
            source=nn(source),
            kind=nn(kind),
            inspect_kind=nn(inspect_kind),
            start=start_bound,
            end=end_bound,
            keyword=keyword,
            pool=pool,
        )
    ]
    p = clamp_int(page, 1, lo=1)
    size = clamp_int(page_size, 50, lo=1, hi=500)
    return items[(p - 1) * size: p * size], len(items)


def detail(alarm_id: str) -> dict[str, Any]:
    """单条报警（``GET /api/v1/alarm/{alarm_id}``），找不到抛 404。"""
    want = (nn(alarm_id) or "").strip()
    for item in all_alarms():
        if item.get("id") == want:
            return item
    raise not_found(f"报警 {want} 不存在", hint="报警编号形如 ALM-S1 / ALM-B007")


def stats(
    *,
    days: int = 30,
    start: str | None = None,
    end: str | None = None,
    group_by: str = "level",
    pool: str | None = "mes",
    kind: str | None = None,
    inspect_kind: str | None = None,
) -> dict[str, Any]:
    """报警统计：等级分布 + 状态分布 + 池分布 + 最高频点位。

    ``days`` / ``start`` / ``end`` / ``pool`` 与 :func:`listing` 用**同一套窗口**，
    保证「列表条数」与「统计总数」永远对得上（默认 30 天，``0`` = 不截断）。
    """
    window = resolve_window(start, end, clamp_int(days, 30, lo=0, hi=365), default_days=0)
    start_bound = fmt_time(window.start)
    end_bound = fmt_time(window.stop)

    items = [
        x
        for x in all_alarms()
        if _match(
            x,
            level=None,
            status=None,
            point=None,
            source=None,
            kind=nn(kind),
            inspect_kind=nn(inspect_kind),
            start=start_bound,
            end=end_bound,
            keyword=None,
            pool=pool,
        )
    ]

    levels = {lv: 0 for lv in LEVELS}
    statuses: dict[str, int] = {}
    points: Counter[str] = Counter()
    groups: Counter[str] = Counter()
    pools: Counter[str] = Counter()
    want_group = (nn(group_by) or "level").strip().lower()

    for item in items:
        lv = str(item.get("level") or "")
        if lv:
            levels[lv] = levels.get(lv, 0) + 1
        st = str(item.get("status") or "")
        if st:
            statuses[st] = statuses.get(st, 0) + 1
        if item.get("kind") == "event":
            points[str(item.get("point") or "")] += 1
        for name in str(item.get("pool") or "mes").split("+"):
            pools[name] += 1

        if want_group == "point":
            key = str(item.get("point") or "—")
        elif want_group == "source":
            key = str(item.get("source") or "—")
        elif want_group == "day":
            key = str(item.get("time") or "")[:10] or "—"
        else:
            key = lv or "—"
        groups[key] += 1

    ordered = dict(sorted(groups.items())) if want_group == "day" else dict(groups.most_common())
    by_kind = Counter(str(x.get("kind") or "") for x in items)
    return {
        "total": len(items),
        "levels": levels,
        "statuses": statuses,
        "story": by_kind.get("story", 0),
        "event": by_kind.get("event", 0),
        "inspect": by_kind.get("inspect", 0),
        "pools": dict(pools),
        "topPoints": [{"point": p, "count": c} for p, c in points.most_common(5)],
        "levelsOrder": list(LEVELS),
        "groupBy": want_group,
        "groups": ordered,
        "window": {
            "start": start_bound, "end": end_bound, "days": int(days or 0),
            "pool": pool, "kind": nn(kind) or "", "inspectKind": nn(inspect_kind) or "",
        },
        "generatedAt": fmt_time(now()),
    }
