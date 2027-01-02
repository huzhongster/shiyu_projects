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
| ``POST /tightening/rootcause/analyze`` | 判异根因分析读取缓存/后台入队 | ``SpcChart.vue`` 弹窗 |
| ``GET /tightening/rootcause/analysis`` | 读取根因分析缓存结果/后台状态 | ``SpcChart.vue`` 弹窗轮询 |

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

from fastapi import APIRouter, Body, Query, Request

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
    q: str | None = Query(None, description="按枪 SN / IP / 控制器 / 最新 Job 号过滤"),
):
    """返回下拉框全部选项 + ``dataWindow``（**默认时间窗的锚点**）。

    ``dataWindow.max`` 是本库 ``MAX(ResultDateTime)``（当前 2026-12-10
    15:16:39）。前端"最近 24 小时"必须从这里往前推，用浏览器当前时间会得到空图。
    """
    drop_cache(refresh)
    with Timer() as t:
        data = tightening_service.filters(refresh=bool(refresh), q=q)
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


@router.post("/rootcause/analyze", summary="获取/入队拧紧判异根因分析（后台生成，快速返回）")
def tightening_rootcause_analyze(request: Request, payload: dict = Body(...)):
    """快速读取已缓存根因结论；无缓存时入队并返回 pending，不在此同步调用大模型。

    请求体与之前一致（异常快照或 ``{"anomalyId": ...}``），额外支持
    ``force=true``（或 ``refresh=true``）强制提交后台重新分析。
    """
    from core.permissions import require_permission
    from services import tightening_rootcause_worker as rca_worker

    require_permission(request, "business:read")
    body = payload or {}
    force = bool(body.get("force") or body.get("refresh"))
    with Timer() as t:
        data = rca_worker.get_or_enqueue(body, force=force)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/rootcause/analysis", summary="读取拧紧判异根因分析缓存结果/后台状态")
def tightening_rootcause_analysis(
    request: Request,
    anomalyId: str | None = Query(None, description="拧紧异常 ID"),
    anomaly_id: str | None = Query(None, include_in_schema=False),
):
    """读取数据库中的根因分析状态与已生成结论（前端点击/轮询使用，不调用大模型）。"""
    from core.api_errors import bad_param, not_found
    from core.permissions import require_permission
    from services import tightening_rootcause_worker as rca_worker

    require_permission(request, "business:read")
    aid = str(anomalyId or anomaly_id or "").strip()
    if not aid:
        raise bad_param("缺少 anomalyId")
    with Timer() as t:
        data = rca_worker.get_analysis(aid)
    if data is None:
        raise not_found(f"拧紧根因分析 {aid} 不存在")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ============================================================
