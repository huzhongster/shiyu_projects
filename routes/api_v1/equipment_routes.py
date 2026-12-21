# -*- coding: utf-8 -*-
"""routes.api_v1.equipment_routes —— 设备健康度 / 预测性维护 / 停机归因（docx 1.4.6）。

**路由声明顺序**：静态路径（``/health`` ``/list`` ``/downtime/summary`` ...）必须
写在 ``/{code}/...`` 之前。

前端 ``Maintenance*.vue`` 硬约束（``/health`` 一次性拉全量）：
  * ``latest[]`` 必须非空（前端直接 ``rows[0].date``）
  * ``confidence`` 是 **0–1 小数**，直接当百分比显示
  * ``healthTrend[]`` 每项 === ``{date, score, score14}`` 且
    ``score`` 为当日全厂平均健康度、``score14`` 为 14 日滚动均值（不再固定某台设备）
  * ``tempTrend[]`` 供温度趋势图，前端阈值线写死 45℃、y 轴起点 30
  * ``root_cause_cat`` 三分类：设备故障 / 来料问题 / 工艺问题

温度口径陷阱：``P-TMP`` 有双语义（TQ 轴端 ≈37.8℃ / PT 烘箱 ≈141.3℃），
全局平均 58.5℃ 是伪值 —— 必须按设备类型分别取值，禁止全库 ``mean()``。
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from routes.api_v1.envelope import Timer, drop_cache, new_trace_id, nyi, ok
from services import equipment as equipment_service
from services import pdm as pdm_service
from services import ts_snapshot as ts_snapshot_service
from services import ts_anomaly as ts_anomaly_service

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


@router.get("/pdm/overview", summary="PdM 车间健康总览（KPI + 区域矩阵 + TopN 风险 + 提前量）")
def equipment_pdm_overview(
    asof: str | None = Query(None, description="健康快照日 YYYY-MM-DD，缺省最新"),
    area: str | None = Query(None, description="区域（area_name）过滤"),
    line: str | None = Query(None, description="产线过滤"),
    top: int = Query(8, ge=1, le=20, description="风险设备 TopN"),
    refresh: int = Query(0, ge=0, le=1),
):
    drop_cache(refresh)
    with Timer() as t:
        data = pdm_service.overview(asof=asof, area=area, line=line, top=top)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/pdm/ts-summary", summary="PdM 近 N 小时测点越限/异常汇总（默认 24h，锚定数据末端）")
def equipment_pdm_ts_summary(
    hours: int = Query(24, ge=1, le=168),
    anchor: str = Query("data_end", pattern="^(data_end|now)$"),
    methods: str = Query("limit", description="逗号分隔：limit,outlier,jitter,ajit,drift,stuck"),
    metrics: str | None = Query(None, description="逗号分隔的测点码，如 TMP,BRG"),
    run_state: int = Query(1, ge=0, le=3),
    top: int = Query(10, ge=1, le=50),
    mode: str = Query("snapshot", pattern="^(snapshot|live|auto)$", description="默认读24h汇总快照；live=强制实时"),
    refresh: int = Query(0, ge=0, le=1),
):
    drop_cache(refresh)
    with Timer() as t:
        data = None
        if mode in ("snapshot", "auto"):
            data = ts_snapshot_service.read_summary(hours=hours, methods=methods)
        if data is None:
            if mode == "snapshot":
                data = {"available": False, "source": "snapshot", "summary": {},
                        "topSeries": [], "notes": ["24h 汇总快照不存在，请切换实时计算"]}
            else:
                data = pdm_service.ts_summary(
                    hours=hours, anchor=anchor, methods=methods,
                    metrics=metrics or "", run_state=run_state, top=top,
                )
                data["source"] = "live"
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 动态路径 ─────────────────────────────────────────────────
@router.get("/{code}/health", summary="单设备健康度明细（降级指标/阈值/失败窗口/维护窗口）")
def equipment_health_detail(
    code: str,
    days: int = Query(79, ge=1, le=365),
):
    return nyi("GET /api/v1/equipment/{code}/health", phase="C")


@router.get("/{code}/ts-anomaly", summary="单设备时序异常（越限/抖动/异常抖动/野值，任意区间）")
def equipment_ts_anomaly(
    code: str,
    param: str | None = Query(None, description="测点列；不传则检测该设备全部可用六测点"),
    metrics: str | None = Query(None, description="逗号分隔的测点码，如 TMP,CUR,VIB"),
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(1, ge=1, le=365),
    run_state: int = Query(1, ge=0, le=3),
    methods: str | None = Query(None, description="逗号分隔：limit,jitter,ajit,outlier,drift,stuck"),
    include_samples: int = Query(0, ge=0, le=1, description="1=同时返回绘制用原始点（单测点模式）"),
    mode: str = Query("auto", pattern="^(auto|snapshot|live)$", description="auto=优先快照；live=强制实时"),
):
    meth = [m.strip() for m in (methods or "").split(",") if m.strip()] or None
    ms = [m.strip() for m in (metrics or "").split(",") if m.strip()] or None
    data = None
    entity = ts_anomaly_service.resolve_entities(code)[0] if code else ""
    if param and mode in ("auto", "snapshot") and not include_samples:
        data = ts_snapshot_service.read_point(
            entity, param, start=start, end=end, days=days, methods=meth,
            run_state=None if int(run_state) < 0 else int(run_state),
        )
    if data is None:
        if mode == "snapshot":
            data = {"available": False, "source": "snapshot", "entity": entity,
                    "param": param, "segments": [], "points": [],
                    "summary": {"verdict": "insufficient", "n": 0, "counts": {},
                                "notes": ["快照不存在，请切换实时检测"]},
                    "notes": ["快照不存在，请切换实时检测"]}
        elif param:
            data = ts_anomaly_service.detect_point(
                entity, param, start=start, end=end, days=days,
                run_state=None if int(run_state) < 0 else int(run_state),
                methods=meth, include_samples=bool(include_samples),
            )
            data["source"] = "live"
        else:
            data = ts_anomaly_service.detect_device(
                code, start=start, end=end, days=days, metrics=ms,
                run_state=None if int(run_state) < 0 else int(run_state), methods=meth,
            )
            data["source"] = "live"
    return ok(data, query_ms=0, trace_id=new_trace_id())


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
