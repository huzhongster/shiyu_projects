# -*- coding: utf-8 -*-
"""routes.api_v1.ts_routes —— 时序数据底座（只读浏览 InfluxDB 全部三个 measurement）。

与相邻端点的分工：

======================  ============================================
端点                     回答什么问题
======================  ============================================
``/datahub/ingest``      四个库各自的规模与连通性（跨库总览）
``/datahub/ts-continuity`` 按设备×参数找**断点**（数据质量视角）
``/ts/sources``          时序库里**有哪些数据源**、各多少点位/读数/跨度
``/ts/points``           某个源里有**哪些点位**、每个点位的全量统计与可统计性
``/ts/samples``          某个点位的**曲线数据** + 当前窗口统计
======================  ============================================

为什么单独开一组而不是塞进 ``/datahub``：``/datahub/*`` 的口径是"治理"，
返回值面向"是否达标"；``/ts/*`` 面向"有什么、能不能用、画出来"，
参数与返回形状完全不同（需要 ``profile`` 降采样和逐点时间戳）。

全部为只读；不写 InfluxDB，也不碰 MySQL。
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from routes.api_v1.envelope import Timer, drop_cache, new_trace_id, ok
from services import ts as ts_service

router = APIRouter(prefix="/ts", tags=["v1 · ts"])


@router.get("/sources", summary="时序数据源清单（三个 measurement 的点位/读数/时间跨度/采样间隔）")
def ts_sources(refresh: int = Query(0, ge=0, le=1, description="1 = 丢弃缓存重查")):
    """三个数据源的规模一览。

    Note:
        时序库整体连不上时**仍然返回 200**（``available=false`` + ``reason``）。
        这是唯一能降级的端点：前端据此显示"时序库未连接"，而不是白屏。
    """
    drop_cache(refresh)
    with Timer() as t:
        data = ts_service.sources()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/points", summary="点位清单（按车门/产线/设备分节，带全量统计与可统计性判定）")
def ts_points(
    source: str = Query("tightening", description="数据源：tightening / tool / env（也接受 measurement 名）"),
    group: str | None = Query(None, description="分节过滤（精确匹配）：车门 / 产线 / 设备"),
    keyword: str | None = Query(None, description="关键词，匹配点位号/参数码/名称/工位/单位"),
    live: int = Query(1, ge=0, le=1, description="1 = 现查全量统计；0 = 只回主数据（首屏快路径）"),
    refresh: int = Query(0, ge=0, le=1),
):
    """点位网格。

    Note:
        统计**恒为全量**，不接受时间窗参数 —— 网格回答"库里有什么"，
        时间窗是曲线页（``/ts/samples``）的事，所以结果可以整体缓存 300 s。
    """
    drop_cache(refresh)
    with Timer() as t:
        data = ts_service.points(source, group=group, keyword=keyword, live=bool(live))
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/samples", summary="曲线读数（原始或服务端降采样，附全窗口统计与规格限）")
def ts_samples(
    source: str = Query("tightening", description="数据源：tightening / tool / env"),
    entity: str = Query(..., description="拧紧源是 point_id（如 LH-09）；设备/环境源是 equipment"),
    param: str | None = Query(None, description="设备/环境源的 param_code（如 P-TMP）；拧紧源忽略"),
    start: str | None = Query(None, description="窗口起始，缺省为数据末端往前 days 天"),
    end: str | None = Query(None, description="窗口结束（左闭右开，末端自动 +1 s）"),
    days: int = Query(0, ge=0, le=3650, description="未给 start/end 时回看天数，缺省 1 天"),
    profile: str = Query("raw", description="raw = 原样返回；decimated = 按 max_points 均值降采样"),
    max_points: int = Query(2000, ge=1, le=20000, description="raw 模式上限（超出直接 400）；decimated 目标点数"),
    with_status: int = Query(1, ge=0, le=1, description="拧紧源是否附带逐点 OK/NOK"),
):
    """单条曲线的读数。

    Note:
        ``stats`` **永远用窗口全量算**，与 ``profile`` 无关：降采样只影响
        绘制点数，不影响 KPI。``raw`` 超出 ``max_points`` 直接 400 并给出
        ``hint``，**绝不静默截断** —— 否则页面会把"没显示的部分"当成"没有数据"。
    """
    with Timer() as t:
        data = ts_service.samples(
            source,
            entity,
            param,
            start=start,
            end=end,
            days=days,
            profile=profile,
            max_points=max_points,
            with_status=bool(with_status),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())
