# -*- coding: utf-8 -*-
"""routes.api_v1.supplier_routes —— 供应商质量画像与风险预警（docx 1.4.4 / 1.4.5）。

**路由声明顺序**：静态路径（``/profile`` ``/list`` ``/risk/...`` ``/alerts`` ``/exposure``）
必须全部写在 ``/{code}`` 之前。

前端 ``Supplier*.vue`` 硬约束（``/profile`` 一次性拉全量快照）：
  * ``dates[]`` 必须非空；``snapshots[date]`` 对 ``dates`` 里每一天都必须存在
  * ``risk`` 只能是 ``高`` / ``中`` / ``低`` 三个字面量（否则前端排序出 NaN）
  * ``rows`` 必须是数组
  * 每家供应商字段：``{code,name,level,abnormal,spc,vin,stop,rpn,score,risk}``

分级口径来自 ``skills/jac-supplier-quality``（``LOW_RISK_MIN_SCORE=85``），
不要在路由里另写一套阈值。
"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from routes.api_v1.envelope import (
    Timer,
    drop_cache,
    new_trace_id,
    ok,
    ok_page,
)
from routes.api_v1._leak_guard import actor_of
from services import supplier as supplier_service
from services import supplier_alert as supplier_alert_service

router = APIRouter(prefix="/supplier", tags=["v1 · supplier"])


# ── 静态路径（必须在 /{code} 之前）─────────────────────────────
@router.get("/profile", summary="供应商质量画像全量快照（dates + snapshots{date:[...]}）")
def supplier_profile(
    start: str | None = Query(None, description="起始快照日 YYYY-MM-DD"),
    end: str | None = Query(None, description="结束快照日 YYYY-MM-DD"),
    level: str | None = Query(None, description="供应商层级 T1/T2/T3，可逗号分隔"),
    risk: str | None = Query(None, description="风险等级 高/中/低，可逗号分隔"),
    refresh: int = Query(0, ge=0, le=1),
):
    drop_cache(refresh)
    with Timer() as t:
        data = supplier_service.profile(start=start, end=end, level=level, risk=risk)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/list", summary="供应商主数据清单（mes_supplier + 最新评分概要）")
def supplier_list(
    level: str | None = Query(None),
    category: str | None = Query(None, description="供货类别，如 紧固件"),
    access_status: str | None = Query(None, description="准入状态，如 合格"),
    keyword: str | None = Query(None, description="编码/名称模糊匹配"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
):
    with Timer() as t:
        rows, total = supplier_service.list_suppliers(
            level=level,
            category=category,
            access_status=access_status,
            keyword=keyword,
            page=page,
            page_size=page_size,
        )
    return ok_page(
        rows, page=page, page_size=page_size, total=total,
        query_ms=t.ms, trace_id=new_trace_id(),
    )


@router.get("/scorecards", summary="供应商六维评分卡清单（可筛选风险/等级/层级）")
def supplier_scorecards(
    snapshot_date: str | None = Query(None, description="快照日，缺省取最新"),
    risk: str | None = Query(None, description="高/中/低，可逗号分隔"),
    grade: str | None = Query(None, description="A/B/C/D/E，可逗号分隔"),
    level: str | None = Query(None, description="T1/T2/T3"),
    keyword: str | None = Query(None),
    veto_only: int = Query(0, ge=0, le=1, description="1 = 只看触发否决项"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
):
    from services import supplier_score as score_service

    with Timer() as t:
        payload = score_service.scorecards(
            snapshot_date,
            risk=risk,
            grade=grade,
            level=level,
            keyword=keyword,
            veto_only=bool(veto_only),
        )
    rows = payload.get("rows") or []
    total = len(rows)
    return ok_page(
        rows[(page - 1) * page_size: page * page_size],
        page=page, page_size=page_size, total=total,
        query_ms=t.ms, trace_id=new_trace_id(),
        extra_meta={"snapshotDate": payload.get("snapshotDate"),
                    "stats": payload.get("stats")},
    )


@router.get("/dimensions", summary="评分维度与指标权重定义（六维 25/25/15/15/10/10）")
def supplier_dimensions():
    from services import supplier_score as score_service

    with Timer() as t:
        data = {
            "dimensions": score_service.dimensions(),
            "windowDays": score_service.WINDOW_DAYS,
        }
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/recompute", summary="重算某快照的供应商评分卡（写 jac_supplier_scorecard）")
def supplier_recompute(
    request: Request,
    snapshot_date: str | None = Query(None, description="快照日，缺省取最新"),
):
    require_permission(request, "ops:execute")
    from services import supplier_score as score_service

    with Timer() as t:
        data = score_service.recompute(snapshot_date)
    drop_cache(1)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/risk/distribution", summary="风险分布（高/中/低 × 层级 × 供货类别 交叉统计）")
def supplier_risk_distribution(
    snapshot_date: str | None = Query(None, description="快照日，缺省取最新"),
    group_by: str = Query("level", description="level / category / risk"),
):
    with Timer() as t:
        data = supplier_service.risk_distribution(
            snapshot_date=snapshot_date, group_by=group_by
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/alerts", summary="供应商预警列表（含推送对象与联动工单）")
def supplier_alerts(
    level: str | None = Query(None, description="高/中/低"),
    supplier_code: str | None = Query(None),
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
):
    with Timer() as t:
        payload = supplier_service.alerts()
    rows = payload.get("items") or []
    if level:
        rows = [r for r in rows if r.get("risk") == level]
    if supplier_code:
        rows = [r for r in rows if r.get("code") == supplier_code]
    if start:
        rows = [r for r in rows if str(r.get("date") or "") >= start]
    if end:
        rows = [r for r in rows if str(r.get("date") or "") <= end]
    total = len(rows)
    return ok_page(
        rows[(page - 1) * page_size: page * page_size],
        page=page,
        page_size=page_size,
        total=total,
        query_ms=t.ms,
        trace_id=new_trace_id(),
    )


@router.post("/alerts/{alert_id}/dispatch", summary="预警推送/派单（写 jac_supplier_alert + 联动整改工单）")
def supplier_alert_dispatch(
    alert_id: str,
    request: Request,
    target_dept: str | None = Query(None, description="推送目标部门，如 采购部"),
    target_person: str | None = Query(None),
    create_ticket: int = Query(0, ge=0, le=1, description="1 = 同时生成整改工单"),
):
    require_permission(request, "ops:execute")
    with Timer() as t:
        data = supplier_service.dispatch(
            alert_id,
            target_dept=target_dept,
            target_person=target_person,
            create_ticket=bool(create_ticket),
            operator=actor_of(request),
        )
    drop_cache(1)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/alert-rules", summary="供应商预警规则字典（阈值可配置，红牱1.4.5）")
def supplier_alert_rules(
    level: str | None = Query(None, description="报警档位 红灯/判异/预警"),
    dim: str | None = Query(None, description="维度码 overall/quality/process/..."),
):
    """返回 ``conf/supplier_alert_rules.json`` 的规则表 + 汇总。

    规则是**配置**而不是代码：前端把它渲染成“阈值清单”，业务改阈值只改 JSON，
    不用发版；巡检与推送都读同一份文件，不会出现“页面写的是一套、实际推的是
    另一套”。
    """
    with Timer() as t:
        rows = supplier_alert_service.rules()
    if level:
        rows = [r for r in rows if r["level"] == level]
    if dim:
        rows = [r for r in rows if r["dim"] == dim]
    return ok(
        {"items": rows, "summary": supplier_alert_service.summary()},
        query_ms=t.ms,
        trace_id=new_trace_id(),
    )


@router.get("/exposure", summary="来料暴露量分析（受影响 VIN 数 / 在库量 / 未装配量）")
def supplier_exposure(
    supplier_code: str | None = Query(None),
    material_lot: str | None = Query(None),
    material_no: str | None = Query(None),
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
):
    with Timer() as t:
        data = supplier_service.exposure(
            supplier_code=supplier_code,
            material_lot=material_lot,
            material_no=material_no,
            start=start,
            end=end,
            days=days,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/spc/violations", summary="SPC 判异清单（R1–R8，红灯/判异分级）")
def supplier_spc_violations(
    alarm_level: str | None = Query(None, description="红灯 / 判异"),
    status: str | None = Query(None, description="open / closed"),
    supplier_code: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
):
    from services import supplier_spc as spc_service

    with Timer() as t:
        payload = spc_service.violations(
            alarm_level=alarm_level, status=status,
            supplier_code=supplier_code, limit=500,
        )
    rows = payload.get("items") or []
    return ok_page(
        rows[(page - 1) * page_size: page * page_size],
        page=page, page_size=page_size, total=len(rows),
        query_ms=t.ms, trace_id=new_trace_id(),
    )


@router.post("/spc/recompute", summary="重算供应商 SPC 控制限并落判异（冻结基线 8 周）")
def supplier_spc_recompute(
    request: Request,
    snapshot_date: str | None = Query(None, description="判异截止日，缺省今天"),
    supplier_code: str | None = Query(None, description="只算某一家"),
):
    require_permission(request, "ops:execute")
    from services import supplier_spc as spc_service

    with Timer() as t:
        data = spc_service.recompute(snapshot_date, supplier_code=supplier_code)
    drop_cache(1)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── T1 质量画像（六维含变更频次/索赔，红/黄/绿分级）─────────────
# 注意：``/t1/profiles`` ``/t1/summary`` 是两段静态路径，但仍要写在
# ``/t1/{code}`` 之前，否则会被后者吞掉。
@router.get("/t1/profiles", summary="T1 供应商质量画像清单（红/黄/绿 + 六维）")
def supplier_t1_profiles(
    snapshot_date: str | None = Query(None, description="快照日，缺省取最新"),
    band: str | None = Query(None, description="红 / 黄 / 绿"),
    risk: str | None = Query(None, description="高 / 中 / 低"),
    keyword: str | None = Query(None, description="编码/名称模糊匹配"),
    veto_only: int = Query(0, ge=0, le=1, description="1 = 只看触发一票否决"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
):
    from services import supplier_t1 as t1_service

    with Timer() as t:
        payload = t1_service.profiles(
            snapshot_date, band=band, risk=risk, keyword=keyword,
            veto_only=bool(veto_only), page=page, page_size=page_size,
        )
    return ok_page(
        payload.get("rows") or [],
        page=page, page_size=page_size, total=payload.get("total") or 0,
        query_ms=t.ms, trace_id=new_trace_id(),
        extra_meta={"snapshotDate": payload.get("snapshotDate"),
                    "stats": payload.get("stats")},
    )


@router.get("/t1/summary", summary="T1 质量画像汇总（红黄绿/评级分布 + 六维均分）")
def supplier_t1_summary(
    snapshot_date: str | None = Query(None, description="快照日，缺省取最新"),
):
    from services import supplier_t1 as t1_service

    with Timer() as t:
        data = t1_service.summary(t1_service.ensure(snapshot_date))
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/t1/recompute", summary="重算 T1 质量画像（写 jac_supplier_t1_profile，幂等）")
def supplier_t1_recompute(
    request: Request,
    snapshot_date: str | None = Query(None, description="快照日，缺省取最新"),
):
    require_permission(request, "ops:execute")
    from services import supplier_t1 as t1_service

    with Timer() as t:
        data = t1_service.recompute(snapshot_date)
    drop_cache(1)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/t1/{code}", summary="T1 供应商画像卡（六维 + 变更/索赔明细 + 穿透）")
def supplier_t1_profile(
    code: str,
    snapshot_date: str | None = Query(None),
):
    from services import supplier_t1 as t1_service

    with Timer() as t:
        data = t1_service.profile(code, snapshot_date)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/t1/{code}/trend", summary="T1 画像趋势（分数/评级/色带）")
def supplier_t1_trend(
    code: str,
    days: int = Query(90, ge=1, le=365),
):
    from services import supplier_t1 as t1_service

    with Timer() as t:
        data = t1_service.trend(code, days=days)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 动态路径 ─────────────────────────────────────────────────
@router.get("/{code}", summary="单供应商详情（主数据 + 最新画像 + 关联物料）")
def supplier_detail(code: str, snapshot_date: str | None = Query(None)):
    with Timer() as t:
        data = supplier_service.detail(code)
    return ok(
        data,
        query_ms=t.ms,
        trace_id=new_trace_id(),
        extra_meta={"snapshotDate": snapshot_date} if snapshot_date else None,
    )


@router.get("/{code}/trend", summary="供应商指标趋势（异常频次/SPC 关联/VIN 数/RPN/评分）")
def supplier_trend(
    code: str,
    metric: str = Query("score", description="score / abnormal_freq / spc_rel_count / vin_count / rpn_avg"),
    start: str | None = Query(None),
    end: str | None = Query(None),
):
    with Timer() as t:
        data = supplier_service.trend(code)
    if metric and metric != "score":
        data = {**data, "metric": metric}
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/{code}/scorecard", summary="供应商评分卡（六维明细 + 指标值）")
def supplier_scorecard(
    code: str,
    snapshot_date: str | None = Query(None),
    days: int = Query(90, ge=1, le=365),
):
    from services import supplier_score as score_service

    with Timer() as t:
        data = score_service.scorecard(code, snapshot_date)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/{code}/penetration", summary="子供应商分数穿透（自身 75% + 子件 25%）")
def supplier_penetration(code: str, snapshot_date: str | None = Query(None)):
    from services import supplier_score as score_service

    with Timer() as t:
        card = score_service.scorecard(code, snapshot_date)
    data = {
        "code": code,
        "name": card.get("name"),
        "snapshotDate": card.get("snapshotDate"),
        "ownScore": card.get("ownScore"),
        "childScore": card.get("childScore"),
        "penetrationScore": card.get("penetrationScore"),
        "score": card.get("score"),
        "children": card.get("children") or [],
    }
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/{code}/spc", summary="供应商 SPC 控制图与判异（p 图 / I-MR，冻结控制限）")
def supplier_spc(code: str, snapshot_date: str | None = Query(None)):
    from services import supplier_spc as spc_service

    with Timer() as t:
        data = spc_service.report(code, snapshot_date)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/{code}/spc/series", summary="单册控制图绘图数据（基线点 + 判异期点 + 冻结控制限）")
def supplier_spc_series(
    code: str,
    material_no: str = Query(..., description="物料编码，如 BOM-MQ-001"),
    metric_code: str = Query(..., description="指标编码，如 FRICTION / iqc_defect_rate"),
    snapshot_date: str | None = Query(None),
):
    from services import supplier_spc as spc_service

    with Timer() as t:
        data = spc_service.series(
            code, material_no=material_no, metric_code=metric_code,
            snapshot_date=snapshot_date,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())
