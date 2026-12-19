# -*- coding: utf-8 -*-
"""协同整改闭环工作台：字段扩展、统计筛选、权限脱敏、存证与知识回流。"""
from __future__ import annotations

import uuid

import pytest

from core.api_errors import ApiError, ErrorCode
from dao import base as dao_base
import hashlib
from services import inspect as I
from services import kb_service, rectify as R


@pytest.fixture(scope="module")
def db():
    try:
        dao_base.scalar("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"归档库不可达：{type(exc).__name__}: {exc}")
    return dao_base


@pytest.fixture()
def cleanup(db):
    tickets: list[str] = []
    docs: list[str] = []

    def reg(rw: str, doc_id: str | None = None) -> str:
        if rw:
            tickets.append(rw)
        if doc_id:
            docs.append(doc_id)
        return rw

    yield reg
    from services import file_store  # noqa: PLC0415

    for rw in tickets:
        doc = db.scalar(
            "SELECT kb_doc_id FROM jac_rectify_ticket WHERE rw_no=%s", [rw], None)
        if doc:
            docs.append(str(doc))
        db.execute("DELETE FROM jac_rectify_event WHERE rw_no=%s", [rw])
        db.execute("DELETE FROM jac_evidence WHERE kind='rectify' AND ref_id=%s", [rw])
        db.execute("DELETE FROM jac_rectify_ticket WHERE rw_no=%s", [rw])
    for doc_id in sorted(set(docs)):
        try:
            row = db.query_one("SELECT file_id FROM jac_kb_document WHERE doc_id=%s", [doc_id])
            kb_service.delete_document(doc_id)
            if row and row.get("file_id"):
                file_store.delete_file(str(row["file_id"]))
        except Exception:  # noqa: BLE001
            pass
    from core.cache import clear_all  # noqa: PLC0415

    clear_all()


def test_fields_optimistic_lock_evidence_and_kb_writeback(db, cleanup):
    rw = cleanup(R.create(
        source="供应商",
        problem_desc=f"工作台字段回归 {uuid.uuid4().hex[:6]}",
        resp_dept="质量部",
        resp_person="张工",
        plan_finish="2026-12-31",
        link_type="supplier_alert",
        link_ref="2026-12-19-HW0001",
        supplier_code="HW0001",
        owner_type="供应商",
        d8_stage="D1",
        d8_due="2027-01-15",
        operator="回归",
    )["rw"])
    data = R.detail(rw)
    assert data["supplierCode"] == "HW0001"
    assert data["ownerType"] == "供应商"
    assert data["d8Stage"] == "D1" and data["d8Due"] == "2027-01-15"
    assert data["linkType"] == "supplier_alert" and data["linkRef"] == "2026-12-19-HW0001"
    assert data["dataSource"] == "platform"
    assert data["version"] == 1

    with pytest.raises(ApiError) as exc:
        R.update(rw, resp_person="李工", version=99)
    assert exc.value.code == ErrorCode.CONFLICT

    updated = R.update(
        rw, resp_person="李工", d8_stage="D2", d8_due="2027-02-01",
        version=data["version"], operator="回归",
    )
    assert updated["d8Stage"] == "D2" and updated["d8Due"] == "2027-02-01"
    assert updated["version"] == 2

    verdict = R.verify(rw, result="通过", metric="膜厚", before=41.0, after=46.0, operator="回归")
    assert verdict["passed"] is True
    assert verdict["verifyPassed"] is True
    assert verdict["verifiedAt"]

    closed = R.close(rw, actual_finish="2027-01-01", feedback_kb="是", operator="回归")
    assert closed["closed"] is True and closed["kb"] == "是"
    doc_id = str(closed.get("kbDocId") or "")
    assert doc_id
    cleanup(closed["rw"], doc_id)
    doc = db.query_one(
        "SELECT doc_id, category, parse_status, chunk_count FROM jac_kb_document WHERE doc_id=%s",
        [doc_id],
    )
    assert doc, "知识回流必须生成 jac_kb_document"
    assert doc["category"] == "整改案例"
    assert doc["parse_status"] == "chunked" and int(doc["chunk_count"] or 0) >= 1
    chunks = db.query("SELECT content FROM jac_kb_chunk WHERE doc_id=%s", [doc_id])
    assert chunks and "整改案例" in str(chunks[0].get("content") or "")
    actions = [e["action"] for e in closed["events"]]
    assert "closed" in actions and "kb_synced" in actions
    assert R.timeline(rw)[0]["action"] == "closed"

    with pytest.raises(ApiError) as exc:
        R.close(rw, feedback_kb="是", operator="回归")
    assert exc.value.code == ErrorCode.CONFLICT


def test_stats_filters_and_supplier_scope(db, cleanup):
    dept = f"TEST-{uuid.uuid4().hex[:6]}"
    open_rw = cleanup(R.create(
        source="供应商",
        problem_desc=f"供应商待办 {uuid.uuid4().hex[:5]}",
        resp_dept=dept,
        resp_person="赵工",
        plan_finish="2020-01-01",
        supplier_code="HW0002",
        owner_type="供应商",
        d8_stage="D3",
        link_type="supplier_alert",
        link_ref="ALT-1",
        operator="回归",
    )["rw"])
    closed_rw = cleanup(R.create(
        source="缺陷",
        problem_desc=f"内部已闭环 {uuid.uuid4().hex[:5]}",
        resp_dept=dept,
        resp_person="钱工",
        plan_finish="2026-12-31",
        operator="回归",
    )["rw"])
    R.feedback(closed_rw, measure="调整夹具", actual_finish="2026-12-01", operator="回归")
    R.verify(closed_rw, result="通过", before=1.0, after=1.2, operator="回归")
    R.close(closed_rw, actual_finish="2026-12-02", feedback_kb="否", operator="回归")

    st = R.stats(days=0, dept=dept)
    assert st["total"] == 2 and st["closed"] == 1 and st["open"] == 1, st
    assert st["overdue"] == 1
    assert st["overdueByDept"].get(dept) == 1
    assert st["byDataSource"].get("platform") == 2
    assert st["closeRate"] == 50.0 and st["passed"] is False and st["target"] == 95.0
    assert st["onTimeRate"] == 100.0
    assert st["avgCycleDays"] is not None

    items, total = R.listing(dept=dept, data_source="platform", page=1, page_size=10)
    assert total == 2 and len(items) == 2
    overdue_items, overdue_total = R.listing(dept=dept, overdue=True)
    assert overdue_total == 1 and overdue_items[0]["rw"] == open_rw
    d8_items, d8_total = R.listing(dept=dept, d8_stage="D3", owner_type="供应商")
    assert d8_total == 1 and d8_items[0]["supplierCode"] == "HW0002"
    link_items, link_total = R.listing(dept=dept, link_type="supplier_alert")
    assert link_total == 1 and link_items[0]["linkRef"] == "ALT-1"

    sup_items, sup_total = R.listing(dept=dept, role="supplier")
    assert sup_total == 1 and sup_items[0]["rw"] == open_rw
    assert sup_items[0]["person"] != "赵工"
    assert "*" in sup_items[0]["person"]
    sup_stats = R.stats(days=0, dept=dept, role="supplier")
    assert sup_stats["total"] == 1
    with pytest.raises(ApiError) as exc:
        R.detail(closed_rw, role="supplier")
    assert exc.value.code == ErrorCode.NOT_FOUND
    internal = R.detail(closed_rw)
    assert internal["person"] == "钱工"


def test_rectify_overdue_alarm_dispatch_links_existing_ticket(db, cleanup):
    rw = cleanup(R.create(
        problem_desc=f"整改超期自循环回归 {uuid.uuid4().hex[:6]}",
        resp_dept="质量部",
        operator="回归",
    )["rw"])
    alarm_id = f"ALM-TEST-RECT-{uuid.uuid4().hex[:8].upper()}"
    fp = hashlib.sha1(alarm_id.encode()).hexdigest()
    db.execute(
        "INSERT INTO jac_alarm_event "
        "(alarm_id, fingerprint, kind, level, source, subject, title, detail, status, occur_count) "
        "VALUES (%s,%s,'rectify','红灯','整改超期',%s,'整改超期（回归）','仅测试', '待处理', 1)",
        [alarm_id, fp, rw],
    )
    before = int(db.scalar("SELECT COUNT(*) FROM jac_rectify_ticket", None, 0) or 0)
    try:
        out = I.dispatch_alarm(alarm_id, operator="回归", dept="质量部")
        assert out["rwNo"] == rw, "整改超期告警派单必须回链原工单"
        after = int(db.scalar("SELECT COUNT(*) FROM jac_rectify_ticket", None, 0) or 0)
        assert after == before, "不得创建自循环的新整改工单"
        assert I.get_alarm(alarm_id)["status"] == I.STATUS_DISPATCHED
    finally:
        db.execute("DELETE FROM jac_alarm_event WHERE alarm_id=%s", [alarm_id])
