# -*- coding: utf-8 -*-
"""routes.api_v1.tightening_routes —— 拧紧质量分析（扭矩 / 角度 / 旋入角）。

## 这一组端点为什么独立于 ``/spc``

``/spc/*`` 的 56 个参数点来自 **MES 涂装参数表**（``mes_paint_param_result``，
走 MySQL/GaussDB）；拧紧的结果来自 **ToolsNet 的 SQL Server**（``ACDC.Result``）。
两者连的是不同的库、不同的方言（``?`` vs ``%s``）、不同的时间锚点
（ToolsNet 的 ``MAX(ResultDateTime)`` 是 2026-12-10，而 MES 侧用当天）。
把拧紧硬塞进 ``/spc`` 只会让 ``services/spc.py`` 里出现两套连接与两套窗口逻辑。

## 端点

| 端点 | 用途 | 前端 |
|---|---|---|
| ``GET /tightening/filters`` | 枪清单 / 指标 / 粒度 / 时间锚点 | 所有页面的下拉框 |
| ``GET /tightening/series`` | 实时曲线（默认近 24h、三项指标） | ``Realtime.vue`` |
| ``GET /tightening/cpk`` | 能力指数（Cp/Cpk/Pp/Ppk + 等级） | ``Realtime.vue`` 标签、``Stats.vue`` |
| ``GET /tightening/spc`` | I-MR 控制图 + Nelson 判异 | ``SpcChart.vue`` |
| ``GET /tightening/stats`` | 按枪汇总（横向比较） | ``Stats.vue`` |
| ``GET /tightening/detail`` | 原始结果分页明细 | ``Detail.vue`` |
| ``GET /tightening/rootcause`` | 供应商穿透根因 | ``RootCause.vue``（当前 501） |

## 前端契约（不要改）

* 时间一律 ``YYYY-MM-DD HH:mm:ss``（``envelope.fmt_time``），前端 ``slice(5,16)``。
* ``series.metrics.<key>.points[]`` 按 ``ts`` **升序**；``bucket != raw`` 时
  每点是 ``{ts, value, n, min, max, first, last}``（桶均值 + 桶内极值）。
* ``limits.source`` ∈ ``serial`` / ``program`` / ``config`` / ``statistical`` /
  ``none`` —— 前端要把它显示成"本图规格限来自 X"，统计限必须显式提示，
  否则用户会把 μ±3σ 当成图纸公差。
* 数值字段**必须是 JSON number 或 ``null``**，不能是字符串（``fmtNum`` 会渲染 NaN）。

## ``rootcause`` 为什么直接 501

ToolsNet 里没有供应商 / 批次 / VIN 的任何字段（``ACDC.Result`` 最细只到
``JobResultID``），"扭矩异常 → 上游紧固件批次 → 供应商"这条链**物理上取不到
数据**。这里用 ``nyi()`` 明确返回 501 + ``phase=D``，前端空状态直接读
``error.detail.phase``，而不是让一个编造的分析结果挂在页面上。
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from routes.api_v1.envelope import (
    MAX_PAGE_SIZE,
    Timer,
    drop_cache,
    new_trace_id,
    nyi,
    ok,
)
from services import tightening as tightening_service

router = APIRouter(prefix="/tightening", tags=["v1 · tightening"])


@router.get("/filters", summary="拧紧筛选项（枪清单 / 指标 / 粒度 / 数据时间锚点）")
def tightening_filters(
    refresh: int = Query(0, ge=0, le=1, description="1 = 绕过 TTL 缓存"),
):
    """返回下拉框全部选项 + ``dataWindow``（**默认时间窗的锚点**）。

    ``dataWindow.max`` 是本库 ``MAX(ResultDateTime)``（当前 2026-12-10
    15:16:39）。前端"最近 24 小时"必须从这里往前推，用浏览器当前时间会得到空图。
    """
    drop_cache(refresh)
    with Timer() as t:
        data = tightening_service.filters(refresh=bool(refresh))
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/series", summary="实时曲线（默认近 24h × 三项指标 × 原始点）")
def tightening_series(
    serial: str | None = Query(None, description="枪序列号 ACDC.Tool.SerialNumber，缺省取结果数最多的一把"),
    metric: str = Query("all", description="torque / angle / rundown / all"),
    start: str | None = Query(None, description="起始时间 YYYY-MM-DD[ HH:mm:ss]"),
    end: str | None = Query(None, description="结束时间 YYYY-MM-DD[ HH:mm:ss]"),
    hours: int = Query(24, ge=1, le=8784, description="未给 start/end 时的回溯小时数"),
    bucket: str = Query("raw", description="抽稀粒度 raw / 1m / 5m / 15m / 1h"),
    status: str = Query("all", description="all（默认）/ ok / nok"),
    refresh: int = Query(0, ge=0, le=1),
):
    """一次返回一~三个指标的时序 + 规格限 + 统计量 + 能力指数。

    ``metric=all``（默认）只用**一次 SQL** 就把三项都带回来 —— 实时页三张图
    共用这一次请求，比逐指标请求少 2 次往返、也保证三张图的时间轴完全对齐。
    """
    drop_cache(refresh)
    with Timer() as t:
        data = tightening_service.series(
            serial=serial, metric=metric, start=start, end=end,
            hours=hours, bucket=bucket, status=status, refresh=bool(refresh),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/cpk", summary="过程能力（Cp/Cpk/Pp/Ppk + 等级 + 规格限来源）")
def tightening_cpk(
    serial: str | None = Query(None, description="枪序列号"),
    metric: str = Query("all", description="torque / angle / rundown / all"),
    start: str | None = Query(None, description="起始时间 YYYY-MM-DD[ HH:mm:ss]"),
    end: str | None = Query(None, description="结束时间 YYYY-MM-DD[ HH:mm:ss]"),
    hours: int = Query(24, ge=1, le=8784),
    status: str = Query("all", description="all（默认）/ ok / nok"),
    refresh: int = Query(0, ge=0, le=1),
):
    """能力指数：``cpk``/``cp`` 用组内 σ（MR_bar/1.128），``ppk``/``pp`` 用整体 σ，
    决策值 ``index`` 取两者**更保守**的一个，口径与 ``services/quality.py`` 一致。

    ``status`` 默认 ``all``：本库状态是随机分布，按 OK 过滤会丢掉约 96% 样本
    （黄金回归 ``C6460834 / 2025-12-01..2026-02-01`` 的 ``n=129`` 会掉到 12）。
    """
    drop_cache(refresh)
    with Timer() as t:
        data = tightening_service.cpk(
            serial=serial, metric=metric, start=start, end=end,
            hours=hours, status=status, refresh=bool(refresh),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/spc", summary="I-MR 控制图 + Nelson R1–R8 判异")
def tightening_spc(
    serial: str | None = Query(None, description="枪序列号"),
    metric: str = Query("torque", description="torque / angle / rundown / all"),
    start: str | None = Query(None, description="起始时间 YYYY-MM-DD[ HH:mm:ss]"),
    end: str | None = Query(None, description="结束时间 YYYY-MM-DD[ HH:mm:ss]"),
    hours: int = Query(24, ge=1, le=8784),
    status: str = Query("all", description="all（默认）/ ok / nok"),
    refresh: int = Query(0, ge=0, le=1),
):
    """控制图同时给**两层线**：``ucl/cl/lcl`` 是 3σ 统计控制限，
    ``spec.lsl/usl`` 是规格限。前端前者画虚线、后者画实线。
    """
    drop_cache(refresh)
    with Timer() as t:
        data = tightening_service.spc_chart(
            serial=serial, metric=metric, start=start, end=end,
            hours=hours, status=status, refresh=bool(refresh),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/stats", summary="按枪汇总（结果数 / 合格率 / 能力指数横向比较）")
def tightening_stats(
    metric: str = Query("torque", description="torque / angle / rundown"),
    start: str | None = Query(None, description="起始时间 YYYY-MM-DD[ HH:mm:ss]"),
    end: str | None = Query(None, description="结束时间 YYYY-MM-DD[ HH:mm:ss]"),
    hours: int = Query(24, ge=1, le=8784),
    status: str = Query("all", description="all / ok / nok"),
    top: int = Query(30, ge=1, le=200, description="按结果数取前 N 把枪"),
    refresh: int = Query(0, ge=0, le=1),
):
    """一条 ``PARTITION BY serial`` 的 ``LAG`` 聚合算完 N 把枪（实测 ~240ms）。

    汇总表的规格限取**指标级配置**：这一屏是"哪把枪最差"的横向比较，
    统一基准线才可比；逐枪精确的 Program 限值请看 ``/tightening/cpk``。
    """
    drop_cache(refresh)
    with Timer() as t:
        data = tightening_service.stats(
            metric=metric, start=start, end=end,
            hours=hours, status=status, top=top, refresh=bool(refresh),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/detail", summary="原始结果分页明细（按时间倒序）")
def tightening_detail(
    serial: str | None = Query(None, description="枪序列号"),
    metric: str = Query("torque", description="torque / angle / rundown"),
    start: str | None = Query(None, description="起始时间 YYYY-MM-DD[ HH:mm:ss]"),
    end: str | None = Query(None, description="结束时间 YYYY-MM-DD[ HH:mm:ss]"),
    hours: int = Query(24, ge=1, le=8784),
    status: str = Query("all", description="all / ok / nok"),
    page: int = Query(1, ge=1, description="页码，从 1 起"),
    page_size: int = Query(20, ge=1, le=MAX_PAGE_SIZE, description="每页条数，上限 500"),
    refresh: int = Query(0, ge=0, le=1),
):
    """每行带 ``inSpec``（按该指标的规格限判定），前端把 ``inSpec === false`` 标红。

    分页信息放在 ``meta``（``page/page_size/total/pages``），``data`` 保留完整
    结构（含 ``limits`` / ``metricMeta``），所以这里不用 ``ok_page()``。
    """
    drop_cache(refresh)
    with Timer() as t:
        data = tightening_service.detail(
            serial=serial, metric=metric, start=start, end=end, hours=hours,
            status=status, page=page, page_size=page_size,
            refresh=bool(refresh),
        )
    return ok(
        data,
        query_ms=t.ms,
        trace_id=new_trace_id(),
        extra_meta={
            "page": data["page"],
            "page_size": data["pageSize"],
            "total": data["total"],
            "pages": data["pages"],
        },
    )


@router.get("/rootcause", summary="根因分析（供应商下层穿透）—— Phase D 未交付")
def tightening_rootcause(
    serial: str | None = Query(None, description="枪序列号"),
    metric: str = Query("torque", description="torque / angle / rundown"),
    start: str | None = Query(None, description="起始时间 YYYY-MM-DD[ HH:mm:ss]"),
    end: str | None = Query(None, description="结束时间 YYYY-MM-DD[ HH:mm:ss]"),
    hours: int = Query(24, ge=1, le=8784),
):
    """返回 501：ToolsNet 缺供应商 / 批次 / VIN 字段，追溯链物理上断在 ``JobResult``。

    前端 ``RootCause.vue`` 读 ``error.detail.phase``（``"D"``）展示"待接入"空状态。
    """
    return nyi(
        "/api/v1/tightening/rootcause",
        phase="D",
        hint="供应商下层穿透待 ToolsNet 供应商关系表接入"
             "（缺 紧固件批次→供应商 映射与 Result→VIN 关联）",
    )
