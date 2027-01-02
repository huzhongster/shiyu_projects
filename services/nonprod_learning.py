# -*- coding: utf-8 -*-
"""services.nonprod_learning —— PF-01 非生产时段候选池（P1 纯影子模式）。

P1 只做三件事，**不做模型训练 / LLM 解释 / 自动屏蔽**：

1. 从已闭环的 ``误报 / non_production | maintenance`` 样本（warning.dispositions）、
   人工区域静默、结构化历史证据中提取候选非生产窗口；
2. 用可配置的特征加权打分输出置信度与**结构化证据**（特征名/取值/权重/贡献）；
3. 写入 ``jac_equipment_nonprod_window``（status=open）等待人工确认/驳回；
   确认后设备级窗口直接生效、区域级候选写入/关联 ``jac_area_silence``。

影子模式永远只生成候选，不修改健康分、不屏蔽告警；规则层（production_mask）
始终保持优先。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Mapping, Sequence

from core import audit_log
from core.api_errors import bad_param, conflict, not_found, role_denied
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, now
from services import production_mask as pm
from services import warning_common as wc

logger = logging.getLogger("jac_s800.nonprod_learning")

__all__ = [
    "list_candidates",
    "get_candidate",
    "build_candidates",
    "confirm_candidate",
    "reject_candidate",
    "process_once",
    "start_worker",
    "stop_worker",
]

_TABLE = "jac_equipment_nonprod_window"
_DEFAULT_MODEL_VERSION = "nonprod-shadow-v1"
_DEFAULT_WEIGHTS = {
    "reason_non_production": 0.35,
    "repeat_false_positive": 0.25,
    "manual_silence_overlap": 0.25,
    "out_of_shift_pattern": 0.15,
}
_REASON_MAP = {
    "non_production": "planned_stop",
    "maintenance": "maintenance",
    "planned_stop": "planned_stop",
    "line_stop": "line_stop",
    "model_change": "model_change",
    "other": "other",
}
_WORKER_LOCK = threading.RLock()
_WORKER_THREAD: threading.Thread | None = None
_STOP_EVENT = threading.Event()


def _s(value: Any) -> str:
    return wc.text(value)


def _cfg() -> dict[str, Any]:
    raw = pm.load_rules().get("learning")
    out = {
        "enabled": True,
        "lookback_days": 30,
        "min_confidence": 0.3,
        "model_version": _DEFAULT_MODEL_VERSION,
        "weights": dict(_DEFAULT_WEIGHTS),
    }
    if isinstance(raw, Mapping):
        out.update({k: v for k, v in raw.items() if k != "weights"})
        if isinstance(raw.get("weights"), Mapping):
            out["weights"] = {**_DEFAULT_WEIGHTS, **dict(raw["weights"])}
    return out


def _json_load(value: Any) -> Any:
    if value is None or value == "":
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _json_dump(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, default=str)


def _dt(value: Any) -> datetime | None:
    parsed = wc.parse_dt(value)
    if parsed is None:
        return None
    if isinstance(parsed, str):
        parsed = wc.parse_dt(parsed)
    return parsed


def _candidate_dto(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "scope": _s(row.get("scope")) or "device",
        "equipmentId": _s(row.get("equipment_id")) or None,
        "areaName": _s(row.get("area_name")) or None,
        "lineName": _s(row.get("line_name")) or None,
        "windowStartAt": fmt_time(row.get("window_start_at")),
        "windowEndAt": fmt_time(row.get("window_end_at")),
        "source": _s(row.get("source")) or "ai_candidate",
        "reasonCode": _s(row.get("reason_code")) or "non_production",
        "confidence": float(row.get("confidence")) if row.get("confidence") is not None else None,
        "features": _json_load(row.get("features_json")),
        "evidence": _json_load(row.get("evidence_json")),
        "status": _s(row.get("status")) or "open",
        "modelVersion": _s(row.get("model_version")) or None,
        "silenceId": row.get("silence_id"),
        "reviewedByUid": _s(row.get("reviewed_by_uid")) or None,
        "reviewedByName": _s(row.get("reviewed_by_name")) or None,
        "reviewedAt": fmt_time(row.get("reviewed_at")),
        "createdAt": fmt_time(row.get("created_at")),
        "updatedAt": fmt_time(row.get("updated_at")),
    }


def list_candidates(
    *,
    status: str = "open",
    equipment: str = "",
    days: int = 30,
    limit: int = 100,
) -> list[dict[str, Any]]:
    where: list[str] = []
    args: list[Any] = []
    st = _s(status).lower()
    if st and st != "all":
        if st not in ("open", "confirmed", "rejected", "expired", "revoked"):
            raise bad_param("status 不合法")
        where.append("status=%s")
        args.append(st)
    eq = _s(equipment)
    if eq:
        where.append("(equipment_id=%s OR area_name=%s OR line_name=%s)")
        args.extend([eq, eq, eq])
    if int(days or 0) > 0:
        cutoff = wc.parse_dt(now()) - timedelta(days=int(days))
        where.append("window_end_at >= %s")
        args.append(cutoff)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    sql = (
        "SELECT id, scope, equipment_id, area_name, line_name, window_start_at, window_end_at, "
        "source, reason_code, confidence, features_json, evidence_json, status, model_version, "
        "silence_id, reviewed_by_uid, reviewed_by_name, reviewed_at, created_at, updated_at "
        f"FROM {_TABLE}{clause} ORDER BY "
        "CASE status WHEN 'open' THEN 0 WHEN 'confirmed' THEN 1 WHEN 'rejected' THEN 2 ELSE 3 END, "
        "confidence DESC, window_start_at DESC"
    )
    rows = dao_base.query(sql, args, limit=max(1, min(int(limit or 100), 500)))
    return [_candidate_dto(r) for r in rows]


def get_candidate(candidate_id: int) -> dict[str, Any] | None:
    row = dao_base.query_one(
        "SELECT id, scope, equipment_id, area_name, line_name, window_start_at, window_end_at, "
        "source, reason_code, confidence, features_json, evidence_json, status, model_version, "
        "silence_id, reviewed_by_uid, reviewed_by_name, reviewed_at, created_at, updated_at "
        f"FROM {_TABLE} WHERE id=%s",
        [int(candidate_id)],
    )
    return _candidate_dto(row) if row else None


def _manual_silence_overlap(
    area_name: str, start: datetime, end: datetime,
) -> list[dict[str, Any]]:
    if not area_name:
        return []
    try:
        rows = dao_base.query(
            "SELECT id, area_name, start_at, end_at, reason_code, source "
            "FROM jac_area_silence WHERE domain='paint' AND area_name=%s "
            "AND status='active' AND start_at <= %s AND end_at >= %s",
            [area_name, end, start],
            limit=20,
        )
        return list(rows or [])
    except Exception:  # noqa: BLE001
        return []


def _calendar_nonprod_feature(
    equipment_id: str,
    area_name: str,
    start: datetime,
    end: datetime,
    calendar_eval: Callable[..., float] | None = None,
) -> float:
    if calendar_eval is not None:
        try:
            return max(0.0, min(1.0, float(calendar_eval(equipment_id, area_name, start, end))))
        except Exception:  # noqa: BLE001
            return 0.0
    if start.tzinfo is not None:
        start = start.replace(tzinfo=None)
    try:
        dev = {"uid": equipment_id, "area_name": area_name}
        view = pm.calendar_view(dev, start.date())
        if not view.get("known"):
            return 0.0
        start_ms = int(start.replace(tzinfo=pm.TZ).timestamp() * 1000)
        decision = pm.evaluate_timestamp(start_ms, dev, calendar=view)
        return 0.0 if decision.get("is_production") else 1.0
    except Exception:  # noqa: BLE001 - 日历不可用则特征为 0（保守）
        return 0.0


def _manual_nonprod_overlap(device: str, area: str, start: datetime) -> bool:
    """窗口起始日已被人工指定为非生产日时，不再生成重复候选。"""
    try:
        dev = {"uid": device, "area_name": area}
        view = pm.calendar_view(dev, start.date())
        if view.get("calendar_source") != "manual_override":
            return False
        ov = view.get("override") if isinstance(view.get("override"), Mapping) else {}
        return not bool(ov.get("productionDay"))
    except Exception:  # noqa: BLE001
        return False


def _score_candidate(
    *,
    reason_code: str,
    repeat_count: int,
    manual_silence_overlap: bool,
    out_of_shift: float,
    weights: Mapping[str, Any],
) -> tuple[float, list[dict[str, Any]]]:
    w = {**_DEFAULT_WEIGHTS, **(weights if isinstance(weights, Mapping) else {})}
    features: list[dict[str, Any]] = []

    def add(name: str, value: float, raw: Any, note: str) -> None:
        weight = float(w.get(name) or 0.0)
        features.append({
            "name": name,
            "value": round(float(value), 4),
            "raw": raw,
            "weight": weight,
            "contribution": round(float(value) * weight, 4),
            "note": note,
        })

    reason_score = 1.0 if _s(reason_code) in ("non_production", "maintenance") else 0.0
    add("reason_non_production", reason_score, _s(reason_code),
        "历史误报原因码为非生产/检修停机")
    repeat_score = min(1.0, max(0, int(repeat_count)) / 3.0)
    add("repeat_false_positive", repeat_score, int(repeat_count),
        "近窗口同设备/区域重复误报次数（3 次封顶）")
    silence_score = 1.0 if manual_silence_overlap else 0.0
    add("manual_silence_overlap", silence_score, bool(manual_silence_overlap),
        "与人工区域静默窗口重叠")
    shift_score = max(0.0, min(1.0, float(out_of_shift or 0.0)))
    add("out_of_shift_pattern", shift_score, round(shift_score, 4),
        "窗口落在非生产日历/非排产时段")
    total = sum(float(x["contribution"]) for x in features)
    confidence = round(max(0.0, min(1.0, total)), 4)
    return confidence, features


def build_candidates(
    *,
    days: int | None = None,
    limit: int = 1000,
    now_at: Any = None,
    dispositions: Sequence[Mapping[str, Any]] | None = None,
    calendar_eval: Callable[..., float] | None = None,
    query: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """扫描历史误报样本，生成影子候选（幂等，不改变任何告警/评分）。"""
    cfg = _cfg()
    if not bool(cfg.get("enabled", True)):
        return {"enabled": False, "scanned": 0, "created": 0, "skipped": 0, "errors": 0}
    lookback = int(days if days is not None else (cfg.get("lookback_days") or 30))
    cutoff = (wc.parse_dt(now_at) if now_at is not None else wc.parse_dt(now())) - timedelta(days=max(1, lookback))
    if dispositions is None:
        from services import warning as warning_service  # noqa: PLC0415

        dispositions = warning_service.list_dispositions(
            include_voided=False, limit=max(1, min(int(limit or 1000), 5000)),
        )
    items = [
        dict(d) for d in dispositions
        if _s(d.get("closeType")) == "误报"
        and _s(d.get("reasonCode")) in ("non_production", "maintenance")
        and (not d.get("isLegacy"))
    ]
    # 只保留 lookback 内样本（以窗口结束/发生时间为准）
    selected: list[dict[str, Any]] = []
    for item in items:
        stamp = _dt(item.get("windowEnd") or item.get("occurredAt") or item.get("closedAt"))
        if stamp is not None and stamp < cutoff:
            continue
        selected.append(item)
    counts: dict[str, int] = {}

    def _key_for(item: Mapping[str, Any]) -> tuple[str, str, str]:
        ev = item.get("evidence") if isinstance(item.get("evidence"), Mapping) else {}
        device = _s(item.get("deviceCode") or ev.get("equipment")
                    or ev.get("equipment_id") or ev.get("deviceCode"))
        area = _s(item.get("areaName") or ev.get("area") or ev.get("areaName"))
        scope = "device" if device else ("area" if area else "")
        return scope, device, area

    for item in selected:
        scope, device, area = _key_for(item)
        if not scope:
            continue
        key = f"{scope}:{device or area}"
        counts[key] = counts.get(key, 0) + 1

    q = query or dao_base.query
    created = skipped = errors = 0
    model_version = _s(cfg.get("model_version")) or _DEFAULT_MODEL_VERSION
    min_conf = float(cfg.get("min_confidence") or 0.0)
    weights = cfg.get("weights") or _DEFAULT_WEIGHTS
    for item in selected:
        scope, device, area = _key_for(item)
        if not scope:
            continue
        ev = item.get("evidence") if isinstance(item.get("evidence"), Mapping) else {}
        start = _dt(item.get("windowStart") or item.get("occurredAt"))
        end = _dt(item.get("windowEnd"))
        if start is None:
            skipped += 1
            continue
        if end is None or end <= start:
            end = start + timedelta(hours=1)
        if calendar_eval is None and _manual_nonprod_overlap(device, area, start):
            skipped += 1
            continue
        key = f"{scope}:{device or area}"
        repeat_count = counts.get(key, 1)
        silences = _manual_silence_overlap(area or _s(item.get("areaName")), start, end)
        out_shift = _calendar_nonprod_feature(
            device, area, start, end, calendar_eval=calendar_eval,
        )
        reason = _s(item.get("reasonCode"))
        confidence, features = _score_candidate(
            reason_code=reason,
            repeat_count=repeat_count,
            manual_silence_overlap=bool(silences),
            out_of_shift=out_shift,
            weights=weights,
        )
        if confidence < min_conf:
            skipped += 1
            continue
        line_name = pm.normalize_device(
            {"uid": device, "area_name": area}, rules=pm.load_rules(),
        ).get("line_name") or ""
        feature_blob = {
            "modelVersion": model_version,
            "items": features,
            "weights": {**_DEFAULT_WEIGHTS, **dict(weights)},
        }
        evidence_blob = {
            "ticketNo": item.get("ticketNo"),
            "alarmId": item.get("alarmId"),
            "reasonCode": reason,
            "note": item.get("note"),
            "closedBy": item.get("closedByName"),
            "closedAt": item.get("closedAt"),
            "manualSilenceIds": [s.get("id") for s in silences],
            "sourcePayload": ev,
        }
        try:
            exists = q(
                f"SELECT id FROM {_TABLE} WHERE scope=%s AND equipment_id=%s "
                "AND window_start_at=%s AND window_end_at=%s AND source='ai_candidate' LIMIT 1",
                [scope, device if scope == "device" else "", start, end],
            )
            if exists:
                skipped += 1
                continue
            dao_base.execute(
                "INSERT INTO jac_equipment_nonprod_window "
                "(scope, equipment_id, area_name, line_name, window_start_at, window_end_at, "
                " source, reason_code, confidence, features_json, evidence_json, status, "
                " model_version, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, 'ai_candidate', %s, %s, %s, %s, 'open', %s, %s, %s)",
                [
                    scope, device if scope == "device" else "", area, line_name,
                    start, end, reason, confidence,
                    _json_dump(feature_blob), _json_dump(evidence_blob),
                    model_version, wc.now_dt(), wc.now_dt(),
                ],
            )
            created += 1
        except Exception as exc:  # noqa: BLE001
            errors += 1
            logger.warning(
                "非生产候选写入失败（跳过）| ticket=%s err=%s: %s",
                item.get("ticketNo"), type(exc).__name__, exc,
            )
    return {
        "enabled": True,
        "scanned": len(selected),
        "created": created,
        "skipped": skipped,
        "errors": errors,
        "modelVersion": model_version,
        "shadowOnly": True,
    }


def _actor(value: Any) -> dict[str, Any]:
    return wc.actor_from_user(value)


def _need_review_perm(actor: Mapping[str, Any]) -> None:
    if not wc.has_perm(actor, "warning:silence"):
        raise role_denied(
            "当前账号无确认非生产窗口权限",
            detail={"required": "warning:silence", "role": actor.get("role") or "anonymous"},
        )


def confirm_candidate(
    candidate_id: int, actor: Any, *, request_id: str | None = None,
) -> dict[str, Any]:
    """人工确认候选：设备级窗口生效；区域级写入 jac_area_silence（source=ai_candidate）。"""
    actor_n = _actor(actor)
    _need_review_perm(actor_n)
    row = dao_base.query_one(
        "SELECT id, scope, equipment_id, area_name, line_name, window_start_at, window_end_at, "
        "source, reason_code, confidence, features_json, evidence_json, status, model_version, "
        "silence_id, reviewed_by_uid, reviewed_by_name, reviewed_at, created_at, updated_at "
        f"FROM {_TABLE} WHERE id=%s",
        [int(candidate_id)],
    )
    if not row:
        raise not_found(f"候选窗口 {candidate_id} 不存在")
    status = _s(row.get("status"))
    if status == "confirmed":
        return {**_candidate_dto(row), "idempotent": True}
    if status in ("rejected", "expired", "revoked"):
        raise conflict("候选窗口已被驳回/失效，不能确认", detail={"id": int(candidate_id), "status": status})
    now_dt = wc.now_dt()
    scope = _s(row.get("scope")) or "device"
    silence_id = row.get("silence_id")
    if scope == "area":
        area = _s(row.get("area_name"))
        if not area:
            raise bad_param("区域级候选缺少区域名，无法确认", detail={"field": "area_name"})
        from services import warning as warning_service  # noqa: PLC0415
        from services import warning_silence as silence_service  # noqa: PLC0415

        reason = _REASON_MAP.get(_s(row.get("reason_code")), "planned_stop")
        req_id = _s(request_id) or f"nonprod-candidate-confirm:{int(candidate_id)}"
        out = silence_service.create_silence(
            area, actor_n, request_id=req_id,
            start_at=row.get("window_start_at"), end_at=row.get("window_end_at"),
            reason_code=reason,
            note=f"AI 候选确认（#{int(candidate_id)}，置信度 {row.get('confidence')}）",
            suppress_open=True, source="ai_candidate",
        )
        silence_id = out.get("id")
    dao_base.execute(
        f"UPDATE {_TABLE} SET status='confirmed', silence_id=%s, "
        "reviewed_by_uid=%s, reviewed_by_name=%s, reviewed_at=%s, updated_at=%s "
        "WHERE id=%s AND status='open'",
        [silence_id, _s(actor_n.get("uid")) or None,
         wc.clip(actor_n.get("name"), 64) or None, now_dt, now_dt, int(candidate_id)],
    )
    updated = get_candidate(int(candidate_id)) or _candidate_dto(row)
    audit_log.emit(
        "equipment.nonprod_candidate.confirmed", actor=_s(actor_n.get("uid")),
        target=f"equipment_nonprod_window:{int(candidate_id)}",
        details={"operation": "confirm", "targetType": "equipment_nonprod_window",
                 "result": "confirmed", "changed": ["status"]},
    )
    return {**updated, "idempotent": False}


def reject_candidate(
    candidate_id: int, actor: Any, *, reason: str = "", request_id: str | None = None,
) -> dict[str, Any]:
    """人工驳回候选：保留结构化负样本，不生效、不屏蔽。"""
    actor_n = _actor(actor)
    _need_review_perm(actor_n)
    row = dao_base.query_one(
        "SELECT id, scope, equipment_id, area_name, line_name, window_start_at, window_end_at, "
        "source, reason_code, confidence, features_json, evidence_json, status, model_version, "
        "silence_id, reviewed_by_uid, reviewed_by_name, reviewed_at, created_at, updated_at "
        f"FROM {_TABLE} WHERE id=%s",
        [int(candidate_id)],
    )
    if not row:
        raise not_found(f"候选窗口 {candidate_id} 不存在")
    status = _s(row.get("status"))
    if status == "rejected":
        return {**_candidate_dto(row), "idempotent": True}
    if status == "confirmed":
        raise conflict("候选窗口已确认，不能驳回", detail={"id": int(candidate_id), "status": status})
    now_dt = wc.now_dt()
    evidence = _json_load(row.get("evidence_json")) or {}
    if isinstance(evidence, dict):
        evidence = {**evidence, "rejectReason": wc.clip(reason, 500) or None}
    dao_base.execute(
        f"UPDATE {_TABLE} SET status='rejected', evidence_json=%s, "
        "reviewed_by_uid=%s, reviewed_by_name=%s, reviewed_at=%s, updated_at=%s "
        "WHERE id=%s AND status='open'",
        [_json_dump(evidence), _s(actor_n.get("uid")) or None,
         wc.clip(actor_n.get("name"), 64) or None, now_dt, now_dt, int(candidate_id)],
    )
    updated = get_candidate(int(candidate_id)) or _candidate_dto(row)
    audit_log.emit(
        "equipment.nonprod_candidate.rejected", actor=_s(actor_n.get("uid")),
        target=f"equipment_nonprod_window:{int(candidate_id)}",
        details={"operation": "reject", "targetType": "equipment_nonprod_window",
                 "result": "rejected", "changed": ["status"]},
    )
    return {**updated, "idempotent": False}


def process_once(*, days: int | None = None) -> dict[str, Any]:
    return build_candidates(days=days)


def _worker_enabled() -> bool:
    if "pytest" in __import__("sys").modules:
        return False
    raw = os.environ.get("JAC_NONPROD_WORKER_ENABLED")
    if raw is not None:
        return raw.strip().lower() in ("1", "true", "yes", "on")
    return bool(_cfg().get("enabled", True))


def _worker_interval() -> float:
    try:
        return max(60.0, float(os.environ.get("JAC_NONPROD_WORKER_INTERVAL") or 1800))
    except (TypeError, ValueError):
        return 1800.0


def _worker_loop() -> None:
    interval = _worker_interval()
    logger.info("非生产候选影子扫描线程启动 | interval=%.1fs", interval)
    while not _STOP_EVENT.is_set():
        try:
            res = process_once()
            if res.get("created"):
                logger.info("非生产候选扫描完成 | %s", res)
        except Exception:  # noqa: BLE001
            logger.warning("非生产候选影子扫描异常（忽略）", exc_info=False)
        if _STOP_EVENT.wait(interval):
            break


def start_worker() -> dict[str, Any]:
    global _WORKER_THREAD
    if not _worker_enabled():
        return {"started": False, "reason": "disabled"}
    with _WORKER_LOCK:
        if _WORKER_THREAD is not None and _WORKER_THREAD.is_alive():
            return {"started": False, "reason": "already_running"}
        _STOP_EVENT.clear()
        _WORKER_THREAD = threading.Thread(
            target=_worker_loop, name="nonprod-shadow-candidates", daemon=True,
        )
        _WORKER_THREAD.start()
        return {"started": True, "interval": _worker_interval()}


def stop_worker() -> None:
    global _WORKER_THREAD
    _STOP_EVENT.set()
    with _WORKER_LOCK:
        thread, _WORKER_THREAD = _WORKER_THREAD, None
    if thread is not None and thread.is_alive():
        thread.join(timeout=2.0)
