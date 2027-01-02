# -*- coding: utf-8 -*-
"""services.fmea —— PFMEA 本体知识库的事实表、覆盖合并与增删改查。

## 读模型：MES 基线 + 归档覆盖（按 ``fm_id``）

* ``mes_fmea_failure_mode``（MES 演示库，**只读**）提供初始 12 条基线；
* ``jac_pfmea_record``（归档库）是**可编辑事实源**：
  - 首次编辑某条 MES 记录时，把整行抄进归档表（``origin='mes'``），之后以归档
    行为准；
  - 手工新增（``origin='manual'``）与文档抽取确认（``origin='extract'``）也落
    这张表；
  - 归档行软删（``is_deleted=1``）会**遮蔽**同 ``fm_id`` 的 MES 行，读接口不再
    返回；
  - 同一 ``fm_id`` 允许保留多条软删历史行，但**最多一条活跃行**（GaussDB 用生成列
    ``active_fm_id`` 上的唯一索引、MySQL 用函数唯一索引保证）；软删后再次新增同
    ``fm_id`` 是合法的，旧历史行保持原样。

## 写模型

所有写操作都在一个归档事务里完成三件事：写事实表、写 ``jac_fmea_audit`` 审计、
写 ``jac_fmea_graph_sync`` outbox。图库同步由独立的 worker 消费 outbox，因此
Neo4j 不可用时 HTTP 写请求仍能成功（状态回执里带 ``graphSync='pending'``）。

## RPN

``rpn = S × O × D`` 由服务端统一计算，忽略客户端传入的 ``rpn``；响应里仍返回
``rpnCheck`` 供前端比对。
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from core.api_errors import bad_param, conflict, not_found
from core.cache import clear_all
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, nn, now, round_or_none

__all__ = [
    "DIMS",
    "ORIGINS",
    "EFFECT_TARGETS",
    "WRITE_ROLES",
    "list_records",
    "get_record",
    "deleted_ids",
    "meta",
    "stats",
    "create",
    "update",
    "delete",
    "restore",
    "history",
    "audit_event",
    "enqueue_graph_sync",
]

#: PFMEA 四维（与 services.knowledge.DIMS 保持一致）
DIMS = ("工况层", "运维层", "参数层", "硬件层")
ORIGINS = ("mes", "manual", "extract")
EFFECT_TARGETS = ("安全", "质量", "交付", "设备", "环境", "成本")

#: 允许写 PFMEA 的角色（X-Role 请求头；admin 始终允许）
WRITE_ROLES = frozenset({"admin", "quality", "process", "engineer"})

_RECORD_COLS = (
    "fm_id", "origin", "process_name", "equipment_id", "failure_mode",
    "failure_cause", "dim_category", "effect", "effect_target",
    "severity_s", "occurrence_o", "detection_d", "rpn",
    "detect_method", "control_measure", "history_freq",
    "source_doc_id", "source_chunk_id", "source_excerpt", "confidence",
    "is_deleted", "version", "created_by", "updated_by",
    "created_at", "updated_at", "deleted_by", "deleted_at",
)

_MES_COLS = (
    "fm_id, process_name, equipment_id, failure_mode, failure_cause, dim_category, "
    "effect, severity_s, occurrence_o, detection_d, rpn, detect_method, "
    "control_measure, history_freq"
)

_TEXT_LIMITS = {
    "process_name": 128,
    "equipment_id": 64,
    "failure_mode": 512,
    "failure_cause": 1000,
    "dim_category": 32,
    "effect": 512,
    "effect_target": 64,
    "detect_method": 512,
    "control_measure": 1000,
    "source_doc_id": 40,
    "source_excerpt": 4000,
}

#: 请求体字段别名 → 标准列名
_ALIASES: dict[str, tuple[str, ...]] = {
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
    "origin": ("origin",),
    "source_doc_id": ("source_doc_id", "sourceDocId"),
    "source_chunk_id": ("source_chunk_id", "sourceChunkId"),
    "source_excerpt": ("source_excerpt", "sourceExcerpt"),
    "confidence": ("confidence",),
}

_EDITABLE_COLS = (
    "process_name", "equipment_id", "failure_mode", "failure_cause",
    "dim_category", "effect", "effect_target", "severity_s", "occurrence_o",
    "detection_d", "detect_method", "control_measure", "history_freq",
    "origin", "source_doc_id", "source_chunk_id", "source_excerpt", "confidence",
)


def _s(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return _s(value).lower() in ("1", "true", "yes", "y", "on")


def _body_value(payload: dict[str, Any], col: str) -> tuple[bool, Any]:
    """从请求体按别名取值，返回 ``(是否出现, 值)``。"""
    for key in _ALIASES[col]:
        if key in payload:
            return True, payload.get(key)
    return False, None


def _now_s() -> str:
    return fmt_time(now())


def _iso(value: Any) -> str | None:
    text = fmt_time(value)
    return text or None


def _score(value: Any, label: str) -> int:
    if value is None or value == "":
        return 0
    try:
        n = int(value)
    except (TypeError, ValueError) as exc:
        raise bad_param(f"{label} 必须是 0–10 的整数", detail={"value": value}) from exc
    if n < 0 or n > 10:
        raise bad_param(f"{label} 必须在 0–10 之间", detail={"value": n})
    return n


def _text_field(col: str, value: Any) -> str:
    text = _s(value)
    limit = _TEXT_LIMITS.get(col, 512)
    if len(text) > limit:
        raise bad_param(f"{col} 长度不能超过 {limit} 个字符", detail={"length": len(text)})
    return text


def _normalize_fields(payload: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    """抽取并校验可编辑字段；``partial=True`` 时只返回请求体出现的字段。"""
    out: dict[str, Any] = {}
    for col in _EDITABLE_COLS:
        present, raw = _body_value(payload, col)
        if not present:
            if partial:
                continue
            out[col] = None
            continue
        if col in ("severity_s", "occurrence_o", "detection_d"):
            label = {"severity_s": "严重度 S", "occurrence_o": "发生度 O",
                     "detection_d": "探测度 D"}[col]
            out[col] = _score(raw, label)
        elif col == "history_freq":
            out[col] = max(0, _int(raw, 0))
        elif col in ("source_chunk_id",):
            out[col] = None if raw in (None, "") else _int(raw, 0)
        elif col == "confidence":
            if raw is None or raw == "":
                out[col] = None
            else:
                try:
                    val = float(raw)
                except (TypeError, ValueError) as exc:
                    raise bad_param("confidence 必须是 0–1 的小数") from exc
                out[col] = round(min(max(val, 0.0), 1.0), 4)
        elif col == "origin":
            origin = _s(raw).lower() or "manual"
            if origin not in ORIGINS:
                raise bad_param(f"未知 origin {origin}", detail={"known": list(ORIGINS)})
            out[col] = origin
        elif col == "dim_category":
            dim = _s(raw)
            if dim and dim not in DIMS:
                raise bad_param(f"未知四维分类 {dim}", detail={"known": list(DIMS)})
            out[col] = dim
        else:
            out[col] = _text_field(col, raw)
    if "origin" in out and not out["origin"]:
        out["origin"] = "manual"
    return out


def _rpn(s: int, o: int, d: int) -> int:
    return int(s) * int(o) * int(d)


def _public(raw: dict[str, Any], *, is_mes: bool = False) -> dict[str, Any]:
    """归一化为对外 DTO（兼容旧 ``/knowledge/package`` 的 fmea 字段）。"""
    s = _int(raw.get("severity_s"))
    o = _int(raw.get("occurrence_o"))
    d = _int(raw.get("detection_d"))
    rpn = _rpn(s, o, d)
    origin = _s(raw.get("origin")) or ("mes" if is_mes else "manual")
    history_raw = _int(raw.get("history_freq"), 0)
    conf = raw.get("confidence")
    return {
        # 旧字段（Knowledge.vue / knowledge.package 契约）
        "id": _s(raw.get("fm_id")),
        "process": _s(raw.get("process_name")),
        "equipment": _s(raw.get("equipment_id")),
        "mode": _s(raw.get("failure_mode")),
        "cause": _s(raw.get("failure_cause")),
        "dim": _s(raw.get("dim_category")),
        "effect": _s(raw.get("effect")),
        "s": s,
        "o": o,
        "d": d,
        "rpn": rpn,
        "rpnCheck": rpn,
        "detect": _s(raw.get("detect_method")),
        "control": _s(raw.get("control_measure")),
        "history": str(history_raw),
        # 新增字段（工作台 / 审计 / 来源）
        "fmId": _s(raw.get("fm_id")),
        "origin": origin,
        "processName": _s(raw.get("process_name")),
        "equipmentId": _s(raw.get("equipment_id")),
        "failureMode": _s(raw.get("failure_mode")),
        "failureCause": _s(raw.get("failure_cause")),
        "dimCategory": _s(raw.get("dim_category")),
        "effectTarget": _s(raw.get("effect_target")),
        "severityS": s,
        "occurrenceO": o,
        "detectionD": d,
        "detectMethod": _s(raw.get("detect_method")),
        "controlMeasure": _s(raw.get("control_measure")),
        "historyFreq": history_raw,
        "sourceDocId": _s(raw.get("source_doc_id")) or None,
        "sourceChunkId": raw.get("source_chunk_id"),
        "sourceExcerpt": _s(raw.get("source_excerpt")) or None,
        "confidence": round_or_none(conf, 4) if isinstance(conf, (int, float)) else None,
        "isDeleted": _bool(raw.get("is_deleted")),
        "version": _int(raw.get("version"), 1),
        "createdBy": _s(raw.get("created_by")) or None,
        "updatedBy": _s(raw.get("updated_by")) or None,
        "createdAt": _iso(raw.get("created_at")),
        "updatedAt": _iso(raw.get("updated_at")),
        "deletedBy": _s(raw.get("deleted_by")) or None,
        "deletedAt": _iso(raw.get("deleted_at")),
    }


# ============================================================
# 读：MES + 归档覆盖
# ============================================================
def _archive_rows(where: str = "", params: Iterable[Any] = ()) -> list[dict[str, Any]]:
    # 带上自增 id：同 fm_id 可能有多条软删历史行，必须按 id 倒序取最新。
    cols = ", ".join(("id",) + _RECORD_COLS)
    sql = f"SELECT {cols} FROM jac_pfmea_record"
    if where:
        sql += f" WHERE {where}"
    sql += " ORDER BY id DESC"
    try:
        return dao_base.query(sql, list(params) or None, limit=2000)
    except Exception:
        # 归档库未建表/不可用时退回 MES 只读基线，不让知识页 500
        return []


def _mes_baseline_row(fm_id: str) -> dict[str, Any] | None:
    for raw in _mes_rows():
        if _s(raw.get("fm_id")) == fm_id:
            out = dict(raw)
            out.update(origin="mes", is_deleted=0, version=0)
            return out
    return None


def _resolve_raw(fm_id: str) -> tuple[dict[str, Any] | None, bool]:
    """解析单条 ``fm_id`` 的当前状态，返回 ``(raw, archived)``。

    优先级：活跃归档行 > 最新软删归档行 > MES 基线。若存在软删归档行而没有活跃
    归档行，则返回最新软删行（而非 MES 基线），以保留“已删除”语义。
    """
    fm_id = _s(fm_id)
    if not fm_id:
        return None, False
    rows = _archive_rows("fm_id = %s", (fm_id,))
    if rows:
        for row in rows:
            if not _bool(row.get("is_deleted")):
                return row, True
        return rows[0], True
    baseline = _mes_baseline_row(fm_id)
    if baseline is not None:
        return baseline, False
    return None, False


def _door_baseline_path() -> Path:
    return Path(__file__).resolve().parent.parent / "conf" / "door_tightening_fmea.json"


def _mes_rows() -> list[dict[str, Any]]:
    """车门拧紧 PFMEA 基线（原涂装 MES 基线已由 conf/door_tightening_fmea.json 取代）。"""
    try:
        data = json.loads(_door_baseline_path().read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    rows: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        fm_id = _s(item.get("fm_id"))
        if not fm_id:
            continue
        row = dict(item)
        row["fm_id"] = fm_id
        rows.append(row)
    return sorted(rows, key=lambda x: _s(x.get("fm_id")))


def _merged_raw() -> list[dict[str, Any]]:
    """返回合并后的活跃原始行（已删行不返回；软删遮蔽同 fm_id 的 MES 基线）。"""
    archive = _archive_rows()
    active_by_id: dict[str, dict[str, Any]] = {}
    deleted_ids: set[str] = set()
    for row in archive:  # 已按 id DESC 排序，同 fm_id 取最新活跃行
        fm_id = _s(row.get("fm_id"))
        if not fm_id:
            continue
        if _bool(row.get("is_deleted")):
            deleted_ids.add(fm_id)
        elif fm_id not in active_by_id:
            active_by_id[fm_id] = row

    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in _mes_rows():
        fm_id = _s(raw.get("fm_id"))
        if not fm_id or fm_id in seen:
            continue
        seen.add(fm_id)
        over = active_by_id.get(fm_id)
        if over is not None:
            row = dict(raw)
            row.update({k: over.get(k) for k in _RECORD_COLS if k in over})
            row.setdefault("origin", "mes")
            merged.append(row)
        elif fm_id in deleted_ids:
            # 有软删历史且当前无活跃行：遮蔽 MES 基线
            continue
        else:
            row = dict(raw)
            row.update(
                origin="mes", is_deleted=0, version=1,
                created_by="mes", updated_by="mes",
                created_at=None, updated_at=None,
            )
            merged.append(row)

    for fm_id, row in active_by_id.items():
        if fm_id in seen:
            continue
        seen.add(fm_id)
        merged.append(dict(row))
    return merged


def list_records(
    *,
    dim: str | None = None,
    process: str | None = None,
    equipment: str | None = None,
    min_rpn: int | None = None,
    origin: str | None = None,
    keyword: str | None = None,
    order_by: str = "rpn",
    include_deleted: bool = False,
) -> list[dict[str, Any]]:
    """合并列表（已排序），供 ``/fmea/list`` 与 ``knowledge.fmea()`` 使用。"""
    merged_raw = _merged_raw()
    rows = [_public(r) for r in merged_raw]
    if include_deleted:
        # 每个「当前无活跃行」的 fm_id 只补最新一条软删历史，避免同 fm_id 重复
        active_ids = {_s(r.get("fm_id")) for r in merged_raw if _s(r.get("fm_id"))}
        seen_deleted: set[str] = set()
        for r in _archive_rows("is_deleted = %s", (1,)):
            fm_id = _s(r.get("fm_id"))
            if not fm_id or fm_id in active_ids or fm_id in seen_deleted:
                continue
            seen_deleted.add(fm_id)
            rows.append(_public(r))
    want_dim = _s(dim) or None
    if want_dim and want_dim not in DIMS:
        raise bad_param(f"未知四维分类 {want_dim}", detail={"known": list(DIMS)})
    want_process = _s(process) or None
    want_equipment = _s(equipment) or None
    want_origin = _s(origin) or None
    if want_origin and want_origin not in ORIGINS:
        raise bad_param(f"未知来源 {want_origin}", detail={"known": list(ORIGINS)})
    kw = _s(keyword).lower()
    out: list[dict[str, Any]] = []
    for item in rows:
        if want_dim and item["dim"] != want_dim:
            continue
        if want_process and want_process not in item["process"]:
            continue
        if want_equipment and item["equipment"] != want_equipment:
            continue
        if min_rpn is not None and item["rpn"] < int(min_rpn):
            continue
        if want_origin and item["origin"] != want_origin:
            continue
        if kw:
            hay = " ".join(
                str(item.get(k) or "")
                for k in ("id", "process", "equipment", "mode", "cause", "effect",
                          "detect", "control", "effectTarget")
            ).lower()
            if kw not in hay:
                continue
        out.append(item)

    key = _s(order_by).lower()
    if key in ("s", "o", "d"):
        out.sort(key=lambda x: (-int(x.get(key) or 0), x["id"]))
    elif key == "id":
        out.sort(key=lambda x: x["id"])
    elif key == "updated":
        out.sort(key=lambda x: (x.get("updatedAt") or x.get("createdAt") or "", x["id"]), reverse=True)
    else:
        out.sort(key=lambda x: (-int(x.get("rpn") or 0), x["id"]))
    return out


def deleted_ids() -> set[str]:
    """当前生效的已软删 ``fm_id`` 集合（有软删历史且无活跃行）。"""
    try:
        rows = _archive_rows()
    except Exception:
        return set()
    active: set[str] = set()
    deleted: set[str] = set()
    for row in rows:
        fm_id = _s(row.get("fm_id"))
        if not fm_id:
            continue
        if _bool(row.get("is_deleted")):
            deleted.add(fm_id)
        else:
            active.add(fm_id)
    return deleted - active


def _raw_by_id(fm_id: str) -> dict[str, Any] | None:
    return _resolve_raw(fm_id)[0]


def get_record(fm_id: str, *, include_deleted: bool = False) -> dict[str, Any]:
    raw = _raw_by_id(fm_id)
    if raw is None:
        raise not_found(f"失效模式 {fm_id} 不存在")
    if _bool(raw.get("is_deleted")) and not include_deleted:
        raise not_found(f"失效模式 {fm_id} 已删除")
    return _public(raw)


def meta() -> dict[str, Any]:
    """工作台元数据：可选四维、来源、影响对象、已有工序/设备、计数。"""
    rows = list_records()
    processes = sorted({r["process"] for r in rows if r["process"]})
    equipments = sorted({r["equipment"] for r in rows if r["equipment"]})
    by_dim = {d: sum(1 for r in rows if r["dim"] == d) for d in DIMS}
    by_origin = {o: sum(1 for r in rows if r["origin"] == o) for o in ORIGINS}
    return {
        "dims": list(DIMS),
        "origins": list(ORIGINS),
        "effectTargets": list(EFFECT_TARGETS),
        "processes": processes,
        "equipments": equipments,
        "total": len(rows),
        "byDim": by_dim,
        "byOrigin": by_origin,
        "deleted": len(deleted_ids()),
    }


def stats() -> dict[str, Any]:
    rows = list_records()
    total = len(rows)
    rpn_ge_200 = sum(1 for r in rows if r["rpn"] >= 200)
    avg_rpn = round(sum(r["rpn"] for r in rows) / total, 1) if total else 0.0
    return {
        "total": total,
        "highRisk": rpn_ge_200,
        "avgRpn": avg_rpn,
        "byDim": {d: sum(1 for r in rows if r["dim"] == d) for d in DIMS},
        "byOrigin": {o: sum(1 for r in rows if r["origin"] == o) for o in ORIGINS},
    }


# ============================================================
# 写：事务（事实表 + 审计 + 图同步 outbox）
# ============================================================
def _table_ready(conn: Any) -> None:
    """写前确认归档表存在（给 DB 未初始化的明确 503 提示）。"""
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM jac_pfmea_record LIMIT 1")
    except Exception as exc:  # noqa: BLE001
        raise _store_error(exc) from exc


def _store_error(exc: Exception) -> Exception:
    from core.api_errors import store_unavailable

    return store_unavailable(
        "归档库不可用，无法写入 PFMEA",
        detail=f"{type(exc).__name__}: {exc}",
    )


def _next_fm_id() -> str:
    used: set[str] = set()
    for row in _mes_rows():
        used.add(_s(row.get("fm_id")).upper())
    for row in _archive_rows():
        used.add(_s(row.get("fm_id")).upper())
    biggest = 0
    for fid in used:
        m = re.fullmatch(r"FM[-_]?(\d+)", fid)
        if m:
            biggest = max(biggest, int(m.group(1)))
    n = biggest + 1
    while f"FM-{n:03d}" in used:
        n += 1
    return f"FM-{n:03d}"


def _rid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _json(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, default=str)


def audit_event(
    *,
    entity_type: str,
    entity_id: str,
    action: str,
    before: Any = None,
    after: Any = None,
    actor: str = "system",
    role: str = "system",
    source: str = "api",
) -> str:
    """独立写一条审计（用于抽取任务/文档等非 PFMEA 实体的动作）。"""
    aid = _rid("aud")
    sql = (
        "INSERT INTO jac_fmea_audit "
        "(audit_id, entity_type, entity_id, action, before_json, after_json, "
        " actor, role, source, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
    )
    try:
        dao_base.execute(
            sql,
            (aid, entity_type, _s(entity_id), action, _json(before), _json(after),
             _s(actor) or "system", _s(role) or "system", source, _now_s()),
        )
    except Exception:  # noqa: BLE001 - 审计失败不应阻断主流程
        pass
    return aid


def enqueue_graph_sync(cur: Any, fm_id: str, op: str, now_s: str | None = None) -> None:
    """在调用方事务里写图同步 outbox（幂等 upsert）。"""
    ts = now_s or _now_s()
    cur.execute(
        "INSERT INTO jac_fmea_graph_sync "
        "(fm_id, desired_op, status, attempts, last_error, created_at, updated_at, synced_at) "
        "VALUES (%s, %s, 'pending', 0, NULL, %s, %s, NULL) "
        "ON DUPLICATE KEY UPDATE desired_op = VALUES(desired_op), status = 'pending', "
        "attempts = 0, last_error = NULL, updated_at = VALUES(updated_at), synced_at = NULL",
        (_s(fm_id), op, ts, ts),
    )


def _insert_audit_cur(
    cur: Any, *, entity_type: str, entity_id: str, action: str,
    before: Any, after: Any, actor: str, role: str, source: str, ts: str,
) -> None:
    cur.execute(
        "INSERT INTO jac_fmea_audit "
        "(audit_id, entity_type, entity_id, action, before_json, after_json, "
        " actor, role, source, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (_rid("aud"), entity_type, _s(entity_id), action, _json(before), _json(after),
         _s(actor) or "anonymous", _s(role) or "anonymous", source, ts),
    )


def _insert_record_cur(cur: Any, rec: dict[str, Any], ts: str) -> None:
    cols = list(_RECORD_COLS)
    sql = (
        f"INSERT INTO jac_pfmea_record ({', '.join(cols)}) "
        f"VALUES ({', '.join(['%s'] * len(cols))})"
    )
    cur.execute(sql, [rec.get(c) for c in cols])


def _update_record_cur(
    cur: Any, rec: dict[str, Any], ts: str, archive_id: int | None = None,
) -> None:
    update_cols = [
        "origin", "process_name", "equipment_id", "failure_mode", "failure_cause",
        "dim_category", "effect", "effect_target", "severity_s", "occurrence_o",
        "detection_d", "rpn", "detect_method", "control_measure", "history_freq",
        "source_doc_id", "source_chunk_id", "source_excerpt", "confidence",
        "is_deleted", "version", "updated_by", "updated_at", "deleted_by", "deleted_at",
    ]
    sets = ", ".join(f"{c} = %s" for c in update_cols)
    if archive_id:
        cur.execute(
            f"UPDATE jac_pfmea_record SET {sets} WHERE id = %s AND fm_id = %s",
            [rec.get(c) for c in update_cols] + [archive_id, rec["fm_id"]],
        )
    else:
        cur.execute(
            f"UPDATE jac_pfmea_record SET {sets} WHERE fm_id = %s AND is_deleted = 0",
            [rec.get(c) for c in update_cols] + [rec["fm_id"]],
        )


def _rec_from_public(item: dict[str, Any], *, is_new: bool, actor: str, ts: str) -> dict[str, Any]:
    """把 DTO/合并字段拼成归档表整行（兼容 snake_case 与 DTO 字段名）。"""
    s = int(item.get("severity_s", item.get("s", 0)) or 0)
    o = int(item.get("occurrence_o", item.get("o", 0)) or 0)
    d = int(item.get("detection_d", item.get("d", 0)) or 0)
    return {
        "fm_id": item["fm_id"],
        "origin": item["origin"],
        "process_name": item["process_name"],
        "equipment_id": item["equipment_id"],
        "failure_mode": item["failure_mode"],
        "failure_cause": item["failure_cause"],
        "dim_category": item["dim_category"],
        "effect": item["effect"],
        "effect_target": item["effect_target"],
        "severity_s": s,
        "occurrence_o": o,
        "detection_d": d,
        "rpn": _rpn(s, o, d),
        "detect_method": item["detect_method"],
        "control_measure": item["control_measure"],
        "history_freq": int(item["history_freq"]),
        "source_doc_id": item.get("source_doc_id"),
        "source_chunk_id": item.get("source_chunk_id"),
        "source_excerpt": item.get("source_excerpt"),
        "confidence": item.get("confidence"),
        "is_deleted": 1 if item.get("is_deleted") else 0,
        "version": 1 if is_new else int(item.get("version") or 1) + 1,
        "created_by": actor if is_new else (item.get("created_by") or actor),
        "updated_by": actor,
        "created_at": ts if is_new else (item.get("created_at") or ts),
        "updated_at": ts,
        "deleted_by": item.get("deleted_by"),
        "deleted_at": item.get("deleted_at"),
    }


def _existing_full(fm_id: str) -> dict[str, Any] | None:
    fm_id = _s(fm_id)
    raw, archived = _resolve_raw(fm_id)
    if raw is None:
        return None
    pub = _public(raw)
    pub["_archived"] = bool(archived)
    pub["_archive_id"] = _int(raw.get("id")) if archived else None
    if archived:
        pub["created_by"] = raw.get("created_by")
        pub["created_at"] = _iso(raw.get("created_at"))
        pub["is_deleted"] = _bool(raw.get("is_deleted"))
        pub["version"] = _int(raw.get("version"), 1)
        pub["source_doc_id"] = _s(raw.get("source_doc_id")) or None
        pub["source_chunk_id"] = raw.get("source_chunk_id")
        pub["source_excerpt"] = _s(raw.get("source_excerpt")) or None
        conf = raw.get("confidence")
        pub["confidence"] = float(conf) if isinstance(conf, (int, float)) else None
        pub["deleted_by"] = _s(raw.get("deleted_by")) or None
        pub["deleted_at"] = _iso(raw.get("deleted_at"))
        pub["origin"] = _s(raw.get("origin")) or pub["origin"]
    else:
        pub["created_by"] = "mes"
    return pub


def _public_to_cols(pub: dict[str, Any]) -> dict[str, Any]:
    return {
        "fm_id": pub["id"],
        "origin": pub["origin"],
        "process_name": pub["process"],
        "equipment_id": pub["equipment"],
        "failure_mode": pub["mode"],
        "failure_cause": pub["cause"],
        "dim_category": pub["dim"],
        "effect": pub["effect"],
        "effect_target": pub["effectTarget"],
        "severity_s": pub["s"],
        "occurrence_o": pub["o"],
        "detection_d": pub["d"],
        "detect_method": pub["detect"],
        "control_measure": pub["control"],
        "history_freq": pub["historyFreq"],
        "source_doc_id": pub.get("source_doc_id") if "source_doc_id" in pub else pub.get("sourceDocId"),
        "source_chunk_id": pub.get("source_chunk_id") if "source_chunk_id" in pub else pub.get("sourceChunkId"),
        "source_excerpt": pub.get("source_excerpt") if "source_excerpt" in pub else pub.get("sourceExcerpt"),
        "confidence": pub.get("confidence"),
        "is_deleted": bool(pub.get("is_deleted")),
        "version": int(pub.get("version") or 1),
        "created_by": pub.get("created_by"),
        "updated_by": pub.get("updated_by"),
        "created_at": pub.get("created_at"),
        "updated_at": pub.get("updated_at"),
        "deleted_by": pub.get("deleted_by"),
        "deleted_at": pub.get("deleted_at"),
    }


def _apply_payload(base: dict[str, Any], payload: dict[str, Any], *, partial: bool) -> dict[str, Any]:
    fields = _normalize_fields(payload, partial=partial)
    merged = dict(base)
    for key, value in fields.items():
        if key == "source_chunk_id":
            merged[key] = value
        elif key == "confidence":
            merged[key] = value
        elif key == "history_freq":
            merged[key] = value
        elif key == "origin":
            merged[key] = value or base.get("origin") or "manual"
        elif key in ("severity_s", "occurrence_o", "detection_d"):
            merged[key] = value
        else:
            merged[key] = value if value is not None else ""
    if partial:
        return merged
    # 全量创建补默认
    defaults = {
        "process_name": "", "equipment_id": "", "failure_mode": "",
        "failure_cause": "", "dim_category": "", "effect": "",
        "effect_target": "", "severity_s": 1, "occurrence_o": 1, "detection_d": 1,
        "detect_method": "", "control_measure": "", "history_freq": 0,
        "origin": "manual", "source_doc_id": None, "source_chunk_id": None,
        "source_excerpt": None, "confidence": None,
    }
    for k, v in defaults.items():
        if merged.get(k) is None:
            merged[k] = v
    return merged


def create(
    payload: dict[str, Any],
    *,
    actor: str = "anonymous",
    role: str = "anonymous",
    source: str = "api",
    origin_override: str | None = None,
) -> dict[str, Any]:
    """手工新增失效模式，返回详情 DTO。"""
    if not isinstance(payload, dict):
        raise bad_param("请求体必须是 JSON 对象")
    fields = _apply_payload({}, payload, partial=False)
    if not _s(fields.get("failure_mode")):
        raise bad_param("failure_mode（失效模式）不能为空")
    if origin_override:
        fields["origin"] = origin_override
    req_id = _s(payload.get("fm_id") or payload.get("fmId") or payload.get("id"))
    fm_id = req_id or _next_fm_id()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{2,48}", fm_id):
        raise bad_param("fm_id 只能包含字母、数字、下划线和连字符，长度 2–48")
    existing = _existing_full(fm_id)
    # 软删历史不算占用业务键：只有当前活跃行（或未遮蔽的 MES 基线）才冲突
    if existing is not None and not existing.get("is_deleted"):
        raise conflict(f"fm_id {fm_id} 已存在", detail={"fm_id": fm_id})

    ts = _now_s()
    rec = _rec_from_public({**fields, "fm_id": fm_id, "is_deleted": False}, is_new=True, actor=actor, ts=ts)
    after = _public(rec, is_mes=False)
    try:
        with dao_base.transaction() as cur:
            _insert_record_cur(cur, rec, ts)
            _insert_audit_cur(
                cur, entity_type="pfmea", entity_id=fm_id, action="create",
                before=None, after=after, actor=actor, role=role, source=source, ts=ts,
            )
            enqueue_graph_sync(cur, fm_id, "upsert", ts)
    except Exception as exc:  # noqa: BLE001
        if exc.__class__.__name__ == "ApiError":
            raise
        from core import db_driver  # noqa: PLC0415
        if db_driver.is_duplicate_key(exc):
            raise conflict(f"fm_id {fm_id} 已存在", detail={"fm_id": fm_id}) from exc
        raise _store_error(exc) from exc
    clear_all()
    return get_record(fm_id)


def update(
    fm_id: str,
    payload: dict[str, Any],
    *,
    actor: str = "anonymous",
    role: str = "anonymous",
    source: str = "api",
) -> dict[str, Any]:
    fm_id = _s(fm_id)
    if not isinstance(payload, dict):
        raise bad_param("请求体必须是 JSON 对象")
    existing = _existing_full(fm_id)
    if existing is None:
        raise not_found(f"失效模式 {fm_id} 不存在")
    if existing.get("is_deleted"):
        raise conflict(f"失效模式 {fm_id} 已删除，请先恢复", detail={"fm_id": fm_id})
    want_version = payload.get("version")
    if want_version is not None and _int(want_version, -1) != int(existing.get("version") or 1):
        raise conflict(
            f"失效模式 {fm_id} 已被他人更新（当前版本 {existing.get('version')}）",
            detail={"expected": want_version, "current": existing.get("version")},
        )

    base_cols = _public_to_cols(existing)
    merged = _apply_payload(base_cols, payload, partial=True)
    if not _s(merged.get("failure_mode")):
        raise bad_param("failure_mode（失效模式）不能为空")
    if "origin" in payload and not _s(payload.get("origin")):
        merged["origin"] = existing.get("origin") or "manual"
    before = get_record(fm_id)
    ts = _now_s()
    merged["fm_id"] = fm_id
    merged["is_deleted"] = False
    merged["deleted_by"] = None
    merged["deleted_at"] = None
    rec = _rec_from_public(merged, is_new=False, actor=actor, ts=ts)
    rec["created_by"] = existing.get("created_by") or "mes"
    rec["created_at"] = existing.get("created_at") or ts
    after = _public(rec)

    try:
        with dao_base.transaction() as cur:
            if existing.get("_archived"):
                _update_record_cur(cur, rec, ts, existing.get("_archive_id"))
            else:
                _insert_record_cur(cur, rec, ts)
            _insert_audit_cur(
                cur, entity_type="pfmea", entity_id=fm_id, action="update",
                before=before, after=after, actor=actor, role=role, source=source, ts=ts,
            )
            enqueue_graph_sync(cur, fm_id, "upsert", ts)
    except Exception as exc:  # noqa: BLE001
        from core import db_driver  # noqa: PLC0415
        if db_driver.is_duplicate_key(exc):
            raise conflict(f"fm_id {fm_id} 已被他人更新", detail={"fm_id": fm_id}) from exc
        raise _store_error(exc) from exc
    clear_all()
    return get_record(fm_id)


def delete(
    fm_id: str,
    *,
    actor: str = "anonymous",
    role: str = "anonymous",
    source: str = "api",
) -> dict[str, Any]:
    fm_id = _s(fm_id)
    existing = _existing_full(fm_id)
    if existing is None:
        raise not_found(f"失效模式 {fm_id} 不存在")
    if existing.get("is_deleted"):
        return {**get_record(fm_id, include_deleted=True), "deleted": True}
    before = get_record(fm_id)
    ts = _now_s()
    base_cols = _public_to_cols(existing)
    merged = _apply_payload(base_cols, {}, partial=True)
    merged["fm_id"] = fm_id
    merged["is_deleted"] = True
    merged["deleted_by"] = actor
    merged["deleted_at"] = ts
    rec = _rec_from_public(merged, is_new=False, actor=actor, ts=ts)
    rec["created_by"] = existing.get("created_by") or "mes"
    rec["created_at"] = existing.get("created_at") or ts
    after = _public(rec)

    try:
        with dao_base.transaction() as cur:
            if existing.get("_archived"):
                _update_record_cur(cur, rec, ts, existing.get("_archive_id"))
            else:
                _insert_record_cur(cur, rec, ts)
            _insert_audit_cur(
                cur, entity_type="pfmea", entity_id=fm_id, action="delete",
                before=before, after=after, actor=actor, role=role, source=source, ts=ts,
            )
            enqueue_graph_sync(cur, fm_id, "delete", ts)
    except Exception as exc:  # noqa: BLE001
        raise _store_error(exc) from exc
    clear_all()
    return {**get_record(fm_id, include_deleted=True), "deleted": True}


def restore(
    fm_id: str,
    *,
    actor: str = "anonymous",
    role: str = "anonymous",
    source: str = "api",
) -> dict[str, Any]:
    fm_id = _s(fm_id)
    existing = _existing_full(fm_id)
    if existing is None:
        raise not_found(f"失效模式 {fm_id} 不存在")
    if not existing.get("is_deleted"):
        # 当前已有活跃行：若还存在历史软删行，恢复会产生同 fm_id 两个活跃候选，冲突
        deleted_rows = _archive_rows("fm_id = %s AND is_deleted = %s", (fm_id, 1))
        if deleted_rows:
            raise conflict(
                f"fm_id {fm_id} 已有活跃记录，无法恢复历史删除行",
                detail={"fm_id": fm_id},
            )
        return {**get_record(fm_id), "restored": False}
    before = get_record(fm_id, include_deleted=True)
    ts = _now_s()
    base_cols = _public_to_cols(existing)
    merged = _apply_payload(base_cols, {}, partial=True)
    merged["fm_id"] = fm_id
    merged["is_deleted"] = False
    merged["deleted_by"] = None
    merged["deleted_at"] = None
    rec = _rec_from_public(merged, is_new=False, actor=actor, ts=ts)
    rec["created_by"] = existing.get("created_by") or "mes"
    rec["created_at"] = existing.get("created_at") or ts
    after = _public(rec)
    try:
        with dao_base.transaction() as cur:
            _update_record_cur(cur, rec, ts, existing.get("_archive_id"))
            _insert_audit_cur(
                cur, entity_type="pfmea", entity_id=fm_id, action="restore",
                before=before, after=after, actor=actor, role=role, source=source, ts=ts,
            )
            enqueue_graph_sync(cur, fm_id, "upsert", ts)
    except Exception as exc:  # noqa: BLE001
        if exc.__class__.__name__ == "ApiError":
            raise
        from core import db_driver  # noqa: PLC0415
        if db_driver.is_duplicate_key(exc):
            raise conflict(
                f"fm_id {fm_id} 已有活跃记录，无法恢复历史删除行",
                detail={"fm_id": fm_id},
            ) from exc
        raise _store_error(exc) from exc
    clear_all()
    return {**get_record(fm_id), "restored": True}


def history(fm_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
    """单条失效模式的审计时间线（新 → 旧）。"""
    fm_id = _s(fm_id)
    try:
        rows = dao_base.query(
            "SELECT audit_id, entity_type, entity_id, action, before_json, after_json, "
            "actor, role, source, created_at FROM jac_fmea_audit "
            "WHERE entity_type = %s AND entity_id = %s ORDER BY id DESC",
            ("pfmea", fm_id),
            limit=max(1, min(int(limit or 100), 500)),
        )
    except Exception:
        rows = []
    out: list[dict[str, Any]] = []
    for row in rows:
        out.append({
            "auditId": _s(row.get("audit_id")),
            "entityType": _s(row.get("entity_type")),
            "entityId": _s(row.get("entity_id")),
            "action": _s(row.get("action")),
            "before": dao_base.payload_of(row.get("before_json")),
            "after": dao_base.payload_of(row.get("after_json")),
            "actor": _s(row.get("actor")),
            "role": _s(row.get("role")),
            "source": _s(row.get("source")),
            "createdAt": _iso(row.get("created_at")),
        })
    return out
