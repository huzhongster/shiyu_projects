# -*- coding: utf-8 -*-
"""
供应链管理 — REST API 路由
===========================
覆盖《座椅骨架产线_生产与供应链_全栈技术方案》供应链域 9 个子节点：
  需求预测 / 采购管理 / 供应商管理 / 库存管理 / 物流追踪 / 交付风险 /
  外协 / 质量检测★ / 不良品分析★

数据来源分层（不改变现有框架与表结构）：
  - APS 数仓只读：aps_sales_orders / aps_order_changes / aps_inventory /
    aps_material_intransit / aps_outsourcing / aps_bom / aps_anomaly_history /
    aps_motor_noise_test / aps_line_resources（经 skills/_shared/aps_data_access.py）
  - 需求预测引擎：skills/demand-forecast/scripts/engine_forecast.py（纯函数）
  - 新增表：production_scm（purchase_order / supplier / supplier_score /
    forecast_result / delivery_risk / scm_event_log）
  - 质量共享：spc_alarm_events（告警类型帕累托，只读聚合）

端点前缀: /api/supply/*
"""
from __future__ import annotations

import logging
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, List, Optional

from fastapi import APIRouter, HTTPException, Query

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/supply", tags=["供应链管理"])

# ── 技能层依赖：统一经 core.skill_bridge（P1-5） ──
from core.skill_bridge import (  # noqa: E402
    LINE_CONFIG,
    SeatDeviceQuery,
    fetch_anomaly_history,
    fetch_bom,
    fetch_inventory,
    fetch_line_resources,
    fetch_material_intransit,
    fetch_motor_noise_test,
    fetch_order_changes,
    fetch_outsourcing,
    fetch_sales_orders,
    forecast_demand,
)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

from production_scm import repo as scm_repo  # noqa: E402

from routes.enrich_utils import (  # noqa: E402
    PO_DELIVERY_STATUS_LABELS,
    PO_STATUS_LABELS,
    RISK_LEVEL_LABELS,
    days_between,
    parse_date,
    pct,
    to_num,
)

# 默认客户（理想汽车-L9 项目组）
DEFAULT_CUSTOMER = "lixiang_l9"


def _enrich_po_row(it: dict[str, Any]) -> dict[str, Any]:
    """采购单行派生字段：金额/剩余量/到货率/交付状态/剩余天数。"""
    order_qty = to_num(it.get("order_qty")) or 0
    received = to_num(it.get("received_qty")) or 0
    unit_price = to_num(it.get("unit_price")) or 0
    it["amount"] = round(order_qty * unit_price, 2)
    it["remaining_qty"] = round(max(order_qty - received, 0), 2)
    it["received_rate_pct"] = pct(received, order_qty)
    expected = parse_date(it.get("expected_arrival"))
    actual = parse_date(it.get("actual_arrival"))
    status = it.get("status")
    today = date.today()
    if status == "received":
        ds = "received"
    elif status == "cancelled":
        ds = "cancelled"
    elif actual and expected:
        ds = "on_time" if actual <= expected else "late"
    elif expected and expected < today:
        ds = "overdue"
    elif expected and (expected - today).days <= 3:
        ds = "urgent"
    else:
        ds = "pending"
    it["delivery_status"] = ds
    it["delivery_status_label"] = PO_DELIVERY_STATUS_LABELS.get(ds, ds)
    it["status_label"] = PO_STATUS_LABELS.get(status, status)
    it["days_to_expected"] = days_between(expected) if expected else None
    it["overdue_days"] = max((today - expected).days, 0) if (expected and expected < today and status not in ("received", "cancelled")) else None
    return it

# ── 不良品帕累托：各产线带 ng 计数字段的检测工位 ──
NG_STATIONS: dict[str, dict[str, str]] = {
    # 产线 → {工位: ng 计数字段}
    "seat_rail": {
        "ST30": "ng_tighten_count",
        "ST50": "ng_count",
        "ST60": "ng_count",
        "ST70": "ng_count",
        "ST80": "ng_count",
    },
    "seat_line": {
        "FS02": "ng_count",
        "FS03": "ng_count",
        "FS05": "ng_count",
        "FS09": "ng_count",
        "FS10": "ng_count",
    },
}


