# -*- coding: utf-8 -*-
"""services.rectify —— 协同整改闭环工单服务（/api/v1/rectify）。

数据源与边界
------------
* ``mes_rectify_order``：MES 历史工单（只读，绝不修改）；
* ``jac_rectify_ticket``：平台运行期工单（可写；对 MES 同号工单采用
  copy-on-write 覆盖，归档行优先）；
* ``jac_rectify_event``：工单动作时间线（created/assigned/feedback/verified/
  kb_synced/closed/updated）；
* ``jac_evidence``：关闭/修改后由路由层调用 ``services.evidence.auto_submit``
  自动登记存证台账；
* ``jac_kb_document`` / ``jac_kb_chunk``：关闭时若 ``feedback_kb=是``，生成
  真实「整改案例」知识库文档并分片，供知识库检索复用。

返回字段保持向后兼容：rw/source/problem/dept/person/create/measure/plan/actual/
status/verify/kb/closed/overdue，并追加 linkType/linkRef/threadId/supplierCode/
ownerType/d8Stage/d8Due/dataSource/verifyPassed/verifiedAt/kbDocId/version 等字段。
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta
from typing import Any

from core.api_errors import bad_param, conflict, not_found, store_unavailable
from core.cache import clear_all, ttl_cache
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, normalize_page, now
from skills._shared import jac_db

__all__ = [
    "listing",
    "stats",
    "detail",
    "insert_linked_tx",
    "create",
    "update",
    "feedback",
    "verify",
    "close",
    "timeline",
    "evidence_summary",
    "STATUSES",
    "SOURCES",
]

STATUSES = ("待处理", "进行中", "已闭环")
#: 兼容历史表/派单来源，但可写状态只允许 STATUSES（既有测试/前端契约）。
LEGACY_STATUS_MAP = {"待分派": "待处理", "待验证": "进行中", "已挂起": "进行中"}
SOURCES = ("SPC判异", "缺陷", "预测维护", "供应商", "IQC", "巡检", "设备", "整改超期")
D8_STAGES = tuple(f"D{i}" for i in range(1, 9))
OWNER_TYPES = ("内部", "供应商")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "待处理": ("进行中", "已闭环"),
    "进行中": ("待处理", "已闭环"),
    "已闭环": (),
}

_ARCHIVE_COLS = (
    "rw_no, source, problem_desc, resp_dept, resp_person, create_time, measure, "
    "plan_finish, actual_finish, status, verify_result, feedback_kb, link_type, "
    "link_ref, thread_id, supplier_code, owner_type, d8_stage, d8_due, "
    "verify_passed, verified_at, verified_by, kb_doc_id, updated_by, version, updated_at"
)
_MES_COLS = (
    "rw_no, source, problem_desc, resp_dept, resp_person, create_time, measure, "
    "plan_finish, actual_finish, status, verify_result, feedback_kb, "
    "supplier_code, owner_type, d8_stage, d8_due"
)
_MAX_ROWS = 500
_CLOSE_TARGET = 95.0


def _text(value: Any) -> str:
    """任意单元格 → 去空白字符串；日期类型统一转字符串。"""
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return fmt_time(value)
    return str(value).strip()


def _clip(value: Any, limit: int) -> str:
    return _text(value)[:limit]


def _date(value: Any) -> str | None:
    text = fmt_time(value)
    return text[:10] if text else None


def _parse_day(value: Any) -> date | None:
    text = _date(value)
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _day(value: str | None) -> str | None:
    """``YYYY-MM-DD`` → ``YYYY-MM-DD 00:00:00``；非真实日历日期 400。"""
    text = _text(value)
    if not text:
        return None
    raw = text[:10]
    try:
        parsed = date.fromisoformat(raw)
    except ValueError as exc:
        raise bad_param(
            f"日期格式应为真实日期 YYYY-MM-DD：{text}",
            hint="如 2026-11-20",
            detail={"field": "plan_finish / actual_finish / d8_due"},
        ) from exc
    return f"{parsed.isoformat()} 00:00:00"


def _date_only(value: str | None) -> str | None:
    full = _day(value)
    return full[:10] if full else None


def _today() -> str:
    return fmt_time(now())[:10]


def _canon_status(status: Any) -> str:
    raw = _text(status)
    return LEGACY_STATUS_MAP.get(raw, raw)


def _check_status(status: str | None) -> str | None:
    want = _text(status) or None
    if want and want not in STATUSES:
        raise bad_param(
            f"未知工单状态 {want}",
            hint=f"可选 {(' / '.join(STATUSES))}",
            detail={"known": list(STATUSES)},
        )
    return want


def _check_d8_stage(value: str | None) -> str | None:
    stage = _text(value).upper() or None
    if stage and stage not in D8_STAGES:
        raise bad_param(
            f"未知 8D 阶段 {stage}",
            hint="可选 D1–D8",
            detail={"known": list(D8_STAGES), "field": "d8_stage"},
        )
    return stage


def _check_owner_type(value: str | None) -> str | None:
    owner = _text(value) or None
    if owner and owner not in OWNER_TYPES:
        raise bad_param("owner_type 只能是 内部 / 供应商", detail={"field": "owner_type"})
    return owner


def _check_link_type(value: str | None) -> str | None:
    link = _text(value).lower() or None
    allowed = {"alarm", "spc", "trace", "equipment", "supplier_alert", "rectify", "inspection", "thread"}
    if link and link not in allowed:
        raise bad_param(f"未知关联类型 {link}", detail={"known": sorted(allowed), "field": "link_type"})
    return link


def _mask_person(value: Any) -> str:
    text = _text(value)
    if not text:
        return ""
    if len(text) <= 1:
        return "**"
    return text[0] + "*" * min(4, max(1, len(text) - 1))


def _evidence_summary(rw_no: str) -> dict[str, Any] | None:
    """读取该工单在 jac_evidence 的最新存证状态（缺失/不可用时返回 None）。"""
    try:
        row = dao_base.query_one(
            "SELECT status, mode, data_id, chained_at, verified_at, verify_result "
            "FROM jac_evidence WHERE kind='rectify' AND ref_id=%s",
            [_text(rw_no)],
        )
    except Exception:  # noqa: BLE001
        return None
    if not row:
        return None
    return {
        "status": _text(row.get("status")) or None,
        "mode": _text(row.get("mode")) or None,
        "dataId": _text(row.get("data_id")) or None,
        "updatedAt": fmt_time(row.get("chained_at")) or fmt_time(row.get("verified_at")),
        "verifyResult": _text(row.get("verify_result")) or None,
    }


def _attach_evidence(items: list[dict[str, Any]]) -> None:
    """给当页列表批量补充存证摘要，避免 N+1 查询。"""
    ids = [x.get("rw") for x in items if x.get("rw")]
    if not ids:
        return
    placeholders = ",".join(["%s"] * len(ids))
    try:
        rows = dao_base.query(
            f"SELECT ref_id, status, mode, data_id, chained_at, verified_at "
            f"FROM jac_evidence WHERE kind='rectify' AND ref_id IN ({placeholders})",
            [str(x) for x in ids],
        )
    except Exception:  # noqa: BLE001
        return
    by_ref = {str(r.get("ref_id") or "").upper(): r for r in rows}
    for item in items:
        row = by_ref.get(str(item.get("rw") or "").upper())
        if not row:
            continue
        item["evidence"] = {
            "status": _text(row.get("status")) or None,
            "mode": _text(row.get("mode")) or None,
            "dataId": _text(row.get("data_id")) or None,
            "updatedAt": fmt_time(row.get("chained_at")) or fmt_time(row.get("verified_at")),
        }



def _source_info(link_type: str | None, link_ref: str | None) -> dict[str, Any] | None:
    if not link_type and not link_ref:
        return None
    return {"type": link_type or "", "ref": link_ref or ""}


def _row(raw: dict[str, Any], *, data_source: str = "platform") -> dict[str, Any]:
    """数据库行 → API DTO；兼容旧 12 字段并追加闭环字段。"""
    raw_status = _text(raw.get("status"))
    status = _canon_status(raw_status)
    kb = _text(raw.get("feedback_kb"))
    supplier = _text(raw.get("supplier_code")) or None
    owner = _text(raw.get("owner_type")) or ("供应商" if supplier else "内部")
    plan = _date(raw.get("plan_finish"))
    verify_passed_raw = raw.get("verify_passed")
    try:
        verify_passed = None if verify_passed_raw is None else bool(int(verify_passed_raw))
    except (TypeError, ValueError):
        verify_passed = bool(verify_passed_raw) if verify_passed_raw is not None else None
    return {
        "rw": _text(raw.get("rw_no")),
        "source": _text(raw.get("source")),
        "problem": _text(raw.get("problem_desc")),
        "dept": _text(raw.get("resp_dept")),
        "person": _text(raw.get("resp_person")),
        "create": fmt_time(raw.get("create_time")),
        "measure": _text(raw.get("measure")),
        "plan": plan,
        "actual": _date(raw.get("actual_finish")),
        "status": status,
        "statusRaw": raw_status if raw_status and raw_status != status else status,
        "verify": _text(raw.get("verify_result")) or None,
        "kb": kb if kb in ("是", "否") else "否",
        "closed": status == "已闭环",
        "overdue": bool(
            status != "已闭环"
            and plan
            and plan < _today()
        ),
        # 新增闭环字段（保持旧字段兼容）
        "linkType": _text(raw.get("link_type")) or None,
        "linkRef": _text(raw.get("link_ref")) or None,
        "threadId": _text(raw.get("thread_id")) or None,
        "supplierCode": supplier,
        "ownerType": owner,
        "d8Stage": _text(raw.get("d8_stage")) or None,
        "d8Due": _date(raw.get("d8_due")),
        "dataSource": data_source,
        "updatedAt": fmt_time(raw.get("updated_at")) or None,
        "verifyPassed": verify_passed,
        "verifiedAt": fmt_time(raw.get("verified_at")) or None,
        "verifiedBy": _text(raw.get("verified_by")) or None,
        "kbDocId": _text(raw.get("kb_doc_id")) or None,
        "version": int(raw.get("version") or 1),
    }


@ttl_cache(60, name="services.rectify.rows")
def _rows() -> list[dict[str, Any]]:
    """归档表覆盖 MES 表；返回带 dataSource 标识的合并列表。"""
    archive_raw: list[dict[str, Any]] = []
    try:
        archive_raw = jac_db.query(
            f"SELECT {_ARCHIVE_COLS} FROM jac_paint_agent.jac_rectify_ticket",
            limit=_MAX_ROWS,
        )
    except Exception:  # noqa: BLE001 - 归档库不可用时退回 MES 只读视图
        archive_raw = []
    mes_raw = jac_db.query(f"SELECT {_MES_COLS} FROM mes_rectify_order", limit=_MAX_ROWS)
    mes_keys = {_text(r.get("rw_no")).upper() for r in mes_raw}
    archive_keys = {_text(r.get("rw_no")).upper() for r in archive_raw}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in archive_raw:
        item = _row(raw, data_source="overlay" if _text(raw.get("rw_no")).upper() in mes_keys else "platform")
        key = item["rw"].upper()
        if key and key not in seen:
            seen.add(key)
            out.append(item)
    for raw in mes_raw:
        key = _text(raw.get("rw_no")).upper()
        if key and key not in archive_keys and key not in seen:
            seen.add(key)
            out.append(_row(raw, data_source="mes"))
    out.sort(key=lambda x: (x["create"] or "", x["rw"]), reverse=True)
    return out


def truncated() -> bool:
    return len(_rows()) >= _MAX_ROWS


def _in_scope(item: dict[str, Any], role: str | None) -> bool:
    if _text(role).lower() != "supplier":
        return True
    return item.get("source") == "供应商"


def _mask_for_role(item: dict[str, Any], role: str | None) -> dict[str, Any]:
    if _text(role).lower() != "supplier":
        return item
    copied = dict(item)
    copied["person"] = _mask_person(copied.get("person"))
    if copied.get("verifiedBy"):
        copied["verifiedBy"] = _mask_person(copied.get("verifiedBy"))
    copied["supplierScoped"] = True
    return copied


def listing(
    *,
    status: str | None = None,
    source: str | None = None,
    dept: str | None = None,
    person: str | None = None,
    kb: str | None = None,
    start: str | None = None,
    end: str | None = None,
    keyword: str | None = None,
    data_source: str | None = None,
    supplier_code: str | None = None,
    owner_type: str | None = None,
    d8_stage: str | None = None,
    link_type: str | None = None,
    overdue: bool | None = None,
    page: int = 1,
    page_size: int = 50,
    role: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """工单列表（``GET /api/v1/rectify/list``），返回 ``(当页 items, total)``。"""
    page_no, size = normalize_page(page, page_size)
    want_status = _text(status) or None
    if want_status and want_status in ("overdue", "超期"):
        want_status = None
        overdue = True
    if want_status:
        want_status = _canon_status(want_status)
        if want_status not in STATUSES:
            raise bad_param(f"未知工单状态 {want_status}", detail={"known": list(STATUSES)})
    want_source = _text(source) or None
    want_dept = _text(dept) or None
    want_person = _text(person) or None
    want_kb = _text(kb) or None
    want_ds = _text(data_source) or None
    want_supplier = _text(supplier_code) or None
    want_owner = _text(owner_type) or None
    want_d8 = _text(d8_stage).upper() or None
    want_link = _text(link_type) or None
    lo = _date(start)
    hi = _date(end)
    words = _text(keyword).lower()

    def keep(x: dict[str, Any]) -> bool:
        if not _in_scope(x, role):
            return False
        create = (x["create"] or "")[:10]
        if want_status and x["status"] != want_status:
            return False
        if overdue is True and not x["overdue"]:
            return False
        if overdue is False and x["overdue"]:
            return False
        if want_source and x["source"] != want_source:
            return False
        if want_dept and x["dept"] != want_dept:
            return False
        if want_person and x["person"] != want_person:
            return False
        if want_kb and x["kb"] != want_kb:
            return False
        if want_ds and x["dataSource"] != want_ds:
            return False
        if want_supplier and (x.get("supplierCode") or "") != want_supplier:
            return False
        if want_owner and (x.get("ownerType") or "") != want_owner:
            return False
        if want_d8 and (x.get("d8Stage") or "").upper() != want_d8:
            return False
        if want_link and (x.get("linkType") or "") != want_link:
            return False
        if lo and create < lo:
            return False
        if hi and create > hi:
            return False
        if words and words not in " ".join(
            str(x.get(k) or "") for k in
            ("rw", "problem", "measure", "dept", "person", "verify", "supplierCode", "linkRef", "d8Stage")
        ).lower():
            return False
        return True

    filtered = [_mask_for_role(x, role) for x in _rows() if keep(x)]
    total = len(filtered)
    begin = (page_no - 1) * size
    page_items = [dict(x) for x in filtered[begin: begin + size]]
    _attach_evidence(page_items)
    return page_items, total


def _close_target() -> float:
    raw = os.environ.get("JAC_RECTIFY_CLOSE_TARGET", "").strip()
    try:
        target = float(raw) if raw else _CLOSE_TARGET
    except ValueError:
        target = _CLOSE_TARGET
    return min(100.0, max(0.0, target))


def stats(
    *,
    days: int = 0,
    start: str | None = None,
    end: str | None = None,
    source: str | None = None,
    dept: str | None = None,
    status: str | None = None,
    kb: str | None = None,
    data_source: str | None = None,
    role: str | None = None,
) -> dict[str, Any]:
    """工单统计（``GET /api/v1/rectify/stats``）。"""
    items = [x for x in _rows() if _in_scope(x, role)]
    if start:
        items = [x for x in items if (x["create"] or "")[:10] >= _date(start)[:10]]
    elif days and int(days) > 0:
        floor = (date.fromisoformat(_today()) - timedelta(days=int(days) - 1)).isoformat()
        items = [x for x in items if (x["create"] or "")[:10] >= floor]
    if end:
        items = [x for x in items if (x["create"] or "")[:10] <= _date(end)[:10]]
    if source:
        items = [x for x in items if x["source"] == source]
    if dept:
        items = [x for x in items if x["dept"] == dept]
    if status:
        want = _canon_status(status)
        if want not in STATUSES:
            raise bad_param(f"未知工单状态 {want}", detail={"known": list(STATUSES)})
        items = [x for x in items if x["status"] == want]
    if kb:
        items = [x for x in items if x["kb"] == kb]
    if data_source:
        items = [x for x in items if x["dataSource"] == data_source]

    by_status = {s: sum(1 for x in items if x["status"] == s) for s in STATUSES}
    by_source: dict[str, int] = {}
    by_dept: dict[str, int] = {}
    by_data_source: dict[str, int] = {}
    overdue_by_dept: dict[str, int] = {}
    for x in items:
        by_source[x["source"]] = by_source.get(x["source"], 0) + 1
        by_dept[x["dept"]] = by_dept.get(x["dept"], 0) + 1
        by_data_source[x["dataSource"]] = by_data_source.get(x["dataSource"], 0) + 1
        if x["overdue"]:
            overdue_by_dept[x["dept"]] = overdue_by_dept.get(x["dept"], 0) + 1
    closed_items = [x for x in items if x["closed"]]
    closed = len(closed_items)
    cycle_days: list[int] = []
    on_time = 0
    for x in closed_items:
        c = _parse_day(x.get("create"))
        a = _parse_day(x.get("actual"))
        p = _parse_day(x.get("plan"))
        if c and a:
            cycle_days.append(max(0, (a - c).days))
        if a and p and a <= p:
            on_time += 1
    close_rate = round(100.0 * closed / len(items), 1) if items else 0.0
    target = _close_target()
    kb_all = sum(1 for x in items if x["kb"] == "是")
    kb_closed = sum(1 for x in closed_items if x["kb"] == "是")
    return {
        "total": len(items),
        "closed": closed,
        "open": len(items) - closed,
        "overdue": sum(1 for x in items if x["overdue"]),
        "kb": kb_all,
        "byStatus": by_status,
        "bySource": by_source,
        "byDept": by_dept,
        "byDataSource": by_data_source,
        "overdueByDept": overdue_by_dept,
        "closeRate": close_rate,
        "target": target,
        "passed": bool(items) and close_rate >= target,
        "avgCycleDays": round(sum(cycle_days) / len(cycle_days), 1) if cycle_days else None,
        "onTimeRate": round(100.0 * on_time / closed, 1) if closed else None,
        "kbRate": round(100.0 * kb_closed / closed, 1) if closed else None,
        "kbRateAll": round(100.0 * kb_all / len(items), 1) if items else None,
        "truncated": truncated(),
        "filters": {
            "days": int(days or 0), "start": start, "end": end, "source": source,
            "dept": dept, "status": status, "kb": kb, "dataSource": data_source,
        },
        "generatedAt": fmt_time(now()),
    }


def timeline(rw_no: str, *, mask: bool = False) -> list[dict[str, Any]]:
    """工单动作时间线（``jac_rectify_event``，新→旧）。"""
    try:
        rows = dao_base.query(
            "SELECT at, action, actor, note, payload FROM jac_rectify_event "
            "WHERE rw_no = %s ORDER BY at DESC, id DESC",
            [_text(rw_no)],
            limit=200,
        )
    except Exception:  # noqa: BLE001 - 历史 MES 单/事件表不可用时不阻断详情
        return []
    return [
        {
            "at": fmt_time(r.get("at")),
            "action": _text(r.get("action")),
            "actor": _mask_person(r.get("actor")) if mask else _text(r.get("actor")),
            "note": _text(r.get("note")),
            "payload": dao_base.payload_of(r.get("payload"), None),
        }
        for r in rows
    ]


def detail(rw_no: str, *, role: str | None = None) -> dict[str, Any]:
    """单工单详情（含时间线、存证摘要、知识回流文档号）。"""
    key = _text(rw_no).upper()
    hit = next((x for x in _rows() if x["rw"].upper() == key), None)
    if hit is None or not _in_scope(hit, role):
        raise not_found(f"工单 {rw_no} 不存在", hint="工单号形如 RW001")
    item = _mask_for_role(hit, role)
    is_supplier_role = _text(role).lower() == "supplier"
    return {
        **item,
        "events": timeline(item["rw"], mask=is_supplier_role),
        "evidence": _evidence_summary(item["rw"]),
        "sourceInfo": _source_info(item.get("linkType"), item.get("linkRef")),
        "generatedAt": fmt_time(now()),
    }


# ============================================================
# 写操作
# ============================================================
def _log_event(
    rw_no: str,
    action: str,
    actor: str | None,
    note: str | None = None,
    payload: Any = None,
) -> None:
    dao_base.execute(
        "INSERT INTO jac_rectify_event (rw_no, at, action, actor, note, payload) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        [
            rw_no, fmt_time(now()), action[:16], _clip(actor, 64) or "系统",
            _clip(note, 1000) or None,
            json.dumps(payload, ensure_ascii=False, default=str) if payload else None,
        ],
    )


def _archive_row(rw_no: str) -> dict[str, Any] | None:
    return dao_base.query_one(
        "SELECT * FROM jac_rectify_ticket WHERE rw_no = %s", [_text(rw_no)]
    )


def _writable(hit: dict[str, Any]) -> dict[str, Any]:
    """确保工单在归档库有可写行；MES 历史单首次操作复制覆盖并保留全部元数据。"""
    row = _archive_row(hit["rw"])
    if row is not None:
        return row
    plan = hit.get("plan")
    actual = hit.get("actual")
    dao_base.upsert(
        "jac_rectify_ticket",
        {
            "rw_no": hit["rw"],
            "source": hit["source"] or "缺陷",
            "problem_desc": _clip(hit["problem"], 1024),
            "resp_dept": _clip(hit["dept"], 64),
            "resp_person": _clip(hit["person"], 64),
            "create_time": hit["create"] or fmt_time(now()),
            "measure": _clip(hit["measure"], 1024) or None,
            "plan_finish": f"{plan} 00:00:00" if plan else None,
            "actual_finish": f"{actual} 00:00:00" if actual else None,
            "status": _canon_status(hit["status"]) or "待处理",
            "verify_result": _clip(hit["verify"], 512) or None,
            "feedback_kb": hit["kb"],
            "link_type": hit.get("linkType") or "rectify",
            "link_ref": hit.get("linkRef") or hit["rw"],
            "thread_id": hit.get("threadId") or None,
            "supplier_code": hit.get("supplierCode") or None,
            "owner_type": hit.get("ownerType") or ("供应商" if hit.get("supplierCode") else "内部"),
            "d8_stage": hit.get("d8Stage") or None,
            "d8_due": hit.get("d8Due") or None,
            "verify_passed": 1 if hit.get("verifyPassed") is True else (0 if hit.get("verifyPassed") is False else None),
            "verified_at": hit.get("verifiedAt") or None,
            "verified_by": hit.get("verifiedBy") or None,
            "kb_doc_id": hit.get("kbDocId") or None,
            "updated_by": None,
            "version": int(hit.get("version") or 1),
        },
    )
    row = _archive_row(hit["rw"])
    if row is None:  # pragma: no cover
        raise conflict(f"工单 {hit['rw']} 无法在归档库建立可写行")
    return row


def _require(rw_no: str) -> dict[str, Any]:
    key = _text(rw_no).upper()
    hit = next((x for x in _rows() if x["rw"].upper() == key), None)
    if hit is None:
        raise not_found(f"工单 {rw_no} 不存在", hint="工单号形如 RW001")
    return hit


def _next_rw_no() -> str:
    nums = [int(m.group(1)) for x in _rows() if (m := re.fullmatch(r"RW(\d+)", x["rw"]))]
    return f"RW{max(nums, default=0) + 1:03d}"


def _is_dup(exc: Exception) -> bool:
    try:
        from core import db_driver
        return bool(db_driver.is_duplicate_key(exc))
    except Exception:  # noqa: BLE001
        text = str(exc).lower()
        return "uk_rw_no" in text or "duplicate" in text


def insert_linked_tx(
    cur,
    rw_no: str,
    *,
    source: str = "预测维护",
    problem_desc: str,
    resp_dept: str | None = None,
    resp_person: str | None = None,
    measure: str | None = None,
    plan_finish: str | None = None,
    link_type: str | None = None,
    link_ref: str | None = None,
    operator: str | None = None,
) -> str:
    """事务内幂等创建关联整改工单（供预警工单派单复用）。

    与 :func:`create` 的区别：工单号由调用方确定性给出，重试不会撞出第二张单；
    使用调用方的事务游标，保证“派单成功 + 回写 rw_no + 写流水”同事务提交。
    """
    rw = _clip(rw_no, 32)
    if not rw:
        raise bad_param("关联整改工单号不能为空", detail={"field": "rw_no"})
    cur.execute("SELECT rw_no FROM jac_rectify_ticket WHERE rw_no=%s", (rw,))
    if cur.fetchone():
        return rw
    problem = _text(problem_desc)
    if not problem:
        raise bad_param("问题描述不能为空", detail={"field": "problem_desc"})
    src = _text(source) or "预测维护"
    if src not in SOURCES:
        src = "预测维护"
    plan = _day(plan_finish)
    link = _check_link_type(link_type)
    dept = _clip(resp_dept, 64)
    person = _clip(resp_person, 64)
    values = {
        "rw_no": rw,
        "source": src,
        "problem_desc": problem[:1024],
        "resp_dept": dept,
        "resp_person": person,
        "create_time": fmt_time(now()),
        "measure": _clip(measure, 1024) or None,
        "plan_finish": plan,
        "status": "进行中" if person else "待处理",
        "feedback_kb": "否",
        "link_type": link,
        "link_ref": _clip(link_ref, 64) or None,
        "owner_type": "内部",
        "updated_by": _clip(operator, 64) or None,
        "version": 1,
    }
    cols = list(values)
    cur.execute(
        f"INSERT INTO jac_rectify_ticket ({', '.join(cols)}) "
        f"VALUES ({', '.join(['%s'] * len(cols))})",
        tuple(values[k] for k in cols),
    )
    cur.execute(
        "INSERT INTO jac_rectify_event (rw_no, at, action, actor, note, payload) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (
            rw, fmt_time(now()), "created", _clip(operator, 64) or "系统",
            f"由预警工单派单生成：{problem[:120]}",
            json.dumps({"source": src, "linkType": link,
                        "linkRef": values["link_ref"]}, ensure_ascii=False),
        ),
    )
    return rw


def create(
    *,
    source: str = "缺陷",
    problem_desc: str,
    resp_dept: str | None = None,
    resp_person: str | None = None,
    measure: str | None = None,
    plan_finish: str | None = None,
    link_type: str | None = None,
    link_ref: str | None = None,
    thread_id: str | None = None,
    operator: str | None = None,
    supplier_code: str | None = None,
    owner_type: str | None = None,
    d8_stage: str | None = None,
    d8_due: str | None = None,
) -> dict[str, Any]:
    """新建整改工单（``POST /api/v1/rectify``）。"""
    problem = _text(problem_desc)
    if not problem:
        raise bad_param("问题描述不能为空", hint="problem_desc 是必填")
    src = _text(source) or "缺陷"
    if src not in SOURCES:
        raise bad_param(f"未知来源 {src}", hint=f"可选 {(' / '.join(SOURCES))}", detail={"known": list(SOURCES)})
    plan = _day(plan_finish)
    supplier = _clip(supplier_code, 32) or None
    owner = _check_owner_type(owner_type) or ("供应商" if supplier else "内部")
    stage = _check_d8_stage(d8_stage)
    due = _date_only(d8_due)
    link = _check_link_type(link_type)
    payload = {
        "source": src,
        "problem_desc": problem[:1024],
        "resp_dept": _clip(resp_dept, 64),
        "resp_person": _clip(resp_person, 64),
        "measure": _clip(measure, 1024) or None,
        "plan_finish": plan,
        "create_time": fmt_time(now()),
        "status": "进行中" if _clip(resp_person, 64) else "待处理",
        "feedback_kb": "否",
        "link_type": link,
        "link_ref": _clip(link_ref, 64) or None,
        "thread_id": _clip(thread_id, 64) or None,
        "supplier_code": supplier,
        "owner_type": owner,
        "d8_stage": stage,
        "d8_due": due,
        "verify_passed": None,
        "kb_doc_id": None,
        "updated_by": _clip(operator, 64) or None,
        "version": 1,
    }
    last_err: Exception | None = None
    for _ in range(5):
        rw_no = _next_rw_no()
        row = {"rw_no": rw_no, **payload}
        try:
            dao_base.execute(
                "INSERT INTO jac_rectify_ticket "
                f"({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))})",
                [row[k] for k in row],
            )
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if not _is_dup(exc):
                raise
            clear_all()
            continue
        _log_event(
            rw_no, "created", operator, f"新建工单：{problem[:80]}",
            {"source": src, "link_type": link, "link_ref": payload["link_ref"],
             "supplier_code": supplier, "owner_type": owner},
        )
        clear_all()
        return detail(rw_no)
    raise conflict(f"工单号分配失败（连续撞号）：{last_err}")


def update(
    rw_no: str,
    *,
    resp_dept: str | None = None,
    resp_person: str | None = None,
    measure: str | None = None,
    plan_finish: str | None = None,
    status: str | None = None,
    operator: str | None = None,
    note: str | None = None,
    supplier_code: str | None = None,
    owner_type: str | None = None,
    d8_stage: str | None = None,
    d8_due: str | None = None,
    version: int | None = None,
) -> dict[str, Any]:
    """分派 / 改期 / 改措施 / 改状态 / 8D 阶段更新（``PATCH /api/v1/rectify/{rw_no}``）。"""
    hit = _require(rw_no)
    row = _writable(hit)
    current_version = int(row.get("version") or 1)
    if version is not None and int(version) != current_version:
        raise conflict(
            f"工单 {hit['rw']} 已被其他操作更新，请刷新后重试",
            detail={"expectedVersion": current_version, "version": int(version)},
        )
    # 由预警工单派生的整改单：责任人/部门以预警工单为准，不接受整改页直接改。
    linked = dao_base.query_one(
        "SELECT ticket_no, assignee_name, assignee_dept FROM jac_warning_ticket "
        "WHERE rw_no=%s", [hit["rw"]]
    )
    if not linked:
        linked = dao_base.query_one(
            "SELECT ticket_no, assignee_name, assignee_dept FROM jac_tightening_warning_ticket "
            "WHERE rw_no=%s", [hit["rw"]]
        )
    if linked:
        if resp_person and _clip(resp_person, 64) != _text(row.get("resp_person")):
            raise conflict(
                "关联整改单的负责人由预警工单转派维护，请在预警工单中操作",
                detail={"ticketNo": linked.get("ticket_no")},
            )
        if resp_dept and _clip(resp_dept, 64) != _text(row.get("resp_dept")):
            raise conflict(
                "关联整改单的责任部门由预警工单主责人带出，请在预警工单中操作",
                detail={"ticketNo": linked.get("ticket_no")},
            )
    current_status = _canon_status(row.get("status")) or "待处理"
    want_status = _check_status(status)
    if current_status == "已闭环" and want_status not in (None, "已闭环"):
        raise conflict(
            f"工单 {hit['rw']} 已闭环，不能再修改状态",
            hint="终态不允许回退，需要重开请新建工单",
            detail={"status": current_status},
        )
    if want_status is None and current_status == "待处理" and _clip(resp_person, 64):
        want_status = "进行中"
    if want_status:
        if want_status != current_status and want_status not in TRANSITIONS.get(current_status, ()):
            raise conflict(
                f"非法状态流转 {current_status} → {want_status}",
                hint=f"{current_status} 只能流转到 {(' / '.join(TRANSITIONS.get(current_status, ()))) or '（终态）'}",
                detail={"from": current_status, "to": want_status},
            )

    sets: list[str] = []
    args: list[Any] = []
    changed: dict[str, Any] = {}
    field_values: list[tuple[str, Any]] = [
        ("resp_dept", _clip(resp_dept, 64)),
        ("resp_person", _clip(resp_person, 64)),
        ("measure", _clip(measure, 1024)),
        ("plan_finish", _day(plan_finish)),
        ("status", want_status),
        ("supplier_code", _clip(supplier_code, 32)),
        ("owner_type", _check_owner_type(owner_type)),
        ("d8_stage", _check_d8_stage(d8_stage)),
        ("d8_due", _date_only(d8_due)),
    ]
    for col, value in field_values:
        if value is None or value == "":
            continue
        old = _text(row.get(col))
        if col == "status":
            old = _canon_status(old)
        if old == str(value):
            continue
        sets.append(f"{col} = %s")
        args.append(value)
        changed[col] = {"from": old or None, "to": value}
    if not sets:
        return detail(hit["rw"])
    sets.extend(["version = version + 1", "updated_by = %s"])
    args.append(_clip(operator, 64) or None)
    args.extend([row["id"], current_version])
    affected = dao_base.execute(
        f"UPDATE jac_rectify_ticket SET {', '.join(sets)} WHERE id = %s AND version = %s",
        args,
    )
    if not affected:
        raise conflict(f"工单 {hit['rw']} 已被其他操作更新，请刷新后重试")
    touched = set(changed) - {"status"}
    action = "assigned" if touched and touched <= {"resp_dept", "resp_person"} else "updated"
    if changed.get("status", {}).get("to") == "已闭环":
        action = "closed"
    _log_event(hit["rw"], action, operator, _clip(note, 1000) or "更新：" + "、".join(changed), changed)
    clear_all()
    return detail(hit["rw"])


def feedback(
    rw_no: str,
    *,
    measure: str,
    actual_finish: str | None = None,
    operator: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """整改反馈（``POST /api/v1/rectify/{rw_no}/feedback``）→ 进行中。"""
    hit = _require(rw_no)
    row = _writable(hit)
    if _canon_status(row.get("status")) == "已闭环":
        raise conflict(f"工单 {hit['rw']} 已闭环，不能再提交反馈")
    text = _clip(measure, 1024)
    if not text:
        raise bad_param("整改措施不能为空", hint="measure 是必填")
    actual = _day(actual_finish) or fmt_time(now())
    dao_base.execute(
        "UPDATE jac_rectify_ticket SET measure = %s, actual_finish = %s, status = %s, "
        "updated_by = %s, version = version + 1 WHERE id = %s",
        [text, actual, "进行中", _clip(operator, 64) or None, row["id"]],
    )
    _log_event(hit["rw"], "feedback", operator, _clip(note, 1000) or text,
               {"actual_finish": actual})
    clear_all()
    return detail(hit["rw"])


def verify(
    rw_no: str,
    *,
    result: str = "通过",
    metric: str | None = None,
    before: float | None = None,
    after: float | None = None,
    verify_result: str | None = None,
    operator: str | None = None,
) -> dict[str, Any]:
    """效果验证（``POST /api/v1/rectify/{rw_no}/verify``），结论由数据计算。"""
    hit = _require(rw_no)
    row = _writable(hit)
    if _canon_status(row.get("status")) == "已闭环":
        raise conflict(f"工单 {hit['rw']} 已闭环，不能再修改验证结果")
    verdict = _text(result) or "通过"
    if verdict not in ("通过", "不通过"):
        raise bad_param(f"验证结论只能是 通过 / 不通过：{verdict}", detail={"field": "result"})
    passed = verdict == "通过"
    if passed and before is not None and after is not None and after < before:
        passed = False
    summary = _clip(verify_result, 512) or (
        f"{_clip(metric, 64) or '验证指标'} {before if before is not None else '—'} → "
        f"{after if after is not None else '—'}（{'通过' if passed else '不通过'}）"
    )[:512]
    ts = fmt_time(now())
    dao_base.execute(
        "UPDATE jac_rectify_ticket SET verify_result = %s, verify_passed = %s, "
        "verified_at = %s, verified_by = %s, updated_by = %s, version = version + 1 "
        "WHERE id = %s",
        [summary, 1 if passed else 0, ts, _clip(operator, 64) or None,
         _clip(operator, 64) or None, row["id"]],
    )
    _log_event(hit["rw"], "verified", operator, summary,
               {"metric": metric, "before": before, "after": after, "passed": passed})
    clear_all()
    return {**detail(hit["rw"]), "passed": passed}


def _kb_case_markdown(hit: dict[str, Any], row: dict[str, Any], *,
                      actual: str, verify_text: str | None, operator: str | None) -> str:
    rw = hit["rw"]
    lines = [
        f"# 整改案例 {rw}：{hit.get('problem') or '整改闭环案例'}"[:120],
        "",
        f"- 工单号：{rw}",
        f"- 来源：{hit.get('source') or '—'}",
        f"- 数据来源：{hit.get('dataSource') or 'platform'}",
        f"- 责任部门：{hit.get('dept') or '—'}",
        f"- 供应商：{hit.get('supplierCode') or '—'}",
        f"- 责任类型：{hit.get('ownerType') or '内部'}",
        f"- 8D 阶段：{hit.get('d8Stage') or '—'}",
        f"- 创建时间：{hit.get('create') or '—'}",
        f"- 实际完成：{actual[:10] if actual else '—'}",
        f"- 关闭人：{operator or '系统'}",
        "",
        "## 问题描述",
        hit.get("problem") or "—",
        "",
        "## 整改措施",
        _text(row.get("measure")) or hit.get("measure") or "—",
        "",
        "## 效果验证",
        verify_text or "未记录验证结论",
        "",
        "## 闭环结论",
        f"工单 {rw} 已闭环，验证结果已记录并回流本知识库案例。",
        "",
    ]
    return "\n".join(lines)


def _sync_kb_case(hit: dict[str, Any], row: dict[str, Any], *,
                  actual: str, verify_text: str | None, operator: str | None) -> str:
    """把闭环工单写成真实「整改案例」知识库文档（BLOB 文件 + 分片）。"""
    from services import file_store, kb_service  # noqa: PLC0415

    content = _kb_case_markdown(hit, row, actual=actual, verify_text=verify_text, operator=operator)
    meta = file_store.store_bytes(
        content.encode("utf-8"), purpose="kb", filename=f"rectify-{hit['rw']}.md",
    )
    file_id = _text(meta.get("file_id"))
    doc_id = ""
    try:
        doc = kb_service.ingest(
            meta, title=f"[整改案例] {hit['rw']} {hit.get('problem') or ''}"[:255],
            category="整改案例", version="v1", operator=operator or "系统",
        )
        doc_id = _text(doc.get("docId"))
        if doc_id and _text(doc.get("parseStatus")) != "chunked":
            kb_service.chunk_document(doc_id)
    except Exception as exc:  # noqa: BLE001
        if file_id:
            try:
                file_store.delete_file(file_id)
            except Exception:  # noqa: BLE001
                pass
        if isinstance(exc, Exception) and hasattr(exc, "message"):
            raise
        raise store_unavailable("整改案例回流知识库失败，请稍后重试",
                                detail={"rw": hit["rw"], "error": type(exc).__name__}) from exc
    if not doc_id:
        raise store_unavailable("整改案例回流知识库失败：未返回文档编号", detail={"rw": hit["rw"]})
    return doc_id


def close(
    rw_no: str,
    *,
    actual_finish: str | None = None,
    verify_result: str | None = None,
    feedback_kb: str = "是",
    operator: str | None = None,
) -> dict[str, Any]:
    """关闭工单（``POST /api/v1/rectify/{rw_no}/close``），必要时真实回流知识库。"""
    hit = _require(rw_no)
    row = _writable(hit)
    if _canon_status(row.get("status")) == "已闭环":
        raise conflict(f"工单 {hit['rw']} 已闭环，不能重复关闭")
    kb = _text(feedback_kb) or "是"
    if kb not in ("是", "否"):
        raise bad_param(f"feedback_kb 只能是 是 / 否：{kb}", detail={"field": "feedback_kb"})
    existing_actual = _date(row.get("actual_finish"))
    actual = _day(actual_finish) or (f"{existing_actual} 00:00:00" if existing_actual else fmt_time(now()))
    verify_text = _clip(verify_result, 512) or _text(row.get("verify_result")) or None
    existing_kb_doc = _text(row.get("kb_doc_id"))
    kb_doc_id = existing_kb_doc or None
    created_kb_doc = ""
    if kb == "是" and not kb_doc_id:
        created_kb_doc = _sync_kb_case(
            hit, row, actual=actual, verify_text=verify_text, operator=operator,
        )
        kb_doc_id = created_kb_doc
    try:
        dao_base.execute(
            "UPDATE jac_rectify_ticket SET status = %s, actual_finish = %s, "
            "feedback_kb = %s, verify_result = COALESCE(%s, verify_result), kb_doc_id = %s, "
            "updated_by = %s, version = version + 1 WHERE id = %s AND version = %s",
            ["已闭环", actual, kb, verify_text, kb_doc_id, _clip(operator, 64) or None,
             row["id"], int(row.get("version") or 1)],
        )
    except Exception:
        if created_kb_doc:
            try:
                from services import kb_service  # noqa: PLC0415
                kb_service.delete_document(created_kb_doc)
            except Exception:  # noqa: BLE001
                pass
        raise
    if kb_doc_id:
        _log_event(hit["rw"], "kb_synced", operator, f"整改案例已回流知识库：{kb_doc_id}",
                   {"kbDocId": kb_doc_id})
    _log_event(
        hit["rw"], "closed", operator, verify_text or "工单闭环",
        {"actual_finish": actual, "feedback_kb": kb, "kbDocId": kb_doc_id},
    )
    clear_all()
    return detail(hit["rw"])
