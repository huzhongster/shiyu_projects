# -*- coding: utf-8 -*-
"""routes.api_v1.spc_routes —— SPC / CPK / 控制限 / 判异事件。

前端 ``src/views/Spc*.vue`` 用前三个端点（``package`` 一次性拿全量，
``series``/``cpk`` 已登记但视图暂未调用）；其余为 Phase C 的能力面。

前端硬约束：
  * ``series[point]`` = ``[[ts, value, "OK"|"NOK"]]``，**必须升序**，
    ``ts`` 形如 ``YYYY-MM-DD HH:mm:ss``（前端 ``slice(5,16)`` 直接切）
  * ``events[].vin`` 为 NULL 时前端展示字面量 ``\\N`` —— 后端统一返回 ``null``，
    由前端补丁兼容
  * ``limits[point]`` 需含 ``ucl/cl/lcl/part/station``（前端表格列写死）
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from routes.api_v1.envelope import Timer, drop_cache, new_trace_id, nyi, ok
from services import spc as spc_service

router = APIRouter(prefix="/spc", tags=["v1 · spc"])


# ── 前端契约端点 ─────────────────────────────────────────────
@router.get("/package", summary="SPC 数据包（limits + cpk + series + events 全量，前端一次拉取）")
def spc_package(
    days: int = Query(0, ge=0, le=365, description="回溯天数，0 = 默认窗口"),
    start: str | None = Query(None, description="起始日期 YYYY-MM-DD"),
    end: str | None = Query(None, description="结束日期 YYYY-MM-DD"),
    point: str | None = Query(None, description="只取指定点位（缺省全部 56 点）"),
    include_series: int = Query(1, ge=0, le=1, description="0 = 不返回 series（体积降 90%）"),
    refresh: int = Query(0, ge=0, le=1),
):
    drop_cache(refresh)
    with Timer() as t:
        data = spc_service.package(
            days=days,
            start=start,
            end=end,
            point=point,
            include_series=include_series,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/series", summary="单点位时序（按时间升序的 [ts, value, status] 三元组）")
def spc_series(
    point: str = Query(..., description="参数点 ID，如 MQ-03"),
    start: str | None = Query(None, description="起始时间 YYYY-MM-DD[ HH:mm:ss]"),
    end: str | None = Query(None, description="结束时间 YYYY-MM-DD[ HH:mm:ss]"),
    shift: str | None = Query(None, description="班次 A/B"),
    status: str | None = Query(None, description="只取 OK / NOK"),
    limit: int = Query(5000, ge=1, le=20000, description="最多返回点数"),
):
    with Timer() as t:
        data = spc_service.series(
            point, start=start, end=end, shift=shift, status=status, limit=limit
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/cpk", summary="单点位 Cpk（含 n / mean / sd / 分级）")
def spc_cpk(
    point: str = Query(..., description="参数点 ID，如 MQ-03"),
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(
        0,
        ge=0,
        le=365,
        description="回溯天数；0 = 默认窗口（14 天，与 /spc/package 的 cpk 同口径）",
    ),
    shift: str | None = Query(None, description="班次 A/B"),
    refresh: int = Query(0, ge=0, le=1),
):
    drop_cache(refresh)
    with Timer() as t:
        data = spc_service.cpk(point, start=start, end=end, days=days, shift=shift)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 控制限 ───────────────────────────────────────────────────
@router.get("/limits", summary="全部点位控制限（UCL/CL/LCL + 规格限 + 关键度）")
def spc_limits(
    process: str | None = Query(None, description="工序过滤：前处理/电泳/中涂/面漆/..."),
    criticality: str | None = Query(None, description="关键度 A/B/C"),
    source: str | None = Query(None, description="spec = 规格限；stat = 统计控制限；缺省两者都返回"),
):
    return nyi("GET /api/v1/spc/limits", phase="C")


@router.get("/limits/{point}", summary="单点位控制限明细（含变更历史）")
def spc_limit_detail(point: str):
    return nyi("GET /api/v1/spc/limits/{point}", phase="C")


@router.post("/limits/{point}/recalc", summary="重算控制限（写 jac_spc_limits，仅 admin）")
def spc_limit_recalc(
    point: str,
    days: int = Query(90, ge=30, le=365, description="参与计算的天数（≥30）"),
    method: str = Query("sigma", description="sigma（均值±3σ）/ pct（P0.135–P99.865）"),
    dry_run: int = Query(0, ge=0, le=1, description="1 = 只算不落库"),
):
    return nyi("POST /api/v1/spc/limits/{point}/recalc", phase="C")


@router.put("/limits/{point}/lock", summary="锁定/解锁控制限（锁定后 recalc 不覆盖）")
def spc_limit_lock(
    point: str,
    locked: int = Query(1, ge=0, le=1),
    note: str | None = Query(None, description="锁定原因"),
):
    return nyi("PUT /api/v1/spc/limits/{point}/lock", phase="C")


# ── 判异事件 ─────────────────────────────────────────────────
@router.get("/events", summary="SPC 判异事件列表（三档：预警/红灯/判异）")
def spc_events(
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    point: str | None = Query(None, description="可逗号分隔多点"),
    level: str | None = Query(None, description="预警 / 红灯 / 判异，可逗号分隔"),
    rule: str | None = Query(None, description="判异规则名，如 单点超下限"),
    vin: str | None = Query(None, description="按 VIN 反查"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
):
    return nyi("GET /api/v1/spc/events", phase="C")


@router.get("/events/{spc_id}", summary="判异事件详情（含同点位前后曲线与关联缺陷）")
def spc_event_detail(spc_id: str):
    return nyi("GET /api/v1/spc/events/{spcId}", phase="C")


@router.post("/events/{spc_id}/verify", summary="判异确认/误报标记（写 jac_spc_violation）")
def spc_event_verify(
    spc_id: str,
    result: str = Query(..., description="确认 / 误报"),
    note: str | None = Query(None),
    operator: str | None = Query(None),
):
    return nyi("POST /api/v1/spc/events/{spcId}/verify", phase="C")


# ── 过程能力汇总 ─────────────────────────────────────────────
@router.get("/capability/list", summary="全部点位 Cpk/Cmk 能力表（含分级与不达标原因）")
def spc_capability_list(
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(90, ge=1, le=365),
    shift: str | None = Query(None),
    process: str | None = Query(None),
    grade: str | None = Query(None, description="只取某等级，如 不足/勉强/充足"),
):
    return nyi("GET /api/v1/spc/capability/list", phase="C")


@router.get("/capability/dashboard", summary="能力看板（分布直方图 + TOP/BOTTOM + 趋势）")
def spc_capability_dashboard(
    days: int = Query(90, ge=1, le=365),
    top: int = Query(5, ge=1, le=20, description="各取前 N 名"),
):
    return nyi("GET /api/v1/spc/capability/dashboard", phase="C")
