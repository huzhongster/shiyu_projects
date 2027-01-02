# -*- coding: utf-8 -*-
"""routes.api_v1.knowledge_routes —— 本体知识库 / 知识图谱 / FMEA（docx 1.5.2 / 1.5.3）。

本模块**不设 prefix**（路径跨 ``/knowledge`` ``/graph`` ``/fmea`` 三个命名空间），
所有路径写全。装配时仍挂在 ``/api/v1`` 之下。

**路由声明顺序**：``/fmea/list`` 必须在 ``/fmea/{fm_id}`` 之前。

前端 ``Knowledge*.vue`` 硬约束（``/knowledge/package`` 一次性拉全量）：
  * ``stats`` 是 ``{中文展示名: 计数}`` 的对象（不是数组，键不能是英文）
  * ``categories[]`` 是字符串数组，且必须与 ``nodes[].category`` **精确匹配**
    （前端按 ``catColor`` 的 6 个中文色名查表，不匹配则回退灰色）
  * ``nodes[]`` = ``{id, name, category, ...}``；``links[]`` = ``{source, target}``
  * ``fmea[]`` 每项需含 ``{id, process, mode, cause, effect, dim, s, o, d, rpn,
    detect, control, freq}``；``dim`` 是四维中文（工况层/运维层/参数层/硬件层）；
    前端以 ``rpn >= 200`` 高亮

只读约束：``/graph/query`` 走 ``skills/_shared/jac_graph.py``，仅允许
``MATCH/RETURN/WITH/WHERE/ORDER/LIMIT`` 等读子句，出现 ``CREATE/MERGE/DELETE/SET/
REMOVE/CALL`` 一律 400 ``cypher_forbidden``。
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Query

from routes.api_v1.envelope import (
    Timer,
    clamp_int,
    drop_cache,
    new_trace_id,
    nyi,
    ok,
    ok_page,
)
from services import fmea as fmea_service
from services import knowledge as knowledge_service

router = APIRouter(tags=["v1 · knowledge"])


# ── 知识库包 ─────────────────────────────────────────────────
@router.get("/knowledge/package", summary="知识库全量包（图谱 + 分类 + 统计 + FMEA）")
def knowledge_package(
    category: str | None = Query(None, description="分类过滤，可逗号分隔"),
    include_fmea: int = Query(1, ge=0, le=1),
    limit_nodes: int = Query(500, ge=1, le=5000, description="图谱节点上限"),
    refresh: int = Query(0, ge=0, le=1),
):
    drop_cache(refresh)
    with Timer() as t:
        data = knowledge_service.package(
            category=category, include_fmea=include_fmea, limit_nodes=limit_nodes
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/knowledge/ontology", summary="本体定义（11 类实体 + 5 类关系 + 属性约束）")
def knowledge_ontology(
    label: str | None = Query(None, description="只取某类实体"),
):
    return nyi("GET /api/v1/knowledge/ontology", phase="C")


@router.get("/knowledge/cases", summary="失效分析知识库（现象-根因-措施-验证 案例集）")
def knowledge_cases(
    dim: str | None = Query(None, description="四维过滤"),
    keyword: str | None = Query(None, description="现象/根因关键词"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
):
    return nyi("GET /api/v1/knowledge/cases", phase="C")


# ── 图谱查询 ─────────────────────────────────────────────────
@router.get("/graph/overview", summary="图谱概览（节点/关系计数与类型分布）")
def graph_overview():
    return nyi("GET /api/v1/graph/overview", phase="C")


@router.post("/graph/query", summary="Cypher 只读查询（写子句一律 400 cypher_forbidden）")
def graph_query(
    cypher: str = Body(..., embed=True, description="只读 Cypher 语句"),
    limit: int = Body(200, embed=True, ge=1, le=2000, description="结果行上限"),
    params: dict | None = Body(None, embed=True, description="Cypher 参数"),
):
    return nyi("POST /api/v1/graph/query", phase="C")


@router.get("/graph/trace", summary="图谱追溯（VIN / 批次 / 点位 / 设备 四选一，hops 1–5）")
def graph_trace(
    vin: str | None = Query(None),
    lot: str | None = Query(None),
    point_id: str | None = Query(None),
    equipment: str | None = Query(None),
    hops: int = Query(2, ge=1, le=5),
):
    return nyi("GET /api/v1/graph/trace", phase="C")


@router.get("/graph/path", summary="最短路径查询（两节点间关系链）")
def graph_path(
    from_label: str = Query(..., description="起点标签，如 Vehicle"),
    from_id: str = Query(..., description="起点业务 ID"),
    to_label: str = Query(..., description="终点标签，如 Supplier"),
    to_id: str = Query(..., description="终点业务 ID"),
    max_hops: int = Query(5, ge=1, le=5),
):
    return nyi("GET /api/v1/graph/path", phase="C")


@router.get("/graph/node/{label}/{node_id}", summary="单节点详情（属性 + 一跳邻居）")
def graph_node(label: str, node_id: str):
    return nyi("GET /api/v1/graph/node/{label}/{id}", phase="C")


# ── FMEA ─────────────────────────────────────────────────────
@router.get("/fmea/list", summary="FMEA 失效模式清单（含 S/O/D/RPN 与四维分类）")
def fmea_list(
    dim: str | None = Query(None, description="四维：工况层 / 运维层 / 参数层 / 硬件层"),
    process: str | None = Query(None, description="工序名，如 面漆"),
    equipment: str | None = Query(None, description="设备编码"),
    min_rpn: int | None = Query(None, description="只取 RPN ≥ 该值（前端高亮阈值 200）"),
    origin: str | None = Query(None, description="来源：mes / manual / extract"),
    keyword: str | None = Query(None, description="关键词（模式/原因/影响/措施等）"),
    include_deleted: int = Query(0, ge=0, le=1, description="1 = 包含已软删记录"),
    order_by: str = Query("rpn", description="rpn / s / o / d / id / updated"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
):
    with Timer() as t:
        rows = fmea_service.list_records(
            dim=dim, process=process, equipment=equipment, min_rpn=min_rpn,
            origin=origin, keyword=keyword, order_by=order_by,
            include_deleted=bool(include_deleted),
        )
    total = len(rows)
    p = clamp_int(page, 1, lo=1)
    size = clamp_int(page_size, 50, lo=1, hi=500)
    return ok_page(
        rows[(p - 1) * size: p * size],
        page=p,
        page_size=size,
        total=total,
        query_ms=t.ms,
        trace_id=new_trace_id(),
    )


@router.get("/fmea/{fm_id}", summary="单条失效模式详情（含历史频次与审计历史）")
def fmea_detail(
    fm_id: str,
    include_deleted: int = Query(0, ge=0, le=1, description="1 = 允许读取已软删记录"),
):
    with Timer() as t:
        data = fmea_service.get_record(fm_id, include_deleted=bool(include_deleted))
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/fmea/{fm_id}/writeback", summary="案例回流 PFMEA（写 jac_spc_violation 关联证据 + 更新频次）")
def fmea_writeback(
    fm_id: str,
    case_id: str | None = Query(None, description="回流案例 ID"),
    rw_no: str | None = Query(None, description="关联整改工单号"),
    history_freq_delta: int = Query(1, ge=0, le=100, description="历史频次增量"),
    note: str | None = Query(None),
):
    return nyi("POST /api/v1/fmea/{fmId}/writeback", phase="C")
