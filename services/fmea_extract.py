# -*- coding: utf-8 -*-
"""services.fmea_extract —— 文档分片 → LLM 抽取 → 候选草稿 → 人工审核入库。

流程约束
========
* 模型**只产出候选草稿**（``jac_fmea_extract_candidate``），绝不直接写事实表；
* 候选必须经过人工 ``approve`` 才会调用 ``services.fmea.create/update`` 落库；
* 每个候选带 ``source_doc_id / source_chunk_id / source_excerpt``，可追溯到原文分片；
* 模型输出非 JSON 时做一次修复重试；单分片失败则整个任务进入 ``failed``，
  已写入的候选保留给人工处理（状态仍为 ``pending_review``）；
* 任务在守护线程中执行，生命周期内查询任务进度用 ``GET .../jobs/{job_id}``；
  测试可直接同步调用 ``run_job(job_id, llm=...)`` 并注入假 LLM。
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import uuid
from typing import Any

from core.api_errors import ApiError, bad_param, conflict, not_found, store_unavailable
from core.cache import clear_all
from dao import base as dao_base
from prompts import fmea_extract as prompt_mod
from routes.api_v1.envelope import fmt_time, now
from services import fmea, kb_service

__all__ = [
    "extract_chunk",
    "normalize_candidate",
    "create_job",
    "run_job",
    "cancel_job",
    "get_job",
    "list_jobs",
    "list_candidates",
    "get_candidate",
    "update_candidate",
    "approve_candidate",
    "reject_candidate",
    "batch_review",
    "normalized_key",
]

_JOB_COLS = (
    "job_id, doc_id, status, chunk_total, chunk_done, candidate_count, error, "
    "operator, created_at, started_at, finished_at"
)
_CAND_COLS = (
    "candidate_id, job_id, doc_id, chunk_id, chunk_seq, process_name, equipment_id, "
    "failure_mode, failure_cause, dim_category, effect, effect_target, severity_s, "
    "occurrence_o, detection_d, rpn, detect_method, control_measure, history_freq, "
    "source_excerpt, confidence, normalized_key, suggested_action, matched_fm_id, "
    "status, review_note, reviewed_by, reviewed_at, created_fm_id, created_at"
)

_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "process_name": ("process_name", "processName", "process"),
    "equipment_id": ("equipment_id", "equipmentId", "equipment"),
    "failure_mode": ("failure_mode", "failureMode", "mode"),
    "failure_cause": ("failure_cause", "failureCause", "cause"),
    "dim_category": ("dim_category", "dimCategory", "dim"),
    "effect": ("effect",),
    "effect_target": ("effect_target", "effectTarget"),
    "severity_s": ("severity_s", "severityS", "s"),
    "occurrence_o": ("occurrence_o", "occurrenceO", "o"),
    "detection_d": ("detection_d", "detectionD", "d"),
    "detect_method": ("detect_method", "detectMethod", "detect"),
    "control_measure": ("control_measure", "controlMeasure", "control"),
    "history_freq": ("history_freq", "historyFreq", "history"),
    "source_excerpt": ("source_excerpt", "sourceExcerpt", "excerpt"),
    "confidence": ("confidence",),
}

_WRITE_FIELDS = (
    "process_name", "equipment_id", "failure_mode", "failure_cause", "dim_category",
    "effect", "effect_target", "severity_s", "occurrence_o", "detection_d",
    "detect_method", "control_measure", "history_freq", "source_excerpt", "confidence",
)


def _s(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _now_s() -> str:
    return fmt_time(now())


def _iso(value: Any) -> str | None:
    text = fmt_time(value)
    return text or None


def _int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _score(value: Any) -> int:
    n = _int(value, 0)
    return max(0, min(n, 10))


def _float_or_none(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return round(min(max(float(value), 0.0), 1.0), 4)
    except (TypeError, ValueError):
        return None


def _pick(raw: dict[str, Any], col: str) -> Any:
    for key in _FIELD_ALIASES.get(col, (col,)):
        if key in raw:
            return raw[key]
    return None


def _clip(text: str, limit: int) -> str:
    return text[:limit] if len(text) > limit else text


def _ws_norm(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def normalized_key(process_name: str, failure_mode: str, failure_cause: str, effect: str) -> str:
    raw = "|".join(_ws_norm(x).lower() for x in (process_name, failure_mode, failure_cause, effect))
    # 仅用于 FMEA 候选去重指纹，不用于安全目的（B324 已显式标注）
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()


def normalize_candidate(
    raw: dict[str, Any],
    *,
    chunk_content: str,
    doc_id: str,
    chunk_id: int | None,
    chunk_seq: int,
) -> dict[str, Any] | None:
    """把模型单条输出清洗为候选字段；没有 failure_mode 的条目丢弃。"""
    if not isinstance(raw, dict):
        return None
    mode = _clip(_s(_pick(raw, "failure_mode")), 512)
    if not mode:
        return None
    cause = _clip(_s(_pick(raw, "failure_cause")), 1000)
    process = _clip(_s(_pick(raw, "process_name")), 128)
    equipment = _clip(_s(_pick(raw, "equipment_id")), 64)
    dim = _s(_pick(raw, "dim_category"))
    if dim not in fmea.DIMS:
        dim = ""
    effect = _clip(_s(_pick(raw, "effect")), 512)
    target = _s(_pick(raw, "effect_target"))
    if target not in fmea.EFFECT_TARGETS:
        target = ""
    s = _score(_pick(raw, "severity_s"))
    o = _score(_pick(raw, "occurrence_o"))
    d = _score(_pick(raw, "detection_d"))
    history = max(0, _int(_pick(raw, "history_freq"), 0))
    detect = _clip(_s(_pick(raw, "detect_method")), 512)
    control = _clip(_s(_pick(raw, "control_measure")), 1000)
    confidence = _float_or_none(raw.get("confidence"))
    excerpt = _clip(_s(_pick(raw, "source_excerpt")), 1000)
    content = chunk_content or ""
    if not excerpt:
        excerpt = _clip(content[:300], 4000)
    elif _ws_norm(excerpt) and _ws_norm(excerpt) not in _ws_norm(content):
        # 证据不是原文摘录：退回分片开头并降低置信度，提示人工核对
        excerpt = _clip(content[:300], 4000)
        if confidence is not None:
            confidence = round(max(0.0, confidence - 0.2), 4)
    return {
        "doc_id": doc_id,
        "chunk_id": chunk_id,
        "chunk_seq": int(chunk_seq or 0),
        "process_name": process,
        "equipment_id": equipment,
        "failure_mode": mode,
        "failure_cause": cause,
        "dim_category": dim,
        "effect": effect,
        "effect_target": target,
        "severity_s": s,
        "occurrence_o": o,
        "detection_d": d,
        "rpn": s * o * d,
        "detect_method": detect,
        "control_measure": control,
        "history_freq": history,
        "source_excerpt": excerpt,
        "confidence": confidence,
        "normalized_key": normalized_key(process, mode, cause, effect),
    }


# ============================================================
# LLM 调用与 JSON 解析
# ============================================================
def _content_text(resp: Any) -> str:
    content = getattr(resp, "content", resp)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(_s(item.get("text") or item.get("content")))
            else:
                parts.append(_s(getattr(item, "text", "")))
        return "".join(parts)
    return _s(content)


def _invoke_llm(llm: Any, system: str, user: str) -> str:
    if hasattr(llm, "invoke"):
        from langchain_core.messages import HumanMessage, SystemMessage

        resp = llm.invoke([SystemMessage(content=system), HumanMessage(content=user)])
        return _content_text(resp)
    if callable(llm):
        return _content_text(llm(system, user))
    raise RuntimeError("LLM 实例不可调用")


def _parse_json_array(text: str) -> list[dict[str, Any]]:
    raw = _s(text)
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    start = raw.find("[")
    end = raw.rfind("]")
    if start == -1 or end == -1 or end < start:
        raise ValueError("响应中没有 JSON 数组")
    payload = json.loads(raw[start:end + 1])
    if isinstance(payload, dict):
        for key in ("items", "candidates", "data", "results"):
            if isinstance(payload.get(key), list):
                payload = payload[key]
                break
    if not isinstance(payload, list):
        raise ValueError("响应顶层不是 JSON 数组")
    return [item for item in payload if isinstance(item, dict)]


def extract_chunk(
    chunk: dict[str, Any],
    *,
    doc: dict[str, Any],
    llm: Any = None,
) -> list[dict[str, Any]]:
    """对单个分片调用 LLM 并返回清洗后的候选列表（不读写数据库）。"""
    if llm is None:
        from core.llm_runtime import get_llm
        llm = get_llm()
    content = _s(chunk.get("content"))
    if not content.strip():
        return []
    user = prompt_mod.build_user_prompt(
        doc_title=_s(doc.get("title")),
        section_path=_s(chunk.get("sectionPath") or chunk.get("section_path")),
        content=content,
    )
    text = _invoke_llm(llm, prompt_mod.SYSTEM_PROMPT, user)
    try:
        items = _parse_json_array(text)
    except Exception as exc:  # noqa: BLE001 - 一次修复重试
        repair_user = (
            user + "\n\n" + prompt_mod.REPAIR_PROMPT.format(error=str(exc))
            + "\n上一轮输出：\n" + _s(text)[:6000]
        )
        repaired = _invoke_llm(llm, prompt_mod.SYSTEM_PROMPT, repair_user)
        items = _parse_json_array(repaired)
    doc_id = _s(doc.get("docId") or doc.get("doc_id"))
    chunk_id = chunk.get("id")
    seq = _int(chunk.get("seq"), 0)
    out: list[dict[str, Any]] = []
    for raw in items[:30]:
        cand = normalize_candidate(
            raw, chunk_content=content, doc_id=doc_id,
            chunk_id=_int(chunk_id, 0) or None, chunk_seq=seq,
        )
        if cand:
            out.append(cand)
    return out


# ============================================================
# DTO
# ============================================================
def _job_dto(row: dict[str, Any]) -> dict[str, Any]:
    total = int(row.get("chunk_total") or 0)
    done = int(row.get("chunk_done") or 0)
    return {
        "jobId": _s(row.get("job_id")),
        "docId": _s(row.get("doc_id")),
        "status": _s(row.get("status")) or "queued",
        "chunkTotal": total,
        "chunkDone": done,
        "progress": round(done / total, 4) if total else 0.0,
        "candidateCount": int(row.get("candidate_count") or 0),
        "error": _s(row.get("error")) or None,
        "operator": _s(row.get("operator")) or None,
        "createdAt": _iso(row.get("created_at")),
        "startedAt": _iso(row.get("started_at")),
        "finishedAt": _iso(row.get("finished_at")),
    }


def _cand_dto(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "candidateId": _s(row.get("candidate_id")),
        "jobId": _s(row.get("job_id")),
        "docId": _s(row.get("doc_id")),
        "chunkId": row.get("chunk_id"),
        "chunkSeq": int(row.get("chunk_seq") or 0),
        "processName": _s(row.get("process_name")),
        "equipmentId": _s(row.get("equipment_id")),
        "failureMode": _s(row.get("failure_mode")),
        "failureCause": _s(row.get("failure_cause")),
        "dimCategory": _s(row.get("dim_category")),
        "effect": _s(row.get("effect")),
        "effectTarget": _s(row.get("effect_target")),
        "severityS": int(row.get("severity_s") or 0),
        "occurrenceO": int(row.get("occurrence_o") or 0),
        "detectionD": int(row.get("detection_d") or 0),
        "rpn": int(row.get("rpn") or 0),
        "detectMethod": _s(row.get("detect_method")),
        "controlMeasure": _s(row.get("control_measure")),
        "historyFreq": int(row.get("history_freq") or 0),
        "sourceExcerpt": _s(row.get("source_excerpt")),
        "confidence": float(row["confidence"]) if row.get("confidence") is not None else None,
        "normalizedKey": _s(row.get("normalized_key")),
        "suggestedAction": _s(row.get("suggested_action")) or "create",
        "matchedFmId": _s(row.get("matched_fm_id")) or None,
        "status": _s(row.get("status")) or "pending_review",
        "reviewNote": _s(row.get("review_note")) or None,
        "reviewedBy": _s(row.get("reviewed_by")) or None,
        "reviewedAt": _iso(row.get("reviewed_at")),
        "createdFmId": _s(row.get("created_fm_id")) or None,
        "createdAt": _iso(row.get("created_at")),
    }


# ============================================================
# 任务
# ============================================================
def _job_row(job_id: str) -> dict[str, Any] | None:
    return dao_base.query_one(
        f"SELECT {_JOB_COLS} FROM jac_fmea_extract_job WHERE job_id = %s",
        (_s(job_id),),
    )


def _update_job(job_id: str, **fields: Any) -> None:
    if not fields:
        return
    sets = ", ".join(f"{k} = %s" for k in fields)
    dao_base.execute(
        f"UPDATE jac_fmea_extract_job SET {sets} WHERE job_id = %s",
        list(fields.values()) + [job_id],
    )


def create_job(
    doc_id: str,
    *,
    operator: str = "anonymous",
    role: str = "anonymous",
    background: bool = True,
    chunk_size: int = 800,
    overlap: int = 80,
) -> dict[str, Any]:
    """创建抽取任务。默认后台线程执行；``background=False`` 供测试同步跑。"""
    doc = kb_service.get_document(doc_id)
    chunks = kb_service.ensure_chunks(doc_id, chunk_size=chunk_size, overlap=overlap)
    if not chunks:
        raise bad_param("文档没有可抽取的分片")
    job_id = "exj-" + uuid.uuid4().hex[:12]
    ts = _now_s()
    try:
        dao_base.execute(
            "INSERT INTO jac_fmea_extract_job "
            "(job_id, doc_id, status, chunk_total, chunk_done, candidate_count, "
            " error, operator, created_at, started_at, finished_at) "
            "VALUES (%s,%s,'queued',%s,0,0,NULL,%s,%s,NULL,NULL)",
            (job_id, doc_id, len(chunks), _s(operator) or "anonymous", ts),
        )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法创建抽取任务", detail=str(exc)) from exc
    fmea.audit_event(
        entity_type="extract_job", entity_id=job_id, action="create",
        after={"docId": doc_id, "chunkTotal": len(chunks)},
        actor=operator, role=role, source="extract",
    )
    clear_all()
    job = _job_dto(_job_row(job_id) or {
        "job_id": job_id, "doc_id": doc_id, "status": "queued",
        "chunk_total": len(chunks), "chunk_done": 0, "candidate_count": 0,
        "operator": operator, "created_at": ts,
    })
    if background:
        thread = threading.Thread(
            target=run_job, args=(job_id,), kwargs={"role": role},
            name=f"fmea-extract-{job_id[:12]}", daemon=True,
        )
        thread.start()
    return job


def run_job(job_id: str, *, llm: Any = None, role: str = "system") -> dict[str, Any]:
    """同步执行抽取任务；供后台线程和测试共用。"""
    row = _job_row(job_id)
    if not row:
        raise not_found(f"抽取任务 {job_id} 不存在")
    if _s(row.get("status")) == "cancelled":
        return _job_dto(row)
    ts = _now_s()
    _update_job(job_id, status="running", started_at=ts, error=None)
    try:
        doc = kb_service.get_document(_s(row.get("doc_id")))
        chunks = kb_service.get_chunks(_s(row.get("doc_id")))
        existing = fmea.list_records(include_deleted=False)
        exact_map: dict[str, str] = {}
        loose_map: dict[str, str] = {}
        for rec in existing:
            key = normalized_key(
                rec.get("process") or "", rec.get("mode") or "",
                rec.get("cause") or "", rec.get("effect") or "",
            )
            exact_map.setdefault(key, rec.get("fmId") or rec.get("id") or "")
            loose = f"{_ws_norm(rec.get('process') or '').lower()}|{_ws_norm(rec.get('mode') or '').lower()}"
            loose_map.setdefault(loose, rec.get("fmId") or rec.get("id") or "")
        seen_in_job: set[str] = set()
        done = 0
        candidate_count = 0
        for chunk in chunks:
            cur_job = _job_row(job_id) or {}
            if _s(cur_job.get("status")) == "cancelled":
                _update_job(job_id, finished_at=_now_s(), error="任务已取消")
                return _job_dto(_job_row(job_id) or cur_job)
            items = extract_chunk(chunk, doc=doc, llm=llm)
            for cand in items:
                key = cand["normalized_key"]
                loose = f"{_ws_norm(cand['process_name']).lower()}|{_ws_norm(cand['failure_mode']).lower()}"
                action = "create"
                matched: str | None = None
                if key in exact_map:
                    action, matched = "duplicate", exact_map[key]
                elif loose in loose_map:
                    action, matched = "update", loose_map[loose]
                elif key in seen_in_job:
                    action, matched = "duplicate", None
                seen_in_job.add(key)
                cid = "cand-" + uuid.uuid4().hex[:12]
                try:
                    dao_base.execute(
                        "INSERT INTO jac_fmea_extract_candidate "
                        "(candidate_id, job_id, doc_id, chunk_id, chunk_seq, process_name, "
                        " equipment_id, failure_mode, failure_cause, dim_category, effect, "
                        " effect_target, severity_s, occurrence_o, detection_d, rpn, "
                        " detect_method, control_measure, history_freq, source_excerpt, "
                        " confidence, normalized_key, suggested_action, matched_fm_id, "
                        " status, created_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending_review',%s)",
                        (
                            cid, job_id, cand["doc_id"], cand["chunk_id"], cand["chunk_seq"],
                            cand["process_name"], cand["equipment_id"], cand["failure_mode"],
                            cand["failure_cause"], cand["dim_category"], cand["effect"],
                            cand["effect_target"], cand["severity_s"], cand["occurrence_o"],
                            cand["detection_d"], cand["rpn"], cand["detect_method"],
                            cand["control_measure"], cand["history_freq"],
                            cand["source_excerpt"], cand["confidence"], key, action,
                            matched, _now_s(),
                        ),
                    )
                except Exception as exc:  # noqa: BLE001
                    raise store_unavailable("归档库不可用，无法保存候选", detail=str(exc)) from exc
                candidate_count += 1
            done += 1
            _update_job(job_id, chunk_done=done, candidate_count=candidate_count)
        _update_job(job_id, status="review_ready", finished_at=_now_s(),
                    chunk_done=done, candidate_count=candidate_count)
        fmea.audit_event(
            entity_type="extract_job", entity_id=job_id, action="extract",
            after={"status": "review_ready", "candidateCount": candidate_count},
            actor=_s(row.get("operator")) or "system", role=role, source="extract",
        )
    except Exception as exc:  # noqa: BLE001
        msg = getattr(exc, "message", None) or str(exc) or exc.__class__.__name__
        try:
            _update_job(job_id, status="failed", error=str(msg)[:500], finished_at=_now_s())
        except Exception:
            pass
        fmea.audit_event(
            entity_type="extract_job", entity_id=job_id, action="fail",
            after={"error": str(msg)[:500]},
            actor=_s(row.get("operator")) or "system", role=role, source="extract",
        )
    finally:
        clear_all()
    latest = _job_row(job_id)
    return _job_dto(latest or row)


def cancel_job(job_id: str, *, actor: str = "anonymous", role: str = "anonymous") -> dict[str, Any]:
    row = _job_row(job_id)
    if not row:
        raise not_found(f"抽取任务 {job_id} 不存在")
    status = _s(row.get("status"))
    if status in ("review_ready", "failed", "cancelled"):
        raise conflict(f"任务状态为 {status}，无法取消")
    try:
        _update_job(job_id, status="cancelled", error="用户取消", finished_at=_now_s())
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法取消任务", detail=str(exc)) from exc
    fmea.audit_event(
        entity_type="extract_job", entity_id=job_id, action="cancel",
        before={"status": status}, after={"status": "cancelled"},
        actor=actor, role=role, source="extract",
    )
    clear_all()
    return _job_dto(_job_row(job_id) or row)


def get_job(job_id: str) -> dict[str, Any]:
    row = _job_row(job_id)
    if not row:
        raise not_found(f"抽取任务 {job_id} 不存在")
    return _job_dto(row)


def list_jobs(
    *,
    doc_id: str | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[dict[str, Any]], int]:
    sql = f"SELECT {_JOB_COLS} FROM jac_fmea_extract_job WHERE 1=1"
    params: list[Any] = []
    if _s(doc_id):
        sql += " AND doc_id = %s"
        params.append(_s(doc_id))
    if _s(status):
        sql += " AND status = %s"
        params.append(_s(status))
    sql += " ORDER BY created_at DESC, id DESC"
    try:
        rows = dao_base.query(sql, params, limit=1000)
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法读取抽取任务", detail=str(exc)) from exc
    items = [_job_dto(r) for r in rows]
    total = len(items)
    p = max(1, int(page or 1))
    size = max(1, min(int(page_size or 20), 200))
    return items[(p - 1) * size: p * size], total


# ============================================================
# 候选审核
# ============================================================
def _cand_row(candidate_id: str) -> dict[str, Any] | None:
    return dao_base.query_one(
        f"SELECT {_CAND_COLS} FROM jac_fmea_extract_candidate WHERE candidate_id = %s",
        (_s(candidate_id),),
    )


def get_candidate(candidate_id: str) -> dict[str, Any]:
    row = _cand_row(candidate_id)
    if not row:
        raise not_found(f"候选 {candidate_id} 不存在")
    return _cand_dto(row)


def list_candidates(
    *,
    job_id: str | None = None,
    doc_id: str | None = None,
    status: str | None = None,
    suggested_action: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    sql = f"SELECT {_CAND_COLS} FROM jac_fmea_extract_candidate WHERE 1=1"
    params: list[Any] = []
    if _s(job_id):
        sql += " AND job_id = %s"
        params.append(_s(job_id))
    if _s(doc_id):
        sql += " AND doc_id = %s"
        params.append(_s(doc_id))
    if _s(status):
        sql += " AND status = %s"
        params.append(_s(status))
    if _s(suggested_action):
        sql += " AND suggested_action = %s"
        params.append(_s(suggested_action))
    sql += " ORDER BY chunk_seq, id"
    try:
        rows = dao_base.query(sql, params, limit=5000)
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法读取候选", detail=str(exc)) from exc
    items = [_cand_dto(r) for r in rows]
    total = len(items)
    p = max(1, int(page or 1))
    size = max(1, min(int(page_size or 50), 500))
    return items[(p - 1) * size: p * size], total


def _overrides_payload(overrides: dict[str, Any] | None) -> dict[str, Any]:
    if not overrides:
        return {}
    out: dict[str, Any] = {}
    for col in _WRITE_FIELDS:
        raw = _pick(overrides, col)
        if raw is None and col not in overrides:
            continue
        if raw is None:
            continue
        if col in ("severity_s", "occurrence_o", "detection_d"):
            out[col] = _score(raw)
        elif col == "history_freq":
            out[col] = max(0, _int(raw, 0))
        elif col == "confidence":
            out[col] = _float_or_none(raw)
        elif col == "dim_category":
            dim = _s(raw)
            if dim and dim not in fmea.DIMS:
                raise bad_param(f"未知四维分类 {dim}", detail={"known": list(fmea.DIMS)})
            out[col] = dim
        elif col == "effect_target":
            target = _s(raw)
            if target and target not in fmea.EFFECT_TARGETS:
                raise bad_param(f"未知影响对象 {target}", detail={"known": list(fmea.EFFECT_TARGETS)})
            out[col] = target
        else:
            out[col] = _s(raw)
    return out


def _cand_to_fmea_fields(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "origin": "extract",
        "process_name": _s(row.get("process_name")),
        "equipment_id": _s(row.get("equipment_id")),
        "failure_mode": _s(row.get("failure_mode")),
        "failure_cause": _s(row.get("failure_cause")),
        "dim_category": _s(row.get("dim_category")),
        "effect": _s(row.get("effect")),
        "effect_target": _s(row.get("effect_target")),
        "severity_s": int(row.get("severity_s") or 0),
        "occurrence_o": int(row.get("occurrence_o") or 0),
        "detection_d": int(row.get("detection_d") or 0),
        "detect_method": _s(row.get("detect_method")),
        "control_measure": _s(row.get("control_measure")),
        "history_freq": int(row.get("history_freq") or 0),
        "source_doc_id": _s(row.get("doc_id")),
        "source_chunk_id": row.get("chunk_id"),
        "source_excerpt": _s(row.get("source_excerpt")),
        "confidence": float(row["confidence"]) if row.get("confidence") is not None else None,
    }


def update_candidate(
    candidate_id: str,
    payload: dict[str, Any],
    *,
    actor: str = "anonymous",
    role: str = "anonymous",
) -> dict[str, Any]:
    """审核前人工修订候选字段（仅 pending_review 可改）。"""
    row = _cand_row(candidate_id)
    if not row:
        raise not_found(f"候选 {candidate_id} 不存在")
    if _s(row.get("status")) != "pending_review":
        raise conflict(f"候选状态为 {_s(row.get('status'))}，不可编辑")
    merged = {
        "process_name": _s(row.get("process_name")),
        "equipment_id": _s(row.get("equipment_id")),
        "failure_mode": _s(row.get("failure_mode")),
        "failure_cause": _s(row.get("failure_cause")),
        "dim_category": _s(row.get("dim_category")),
        "effect": _s(row.get("effect")),
        "effect_target": _s(row.get("effect_target")),
        "severity_s": int(row.get("severity_s") or 0),
        "occurrence_o": int(row.get("occurrence_o") or 0),
        "detection_d": int(row.get("detection_d") or 0),
        "detect_method": _s(row.get("detect_method")),
        "control_measure": _s(row.get("control_measure")),
        "history_freq": int(row.get("history_freq") or 0),
        "source_excerpt": _s(row.get("source_excerpt")),
        "confidence": float(row["confidence"]) if row.get("confidence") is not None else None,
    }
    merged.update(_overrides_payload(payload))
    if not _s(merged.get("failure_mode")):
        raise bad_param("failure_mode（失效模式）不能为空")
    rpn = int(merged["severity_s"]) * int(merged["occurrence_o"]) * int(merged["detection_d"])
    key = normalized_key(merged["process_name"], merged["failure_mode"],
                         merged["failure_cause"], merged["effect"])
    # 重新比对既有事实表
    action, matched = "create", None
    try:
        existing = fmea.list_records(include_deleted=False)
    except Exception:
        existing = []
    for rec in existing:
        rkey = normalized_key(rec.get("process") or "", rec.get("mode") or "",
                              rec.get("cause") or "", rec.get("effect") or "")
        if rkey == key:
            action, matched = "duplicate", rec.get("fmId") or rec.get("id")
            break
    if action == "create":
        for rec in existing:
            if (_ws_norm(rec.get("process") or "").lower() == _ws_norm(merged["process_name"]).lower()
                    and _ws_norm(rec.get("mode") or "").lower() == _ws_norm(merged["failure_mode"]).lower()):
                action, matched = "update", rec.get("fmId") or rec.get("id")
                break
    before = _cand_dto(row)
    try:
        dao_base.execute(
            "UPDATE jac_fmea_extract_candidate SET process_name=%s, equipment_id=%s, "
            "failure_mode=%s, failure_cause=%s, dim_category=%s, effect=%s, effect_target=%s, "
            "severity_s=%s, occurrence_o=%s, detection_d=%s, rpn=%s, detect_method=%s, "
            "control_measure=%s, history_freq=%s, source_excerpt=%s, confidence=%s, "
            "normalized_key=%s, suggested_action=%s, matched_fm_id=%s "
            "WHERE candidate_id=%s",
            (
                merged["process_name"], merged["equipment_id"], merged["failure_mode"],
                merged["failure_cause"], merged["dim_category"], merged["effect"],
                merged["effect_target"], merged["severity_s"], merged["occurrence_o"],
                merged["detection_d"], rpn, merged["detect_method"], merged["control_measure"],
                merged["history_freq"], merged["source_excerpt"], merged["confidence"],
                key, action, matched, candidate_id,
            ),
        )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法更新候选", detail=str(exc)) from exc
    after = get_candidate(candidate_id)
    fmea.audit_event(
        entity_type="candidate", entity_id=candidate_id, action="update",
        before=before, after=after, actor=actor, role=role, source="extract",
    )
    clear_all()
    return after


def _mark_candidate(
    candidate_id: str,
    *,
    status: str,
    actor: str,
    role: str,
    note: str | None = None,
    created_fm_id: str | None = None,
) -> dict[str, Any]:
    try:
        dao_base.execute(
            "UPDATE jac_fmea_extract_candidate SET status=%s, review_note=%s, "
            "reviewed_by=%s, reviewed_at=%s, created_fm_id=%s WHERE candidate_id=%s",
            (status, _clip(_s(note), 512) or None, _s(actor) or "anonymous", _now_s(),
             created_fm_id, candidate_id),
        )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法更新候选状态", detail=str(exc)) from exc
    return get_candidate(candidate_id)


def approve_candidate(
    candidate_id: str,
    *,
    actor: str = "anonymous",
    role: str = "anonymous",
    overrides: dict[str, Any] | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """审核通过：create/update 写入事实表，duplicate 仅关联既有 fm_id。"""
    row = _cand_row(candidate_id)
    if not row:
        raise not_found(f"候选 {candidate_id} 不存在")
    if _s(row.get("status")) != "pending_review":
        raise conflict(f"候选状态为 {_s(row.get('status'))}，不可重复审核")
    fields = _cand_to_fmea_fields(row)
    if overrides:
        fields.update(_overrides_payload(overrides))
    if not _s(fields.get("failure_mode")):
        raise bad_param("failure_mode（失效模式）不能为空")
    action = _s(row.get("suggested_action")) or "create"
    matched = _s(row.get("matched_fm_id"))
    before = _cand_dto(row)
    created_fm_id: str | None = None
    new_status = "approved"
    try:
        if action == "duplicate" and matched:
            created_fm_id = matched
            new_status = "merged"
        elif action == "update" and matched:
            rec = fmea.update(matched, fields, actor=actor, role=role, source="extract")
            created_fm_id = rec.get("fmId") or matched
            new_status = "merged"
        else:
            rec = fmea.create(fields, actor=actor, role=role, source="extract",
                              origin_override="extract")
            created_fm_id = rec.get("fmId")
            new_status = "approved"
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("审核入库失败", detail=str(exc)) from exc
    after = _mark_candidate(
        candidate_id, status=new_status, actor=actor, role=role,
        note=note, created_fm_id=created_fm_id,
    )
    # 候选成功后建议动作固定为 create/update（不再是 duplicate）
    fmea.audit_event(
        entity_type="candidate", entity_id=candidate_id, action="approve",
        before=before, after={**after, "result": new_status},
        actor=actor, role=role, source="extract",
    )
    clear_all()
    return after


def reject_candidate(
    candidate_id: str,
    *,
    actor: str = "anonymous",
    role: str = "anonymous",
    note: str | None = None,
) -> dict[str, Any]:
    row = _cand_row(candidate_id)
    if not row:
        raise not_found(f"候选 {candidate_id} 不存在")
    if _s(row.get("status")) != "pending_review":
        raise conflict(f"候选状态为 {_s(row.get('status'))}，不可重复审核")
    before = _cand_dto(row)
    after = _mark_candidate(candidate_id, status="rejected", actor=actor, role=role, note=note)
    fmea.audit_event(
        entity_type="candidate", entity_id=candidate_id, action="reject",
        before=before, after=after, actor=actor, role=role, source="extract",
    )
    clear_all()
    return after


def batch_review(
    candidate_ids: list[str],
    action: str,
    *,
    actor: str = "anonymous",
    role: str = "anonymous",
    note: str | None = None,
) -> dict[str, Any]:
    """批量通过/驳回；逐条返回成功与失败明细（不因单条失败整体回滚）。"""
    act = _s(action).lower()
    if act not in ("approve", "reject"):
        raise bad_param("action 只能是 approve 或 reject")
    ids = [(_s(x)) for x in (candidate_ids or []) if _s(x)]
    if not ids:
        raise bad_param("candidate_ids 不能为空")
    if len(ids) > 100:
        raise bad_param("单次批量审核最多 100 条")
    results: list[dict[str, Any]] = []
    ok_count = 0
    fail_count = 0
    for cid in ids:
        try:
            if act == "approve":
                item = approve_candidate(cid, actor=actor, role=role, note=note)
            else:
                item = reject_candidate(cid, actor=actor, role=role, note=note)
            results.append({"candidateId": cid, "ok": True, "status": item.get("status"),
                            "createdFmId": item.get("createdFmId")})
            ok_count += 1
        except Exception as exc:  # noqa: BLE001
            msg = getattr(exc, "message", None) or str(exc)
            results.append({"candidateId": cid, "ok": False, "error": f"{msg}"[:300]})
            fail_count += 1
    return {"action": act, "total": len(ids), "succeeded": ok_count,
            "failed": fail_count, "results": results}
