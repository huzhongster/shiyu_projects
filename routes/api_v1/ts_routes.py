# -*- coding: utf-8 -*-
"""routes.api_v1.ts_routes —— 时序数据底座（只读浏览 TDengine ``paint_ts``）。

与相邻端点的分工：

======================  ============================================
端点                     回答什么问题
======================  ============================================
``/datahub/ingest``      各库各自的规模与连通性（跳库总览）
``/datahub/ts-continuity`` 按设备×参数找**断点**（数据质量视角）
``/ts/sources``          时序库里**有哪些超级表**、各多少点位/读数/跨度
``/ts/points``           某个源里有**哪些点位**、每个点位的全量统计与可统计性
``/ts/samples``          某个点位的**曲线数据** + 当前窗口统计
======================  ============================================

为什么单独开一组而不是塞进 ``/datahub``：``/datahub/*`` 的口径是"治理"，
返回值面向"是否达标"；``/ts/*`` 面向"有什么、能不能用、画出来"，
参数与返回形状完全不同（需要 ``profile`` 降采样和逐点时间戳）。

全部为只读；不写 TDengine，也不碰 MySQL。
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from routes.api_v1.envelope import Timer, drop_cache, new_trace_id, ok
from services import ts as ts_service
from services import ts_anomaly as ts_anomaly_service
from services import ts_chart as ts_chart_service
from services import ts_live as ts_live_service
from services import ts_snapshot as ts_snapshot_service

router = APIRouter(prefix="/ts", tags=["v1 · ts"])


@router.get("/sources", summary="时序数据源清单（超级表的点位/读数/时间跨度/采样间隔）")
def ts_sources(refresh: int = Query(0, ge=0, le=1, description="1 = 丢弃缓存重查")):
    """数据源的规模一览。

    Note:
        时序库整体连不上时**仍然返回 200**（``available=false`` + ``reason``）。
        这是唯一能降级的端点：前端据此显示"时序库未连接"，而不是白屏。
    """
    drop_cache(refresh)
    with Timer() as t:
        data = ts_service.sources()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/points", summary="点位清单（按区域/系统/设备分节，带全量统计与可统计性判定）")
def ts_points(
    source: str = Query("equip", description="数据源：equip（TDengine 涂装设备宽表）"),
    group: str | None = Query(None, description="分节过滤（精确匹配）：区域 / 系统 / 设备"),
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


@router.get("/live/scan", summary="实时时序异常扫描（60 分钟窗，全厂/指定设备，2s 轮询）")
def ts_live_scan(
    cursor: str | None = Query(None, description="回放时钟右端点；缺省 = 数据末端"),
    window_minutes: int = Query(60, ge=1, le=1440, description="扫描窗口（分钟）"),
    baseline_hours: int = Query(2, ge=1, le=24, description="基线回看小时数"),
    metrics: str | None = Query(None, description="逗号分隔测点码：TMP,CUR,SPD,VIB,UNB,BRG,BRG_INDEX"),
    entities: str | None = Query(None, description="逗号分隔设备码/子表名；缺省 = 全厂"),
    methods: str | None = Query(None, description="逗号分隔：limit,outlier,jitter,ajit,drift,stuck"),
    max_series: int = Query(800, ge=1, le=800, description="最多扫描序列数"),
    max_findings: int = Query(200, ge=1, le=500, description="最多返回事件数"),
    anchor: str = Query("data_end", description="data_end = 数据末端回放；now = 生产真时钟"),
    include_series: int = Query(1, ge=0, le=1, description="1 = 同时返回逐序列判定（点阵/心跳）"),
    refresh: int = Query(0, ge=0, le=1, description="1 = 跳过 2s 结果缓存"),
):
    """实时扫描快照：findings 展平 + 聚合 + 数据时钟 + 计算耗时。

    Note:
        内部调用 ``ts_anomaly.scan_window``，与巡检共用同一套算法与口径；
        只读、不写告警池。TDengine 故障时返回 200 + ``available=false``，
        并尽量带出上一次成功结果（``stale=true``），页面不白屏。
    """
    with Timer() as t:
        data = ts_live_service.scan_fleet(
            cursor=cursor,
            window_minutes=window_minutes,
            baseline_hours=baseline_hours,
            metrics=metrics,
            entities=entities,
            methods=methods,
            max_series=max_series,
            max_findings=max_findings,
            anchor=anchor,
            include_series=bool(include_series),
            refresh=bool(refresh),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/anomalies", summary="设备时序异常检测（任意时间区间：越限/抖动/异常抖动/野值/漂移）")
def ts_anomalies(
    source: str = Query("equip", description="数据源：equip（TDengine 涂装设备宽表）"),
    entity: str = Query(..., description="子表名（如 d_spmt02_eau103fan061_ma1）"),
    param: str = Query(..., description="测点列（temp_c/current_a/speed_rpm/vib_mm_s/unbalance_um/bearing_temp_c）"),
    start: str | None = Query(None, description="窗口起始；缺省为数据末端往前 days 天"),
    end: str | None = Query(None, description="窗口结束；缺省为数据末端"),
    days: int = Query(1, ge=1, le=3650, description="未给 start/end 时的回看天数"),
    run_state: int = Query(1, ge=0, le=3, description="工况过滤：1=运行（检测默认）；-1 表示不过滤"),
    methods: str | None = Query(None, description="逗号分隔：limit,jitter,ajit,outlier,drift,stuck"),
    baseline_days: int = Query(1, ge=1, le=365, description="基线回看天数"),
    include_samples: int = Query(0, ge=0, le=1, description="1=同时返回绘制用原始/小时点"),
    mode: str = Query("auto", pattern="^(auto|snapshot|live)$", description="auto=优先快照；live=强制实时"),
    refresh: int = Query(0, ge=0, le=1),
):
    """单系列任意区间检测（只读，不写告警池）。

    返回 ``summary/points/segments/detectors/dataWindow/notes``；前端用同一窗口
    并行请求 ``/ts/samples`` 与 ``/ts/anomalies``，把异常点/异常段叠加到曲线上。
    """
    drop_cache(refresh)
    meth = [m.strip() for m in (methods or "").split(",") if m.strip()] or None
    with Timer() as t:
        data = None
        if mode in ("auto", "snapshot") and not include_samples:
            data = ts_snapshot_service.read_point(
                entity, param, start=start, end=end, days=days,
                methods=meth, run_state=None if int(run_state) < 0 else int(run_state),
            )
        if data is None:
            if mode == "snapshot":
                data = {"available": False, "source": "snapshot", "entity": entity,
                        "param": param, "segments": [], "points": [],
                        "summary": {"verdict": "insufficient", "n": 0, "counts": {},
                                    "notes": ["快照不存在，请切换实时检测"]},
                        "notes": ["快照不存在，请切换实时检测"]}
            else:
                data = ts_anomaly_service.detect_point(
                    entity, param, start=start, end=end, days=days,
                    run_state=None if int(run_state) < 0 else int(run_state),
                    methods=meth, baseline_days=baseline_days,
                    include_samples=bool(include_samples),
                )
                data["source"] = "live"
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/anomaly-rules", summary="设备时序异常规则字典（规则码/算法/各测点生效阈值）")
def ts_anomaly_rules():
    """前端“规则详情”弹窗的数据源；只读配置文件，不查库。"""
    with Timer() as t:
        data = ts_anomaly_service.rule_catalog()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/chart", summary="AI 问答图表数据（有界曲线 + 异常点/异常段，只读）")
def ts_chart(
    entity: str = Query(..., description="子表名（如 d_spmt02_eau102fan061_ma1）"),
    param: str = Query(..., description="测点列（temp_c/current_a/speed_rpm/vib_mm_s/...）"),
    start: str | None = Query(None, description="窗口起始；缺省为数据末端往前 days 天"),
    end: str | None = Query(None, description="窗口结束"),
    days: int = Query(1, ge=1, le=3650, description="未给 start/end 时的回看天数"),
    methods: str | None = Query(None, description="逗号分隔：limit,jitter,ajit,outlier,drift,stuck"),
    run_state: int = Query(1, ge=0, le=3, description="工况过滤：1=运行"),
    max_points: int = Query(800, ge=100, le=2000, description="曲线目标点数（服务端均值降采样）"),
):
    """返回图表卡片所需的有界曲线、异常点/段、统计与口径 notes。

    与 ``/ts/anomalies`` 共用 ``detect_point``，曲线和异常检测使用同一个
    裁剪窗口与 ``run_state``；不会把整窗原始点全部塞给前端或模型。
    """
    meth = [m.strip() for m in (methods or "").split(",") if m.strip()] or None
    with Timer() as t:
        data = ts_chart_service.build_chart(
            entity, param, start=start, end=end, days=days,
            methods=meth, run_state=int(run_state), max_points=max_points,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/samples", summary="曲线读数（原始或服务端降采样，附全窗口统计与规格限）")
def ts_samples(
    source: str = Query("equip", description="数据源：equip（TDengine 涂装设备宽表）"),
    entity: str = Query(..., description="equip 源是子表名（如 d_ed01_pe201pp101）"),
    param: str | None = Query(None, description="equip 源的 param_code（如 temp_c、vib_mm_s）"),
    start: str | None = Query(None, description="窗口起始，缺省为数据末端往前 days 天"),
    end: str | None = Query(None, description="窗口结束（左闭右开，末端自动 +1 s）"),
    days: int = Query(0, ge=0, le=3650, description="未给 start/end 时回看天数，缺省 1 天"),
    profile: str = Query("raw", description="raw = 原样返回；decimated = 按 max_points 均值降采样"),
    max_points: int = Query(2000, ge=1, le=20000, description="raw 模式上限（超出直接 400）；decimated 目标点数"),
    with_status: int = Query(1, ge=0, le=1, description="设备源是否附带状态位（当前恒为 0）"),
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
