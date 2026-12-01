# -*- coding: utf-8 -*-
"""routes.api_v1.equipment_routes —— 设备健康度 / 预测性维护 / 停机归因（docx 1.4.6）。

**路由声明顺序**：静态路径（``/health`` ``/list`` ``/downtime/summary`` ...）必须
写在 ``/{code}/...`` 之前。

前端 ``Maintenance*.vue`` 硬约束（``/health`` 一次性拉全量）：
  * ``latest[]`` 必须非空（前端直接 ``rows[0].date``）
  * ``confidence`` 是 **0–1 小数**，直接当百分比显示
  * ``healthTrend[]`` 每项 === ``{date, score, score14}`` 且
    ``score`` 固定取 **TQ-026**、``score14`` 固定取 **TQ-014**（前端字段名写死）
  * ``tempTrend[]`` 供温度趋势图，前端阈值线写死 45℃、y 轴起点 30
  * ``root_cause_cat`` 三分类：设备故障 / 来料问题 / 工艺问题

温度口径陷阱：``P-TMP`` 有双语义（TQ 轴端 ≈37.8℃ / PT 烘箱 ≈141.3℃），
全局平均 58.5℃ 是伪值 —— 必须按设备类型分别取值，禁止全库 ``mean()``。
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from routes.api_v1.envelope import Timer, drop_cache, new_trace_id, nyi, ok
from services import equipment as equipment_service

router = APIRouter(prefix="/equipment", tags=["v1 · equipment"])


# ── 静态路径（必须在 /{code}/... 之前）────────────────────────
@router.get("/health", summary="设备健康度（latest + tempTrend + healthTrend）")
def equipment_health(
    snapshot_date: str | None = Query(None, description="快照日，缺省取最新（2026-11-09 之后）"),
    line: str | None = Query(None, description="产线过滤"),
    equipment_type: str | None = Query(None, description="工具 / 工位 / 设备"),
    min_score: float | None = Query(None, description="只取健康度 ≤ 该值的设备（看坏设备用）"),
    refresh: int = Query(0, ge=0, le=1),
):
    drop_cache(refresh)
    with Timer() as t:
        data = equipment_service.health(
            snapshot_date=snapshot_date,
            line=line,
            equipment_type=equipment_type,
            min_score=min_score,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/health/snapshot", summary="健康度历史快照序列（按 snapshot_date 去重后逐日）")
def equipment_health_snapshot(
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(79, ge=1, le=365),
    equipment: str | None = Query(None, description="设备编码，缺省全部 26 台"),
):
    return nyi("GET /api/v1/equipment/health/snapshot", phase="C")


@router.get("/list", summary="设备台账（mes_equipment，含标定周期与最近标定日）")
def equipment_list(
    line: str | None = Query(None),
    station: str | None = Query(None),
    resource_type: str | None = Query(None, description="工具 / 工位 / 设备"),
    status: str | None = Query(None, description="在用 等"),
    keyword: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
):
    return nyi("GET /api/v1/equipment/list", phase="C")


@router.get("/downtime/summary", summary="非计划停机汇总（按设备/产线/根因三分类）")
def equipment_downtime_summary(
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    group_by: str = Query("equipment", description="equipment / line / root_cause_cat"),
):
    return nyi("GET /api/v1/equipment/downtime/summary", phase="C")


@router.get("/maintenance/window", summary="最优维护窗口建议（jac-predictive-maintenance leadtime 口径）")
def equipment_maintenance_window(
    equipment: str | None = Query(None, description="设备编码，缺省按紧急度排序全量"),
    asof: str | None = Query(None, description="评估基准日 YYYY-MM-DD，缺省 2026-11-12"),
    top: int = Query(10, ge=1, le=50),
):
    return nyi("GET /api/v1/equipment/maintenance/window", phase="C")


@router.get("/fmea", summary="设备相关失效模式（FailureMode ← AFFECTS → Equipment）")
def equipment_fmea(
    equipment: str | None = Query(None, description="设备编码，缺省全部"),
    dim: str | None = Query(None, description="四维：工况层 / 运维层 / 参数层 / 硬件层"),
    min_rpn: int | None = Query(None, description="只取 RPN ≥ 该值"),
):
    return nyi("GET /api/v1/equipment/fmea", phase="C")


# ── 动态路径 ─────────────────────────────────────────────────
@router.get("/{code}/health", summary="单设备健康度明细（降级指标/阈值/失败窗口/维护窗口）")
def equipment_health_detail(
    code: str,
    days: int = Query(79, ge=1, le=365),
):
    return nyi("GET /api/v1/equipment/{code}/health", phase="C")


@router.get("/{code}/ts-anomaly", summary="单设备时序异常（InfluxDB 分窗告警计数与离群点）")
def equipment_ts_anomaly(
    code: str,
    param: str | None = Query(None, description="参数码，如 TQ / P-TMP"),
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    threshold: float | None = Query(None, description="离群阈值，缺省按 jac-process-param 口径"),
):
    return nyi("GET /api/v1/equipment/{code}/ts-anomaly", phase="C")


@router.get("/{code}/leadtime", summary="单设备预警提前量（首次预警日 → 失败窗口日前置天数）")
def equipment_leadtime(
    code: str,
    asof: str | None = Query(None, description="评估基准日，缺省 2026-11-12"),
    threshold: float | None = Query(None, description="健康度告警阈值，缺省 70"),
):
    return nyi("GET /api/v1/equipment/{code}/leadtime", phase="C")


@router.get("/{code}/drift", summary="单设备参数漂移（窗口均值对比 + 线性拟合斜率）")
def equipment_drift(
    code: str,
    param: str | None = Query(None),
    window_days: int = Query(14, ge=3, le=90),
    start: str | None = Query(None),
    end: str | None = Query(None),
):
    return nyi("GET /api/v1/equipment/{code}/drift", phase="C")
