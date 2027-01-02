# -*- coding: utf-8 -*-
"""routes.api_v1.fmea_routes —— PFMEA 工作台写接口、文档抽取与图同步运维接口。

配套只读接口（``/fmea/list``、``/fmea/{fm_id}``）在 ``knowledge_routes``。
写操作要求 ``X-Role`` ∈ ``services.fmea.WRITE_ROLES``（admin/quality/process/
engineer），否则返回 403 ``role_denied``；操作人取 ``X-Operator`` 头，缺省用角色。
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Query, Request

from core.api_errors import bad_param, role_denied
from core.permissions import require_permission
from routes.api_v1._leak_guard import actor_of, role_of
from routes.api_v1.envelope import Timer, new_trace_id, ok, ok_page
from services import fmea, fmea_extract, graph_sync

router = APIRouter(tags=["v1 · fmea"])


def _actor(request: Request) -> tuple[str, str]:
    return actor_of(request), role_of(request)


def _require_write(request: Request) -> tuple[str, str]:
    actor, role = _actor(request)
    require_permission(request, "business:write")
    return actor, role


# ============================================================
# 元数据 / 写操作
# ============================================================
@router.get("/fmea/meta", summary="PFMEA 工作台元数据（四维/来源/工序/设备/计数）")
def fmea_meta():
    with Timer() as t:
        data = fmea.meta()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/fmea/stats", summary="PFMEA 统计摘要（高风险/平均 RPN/维度与来源分布）")
def fmea_stats():
    with Timer() as t:
        data = fmea.stats()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/fmea", summary="新增失效模式（手工编辑，服务端计算 RPN 并写审计/图同步）")
def fmea_create(request: Request, payload: dict = Body(...)):
    actor, role = _require_write(request)
    with Timer() as t:
        data = fmea.create(payload, actor=actor, role=role, source="manual")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.patch("/fmea/{fm_id}", summary="编辑失效模式（局部更新；携带 version 做乐观锁）")
def fmea_update(request: Request, fm_id: str, payload: dict = Body(...)):
    actor, role = _require_write(request)
    with Timer() as t:
        data = fmea.update(fm_id, payload, actor=actor, role=role, source="manual")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.delete("/fmea/{fm_id}", summary="软删除失效模式（MES 基线同步屏蔽，写图同步 outbox）")
def fmea_delete(request: Request, fm_id: str):
    actor, role = _require_write(request)
    with Timer() as t:
        data = fmea.delete(fm_id, actor=actor, role=role, source="manual")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/fmea/{fm_id}/restore", summary="恢复已软删的失效模式")
def fmea_restore(request: Request, fm_id: str):
    actor, role = _require_write(request)
    with Timer() as t:
        data = fmea.restore(fm_id, actor=actor, role=role, source="manual")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/fmea/{fm_id}/history", summary="失效模式审计历史（新→旧）")
def fmea_history(fm_id: str, limit: int = Query(100, ge=1, le=500)):
    with Timer() as t:
        rows = fmea.history(fm_id, limit=limit)
    return ok({"fmId": fm_id, "total": len(rows), "items": rows},
              query_ms=t.ms, trace_id=new_trace_id())


@router.post("/fmea/{fm_id}/graph-sync", summary="立即把单条失效模式同步到 Neo4j")
def fmea_graph_sync_now(request: Request, fm_id: str):
    _require_write(request)
    with Timer() as t:
        data = graph_sync.sync_now(fm_id)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ============================================================
# 图同步 outbox 运维
# ============================================================
@router.get("/fmea/graph-sync/status", summary="图同步 outbox 状态统计")
def fmea_graph_sync_status():
    with Timer() as t:
        data = {"status": graph_sync.outbox_stats()}
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/fmea/graph-sync/run", summary="立即处理一批图同步 outbox")
def fmea_graph_sync_run(request: Request, limit: int = Query(20, ge=1, le=200)):
    _require_write(request)
    with Timer() as t:
        data = graph_sync.process_pending(limit=limit)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ============================================================
# 文档抽取任务
# ============================================================
@router.post("/fmea/extract/jobs", summary="启动文档抽取任务（后台逐分片调用 LLM 生成候选）")
def fmea_extract_start(request: Request, payload: dict = Body(...)):
    actor, role = _require_write(request)
    doc_id = str(payload.get("doc_id") or payload.get("docId") or "").strip()
    if not doc_id:
        raise bad_param("doc_id 不能为空")
    chunk_size = int(payload.get("chunk_size") or payload.get("chunkSize") or 800)
    overlap = int(payload.get("overlap") or 80)
    with Timer() as t:
        data = fmea_extract.create_job(
            doc_id, operator=actor, role=role, background=True,
            chunk_size=chunk_size, overlap=overlap,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/fmea/extract/jobs", summary="抽取任务列表")
def fmea_extract_jobs(
    doc_id: str | None = Query(None, description="来源文档 ID"),
    status: str | None = Query(None, description="queued/running/review_ready/failed/cancelled"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    with Timer() as t:
        items, total = fmea_extract.list_jobs(
            doc_id=doc_id, status=status, page=page, page_size=page_size,
        )
    return ok_page(items, page=page, page_size=page_size, total=total,
                   query_ms=t.ms, trace_id=new_trace_id())


@router.get("/fmea/extract/jobs/{job_id}", summary="抽取任务详情（含进度与候选数）")
def fmea_extract_job_detail(job_id: str):
    with Timer() as t:
        data = fmea_extract.get_job(job_id)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/fmea/extract/jobs/{job_id}/cancel", summary="取消排队/运行中的抽取任务")
def fmea_extract_job_cancel(request: Request, job_id: str):
    actor, role = _require_write(request)
    with Timer() as t:
        data = fmea_extract.cancel_job(job_id, actor=actor, role=role)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ============================================================
# 抽取候选审核
# ============================================================
@router.get("/fmea/extract/candidates", summary="抽取候选列表（按任务/文档/状态过滤）")
def fmea_extract_candidates(
    job_id: str | None = Query(None, description="任务 ID"),
    doc_id: str | None = Query(None, description="文档 ID"),
    status: str | None = Query(None, description="pending_review/approved/rejected/merged"),
    suggested_action: str | None = Query(None, description="create/update/duplicate"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
):
    with Timer() as t:
        items, total = fmea_extract.list_candidates(
            job_id=job_id, doc_id=doc_id, status=status,
            suggested_action=suggested_action, page=page, page_size=page_size,
        )
    return ok_page(items, page=page, page_size=page_size, total=total,
                   query_ms=t.ms, trace_id=new_trace_id())


@router.get("/fmea/extract/candidates/{candidate_id}", summary="候选详情")
def fmea_extract_candidate_detail(candidate_id: str):
    with Timer() as t:
        data = fmea_extract.get_candidate(candidate_id)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.patch("/fmea/extract/candidates/{candidate_id}", summary="审核前修订候选字段")
def fmea_extract_candidate_update(request: Request, candidate_id: str, payload: dict = Body(...)):
    actor, role = _require_write(request)
    with Timer() as t:
        data = fmea_extract.update_candidate(candidate_id, payload, actor=actor, role=role)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/fmea/extract/candidates/{candidate_id}/approve", summary="审核通过候选并写入 PFMEA")
def fmea_extract_candidate_approve(
    request: Request,
    candidate_id: str,
    payload: dict | None = Body(None),
):
    actor, role = _require_write(request)
    body = payload if isinstance(payload, dict) else {}
    with Timer() as t:
        data = fmea_extract.approve_candidate(
            candidate_id, actor=actor, role=role,
            overrides=body or None,
            note=body.get("note") if isinstance(body, dict) else None,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/fmea/extract/candidates/{candidate_id}/reject", summary="驳回候选")
def fmea_extract_candidate_reject(
    request: Request,
    candidate_id: str,
    payload: dict | None = Body(None),
):
    actor, role = _require_write(request)
    body = payload if isinstance(payload, dict) else {}
    with Timer() as t:
        data = fmea_extract.reject_candidate(
            candidate_id, actor=actor, role=role,
            note=body.get("note") if isinstance(body, dict) else None,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/fmea/extract/candidates/batch-review", summary="批量通过/驳回候选")
def fmea_extract_candidate_batch(
    request: Request,
    payload: dict = Body(...),
):
    actor, role = _require_write(request)
    ids = payload.get("candidate_ids") or payload.get("candidateIds") or []
    action = str(payload.get("action") or "").strip()
    note = payload.get("note")
    with Timer() as t:
        data = fmea_extract.batch_review(
            ids, action, actor=actor, role=role,
            note=note if isinstance(note, str) else None,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())
