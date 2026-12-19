# -*- coding: utf-8 -*-
"""
生产制造管理 — REST API 路由
=============================
覆盖《座椅骨架产线_生产与供应链_全栈技术方案》生产域 11 个子节点：
  生产计划 / 工艺参数 / 设备管理 / 人员管理 / 物料流转 / 产线监控 /
  过程控制 / 标准管理 / 系统数据 / 变更管理★ / 追溯管理★

数据来源分层（不改变现有框架与表结构）：
  - 新增表：production_scm（prod_order / prod_schedule / employee /
    shift_roster / equip_maintain / ecn_change / ecn_impact）
  - 实时产线：InfluxDB 经 SeatStatsCalculator（物料流转 / 产线监控）
  - 工艺参数 / 标准管理：复用现有 quality 模块规格限接口（本路由不重复实现）
  - 追溯管理：独立路由 routes/trace_routes.py（/api/trace/*）

端点前缀: /api/production/*
"""
from __future__ import annotations

import logging
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/production", tags=["生产制造管理"])

# ── 技能层依赖：统一经 core.skill_bridge（P1-5） ──
from core.skill_bridge import (  # noqa: E402
    DEFAULT_LINE,
    LINE_CONFIG,
    SeatStatsCalculator,
)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

from production_scm import repo as scm_repo  # noqa: E402

from routes.enrich_utils import (  # noqa: E402
    ECN_STATUS_LABELS,
    MAINTAIN_STATUS_LABELS,
    ORDER_STATUS_LABELS,
    SHIFT_LABELS,
    days_between,
    parse_date,
    pct,
    split_list,
    to_num,
    weekday_cn,
)

# ── 工单状态流转合法值（新建/更新校验共用）──
_ORDER_STATUSES = {"planned", "released", "in_progress", "completed", "cancelled"}
_ECN_STATUSES = {"draft", "review", "approved", "rejected", "implemented"}


def _enrich_order_row(it: dict[str, Any]) -> dict[str, Any]:
    """工单列表/详情行派生字段（原地附加）：进度、剩余量、工期、逾期、状态标签。"""
    qty = int(to_num(it.get("qty")) or 0)
    actual = int(to_num(it.get("actual_qty")) or 0)
    it["progress_pct"] = round(actual / qty * 100.0, 1) if qty > 0 else None
    it["remaining_qty"] = max(qty - actual, 0)
    start, end = parse_date(it.get("plan_start")), parse_date(it.get("plan_end"))
    it["duration_days"] = (end - start).days + 1 if start and end else None
    status = it.get("status")
    it["overdue"] = bool(
        status not in ("completed", "cancelled")
        and end is not None
        and end < date.today()
    )
    it["status_label"] = ORDER_STATUS_LABELS.get(status, status)
    return it


def _enrich_schedule_row(it: dict[str, Any]) -> dict[str, Any]:
    """甘特图/排程行派生字段：工序进度、剩余量。"""
    plan_qty = int(to_num(it.get("plan_qty")) or 0)
    actual_qty = int(to_num(it.get("actual_qty")) or 0)
    it["progress_pct"] = round(actual_qty / plan_qty * 100.0, 1) if plan_qty > 0 else None
    it["remaining_qty"] = max(plan_qty - actual_qty, 0)
    return it


# ══════════════════════════════════════════════════════════════
# 一、生产计划（工单 + 工序排程）
# ══════════════════════════════════════════════════════════════