def _default_range(months: int = 12) -> tuple[str, str]:
    """返回默认查询区间 (start, end)，格式 YYYY-MM-DD。"""
    end = datetime.now()
    start = end - timedelta(days=30 * months)
    return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")


# ══════════════════════════════════════════════════════════════
# 一、需求预测
# ══════════════════════════════════════════════════════════════

@router.get("/forecast", summary="需求预测（实时计算）")
def get_forecast(
    customer: str = Query(DEFAULT_CUSTOMER, description="客户标识（如 lixiang_l9）"),
    horizon: int = Query(6, ge=1, le=12, description="展望月数"),
    months: int = Query(12, ge=3, le=36, description="历史订单取数月数"),
):
    """读取历史销售订单 → engine_forecast.forecast_demand 实时计算分品类预测。

    不落库（落库由 tools/scm_scheduler.py 每日跑批完成），保证接口永远可复算。
    """
    start, end = _default_range(months)
    try:
        orders = fetch_sales_orders(customer, start, end)
    except Exception as e:  # noqa: BLE001
        logger.warning("拉取销售订单失败: %s", e)
        orders = []
    locked = [o for o in orders if o.get("is_locked")]
    result = forecast_demand(orders, horizon=horizon, locked_orders=locked)
    # ── 丰富字段：分品类历史汇总/增长率 + 预测月份标签 ──
    now = datetime.now()
    month_labels = []
    y, m = now.year, now.month
    for _ in range(horizon):
        m += 1
        if m > 12:
            m, y = 1, y + 1
        month_labels.append(f"{y}-{m:02d}")
    history_total = 0.0
    locked_total = 0.0
    for c in result.get("categories", []):
        hist = [to_num(v) for v in (c.get("history_values") or [])]
        hist = [v for v in hist if v is not None]
        c["history_total"] = round(sum(hist), 2)
        c["last_history_value"] = hist[-1] if hist else None
        c["avg_history_monthly"] = round(sum(hist) / len(hist), 2) if hist else None
        horizon_n = to_num(c.get("forecast_horizon")) or 1
        avg_fc = (to_num(c.get("forecast_total")) or 0) / horizon_n
        c["avg_forecast_monthly"] = round(avg_fc, 2)
        if c.get("avg_history_monthly") and avg_fc:
            c["growth_pct"] = round(
                (avg_fc - c["avg_history_monthly"]) / c["avg_history_monthly"] * 100, 1
            )
        else:
            c["growth_pct"] = None
        c["forecast_month_labels"] = month_labels[: int(horizon_n)]
        history_total += c["history_total"]
        locked_total += to_num(c.get("locked_floor")) or 0
    summary = result.get("summary") or {}
    summary["history_total"] = round(history_total, 2)
    summary["locked_floor_total"] = round(locked_total, 2)
    summary["forecast_month_labels"] = month_labels
    result["summary"] = summary
    return {
        "customer": customer,
        "order_window": {"start": start, "end": end, "n_orders": len(orders)},
        "calculated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        **result,
    }


