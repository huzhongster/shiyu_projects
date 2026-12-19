# -*- coding: utf-8 -*-
"""routes.api_v1.trace_routes —— 全链路双向追溯（docx 1.4.2）。

**路由声明顺序**：所有静态前缀路径必须写在 ``/{vin}`` 之前，否则
``GET /api/v1/trace/package`` 会被 ``/{vin}`` 吃掉。

前端 ``Trace*.vue`` 硬约束：
  * ``/package`` → ``{vehicles[], batchChain{}, links[]}``
    - ``vehicles[]`` 每项 ``{vin, config, color, date, shift, lot, nok, defects[]}``
    - ``batchChain`` 形如 ``{ "LOT-MQ-2610-B": ["名称|说明|warn", ...] }``
      —— **管道分隔字符串数组**，前端 ``split('|')`` 解包，不要改成对象数组
  * ``/trace/{vin}`` 必须返回与 ``vehicles[i]`` **完全同形状**的对象（前端直接
    赋值给同一个渲染块）
  * ``defects`` 必须是数组（哪怕是 ``[]``）

答案泄漏：``mes_trace_link.conclusion`` 属结论字段，默认置 ``null`` 并打
``conclusionRedacted: true``，仅 ``include_answer=1 & X-Role=admin`` 放行。
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Query, Request

from routes.api_v1._leak_guard import answer_allowed, redact
from routes.api_v1.envelope import Timer, drop_cache, new_trace_id, nyi, ok
from services import trace as trace_service

router = APIRouter(prefix="/trace", tags=["v1 · trace"])


# ── 静态路径（必须在 /{vin} 之前）─────────────────────────────
@router.get("/package", summary="追溯数据包（车辆清单 + 批次链 + 关联关系）")
def trace_package(
    lot: str | None = Query(None, description="限定批次，如 LOT-MQ-2610-B"),
    line: str | None = Query(None, description="产线过滤"),
    limit: int = Query(200, ge=1, le=2000, description="车辆条数上限（体积控制）"),
    include_vehicle: int = Query(1, ge=0, le=1, description="0 = 不返回 vehicles（只取批次链时省带宽）"),
    refresh: int = Query(0, ge=0, le=1),
):
    drop_cache(refresh)
    with Timer() as t:
        data = trace_service.package(
            lot=lot, line=line, limit=limit, include_vehicle=include_vehicle
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/links", summary="追溯关系明细（mes_trace_link 行级，direction/层级）")
def trace_links(
    direction: str | None = Query(None, description="正向 / 反向"),
    lot: str | None = Query(None),
    vin: str | None = Query(None),
    level: str | None = Query(None, description="T1 / T2 / T3"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
):
    return nyi("GET /api/v1/trace/links", phase="C")


@router.get("/bom", summary="多级 BOM 展开（T1→T2→T3，含版本与用量）")
def trace_bom(
    material_no: str = Query(..., description="料号，如 BOM-MQ-001"),
    level: int = Query(0, ge=0, le=5, description="展开层数，0 = 全展开"),
    version: str | None = Query(None, description="BOM 版本，缺省取生效版本"),
):
    return nyi("GET /api/v1/trace/bom", phase="C")


@router.get("/impact", summary="影响面评估（同批次/同供应商/同设备扩散范围）")
def trace_impact(
    lot: str | None = Query(None),
    vin: str | None = Query(None),
    supplier_code: str | None = Query(None),
    equipment: str | None = Query(None),
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
):
    return nyi("GET /api/v1/trace/impact", phase="C")


@router.post("/evidence", summary="追溯结果存证（委托 /api/v1/evidence/submit）")
def trace_evidence(
    kind: str = Query(..., description="trace / spc / rca / rectify / supplier / inspect / ts / report"),
    ref_id: str = Query(..., description="被存证对象业务 ID"),
    summary: str | None = Query(None, description="人读摘要，缺省自动生成"),
    occurred_at: str | None = Query(None, description="业务发生时间，缺省取明细里的时间"),
    chain: int = Query(1, ge=0, le=1, description="1 立即上链 / 0 只登记本地哈希"),
    payload: dict | None = Body(None, description="待存证内容，缺省由后端按 ref_id 重新取数"),
):
    """兼容入口：历史上这里返回 501。

    存证能力本身是横向的，统一收在 ``/api/v1/evidence``；这里保留路径是为了
    追溯页不需要改调用地址，行为与 ``POST /evidence/submit`` 完全一致。
    """
    from core import api_errors, baas_config
    from core.baas_client import BaaSError
    from routes.api_v1.evidence_routes import store_error
    from services import evidence as evidence_service

    try:
        data = evidence_service.submit(
            kind, ref_id, payload=payload, summary=summary,
            occurred_at=occurred_at, chain=bool(chain),
        )
    except baas_config.BaaSConfigError as exc:
        raise store_error(exc) from exc
    except BaaSError as exc:
        raise store_error(exc) from exc
    except evidence_service.EvidenceError as exc:
        raise api_errors.bad_param(str(exc)) from exc
    return ok(data)



@router.get("/lot/{lot}", summary="按批次反查车辆与物料链（反向追溯）")
def trace_by_lot(
    lot: str,
    hops: int = Query(
        3,
        ge=1,
        le=5,
        description="明细档位 1–5（每档 200 台车；本接口不遍历图，故不是跳数）",
    ),
    include_vehicle: int = Query(0, ge=0, le=1),
):
    with Timer() as t:
        data = trace_service.by_lot(lot, hops=hops)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 动态路径 ─────────────────────────────────────────────────
@router.get("/{vin}", summary="按 VIN 正向追溯（形状与 /package 的 vehicles[i] 一致）")
def trace_by_vin(
    vin: str,
    request: Request,
    hops: int = Query(3, ge=1, le=5, description="图谱跳数 1–5"),
    include_answer: int = Query(0, ge=0, le=1, description="1 且 X-Role=admin 时放行 conclusion"),
):
    with Timer() as t:
        data = trace_service.by_vin(vin, hops=hops)
    return ok(
        redact(data, allow=answer_allowed(request)),
        query_ms=t.ms,
        trace_id=new_trace_id(),
    )