@router.get("/orders", summary="生产工单列表")
def list_prod_orders(
    status: Optional[str] = Query(None, description="planned/released/in_progress/completed/cancelled"),
    line_id: Optional[str] = Query(None, description="产线ID（seat_rail/seat_line）"),
    keyword: Optional[str] = Query(None, description="工单号/销售订单号/品类模糊"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    items, total = scm_repo.list_prod_orders(
        status=status, line_id=line_id, keyword=keyword, page=page, page_size=page_size
    )
    for it in items:
        _enrich_order_row(it)
    counts = scm_repo.schedule_counts(
        [it.get("order_no") for it in items if it.get("order_no")]
    )
    for it in items:
        it["schedule_count"] = int(counts.get(it.get("order_no"), 0))
    summary = scm_repo.prod_order_summary(status=status, line_id=line_id, keyword=keyword)
    return {
        "items": items, "total": total, "page": page, "page_size": page_size,
        "summary": summary,
    }


@router.get("/orders/gantt", summary="工单×工序甘特图数据")
def get_gantt(
    start: Optional[str] = Query(None, description="计划开始起 YYYY-MM-DD"),
    end: Optional[str] = Query(None, description="计划开始止 YYYY-MM-DD"),
):
    rows = scm_repo.list_gantt_schedules(start_date=start, end_date=end)
    for r in rows:
        _enrich_schedule_row(r)
    order_nos = sorted({r.get("order_no") for r in rows if r.get("order_no")})
    plan_qty_total = sum(int(to_num(r.get("plan_qty")) or 0) for r in rows)
    actual_qty_total = sum(int(to_num(r.get("actual_qty")) or 0) for r in rows)
    summary = {
        "n_orders": len(order_nos),
        "n_schedules": len(rows),
        "plan_qty_total": plan_qty_total,
        "actual_qty_total": actual_qty_total,
        "overall_progress_pct": pct(actual_qty_total, plan_qty_total),
        "plan_start_min": min((r.get("plan_start") for r in rows if r.get("plan_start")), default=None),
        "plan_end_max": max((r.get("plan_end") for r in rows if r.get("plan_end")), default=None),
    }
    return {"items": rows, "total": len(rows), "summary": summary}


@router.get("/orders/{order_no}", summary="工单详情（含工序排程）")
def get_prod_order(order_no: str):
    row = scm_repo.get_prod_order(order_no)
    if row is None:
        raise HTTPException(status_code=404, detail=f"工单不存在: {order_no}")
    _enrich_order_row(row)
    schedules = row.get("schedules") or []
    for s in schedules:
        _enrich_schedule_row(s)
    plan_qty = sum(int(to_num(s.get("plan_qty")) or 0) for s in schedules)
    actual_qty = sum(int(to_num(s.get("actual_qty")) or 0) for s in schedules)
    row["schedule_summary"] = {
        "n_schedules": len(schedules),
        "plan_qty_total": plan_qty,
        "actual_qty_total": actual_qty,
        "overall_progress_pct": pct(actual_qty, plan_qty),
        "n_stations_started": sum(
            1 for s in schedules if int(to_num(s.get("actual_qty")) or 0) > 0
        ),
    }
    return row


@router.post("/orders", summary="新建生产工单")
def create_prod_order(data: dict[str, Any]):
    if not data.get("order_no"):
        raise HTTPException(status_code=400, detail="order_no 必填")
    try:
        new_id = scm_repo.create_prod_order(data)
    except Exception as e:  # noqa: BLE001
        logger.warning("新建工单失败: %s", e)
        raise HTTPException(status_code=500, detail=f"新建工单失败: {e}")
    schedules = data.get("schedules")
    if schedules:
        scm_repo.replace_prod_schedules(data["order_no"], schedules)
    return {"success": True, "id": new_id, "order_no": data["order_no"]}


@router.patch("/orders/{order_no}/status", summary="更新工单状态")
def update_prod_order_status(
    order_no: str,
    status: str = Query(..., description="目标状态"),
    actual_qty: Optional[int] = Query(None, description="实际完成数量（可选）"),
):
    valid = _ORDER_STATUSES
    if status not in valid:
        raise HTTPException(status_code=400, detail=f"status 必须为 {sorted(valid)} 之一")
    affected = scm_repo.update_prod_order_status(order_no, status, actual_qty)
    if affected == 0:
        raise HTTPException(status_code=404, detail=f"工单不存在: {order_no}")
    return {"success": True, "order_no": order_no, "status": status}


@router.put("/orders/{order_no}/schedules", summary="整体替换工单工序排程")
def replace_schedules(order_no: str, data: dict[str, Any]):
    schedules = data.get("schedules") or []
    if not schedules:
        raise HTTPException(status_code=400, detail="schedules 列表必填")
    affected = scm_repo.replace_prod_schedules(order_no, schedules)
    return {"success": True, "order_no": order_no, "n_schedules": affected}


# ══════════════════════════════════════════════════════════════
# 二、人员管理（人员主数据 + 班组排班）
# ══════════════════════════════════════════════════════════════

@router.get("/personnel", summary="人员列表")
def list_personnel(
    team: Optional[str] = Query(None, description="班组"),
    keyword: Optional[str] = Query(None, description="工号/姓名/技能模糊"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    items, total = scm_repo.list_employees(
        team=team, keyword=keyword, page=page, page_size=page_size
    )
    for it in items:
        it["skill_list"] = split_list(it.get("skill_cert"))
        it["is_active"] = bool(it.get("is_active")) if it.get("is_active") is not None else True
    summary = scm_repo.employee_summary(team=team, keyword=keyword)
    return {
        "items": items, "total": total, "page": page, "page_size": page_size,
        "summary": summary,
    }


@router.get("/personnel/{emp_no}", summary="人员详情")
def get_personnel(emp_no: str):
    row = scm_repo.get_employee(emp_no)
    if row is None:
        raise HTTPException(status_code=404, detail=f"人员不存在: {emp_no}")
    row["skill_list"] = split_list(row.get("skill_cert"))
    try:
        rosters = scm_repo._rows(
            "SELECT r.shift_date, r.shift, r.line_id, r.team "
            "FROM shift_roster r WHERE r.emp_no = %s "
            "ORDER BY r.shift_date DESC LIMIT 7",
            (emp_no,),
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("人员排班查询失败: %s", e)
        rosters = []
    try:
        cnt_row = scm_repo._row(
            "SELECT COUNT(*) AS cnt FROM shift_roster WHERE emp_no = %s", (emp_no,)
        )
        roster_count = int(cnt_row["cnt"]) if cnt_row else 0
    except Exception as e:  # noqa: BLE001
        logger.warning("人员排班计数失败: %s", e)
        roster_count = 0
    for r in rosters:
        r["shift_label"] = SHIFT_LABELS.get(r.get("shift"), r.get("shift"))
        r["weekday"] = weekday_cn(r.get("shift_date"))
    row["recent_rosters"] = rosters
    row["roster_count"] = roster_count
    return row


@router.post("/personnel", summary="新建人员")
def create_personnel(data: dict[str, Any]):
    if not data.get("emp_no") or not data.get("name"):
        raise HTTPException(status_code=400, detail="emp_no / name 必填")
    try:
        new_id = scm_repo.create_employee(data)
    except Exception as e:  # noqa: BLE001
        logger.warning("新建人员失败: %s", e)
        raise HTTPException(status_code=500, detail=f"新建人员失败: {e}")
    return {"success": True, "id": new_id, "emp_no": data["emp_no"]}


@router.get("/rosters", summary="班组排班")
def list_rosters(
    shift_date: Optional[str] = Query(None, description="班次日期 YYYY-MM-DD"),
    line_id: Optional[str] = Query(None, description="产线ID"),
    shift: Optional[str] = Query(None, description="班次 A/B"),
):
    rows = scm_repo.list_rosters(shift_date=shift_date, line_id=line_id, shift=shift)
    for r in rows:
        r["shift_label"] = SHIFT_LABELS.get(r.get("shift"), r.get("shift"))
        r["weekday"] = weekday_cn(r.get("shift_date"))
    from collections import Counter

    summary = {
        "n_records": len(rows),
        "shift_counts": dict(Counter(r.get("shift") for r in rows if r.get("shift"))),
        "line_counts": dict(Counter(r.get("line_id") for r in rows if r.get("line_id"))),
        "n_employees": len({r.get("emp_no") for r in rows if r.get("emp_no")}),
        "shift_date_min": min((r.get("shift_date") for r in rows if r.get("shift_date")), default=None),
        "shift_date_max": max((r.get("shift_date") for r in rows if r.get("shift_date")), default=None),
    }
    return {"items": rows, "total": len(rows), "summary": summary}


@router.post("/rosters", summary="新增排班记录")
def create_roster(data: dict[str, Any]):
    if not data.get("shift_date") or not data.get("emp_no"):
        raise HTTPException(status_code=400, detail="shift_date / emp_no 必填")
    try:
        new_id = scm_repo.create_roster(data)
    except Exception as e:  # noqa: BLE001
        logger.warning("新增排班失败: %s", e)
        raise HTTPException(status_code=500, detail=f"新增排班失败: {e}")
    return {"success": True, "id": new_id}


# ══════════════════════════════════════════════════════════════
# 三、设备管理（保养/维修日历）
# ══════════════════════════════════════════════════════════════

@router.get("/maintenance", summary="设备保养/维修列表")
def list_maintenance(
    equip_code: Optional[str] = Query(None, description="设备编号"),
    status: Optional[str] = Query(None, description="planned/done/overdue/cancelled"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    items, total = scm_repo.list_maintain(
        equip_code=equip_code, status=status, page=page, page_size=page_size
    )
    today = date.today()
    for it in items:
        plan = parse_date(it.get("plan_date"))
        done = parse_date(it.get("done_date"))
        it["due_in_days"] = days_between(plan)
        st = it.get("status")
        it["is_overdue"] = bool(st == "planned" and plan and plan < today)
        it["overdue_days"] = max((today - plan).days, 0) if (st == "planned" and plan and plan < today) else None
        it["duration_days"] = (done - plan).days if plan and done else None
        it["status_label"] = MAINTAIN_STATUS_LABELS.get(st, st)
    summary = scm_repo.maintain_summary(equip_code=equip_code, status=status)
    return {
        "items": items, "total": total, "page": page, "page_size": page_size,
        "summary": summary,
    }


@router.post("/maintenance", summary="新建保养/维修计划")
def create_maintenance(data: dict[str, Any]):
    if not data.get("equip_code") or not data.get("plan_date"):
        raise HTTPException(status_code=400, detail="equip_code / plan_date 必填")
    try:
        new_id = scm_repo.create_maintain(data)
    except Exception as e:  # noqa: BLE001
        logger.warning("新建保养计划失败: %s", e)
        raise HTTPException(status_code=500, detail=f"新建保养计划失败: {e}")
    return {"success": True, "id": new_id}


@router.patch("/maintenance/{record_id}/complete", summary="标记保养完成")
def complete_maintenance(record_id: int):
    affected = scm_repo.complete_maintain(record_id)
    if affected == 0:
        raise HTTPException(status_code=404, detail=f"保养记录不存在: {record_id}")
    return {"success": True, "id": record_id, "status": "done"}


# ══════════════════════════════════════════════════════════════
# 四、变更管理★（ECN 变更单）
# ══════════════════════════════════════════════════════════════

@router.get("/ecn", summary="变更单列表")
def list_ecn(
    status: Optional[str] = Query(None, description="draft/review/approved/rejected/implemented"),
    ecn_type: Optional[str] = Query(None, description="工艺/设计/物料"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    items, total = scm_repo.list_ecn(status=status, ecn_type=ecn_type, page=page, page_size=page_size)
    impact_counts = scm_repo.ecn_impact_counts(
        [it.get("ecn_no") for it in items if it.get("ecn_no")]
    )
    for it in items:
        it["impact_count"] = int(impact_counts.get(it.get("ecn_no"), 0))
        it["status_label"] = ECN_STATUS_LABELS.get(it.get("status"), it.get("status"))
    summary = scm_repo.ecn_summary(status=status, ecn_type=ecn_type)
    return {
        "items": items, "total": total, "page": page, "page_size": page_size,
        "summary": summary,
    }


@router.get("/ecn/{ecn_no}", summary="变更单详情（含影响面）")
def get_ecn(ecn_no: str):
    row = scm_repo.get_ecn(ecn_no)
    if row is None:
        raise HTTPException(status_code=404, detail=f"变更单不存在: {ecn_no}")
    row["impact_count"] = len(row.get("impacts") or [])
    row["status_label"] = ECN_STATUS_LABELS.get(row.get("status"), row.get("status"))
    row["days_open"] = days_between(parse_date(row.get("created_at")), date.today())
    eff = parse_date(row.get("effective_date"))
    row["is_effective"] = bool(eff and eff <= date.today())
    row["days_to_effective"] = days_between(eff) if eff else None
    return row


@router.post("/ecn", summary="新建变更单（含影响面）")
def create_ecn(data: dict[str, Any]):
    if not data.get("ecn_no") or not data.get("ecn_type"):
        raise HTTPException(status_code=400, detail="ecn_no / ecn_type 必填")
    try:
        new_id = scm_repo.create_ecn(data)
    except Exception as e:  # noqa: BLE001
        logger.warning("新建变更单失败: %s", e)
        raise HTTPException(status_code=500, detail=f"新建变更单失败: {e}")
    return {"success": True, "id": new_id, "ecn_no": data["ecn_no"]}


@router.patch("/ecn/{ecn_no}/status", summary="变更单审批流转")
def update_ecn_status(
    ecn_no: str,
    status: str = Query(..., description="目标状态"),
    approved_by: Optional[str] = Query(None, description="批准人"),
):
    valid = _ECN_STATUSES
    if status not in valid:
        raise HTTPException(status_code=400, detail=f"status 必须为 {sorted(valid)} 之一")
    affected = scm_repo.update_ecn_status(ecn_no, status, approved_by)
    if affected == 0:
        raise HTTPException(status_code=404, detail=f"变更单不存在: {ecn_no}")
    return {"success": True, "ecn_no": ecn_no, "status": status}


# ══════════════════════════════════════════════════════════════
# 五、物料流转 / 产线监控（InfluxDB 实时，SeatStatsCalculator）
# ══════════════════════════════════════════════════════════════

def _get_calc(line: str) -> "SeatStatsCalculator":
    cfg = LINE_CONFIG.get(line)
    if cfg is None:
        raise HTTPException(status_code=400, detail=f"未知产线: {line}，可选: {sorted(LINE_CONFIG)}")
    return SeatStatsCalculator(
        bucket=cfg["bucket"], topology_path=cfg["topology_path"]
    )


@router.get("/material-flow", summary="物料流转/产线整线总览")
def get_material_flow(
    line: str = Query(DEFAULT_LINE, description="产线：seat_line / seat_rail"),
    lookback: str = Query("1h", description="回溯窗口（如 1h/24h/7d）"),
):
    """整线总览（工位产出/WIP/状态/当日产量），驱动物料流转与产线监控视图。"""
    calc = _get_calc(line)
    try:
        result = calc.compute_line_overview(lookback=lookback)
    except Exception as e:  # noqa: BLE001
        logger.warning("整线总览计算失败(%s): %s", line, e)
        raise HTTPException(status_code=500, detail=f"整线总览计算失败: {e}")
    result["line"] = line
    # 附加产线配置（节拍/目标产量）与规模信息
    meta = _load_line_meta(line)
    result["takt_time_s"] = meta.get("takt_time_s")
    result["target_daily_output"] = meta.get("target_daily_output")
    result["n_stations"] = len(result.get("stations", []) or [])
    result["n_auxiliary"] = len(result.get("auxiliary", []) or [])
    return result


@router.get("/line-status", summary="产线状态速览（轻量）")
def get_line_status(
    line: str = Query(DEFAULT_LINE, description="产线：seat_line / seat_rail"),
):
    """仅返回整线状态 + 报警工位，供大屏轮询（比 material-flow 轻）。"""
    calc = _get_calc(line)
    try:
        result = calc.compute_line_overview(lookback="1h")
    except Exception as e:  # noqa: BLE001
        logger.warning("产线状态查询失败(%s): %s", line, e)
        raise HTTPException(status_code=500, detail=f"产线状态查询失败: {e}")
    alarm_stations = result.get("alarm_stations", []) or []
    waiting_stations = result.get("waiting_stations", []) or []
    meta = _load_line_meta(line)
    return {
        "line": line,
        "line_status": result.get("line_status"),
        "alarm_stations": alarm_stations,
        "waiting_stations": waiting_stations,
        "generated_at": datetime.now().isoformat(),
        # ── 丰富字段 ──
        "n_stations": len(result.get("stations", []) or []),
        "alarm_count": len(alarm_stations),
        "waiting_count": len(waiting_stations),
        "line_stats": result.get("line") or {},
        "daily": result.get("daily") or {},
        "takt_time_s": meta.get("takt_time_s"),
        "target_daily_output": meta.get("target_daily_output"),
    }


def _load_line_meta(line: str) -> dict[str, Any]:
    """读取产线拓扑 _meta（节拍/目标产量等）；任何异常返回空 dict。"""
    cfg = LINE_CONFIG.get(line)
    if not cfg:
        return {}
    try:
        from core.skill_bridge import SeatTopology

        topo = SeatTopology(topology_path=cfg["topology_path"])
        return topo.raw_data.get("_meta", {}) or {}
    except Exception as e:  # noqa: BLE001
        logger.warning("产线配置 meta 读取失败(%s): %s", line, e)
        return {}


@router.get("/line-config", summary="产线基础配置（节拍/目标产量）")
def get_line_config(line: str = Query(DEFAULT_LINE)):
    """返回拓扑 _meta 信息（节拍时间/目标日产量/年度目标），驱动节拍计算。"""
    cfg = LINE_CONFIG.get(line)
    if cfg is None:
        raise HTTPException(status_code=400, detail=f"未知产线: {line}，可选: {sorted(LINE_CONFIG)}")
    try:
        from core.skill_bridge import SeatTopology

        topo = SeatTopology(topology_path=cfg["topology_path"])
        meta = topo.raw_data.get("_meta", {})
        return {
            "line": line,
            "description": cfg.get("description"),
            "bucket": cfg.get("bucket"),
            **meta,
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("产线配置读取失败(%s): %s", line, e)
        raise HTTPException(status_code=500, detail=f"产线配置读取失败: {e}")