# TS-04：快照同步 / 读取审计
# ============================================================
@router.get("/sync/status", summary="拧紧快照同步状态与读取策略")
def tightening_sync_status():
    from dao import base as dao_base
    from services import tightening_gateway as gw
    from services import tightening_snapshot as snap
    from routes.api_v1.envelope import fmt_time

    state = dao_base.query_one(
        "SELECT * FROM jac_tightening_sync_state WHERE name='result_sync'"
    ) or {}
    with Timer() as t:
        data = {
            "policy": gw.policy(),
            "snapshotMode": snap.snapshot_mode(),
            "snapshot": snap.local_window(),
            "identityCount": int(dao_base.scalar(
                "SELECT COUNT(*) FROM jac_tightening_identity_snapshot", default=0
            ) or 0),
            "lastStartedAt": fmt_time(state.get("last_started_at")),
            "lastFinishedAt": fmt_time(state.get("last_finished_at")),
            "lastResult": state.get("last_result"),
            "leaseUntil": fmt_time(state.get("lease_until")),
            "audit": gw.audit_stats(7),
        }
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/sync/run", summary="手动触发拧紧快照同步（受读取预算约束）")
def tightening_sync_run(request: Request, payload: dict = Body(...)):
    from core.permissions import require_permission
    from services import tightening_snapshot as snap

    require_permission(request, "ops:execute", "business:write")
    body = payload or {}
    days = body.get("days")
    serials = body.get("serials")
    with Timer() as t:
        data = snap.sync_all(
            serials=serials if isinstance(serials, list) and serials else None,
            days_override=int(days) if days else None,
            max_batches=int(body.get("maxBatches") or 20),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/audit", summary="ToolsNet 只读查询审计汇总")
def tightening_audit(days: int = Query(7, ge=1, le=90)):
    from services import tightening_gateway as gw
    with Timer() as t:
        data = gw.audit_stats(days)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ============================================================
# TS-03：拧紧异常与通知
# ============================================================
@router.get("/alerts", summary="拧紧异常事件列表")
def tightening_alerts_list(
    status: str | None = Query(None, description="active / recovered"),
    serial: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
):
    from services import tightening_alerts as alerts_service
    with Timer() as t:
        data = alerts_service.list_alerts(status=status, serial=serial, limit=limit)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/alerts/summary", summary="拧紧异常计数")
def tightening_alerts_summary():
    from services import tightening_alerts as alerts_service
    with Timer() as t:
        data = alerts_service.alert_summary()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/alerts/scan", summary="立即执行一次拧紧异常扫描（可 dry-run）")
def tightening_alerts_scan(request: Request, payload: dict = Body(None)):
    from core.permissions import require_permission
    from services import tightening_alerts as alerts_service

    require_permission(request, "ops:execute", "business:write")
    body = payload or {}
    with Timer() as t:
        data = alerts_service.scan(dry_run=bool(body.get("dryRun")))
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/alerts/{anomaly_id}", summary="拧紧异常详情（含根因关联）")
def tightening_alert_detail(anomaly_id: str):
    from services import tightening_correlation as corr_service
    with Timer() as t:
        data = corr_service.anomaly_detail(anomaly_id)
    if data is None:
        from core.api_errors import not_found
        raise not_found(f"拧紧异常 {anomaly_id} 不存在")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ============================================================
# TS-05：异常 ↔ 根因条目关联
# ============================================================
@router.get("/rootcause/cases", summary="根因条目元数据（不含 BOM/供应商穿透）")
def tightening_rootcause_cases():
    from services import tightening_correlation as corr_service
    with Timer() as t:
        data = corr_service.list_cases()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/rootcause/cases/{case_id}", summary="根因条目详情与关联异常")
def tightening_rootcause_case_detail(case_id: str):
    from services import tightening_correlation as corr_service
    with Timer() as t:
        data = corr_service.case_detail(case_id)
    if data is None:
        from core.api_errors import not_found
        raise not_found(f"根因条目 {case_id} 不存在")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/correlations", summary="异常/根因关联列表")
def tightening_correlations(
    anomaly_id: str | None = Query(None),
    case_id: str | None = Query(None),
):
    from services import tightening_correlation as corr_service
    with Timer() as t:
        if anomaly_id:
            data = corr_service.links_for_anomaly(anomaly_id)
        elif case_id:
            data = corr_service.links_for_case(case_id)
        else:
            data = []
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/correlations", summary="建立/确认异常与根因条目的关联")
def tightening_correlation_set(request: Request, payload: dict = Body(...)):
    from core.permissions import require_permission
    from services import tightening_correlation as corr_service
    from routes.api_v1._leak_guard import actor_of

    require_permission(request, "business:write")
    body = payload or {}
    with Timer() as t:
        data = corr_service.set_link(
            anomaly_id=body.get("anomalyId") or "",
            case_id=body.get("caseId") or "",
            relation=body.get("relation") or "confirmed",
            reason=body.get("reason") or "",
            actor=actor_of(request),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.patch("/correlations/{corr_id}", summary="确认/排除一条关联")
def tightening_correlation_patch(corr_id: str, request: Request, payload: dict = Body(...)):
    from core.api_errors import not_found
    from core.permissions import require_permission
    from services import tightening_correlation as corr_service
    from routes.api_v1._leak_guard import actor_of
    from dao import base as dao_base

    require_permission(request, "business:write")
    row = dao_base.query_one(
        "SELECT * FROM jac_tightening_correlation WHERE corr_id=%s", [corr_id]
    )
    if not row:
        raise not_found(f"关联 {corr_id} 不存在")
    body = payload or {}
    with Timer() as t:
        data = corr_service.set_link(
            anomaly_id=row["anomaly_id"], case_id=row["case_id"],
            relation=body.get("relation") or "confirmed",
            reason=body.get("reason") or "", actor=actor_of(request),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ============================================================
# 飞书联通性/测试
# ============================================================
@router.get("/feishu/health", summary="飞书应用凭证与连通性检查（不输出密钥）")
def tightening_feishu_health():
    from services import feishu_client
    with Timer() as t:
        data = feishu_client.health()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/notify/test", summary="发送一条飞书测试通知")
def tightening_notify_test(request: Request, payload: dict = Body(...)):
    from core.permissions import require_permission
    from services import notify_outbox
    from routes.api_v1.envelope import now as _now

    require_permission(request, "ops:execute", "business:write")
    body = payload or {}
    did = notify_outbox.enqueue_user(
        dedupe_key=f"tightening-test:{_now().strftime('%Y%m%d%H%M%S')}:{body.get('openId') or body.get('uid') or 'group'}",
        uid=body.get("uid") or "", open_id=body.get("openId") or "",
        group=body.get("group") or "ops",
        title=body.get("title") or "【拧紧平台】飞书通知连通性测试",
        body=body.get("body") or "这是一条来自质量制造协同平台的测试消息。",
        link_url=body.get("linkUrl") or "",
    )
    with Timer() as t:
        processed = notify_outbox.process_outbox(limit=5)
    return ok({"outboxId": did, "processed": processed}, query_ms=t.ms, trace_id=new_trace_id())
