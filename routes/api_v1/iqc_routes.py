# -*- coding: utf-8 -*-
"""routes.api_v1.iqc_routes —— 来料检验（IQC）质量数据。

**路由声明顺序**：``/list`` ``/stats`` 必须在 ``/{inspect_no}`` 之前。

前端 ``Iqc.vue`` 是二期界面，只调 ``/list``；返回结构对齐
``src/mock/iqc.js`` 的 ``rows[]``（``inspect_no / material_no / batch_no /
supplier_name / inspect_item / standard_val / actual_val / judge_result /
inspect_date``）。

``mes_iqc_inspection`` 只有 60 行（合格 56 / 不合格 4），是全库最小的表；
判语口径 ``judge_result ∈ {合格, 不合格}``，不得自创第三态。
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from routes.api_v1.envelope import (
    Timer,
    drop_cache,
    new_trace_id,
    ok,
    ok_page,
)
from services import iqc as iqc_service

router = APIRouter(prefix="/iqc", tags=["v1 · iqc"])


# ── 静态路径（必须在 /{inspect_no} 之前）──────────────────────
@router.get("/list", summary="IQC 检验记录列表")
def iqc_list(
    supplier_code: str | None = Query(None, description="供应商编码"),
    supplier_name: str | None = Query(None, description="供应商名称（模糊）"),
    material_no: str | None = Query(None, description="料号"),
    batch_no: str | None = Query(None, description="来料批次"),
    judge_result: str | None = Query(None, description="合格 / 不合格"),
    inspect_item: str | None = Query(None, description="检验项，如 尺寸 / 硬度 / 外观"),
    start: str | None = Query(None, description="检验起始日 YYYY-MM-DD"),
    end: str | None = Query(None, description="检验结束日 YYYY-MM-DD"),
    days: int = Query(0, ge=0, le=365, description="未给 start/end 时的回溯天数，0 = 全部"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    refresh: int = Query(0, ge=0, le=1),
):
    drop_cache(refresh)
    with Timer() as t:
        items, total = iqc_service.listing(
            supplier_code=supplier_code,
            supplier_name=supplier_name,
            material_no=material_no,
            batch_no=batch_no,
            judge_result=judge_result,
            inspect_item=inspect_item,
            start=start,
            end=end,
            days=days,
            page=page,
            page_size=page_size,
        )
    return ok_page(
        items,
        page=page,
        page_size=page_size,
        total=total,
        query_ms=t.ms,
        trace_id=new_trace_id(),
    )


@router.get("/stats", summary="IQC 统计（合格率 / 按供应商 / 按检验项 / 按料号 Pareto）")
def iqc_stats(
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(90, ge=1, le=365),
    group_by: str = Query("supplier", description="supplier / item / material / month"),
):
    with Timer() as t:
        data = iqc_service.stats(
            days=days, start=start, end=end, group_by=group_by
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 动态路径 ─────────────────────────────────────────────────
@router.get("/{inspect_no}", summary="单条 IQC 检验详情（含规格上下限与实际值偏差）")
def iqc_detail(inspect_no: str):
    with Timer() as t:
        data = iqc_service.detail(inspect_no)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())