@router.get("/forecast/results", summary="需求预测历史跑批结果")
def get_forecast_results(
    customer: Optional[str] = Query(None, description="客户标识（不传=全部）"),
    limit: int = Query(50, ge=1, le=200),
):
    """读取最近一次跑批落库的预测结果（每品类一条）。"""
    rows = scm_repo.list_latest_forecast(customer=customer, limit=limit)
    for r in rows:
        hist = [to_num(v) for v in (r.get("history_values") or [])]
        hist = [v for v in hist if v is not None]
        r["history_total"] = round(sum(hist), 2) if hist else None
        r["last_history_value"] = hist[-1] if hist else None
        fc_values = [to_num(v) for v in (r.get("forecast_values") or [])]
        fc_values = [v for v in fc_values if v is not None]
        r["forecast_max_monthly"] = round(max(fc_values), 2) if fc_values else None
        r["forecast_min_monthly"] = round(min(fc_values), 2) if fc_values else None
    total_forecast = round(sum(r.get("forecast_total") or 0 for r in rows), 2)
    return {
        "items": rows,
        "total": len(rows),
        "latest_calculated_at": scm_repo.latest_forecast_at(customer),
        "summary": {
            "n_categories": len(rows),
            "grand_total_forecast": total_forecast,
            "n_categories_locked": sum(
                1 for r in rows if to_num(r.get("locked_floor")) and (to_num(r.get("locked_floor")) or 0) > 0
            ),
        },
    }


# ══════════════════════════════════════════════════════════════
# 二、采购管理
# ══════════════════════════════════════════════════════════════

