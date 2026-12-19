#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本体知识层管理 — REST API 路由
================================
在只读本体端点（routes/ontology_routes.py, /api/ontology/*）之外，
新增可写管理端点（/api/ontology/*），覆盖：

  A. 实体管理    entities    增删改查（step/variant/failure_mode/cause/effect/device/defect/parameter）
  B. 规则管理    rules       PFMEA 因果规则增删改查（RPN 自动计算，支持按 RPN 排序/过滤）
  C. 关系管理    relationships 实体间关系增删改查（predicate 白名单）
  D. PFMEA 溯源  pfmea/*     反向溯源/正向预测/步骤/TOP/分层/统计/变体/步骤清单
  E. 文档导入    import/*    .xls/.xlsx 上传 → parse(draft) → llm-model(AI 建议,异步)
                              → model-preview(人工预览) → confirm(批量入库)
  F. 快照/种子   rebuild/seed JSON/JSON-LD 快照重建与存量种子导入

错误码风格与 quality_routes 一致：400 参数错误 / 404 不存在 / 409 唯一键冲突。
"""
from __future__ import annotations

import logging
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Query, UploadFile

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ontology", tags=["本体知识管理"])

# ── 依赖路径注入（与 quality_routes 保持一致） ──
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
for _p in [
    str(_PROJECT_ROOT / "ontology_control"),
    str(_PROJECT_ROOT),
]:
    if _p not in sys.path:
        sys.path.insert(0, _p)

from ontology_control import ontology_repo as repo  # noqa: E402
from ontology_control import ontology_service as service  # noqa: E402
from ontology_control.ontology_repo import (  # noqa: E402
    DOC_STATUSES,
    ENTITY_STATUSES,
    ENTITY_TYPES,
    JOB_STATUSES,
    JOB_TYPES,
    REL_PREDICATES,
    REL_STATUSES,
    RULE_STATUSES,
)

_IMPORT_DIR = _PROJECT_ROOT / "data" / "ontology_imports"


# ══════════════════════════════════════════════════════════════
# 工具函数
# ══════════════════════════════════════════════════════════════
def _check_entity_type(v: str) -> None:
    if v and v not in ENTITY_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"非法实体类型: {v}（可选: {', '.join(ENTITY_TYPES)}）",
        )


def _check_status(v: str, allowed: tuple) -> None:
    if v and v not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"非法状态: {v}（可选: {', '.join(allowed)}）",
        )


def _check_predicate(v: str) -> None:
    if v and v not in REL_PREDICATES:
        raise HTTPException(
            status_code=400,
            detail=f"非法谓词: {v}（可选: {', '.join(REL_PREDICATES)}）",
        )


def _parse_variants(variants: str = "") -> Optional[List[str]]:
    return [x.strip() for x in variants.split(",") if x.strip()] or None


def _paginate(page: int, page_size: int) -> tuple:
    return max(1, page), min(max(1, page_size), 200)


def _resolve_doc_path(doc: Dict[str, Any]) -> Path:
    fp = doc.get("file_path") or ""
    p = Path(fp)
    return p if p.is_absolute() else _PROJECT_ROOT / p


# ══════════════════════════════════════════════════════════════
# A. 实体管理
# ══════════════════════════════════════════════════════════════
@router.get("/entities")
def list_entities(
    entity_type: str = "",
    status: str = "",
    source: str = "",
    keyword: str = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
) -> Dict[str, Any]:
    """分页查询本体实体。filter: entity_type/status/source/keyword。"""
    _check_entity_type(entity_type)
    _check_status(status, ENTITY_STATUSES)
    rows, total = repo.list_entities(
        entity_type=entity_type or None,
        status=status or None,
        source=source or None,
        keyword=keyword or None,
        page=page,
        page_size=page_size,
    )
    return {"total": total, "page": page, "page_size": page_size, "items": rows}


@router.get("/entities/{entity_id}")
def get_entity(entity_id: str) -> Dict[str, Any]:
    """查询单个实体详情。"""
    row = repo.get_entity(entity_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"实体 {entity_id} 不存在")
    return row


@router.post("/entities")
def create_entity(body: Dict[str, Any]) -> Dict[str, Any]:
    """创建本体实体。

    Body: entity_id(必填), entity_type(必填), name(必填), name_en, description,
          properties(dict), meta(dict), source, status
    """
    entity_type = body.get("entity_type", "")
    _check_entity_type(entity_type)
    _check_status(body.get("status", ""), ENTITY_STATUSES)
    if not body.get("entity_id") or not body.get("name"):
        raise HTTPException(status_code=400, detail="entity_id / name 为必填字段")
    result = repo.create_entity({
        "entity_id": body["entity_id"],
        "entity_type": entity_type,
        "name": body["name"],
        "name_en": body.get("name_en"),
        "description": body.get("description"),
        "properties": body.get("properties"),
        "meta": body.get("meta"),
        "source": body.get("source", "manual"),
        "status": body.get("status", "pending"),
        "doc_id": body.get("doc_id"),
    })
    if not result.get("success"):
        raise HTTPException(status_code=409, detail=result.get("error", "创建失败"))
    return result


@router.put("/entities/{entity_id}")
def update_entity(entity_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """更新实体（仅更新传入字段）。"""
    _check_entity_type(body.get("entity_type", ""))
    _check_status(body.get("status", ""), ENTITY_STATUSES)
    result = repo.update_entity(entity_id, body)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "更新失败"))
    return result


@router.delete("/entities/{entity_id}")
def delete_entity(entity_id: str) -> Dict[str, Any]:
    """删除实体；返回其在规则/关系中的引用清单，供前端确认级联处理。"""
    result = repo.delete_entity(entity_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "删除失败"))
    return result


# ══════════════════════════════════════════════════════════════
# B. 规则管理
# ══════════════════════════════════════════════════════════════
@router.get("/rules")
def list_rules(
    step: str = "",
    status: str = "",
    keyword: str = "",
    class_: str = Query("", alias="class"),
    min_rpn: Optional[int] = Query(None, ge=1),
    sort_by: str = Query("rpn", pattern="^(rpn|sev|occ|detect|id)$"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
) -> Dict[str, Any]:
    """分页查询因果规则。默认按 RPN 降序。"""
    _check_status(status, RULE_STATUSES)
    rows, total = repo.list_rules(
        step=step or None,
        status=status or None,
        keyword=keyword or None,
        class_=class_ or None,
        min_rpn=min_rpn,
        sort_by=sort_by,
        order=order,
        page=page,
        page_size=page_size,
    )
    return {"total": total, "page": page, "page_size": page_size, "items": rows}


@router.get("/rules/{rule_id}")
def get_rule(rule_id: str) -> Dict[str, Any]:
    """查询单条规则。"""
    row = repo.get_rule(rule_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"规则 {rule_id} 不存在")
    return row


@router.post("/rules")
def create_rule(body: Dict[str, Any]) -> Dict[str, Any]:
    """创建因果规则。sev/occ/detect 齐备时 rpn 自动计算（可显式传入覆盖）。

    Body: rule_id(必填), step, step_id, cause_id, cause, failure_mode_id,
          failure_mode, effect_id, effect, sev, occ, detect, class, variants, status
    """
    _check_status(body.get("status", ""), RULE_STATUSES)
    if not body.get("rule_id"):
        raise HTTPException(status_code=400, detail="rule_id 为必填字段")
    result = repo.create_rule({
        "rule_id": body["rule_id"],
        "step": body.get("step"),
        "step_id": body.get("step_id"),
        "cause_id": body.get("cause_id"),
        "cause": body.get("cause"),
        "failure_mode_id": body.get("failure_mode_id"),
        "failure_mode": body.get("failure_mode"),
        "effect_id": body.get("effect_id"),
        "effect": body.get("effect"),
        "sev": body.get("sev"),
        "occ": body.get("occ"),
        "detect": body.get("detect"),
        "rpn": body.get("rpn"),
        "class": body.get("class"),
        "variants": body.get("variants"),
        "status": body.get("status", "pending"),
        "doc_id": body.get("doc_id"),
    })
    if not result.get("success"):
        raise HTTPException(status_code=409, detail=result.get("error", "创建失败"))
    return result


@router.put("/rules/{rule_id}")
def update_rule(rule_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """更新规则（仅更新传入字段；S/O/D 变化时自动重算 RPN）。"""
    _check_status(body.get("status", ""), RULE_STATUSES)
    result = repo.update_rule(rule_id, body)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "更新失败"))
    return result


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: str) -> Dict[str, Any]:
    """删除规则。"""
    result = repo.delete_rule(rule_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "删除失败"))
    return result


# ══════════════════════════════════════════════════════════════
# C. 关系管理
# ══════════════════════════════════════════════════════════════
@router.get("/relationships")
def list_relationships(
    source_id: str = "",
    target_id: str = "",
    predicate: str = "",
    status: str = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
) -> Dict[str, Any]:
    """分页查询实体关系。filter: source_id/target_id/predicate/status。"""
    _check_predicate(predicate)
    _check_status(status, REL_STATUSES)
    rows, total = repo.list_relationships(
        source_id=source_id or None,
        target_id=target_id or None,
        predicate=predicate or None,
        status=status or None,
        page=page,
        page_size=page_size,
    )
    return {"total": total, "page": page, "page_size": page_size, "items": rows}


@router.get("/relationships/{rel_id}")
def get_relationship(rel_id: str) -> Dict[str, Any]:
    """查询单条关系。"""
    row = repo.get_relationship(rel_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"关系 {rel_id} 不存在")
    return row


@router.post("/relationships")
def create_relationship(body: Dict[str, Any]) -> Dict[str, Any]:
    """创建实体关系。

    Body: source_id(必填), target_id(必填), predicate(必填,白名单), properties, status
    """
    predicate = body.get("predicate", "")
    _check_predicate(predicate)
    _check_status(body.get("status", ""), REL_STATUSES)
    if not body.get("source_id") or not body.get("target_id"):
        raise HTTPException(status_code=400, detail="source_id / target_id 为必填字段")
    result = repo.create_relationship({
        "rel_id": body.get("rel_id"),
        "source_id": body["source_id"],
        "target_id": body["target_id"],
        "predicate": predicate,
        "properties": body.get("properties"),
        "status": body.get("status", "pending"),
        "doc_id": body.get("doc_id"),
    })
    if not result.get("success"):
        raise HTTPException(status_code=409, detail=result.get("error", "创建失败"))
    return result


@router.put("/relationships/{rel_id}")
def update_relationship(rel_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """更新关系（仅更新传入字段）。"""
    _check_predicate(body.get("predicate", ""))
    _check_status(body.get("status", ""), REL_STATUSES)
    result = repo.update_relationship(rel_id, body)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "更新失败"))
    return result


@router.delete("/relationships/{rel_id}")
def delete_relationship(rel_id: str) -> Dict[str, Any]:
    """删除关系。"""
    result = repo.delete_relationship(rel_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "删除失败"))
    return result


# ══════════════════════════════════════════════════════════════
# D. PFMEA 溯源查询
# ══════════════════════════════════════════════════════════════
@router.get("/pfmea/backward")
def pfmea_backward(
    keyword: str = Query(..., min_length=1, description="现象/失效模式关键词，如 ERR01/熔深"),
    variants: str = "",
    limit: int = Query(15, ge=1, le=100),
) -> Dict[str, Any]:
    """反向溯源：现象/失效模式 → 候选原因（按匹配度与 S×O 排序）。"""
    return service.query_pfmea(
        "backward", keyword=keyword, n=limit, variants=_parse_variants(variants)
    )


@router.get("/pfmea/forward")
def pfmea_forward(
    keyword: str = Query(..., min_length=1, description="原因/变量关键词，如 焊接参数"),
    variants: str = "",
    limit: int = Query(15, ge=1, le=100),
) -> Dict[str, Any]:
    """正向预测：原因/变量 → 下游失效模式与后果。"""
    return service.query_pfmea(
        "forward", keyword=keyword, n=limit, variants=_parse_variants(variants)
    )


@router.get("/pfmea/steps/{step}")
def pfmea_by_step(step: str, variants: str = "") -> Dict[str, Any]:
    """指定过程步骤的失效模式清单（按 RPN 降序）。"""
    return service.query_pfmea("by_step", step=step, variants=_parse_variants(variants))


@router.get("/pfmea/top")
def pfmea_top(
    n: int = Query(10, ge=1, le=100), variants: str = ""
) -> Dict[str, Any]:
    """RPN 最高的 N 条因果规则。"""
    return service.query_pfmea("top", n=n, variants=_parse_variants(variants))


@router.get("/pfmea/layers")
def pfmea_layers(
    layer: str = Query("", description="原因分层: 硬件层/参数层/工况层/运维层"),
    variants: str = "",
) -> Dict[str, Any]:
    """按根因分层过滤规则；layer 为空时返回分层分布统计。"""
    if layer:
        return service.query_pfmea(
            "filter_layer", layer=layer, variants=_parse_variants(variants)
        )
    return service.query_pfmea("stats")


@router.get("/pfmea/stats")
def pfmea_stats() -> Dict[str, Any]:
    """知识库统计（步骤/变体/失效模式/原因/规则数 + 原因分层分布 + RPN TOP5）。"""
    return service.query_pfmea("stats")


@router.get("/pfmea/steps")
def pfmea_steps() -> Dict[str, Any]:
    """过程步骤清单。"""
    return service.query_pfmea("steps")


@router.get("/pfmea/variants")
def pfmea_variants() -> Dict[str, Any]:
    """产品变体清单。"""
    return service.query_pfmea("variants")


# ══════════════════════════════════════════════════════════════
# E. 文档导入 + LLM 建模
# ══════════════════════════════════════════════════════════════
@router.post("/import/documents")
async def upload_ontology_document(file: UploadFile = File(...)) -> Dict[str, Any]:
    """上传 PFMEA 文档（.xls/.xlsx）并登记导入记录。

    状态流转起点：uploaded →（parse）→ drafted →（llm-model）→ ai_drafted
                  →（confirm）→ confirmed；任一步失败 → failed。
    """
    original = Path(file.filename or "unnamed").name
    suffix = Path(original).suffix.lower()
    if suffix not in (".xls", ".xlsx"):
        await file.close()
        raise HTTPException(
            status_code=400,
            detail=f"仅支持 .xls / .xlsx 文档（收到: {suffix or '未知格式'}）",
        )

    doc_id = str(uuid.uuid4())
    _IMPORT_DIR.mkdir(parents=True, exist_ok=True)
    dest = _IMPORT_DIR / f"{doc_id}{suffix}"
    try:
        with open(dest, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
    finally:
        await file.close()

    result = repo.create_document({
        "doc_id": doc_id,
        "file_name": original,
        "file_path": str(dest.relative_to(_PROJECT_ROOT)),
        "file_type": suffix.lstrip("."),
        "status": "uploaded",
    })
    if not result.get("success"):
        raise HTTPException(status_code=409, detail=result.get("error", "登记文档失败"))
    return {
        "success": True,
        "doc_id": doc_id,
        "file_name": original,
        "file_type": suffix.lstrip("."),
        "status": "uploaded",
        "next": ["POST /api/ontology/import/documents/{doc_id}/parse"],
    }


@router.get("/import/documents")
def list_import_documents(
    status: str = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
) -> Dict[str, Any]:
    """分页查询导入文档列表（不含 draft 大字段，draft_size 以 JSON 键数表示）。"""
    _check_status(status, DOC_STATUSES)
    rows, total = repo.list_documents(status=status or None, page=page, page_size=page_size)
    return {"total": total, "page": page, "page_size": page_size, "items": rows}


@router.get("/import/documents/{doc_id}")
def get_import_document(doc_id: str) -> Dict[str, Any]:
    """查询导入文档详情（含 draft 与 ai_modeling，供前端预览）。"""
    doc = repo.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"文档 {doc_id} 不存在")
    summary = service.draft_summary(doc["draft"]) if doc.get("draft") else None
    return {**doc, "summary": summary}


@router.post("/import/documents/{doc_id}/parse")
def parse_import_document(doc_id: str) -> Dict[str, Any]:
    """本地解析文档 → draft（status: uploaded/drafted/failed → drafted）。"""
    doc = repo.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"文档 {doc_id} 不存在")
    job_id = str(uuid.uuid4())
    repo.create_job({"job_id": job_id, "doc_id": doc_id, "job_type": "parse"})
    try:
        kb = service.parse_document_file(_resolve_doc_path(doc))
    except ValueError as e:
        repo.update_document(doc_id, {"status": "failed", "error": str(e)})
        repo.finish_job(job_id, False, {"error": str(e)})
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger.exception("解析文档 %s 失败", doc_id)
        repo.update_document(doc_id, {"status": "failed", "error": str(e)})
        repo.finish_job(job_id, False, {"error": str(e)})
        raise HTTPException(status_code=500, detail=f"解析失败: {e}")

    repo.update_document(doc_id, {"draft": kb, "status": "drafted", "error": None})
    summary = service.draft_summary(kb)
    repo.finish_job(job_id, True, {"summary": summary})
    return {
        "success": True,
        "doc_id": doc_id,
        "job_id": job_id,
        "status": "drafted",
        "summary": summary,
        "next": ["POST /api/ontology/import/documents/{doc_id}/llm-model",
                 "POST /api/ontology/import/documents/{doc_id}/confirm"],
    }


def _run_llm_modeling_job(doc_id: str, job_id: str) -> None:
    """后台任务：调用 LLM 生成建模建议并写入 ai_modeling（LLM 永不直接写库）。"""
    try:
        doc = repo.get_document(doc_id)
        if not doc or not doc.get("draft"):
            repo.finish_job(job_id, False, {"error": "draft 缺失，请先执行 parse"})
            return
        suggestions = service.build_llm_modeling_suggestions(doc["draft"])
        repo.update_document(doc_id, {"ai_modeling": suggestions, "status": "ai_drafted"})
        counts = {
            "entityMappings": len(suggestions.get("entityMappings", [])),
            "relationshipSuggestions": len(suggestions.get("relationshipSuggestions", [])),
            "classificationFixes": len(suggestions.get("classificationFixes", [])),
        }
        repo.finish_job(job_id, True, {"summary": suggestions.get("summary", ""), **counts})
    except Exception as e:  # noqa: BLE001
        logger.exception("LLM 建模任务失败: doc_id=%s", doc_id)
        repo.finish_job(job_id, False, {"error": str(e)})


@router.post("/import/documents/{doc_id}/llm-model")
def llm_model_import_document(doc_id: str, background_tasks: BackgroundTasks) -> Dict[str, Any]:
    """触发 LLM 建模（异步）。立即返回 job_id，前端轮询
    GET /api/ontology/import/documents/{doc_id} 直至 status=ai_drafted 或 failed。"""
    doc = repo.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"文档 {doc_id} 不存在")
    if not doc.get("draft"):
        raise HTTPException(status_code=400, detail="尚未解析文档，请先执行 parse")
    job_id = str(uuid.uuid4())
    repo.create_job({"job_id": job_id, "doc_id": doc_id, "job_type": "llm_model"})
    background_tasks.add_task(_run_llm_modeling_job, doc_id, job_id)
    return {
        "success": True,
        "doc_id": doc_id,
        "job_id": job_id,
        "status": "running",
        "poll": f"GET /api/ontology/import/documents/{doc_id}",
    }


@router.get("/import/documents/{doc_id}/model-preview")
def model_preview(doc_id: str) -> Dict[str, Any]:
    """人工确认前的预览：draft 摘要 + AI 建模建议 + 样例数据。"""
    doc = repo.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"文档 {doc_id} 不存在")
    draft = doc.get("draft")
    if not draft:
        raise HTTPException(status_code=400, detail="尚未解析文档，请先执行 parse")
    ai = doc.get("ai_modeling") or {}
    return {
        "doc_id": doc_id,
        "status": doc.get("status"),
        "summary": service.draft_summary(draft),
        "ai_modeling": ai,
        "preview": {
            "failureModes": [
                {
                    "id": f["id"], "step": f["step"], "name": f["name"],
                    "mappedDefect": f.get("mappedDefect"),
                    "class": f.get("class"), "rpn": f.get("rpn"),
                }
                for f in draft.get("failureModes", [])
            ],
            "causes": [
                {"id": c["id"], "name": c["name"], "layer": c.get("layerZh")}
                for c in draft.get("causes", [])
            ],
            "rules": draft.get("rules", [])[:20],
        },
    }


@router.post("/import/documents/{doc_id}/confirm")
def confirm_import_document(doc_id: str) -> Dict[str, Any]:
    """人工确认：把 draft 批量入库（幂等 upsert），并把文档标记 confirmed，
    随后自动重建 JSON/JSON-LD 快照（供只读图谱与溯源端点消费）。"""
    doc = repo.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"文档 {doc_id} 不存在")
    draft = doc.get("draft")
    if not draft:
        raise HTTPException(status_code=400, detail="尚未解析文档，请先执行 parse")

    job_id = str(uuid.uuid4())
    repo.create_job({"job_id": job_id, "doc_id": doc_id, "job_type": "confirm"})
    result = service.confirm_to_db(draft, doc.get("ai_modeling"))
    repo.update_document(doc_id, {"status": "confirmed"})
    rebuild = service.rebuild_snapshots()
    repo.finish_job(job_id, True, {"summary": result, "rebuild": rebuild.get("success")})
    return {
        "success": True,
        "doc_id": doc_id,
        "job_id": job_id,
        "result": result,
        "rebuild": rebuild,
    }


@router.delete("/import/documents/{doc_id}")
def delete_import_document(doc_id: str) -> Dict[str, Any]:
    """删除导入文档记录（保留已入库的本体数据；如需清空请先手动删除实体/规则）。"""
    doc = repo.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"文档 {doc_id} 不存在")
    result = repo.delete_document(doc_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "删除失败"))
    # 清理磁盘文件（尽力而为）
    try:
        p = _resolve_doc_path(doc)
        if p.exists():
            p.unlink()
    except Exception:  # noqa: BLE001
        logger.debug("删除文档文件失败（忽略）: %s", doc.get("file_path"))
    return result


# ── 导入任务查询 ──
@router.get("/import/jobs")
def list_import_jobs(
    doc_id: str = "",
    job_type: str = "",
    status: str = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
) -> Dict[str, Any]:
    """分页查询导入流水线任务。"""
    if job_type and job_type not in JOB_TYPES:
        raise HTTPException(status_code=400, detail=f"非法任务类型: {job_type}")
    _check_status(status, JOB_STATUSES)
    rows, total = repo.list_jobs(
        doc_id=doc_id or None,
        job_type=job_type or None,
        status=status or None,
        page=page,
        page_size=page_size,
    )
    return {"total": total, "page": page, "page_size": page_size, "items": rows}


@router.get("/import/jobs/{job_id}")
def get_import_job(job_id: str) -> Dict[str, Any]:
    """查询单个导入任务。"""
    row = repo.get_job(job_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"任务 {job_id} 不存在")
    return row


# ══════════════════════════════════════════════════════════════
# F. 快照重建 / 存量种子
# ══════════════════════════════════════════════════════════════
@router.post("/rebuild")
def rebuild_snapshots() -> Dict[str, Any]:
    """从最新已确认文档重建 JSON / JSON-LD 快照（供只读图谱与溯源查询）。"""
    return service.rebuild_snapshots()


@router.post("/seed")
def seed_ontology() -> Dict[str, Any]:
    """从 skills/ontology/data/pfmea_knowledge.json 幂等导入存量知识（实体+规则+关系）。

    通常由服务启动钩子自动执行（见 server.py）；本端点用于手动触发/修复。
    """
    return service.seed_from_json()