@router.get("/purchase-orders", summary="采购单列表")
def list_purchase_orders(
    status: Optional[str] = Query(None, description="draft/issued/in_transit/received/cancelled"),
    supplier: Optional[str] = Query(None, description="供应商名称"),
    keyword: Optional[str] = Query(None, description="采购单号/物料编码/物料名称模糊"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    items, total = scm_repo.list_purchase_orders(
        status=status, supplier=supplier, keyword=keyword, page=page, page_size=page_size
    )
    for it in items:
        _enrich_po_row(it)
    summary = scm_repo.purchase_order_summary(
        status=status, supplier=supplier, keyword=keyword
    )
    return {
        "items": items, "total": total, "page": page, "page_size": page_size,
        "summary": summary,
    }


@router.get("/purchase-orders/{po_number}", summary="采购单详情")
def get_purchase_order(po_number: str):
    row = scm_repo.get_purchase_order(po_number)
    if row is None:
        raise HTTPException(status_code=404, detail=f"采购单不存在: {po_number}")
    return _enrich_po_row(row)


@router.post("/purchase-orders", summary="新建采购单")
def create_purchase_order(data: dict[str, Any]):
    if not data.get("po_number"):
        raise HTTPException(status_code=400, detail="po_number 必填")
    try:
        new_id = scm_repo.create_purchase_order(data)
    except Exception as e:  # noqa: BLE001
        logger.warning("新建采购单失败: %s", e)
        raise HTTPException(status_code=500, detail=f"新建采购单失败: {e}")
    return {"success": True, "id": new_id, "po_number": data["po_number"]}


@router.patch("/purchase-orders/{po_number}", summary="更新采购单状态/到货信息")
def update_purchase_order(po_number: str, data: dict[str, Any]):
    affected = scm_repo.update_purchase_order(po_number, data)
    if affected == 0:
        raise HTTPException(status_code=404, detail=f"采购单不存在或无可更新字段: {po_number}")
    return {"success": True, "affected": affected}


# ══════════════════════════════════════════════════════════════
# 三、供应商管理
# ══════════════════════════════════════════════════════════════

@router.get("/suppliers", summary="供应商列表（含最近评分）")
def list_suppliers(
    keyword: Optional[str] = Query(None, description="名称/编码模糊"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    items, total = scm_repo.list_suppliers(keyword=keyword, page=page, page_size=page_size)
    open_stats = scm_repo.supplier_open_po_stats(
        [it.get("name") for it in items if it.get("name")]
    )
    score_counts = scm_repo.supplier_score_counts(
        [it.get("supplier_code") for it in items if it.get("supplier_code")]
    )
    for it in items:
        name = it.get("name")
        code = it.get("supplier_code")
        stats = open_stats.get(name) or {}
        it["open_po_count"] = int(stats.get("count") or 0)
        it["open_po_amount"] = stats.get("amount") or 0.0
        it["n_scores"] = int(score_counts.get(code) or 0)
    summary = scm_repo.supplier_summary(keyword=keyword)
    return {
        "items": items, "total": total, "page": page, "page_size": page_size,
        "summary": summary,
    }


@router.get("/suppliers/{supplier_code}", summary="供应商详情（含评分历史）")
def get_supplier(supplier_code: str):
    row = scm_repo.get_supplier(supplier_code)
    if row is None:
        raise HTTPException(status_code=404, detail=f"供应商不存在: {supplier_code}")
    scores = row.get("score_history") or []
    row["n_scores"] = len(scores)
    row["latest_score"] = scores[-1] if scores else None
    row["level_history"] = dict(
        Counter(s.get("level") for s in scores if s.get("level"))
    )
    row["best_score"] = max((s.get("total_score") or 0 for s in scores), default=None)
    stats = scm_repo.supplier_open_po_stats([row.get("name")]) if row.get("name") else {}
    po = stats.get(row.get("name")) or {}
    row["open_po_count"] = int(po.get("count") or 0)
    row["open_po_amount"] = po.get("amount") or 0.0
    return row


@router.post("/suppliers", summary="新建供应商")
def create_supplier(data: dict[str, Any]):
    if not data.get("supplier_code") or not data.get("name"):
        raise HTTPException(status_code=400, detail="supplier_code / name 必填")
    try:
        new_id = scm_repo.create_supplier(data)
    except Exception as e:  # noqa: BLE001
        logger.warning("新建供应商失败: %s", e)
        raise HTTPException(status_code=500, detail=f"新建供应商失败: {e}")
    return {"success": True, "id": new_id, "supplier_code": data["supplier_code"]}


@router.post("/suppliers/scores", summary="录入供应商评分")
def create_supplier_score(data: dict[str, Any]):
    if not data.get("supplier_code") or not data.get("evaluated_at"):
        raise HTTPException(status_code=400, detail="supplier_code / evaluated_at 必填")
    try:
        new_id = scm_repo.save_supplier_score(data)
    except Exception as e:  # noqa: BLE001
        logger.warning("录入供应商评分失败: %s", e)
        raise HTTPException(status_code=500, detail=f"录入供应商评分失败: {e}")
    return {"success": True, "id": new_id}


# ══════════════════════════════════════════════════════════════
# 四、交付风险
# ══════════════════════════════════════════════════════════════

@router.get("/delivery-risks", summary="交付风险清单")
def list_delivery_risks(
    risk_level: Optional[str] = Query(None, description="high/medium/low"),
    latest_only: bool = Query(True, description="只取每订单最近一次巡检"),
    limit: int = Query(100, ge=1, le=500),
):
    rows = scm_repo.list_delivery_risks(
        risk_level=risk_level, latest_only=latest_only, limit=limit
    )
    summary = Counter(r.get("risk_level") for r in rows)
    for r in rows:
        days_left = r.get("days_left")
        if isinstance(days_left, (int, float)):
            r["overdue"] = days_left < 0
            r["due_soon"] = 0 <= days_left <= 3
        else:
            r["overdue"] = None
            r["due_soon"] = None
        r["risk_level_label"] = RISK_LEVEL_LABELS.get(r.get("risk_level"), r.get("risk_level"))
    scores = [to_num(r.get("risk_score")) for r in rows]
    scores = [s for s in scores if s is not None]
    return {
        "items": rows,
        "total": len(rows),
        "summary": {
            "high": summary.get("high", 0),
            "medium": summary.get("medium", 0),
            "low": summary.get("low", 0),
        },
        # ── 丰富字段（不改变原有 summary 结构） ──
        "overdue_count": sum(1 for r in rows if r.get("overdue")),
        "due_soon_count": sum(1 for r in rows if r.get("due_soon")),
        "avg_risk_score": round(sum(scores) / len(scores), 1) if scores else None,
        "max_risk_score": max(scores) if scores else None,
        "top_risks": [
            {"order_id": r.get("order_id"), "customer_id": r.get("customer_id"),
             "product_code": r.get("product_code"), "due_date": r.get("due_date"),
             "days_left": r.get("days_left"), "risk_level": r.get("risk_level"),
             "risk_score": r.get("risk_score"), "reason": r.get("reason")}
            for r in rows
            if r.get("risk_level") == "high"
        ][:5],
    }


# ══════════════════════════════════════════════════════════════
# 五、库存管理 / 物流追踪 / 外协（APS 数仓只读）
# ══════════════════════════════════════════════════════════════

@router.get("/inventory", summary="库存清单")
def get_inventory(customer: str = Query(DEFAULT_CUSTOMER)):
    try:
        rows = fetch_inventory(customer)
    except Exception as e:  # noqa: BLE001
        logger.warning("拉取库存失败: %s", e)
        rows = []
    n_out = n_low = n_ok = 0
    total_on_hand = 0.0
    for r in rows:
        on_hand = to_num(r.get("on_hand_qty")) or 0
        safety = to_num(r.get("safety_stock")) or 0
        total_on_hand += on_hand
        if on_hand <= 0:
            stock_status = "out_of_stock"
            n_out += 1
        elif on_hand <= safety:
            stock_status = "low"
            n_low += 1
        else:
            stock_status = "ok"
            n_ok += 1
        r["stock_status"] = stock_status
        r["gap_qty"] = round(on_hand - safety, 2)
        r["n_days_supply"] = round(on_hand / max(safety, 1) * 7, 1) if safety > 0 else None
    summary = {
        "n_items": len(rows),
        "total_on_hand": round(total_on_hand, 2),
        "n_out_of_stock": n_out,
        "n_low": n_low,
        "n_ok": n_ok,
        "n_materials": len({r.get("material_code") for r in rows if r.get("material_code")}),
    }
    return {"items": rows, "total": len(rows), "summary": summary}


@router.get("/intransit", summary="在途物料")
def get_intransit(customer: str = Query(DEFAULT_CUSTOMER)):
    try:
        rows = fetch_material_intransit(customer)
    except Exception as e:  # noqa: BLE001
        logger.warning("拉取在途物料失败: %s", e)
        rows = []
    today = date.today()
    total_qty = 0.0
    n_overdue = n_soon = 0
    for r in rows:
        expected = parse_date(r.get("expected_arrival"))
        eta = days_between(expected)
        r["eta_days_left"] = eta
        r["overdue"] = bool(expected and expected < today)
        r["is_arriving_soon"] = bool(eta is not None and 0 <= eta <= 3)
        if r["overdue"]:
            n_overdue += 1
        if r["is_arriving_soon"]:
            n_soon += 1
        total_qty += to_num(r.get("intransit_qty")) or 0
    summary = {
        "n_batches": len(rows),
        "total_intransit_qty": round(total_qty, 2),
        "n_overdue": n_overdue,
        "n_arriving_soon": n_soon,
        "supplier_count": len({r.get("supplier") for r in rows if r.get("supplier")}),
    }
    return {"items": rows, "total": len(rows), "summary": summary}


@router.get("/outsourcing", summary="外协任务")
def get_outsourcing(customer: str = Query(DEFAULT_CUSTOMER)):
    try:
        rows = fetch_outsourcing(customer)
    except Exception as e:  # noqa: BLE001
        logger.warning("拉取外协任务失败: %s", e)
        rows = []
    return {"items": rows, "total": len(rows)}


@router.get("/bom", summary="物料清单 BOM")
def get_bom(customer: str = Query(DEFAULT_CUSTOMER)):
    try:
        rows = fetch_bom(customer)
    except Exception as e:  # noqa: BLE001
        logger.warning("拉取 BOM 失败: %s", e)
        rows = []
    return {"items": rows, "total": len(rows)}


@router.get("/line-resources", summary="产线资源")
def get_line_resources(customer: str = Query(DEFAULT_CUSTOMER)):
    try:
        rows = fetch_line_resources(customer)
    except Exception as e:  # noqa: BLE001
        logger.warning("拉取产线资源失败: %s", e)
        rows = []
    return {"items": rows, "total": len(rows)}


# ══════════════════════════════════════════════════════════════
# 六、订单 / 变更（APS 数仓只读）
# ══════════════════════════════════════════════════════════════

@router.get("/orders", summary="销售订单")
def get_orders(
    customer: str = Query(DEFAULT_CUSTOMER),
    start: Optional[str] = Query(None, description="订单日期起 YYYY-MM-DD"),
    end: Optional[str] = Query(None, description="订单日期止 YYYY-MM-DD"),
):
    if not start or not end:
        start, end = _default_range(12)
    try:
        rows = fetch_sales_orders(customer, start, end)
    except Exception as e:  # noqa: BLE001
        logger.warning("拉取销售订单失败: %s", e)
        rows = []
    summary = {
        "n_orders": len(rows),
        "total_qty": round(sum(to_num(r.get("order_qty")) or 0 for r in rows), 2),
        "total_amount": round(sum(to_num(r.get("order_amount")) or 0 for r in rows), 2),
        "locked_count": sum(1 for r in rows if r.get("is_locked")),
        "n_customers": len({r.get("customer_id") for r in rows if r.get("customer_id")}),
        "n_categories": len({r.get("product_category") for r in rows if r.get("product_category")}),
    }
    return {"items": rows, "total": len(rows), "start": start, "end": end,
            "summary": summary}


@router.get("/order-changes", summary="订单变更记录")
def get_order_changes(
    customer: str = Query(DEFAULT_CUSTOMER),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
):
    if not start or not end:
        start, end = _default_range(12)
    try:
        rows = fetch_order_changes(customer, start, end)
    except Exception as e:  # noqa: BLE001
        logger.warning("拉取订单变更失败: %s", e)
        rows = []
    return {"items": rows, "total": len(rows), "start": start, "end": end}


@router.get("/anomalies", summary="历史异常")
def get_anomalies(
    customer: str = Query(DEFAULT_CUSTOMER),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
):
    if not start or not end:
        start, end = _default_range(6)
    try:
        rows = fetch_anomaly_history(customer, start, end)
    except Exception as e:  # noqa: BLE001
        logger.warning("拉取历史异常失败: %s", e)
        rows = []
    return {"items": rows, "total": len(rows), "start": start, "end": end}


@router.get("/motor-noise-test", summary="电机噪音检测记录")
def get_motor_noise_test(
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
):
    try:
        rows = fetch_motor_noise_test(start, end)
    except Exception as e:  # noqa: BLE001
        logger.warning("拉取电机噪音检测失败: %s", e)
        rows = []
    return {"items": rows, "total": len(rows)}


# ══════════════════════════════════════════════════════════════
# 七、不良品分析★（告警类型帕累托 + 工位 NG 计数）
# ══════════════════════════════════════════════════════════════

@router.get("/defect-pareto", summary="不良品帕累托（告警类型 + 工位 NG）")
def get_defect_pareto(
    line: str = Query("seat_rail", description="产线：seat_rail / seat_line"),
    days: int = Query(7, ge=1, le=30, description="告警统计窗口（天）"),
):
    """质量检测★ / 不良品分析★ 共享数据：

    - alarm_pareto：spc_alarm_events 按 alarm_type 聚合（最近 N 天）
    - station_ng：InfluxDB 各检测工位最新 ng 计数（用于工位级帕累托）
    """
    # 1) 告警类型聚合（只读 GROUP BY）
    start_dt = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    try:
        alarm_rows = scm_repo._rows(
            "SELECT alarm_type, COUNT(*) AS cnt FROM spc_alarm_events "
            "WHERE event_time >= %s GROUP BY alarm_type ORDER BY cnt DESC",
            (start_dt,),
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("告警聚合失败: %s", e)
        alarm_rows = []
    alarm_total = sum(int(r["cnt"]) for r in alarm_rows)
    alarm_pareto = [
        {
            "alarm_type": r["alarm_type"],
            "count": int(r["cnt"]),
            "ratio": round(int(r["cnt"]) / alarm_total, 4) if alarm_total else 0,
        }
        for r in alarm_rows
    ]

    # 2) 工位 NG 计数（InfluxDB 最新值）
    station_ng: list[dict[str, Any]] = []
    cfg = LINE_CONFIG.get(line)
    if cfg:
        try:
            from core.skill_bridge import SeatTopology

            topo = SeatTopology(topology_path=cfg["topology_path"])
            q = SeatDeviceQuery(bucket=cfg["bucket"], topo=topo)
            for station, field in NG_STATIONS.get(line, {}).items():
                try:
                    recs = q.query_device_latest(station, lookback="24h")
                except Exception as e:  # noqa: BLE001
                    logger.debug("工位 %s NG 查询失败: %s", station, e)
                    recs = []
                value = None
                for r in recs:
                    if r.get("_field") == field:
                        value = r.get("_value")
                        break
                station_ng.append({
                    "station": station,
                    "field": field,
                    "ng_count": value if value is not None else 0,
                })
        except Exception as e:  # noqa: BLE001
            logger.warning("工位 NG 帕累托查询失败: %s", e)
            station_ng = []
    station_ng.sort(key=lambda x: x["ng_count"] or 0, reverse=True)

    # ── 丰富字段：帕累托累计占比 + 汇总 ──
    _cum = 0
    for item in alarm_pareto:
        _cum += item["count"]
        item["cumulative_count"] = _cum
        item["cumulative_ratio"] = round(_cum / alarm_total, 4) if alarm_total else 0
    _cum_ng = 0
    station_ng_total = sum(x.get("ng_count") or 0 for x in station_ng)
    for item in station_ng:
        _cum_ng += item.get("ng_count") or 0
        item["cumulative_count"] = _cum_ng
        item["cumulative_ratio"] = round(_cum_ng / station_ng_total, 4) if station_ng_total else 0

    return {
        "line": line,
        "alarm_window_days": days,
        "alarm_pareto": alarm_pareto,
        "alarm_total": alarm_total,
        "station_ng_pareto": station_ng,
        # ── 丰富字段 ──
        "station_ng_total": station_ng_total,
        "n_alarm_types": len(alarm_pareto),
        "n_stations": len(station_ng),
        "top_defect": alarm_pareto[0] if alarm_pareto else None,
        "top_ng_station": station_ng[0] if station_ng else None,
    }


# ══════════════════════════════════════════════════════════════
# 八、供应链事件日志（MQTT 模拟流）
# ══════════════════════════════════════════════════════════════

@router.get("/events", summary="供应链事件日志")
def list_scm_events(
    domain: Optional[str] = Query(None, description="inventory/logistics/purchase/supplier/ecn"),
    event_key: Optional[str] = Query(None, description="业务主键（po_number/supplier_code/ecn_no）"),
    limit: int = Query(100, ge=1, le=500),
):
    rows = scm_repo.list_scm_events(domain=domain, event_key=event_key, limit=limit)
    summary = {
        "n_events": len(rows),
        "by_domain": dict(Counter(r.get("domain") for r in rows if r.get("domain"))),
        "by_type": dict(Counter(r.get("event_type") for r in rows if r.get("event_type"))),
        "latest_ts": max((r.get("ts") for r in rows if r.get("ts")), default=None),
    }
    return {"items": rows, "total": len(rows), "summary": summary}


# ══════════════════════════════════════════════════════════════
# 九、供应链总览（大屏聚合）
# ══════════════════════════════════════════════════════════════

@router.get("/overview", summary="供应链管理总览")
def get_supply_overview(customer: str = Query(DEFAULT_CUSTOMER)):
    """聚合关键 KPI：库存/在途/采购/交付风险/供应商/预测总量。"""
    out: dict[str, Any] = {"customer": customer, "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

    # 采购单状态分布
    try:
        po_rows = scm_repo._rows(
            "SELECT status, COUNT(*) AS cnt FROM purchase_order GROUP BY status"
        )
        out["purchase_order_by_status"] = {r["status"]: int(r["cnt"]) for r in po_rows}
    except Exception as e:  # noqa: BLE001
        logger.warning("采购单聚合失败: %s", e)
        out["purchase_order_by_status"] = {}

    # 交付风险（最新巡检）
    try:
        risks = scm_repo.list_delivery_risks(latest_only=True, limit=500)
        out["delivery_risk_summary"] = Counter(r.get("risk_level") for r in risks)
    except Exception as e:  # noqa: BLE001
        logger.warning("交付风险聚合失败: %s", e)
        out["delivery_risk_summary"] = {}

    # 供应商数量
    try:
        _, total_suppliers = scm_repo.list_suppliers(page=1, page_size=1)
        out["n_suppliers"] = total_suppliers
    except Exception as e:  # noqa: BLE001
        logger.warning("供应商聚合失败: %s", e)
        out["n_suppliers"] = 0

    # 最新预测总量
    try:
        forecasts = scm_repo.list_latest_forecast(customer=customer, limit=100)
        out["forecast"] = {
            "latest_calculated_at": scm_repo.latest_forecast_at(customer),
            "n_categories": len(forecasts),
            "grand_total": round(sum(f.get("forecast_total") or 0 for f in forecasts), 2),
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("预测聚合失败: %s", e)
        out["forecast"] = {}

    # 库存 / 在途（APS 只读）
    out["inventory_total_on_hand"] = 0.0
    out["intransit_qty_total"] = 0.0
    for key, fn in (
        ("inventory", fetch_inventory),
        ("intransit", fetch_material_intransit),
    ):
        try:
            rows = fn(customer)
            out[f"{key}_count"] = len(rows)
            if key == "inventory":
                out["inventory_total_on_hand"] = round(
                    sum(to_num(r.get("on_hand_qty")) or 0 for r in rows), 2
                )
            else:
                out["intransit_qty_total"] = round(
                    sum(to_num(r.get("intransit_qty")) or 0 for r in rows), 2
                )
        except Exception as e:  # noqa: BLE001
            logger.warning("%s 聚合失败: %s", key, e)
            out[f"{key}_count"] = 0

    # ── 丰富字段：采购执行 KPI ──
    try:
        po_summary = scm_repo.purchase_order_summary()
        out["open_po_count"] = sum(
            po_summary.get("status_counts", {}).get(s, 0)
            for s in ("draft", "issued", "in_transit")
        )
        out["open_po_amount"] = po_summary.get("open_amount", 0.0)
        out["overdue_po_count"] = po_summary.get("overdue_count", 0)
        out["arriving_7d_count"] = po_summary.get("arriving_7d_count", 0)
        out["po_total_amount"] = po_summary.get("total_amount", 0.0)
    except Exception as e:  # noqa: BLE001
        logger.warning("采购执行 KPI 聚合失败: %s", e)

    # ── 丰富字段：TOP 风险 + 最新事件 ──
    try:
        top_risks = [
            {"order_id": r.get("order_id"), "customer_id": r.get("customer_id"),
             "product_code": r.get("product_code"), "due_date": r.get("due_date"),
             "days_left": r.get("days_left"), "risk_score": r.get("risk_score"),
             "reason": r.get("reason")}
            for r in risks if r.get("risk_level") == "high"
        ]
        out["top_risks"] = sorted(
            top_risks, key=lambda x: (x.get("risk_score") is None, -(x.get("risk_score") or 0))
        )[:5]
    except Exception as e:  # noqa: BLE001
        logger.warning("TOP 风险聚合失败: %s", e)
        out["top_risks"] = []

    try:
        events = scm_repo.list_scm_events(limit=5)
        out["recent_events"] = [
            {"domain": e.get("domain"), "event_type": e.get("event_type"),
             "event_key": e.get("event_key"), "ts": e.get("ts"),
             "payload": e.get("payload")}
            for e in events
        ]
    except Exception as e:  # noqa: BLE001
        logger.warning("最新事件聚合失败: %s", e)
        out["recent_events"] = []

    return out
