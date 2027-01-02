# -*- coding: utf-8 -*-
"""全量供应商画像：过程/交付/整改/变更索赔四维实时明细离线单测。"""
from __future__ import annotations

import copy
import csv
import io
import json

import pytest

from core.api_errors import ApiError, ErrorCode
from services import supplier_profile_detail as detail
from services import supplier_profile_metrics as metrics

SUPPLIER = "HW0005"
SUPPLIER_NAME = "上海保隆汽车科技（安徽）有限公司"


def _process_params():
    return [
        {"id": 1001, "supplier_code": SUPPLIER, "supplier_name": SUPPLIER_NAME,
         "supplier_id": 500, "bom_code": "B1", "bom_name": "产品一",
         "process_param_no": "PP-001", "check_date": "2026-12-03", "status": "1"},
        {"id": 1002, "supplier_code": "OTHER", "supplier_name": "其他供应商",
         "supplier_id": 901, "bom_code": "B9", "bom_name": "其他",
         "process_param_no": "PP-009", "check_date": "2026-12-03", "status": "1"},
    ]


def _detail_row(rid, item, value, lo, hi, *, pid=1001, conclusion=""):
    return {
        "id": rid, "process_param_id": pid, "check_item_type": "计量",
        "check_item_name": item, "check_unit": "mm", "lower_limit": lo,
        "upper_limit": hi, "standard_value": (lo + hi) / 2 if lo is not None and hi is not None else None,
        "detect_value": value, "check_conclusion": conclusion,
        "deleted": 0, "created_time": "2026-12-03 09:00:00",
    }


def _process_details():
    rows = []
    rid = 2001
    # 分组1: 5 点 [0,2,4,6,8] limits 0~10 -> Cpk 0.422
    for v in [0, 2, 4, 6, 8]:
        rows.append(_detail_row(rid, "扭矩", v, 0, 10)); rid += 1
    # 分组2: 5 点 [10,10,10,10,20] limits 0~15 -> 1 个红灯, Cpk 0.316
    for v in [10, 10, 10, 10, 20]:
        rows.append(_detail_row(rid, "直径", v, 0, 15)); rid += 1
    # 分组3: 11 点，[10]*10 + [30] limits 0~100 -> 1 个判异点
    for v in [10] * 10 + [30]:
        rows.append(_detail_row(rid, "硬度", v, 0, 100)); rid += 1
    # 分组4: 5 点 [5,6,7,8,9] limits 0~20 -> Cpk 1.476 >= 1.33
    for v in [5, 6, 7, 8, 9]:
        rows.append(_detail_row(rid, "间隙", v, 0, 20)); rid += 1
    # 其他供应商明细（不应计入 HW0005）
    rows.append(_detail_row(2999, "扭矩", 1, 0, 10, pid=1002))
    return rows


def _delivery_rows():
    return [
        {"delivery_no": "D1", "supplier_code": SUPPLIER, "material_no": "M1",
         "order_qty": 100, "received_qty": 100, "delay_days": 0, "shortage_qty": 0,
         "actual_date": "2026-12-03", "promised_date": "2026-12-03", "status": "已交付"},
        {"delivery_no": "D2", "supplier_code": SUPPLIER, "material_no": "M1",
         "order_qty": 100, "received_qty": 95, "delay_days": 2, "shortage_qty": 5,
         "actual_date": "2026-12-03", "promised_date": "2026-12-01", "status": "已交付"},
        {"delivery_no": "D3", "supplier_code": SUPPLIER, "material_no": "M2",
         "order_qty": 100, "received_qty": 100, "delay_days": None, "shortage_qty": 0,
         "actual_date": "2026-12-03", "promised_date": "2026-12-03", "status": "已交付"},
        {"delivery_no": "D4", "supplier_code": SUPPLIER, "material_no": "M2",
         "order_qty": 100, "received_qty": 100, "delay_days": 1, "shortage_qty": 0,
         "actual_date": "2026-12-03", "promised_date": "2026-12-02", "status": "已交付"},
        {"delivery_no": "D9", "supplier_code": "OTHER", "material_no": "M9",
         "order_qty": 100, "received_qty": 100, "delay_days": 0, "shortage_qty": 0,
         "actual_date": "2026-12-03", "promised_date": "2026-12-03", "status": "已交付"},
    ]


def _quality_rows():
    return [
        {"id": 401, "supplier_id": 500, "apply_no": "Q1", "problem_code": "P1",
         "bom_code": "B1", "issue_date": "2026-12-03", "severity": "严重",
         "status": "已完成", "required_date": "2026-12-05",
         "d8_summary_date": "2026-12-05", "actual_completion_time": "2026-12-04",
         "claim_amount": 12000, "problem_scenario": "工程变更", "title": "变更评估",
         "is_recurring": "1", "create_time": "2026-12-03 10:00:00"},
        {"id": 402, "supplier_id": 500, "apply_no": "Q2", "problem_code": "P1",
         "bom_code": "B1", "issue_date": "2026-12-03", "severity": "严重",
         "status": "处理中", "required_date": "2026-12-01",
         "d8_summary_date": "2026-12-02", "actual_completion_time": None,
         "claim_amount": None, "problem_scenario": "漏气", "title": "漏气整改",
         "is_recurring": "0", "create_time": "2026-12-03 11:00:00"},
        {"id": 403, "supplier_id": 500, "apply_no": "Q3", "problem_code": "P2",
         "bom_code": "B2", "issue_date": "2026-12-03", "severity": "一般",
         "status": "已完成", "required_date": "2026-12-04",
         "d8_summary_date": "2026-12-04", "actual_completion_time": "2026-12-05",
         "claim_amount": 0, "problem_scenario": "外观", "title": "外观整改",
         "is_recurring": "0", "create_time": "2026-12-03 12:00:00"},
        {"id": 404, "supplier_id": 500, "apply_no": "Q4", "problem_code": "P3",
         "bom_code": "B3", "issue_date": "2026-12-03", "severity": "轻微",
         "status": "进行中", "required_date": "2026-12-10",
         "d8_summary_date": None, "actual_completion_time": None,
         "claim_amount": None, "problem_scenario": "尺寸", "title": "尺寸整改",
         "is_recurring": "0", "create_time": "2026-12-03 13:00:00"},
        {"id": 409, "supplier_id": 901, "apply_no": "Q9", "problem_code": "P9",
         "bom_code": "B9", "issue_date": "2026-12-03", "severity": "轻微",
         "status": "处理中", "required_date": "2026-12-01",
         "d8_summary_date": None, "actual_completion_time": None,
         "claim_amount": 99999, "problem_scenario": "其他", "title": "其他",
         "is_recurring": "0", "create_time": "2026-12-03 14:00:00"},
    ]


def _reject_rows():
    return [
        {"id": 301, "supplier_code": SUPPLIER, "supplier_name": SUPPLIER_NAME,
         "supplier_id": 500, "form_no": "R1", "code": "M1", "name": "物料一",
         "defect_level": "B", "poor_number": "2", "final_mode": "让步接收",
         "decision_opinion": "", "disposal_opinion": "", "checkout_data": "2026-12-03",
         "is_repetition": "0", "del_flag": "0"},
        {"id": 302, "supplier_code": SUPPLIER, "supplier_name": SUPPLIER_NAME,
         "supplier_id": 500, "form_no": "R2", "code": "M1", "name": "物料一",
         "defect_level": "C", "poor_number": "1", "final_mode": "让步接收",
         "decision_opinion": "", "disposal_opinion": "", "checkout_data": "2026-12-03",
         "is_repetition": "0", "del_flag": "0"},
        {"id": 303, "supplier_code": SUPPLIER, "supplier_name": SUPPLIER_NAME,
         "supplier_id": 500, "form_no": "R3", "code": "M2", "name": "物料二",
         "defect_level": "C", "poor_number": "3", "final_mode": "退货",
         "decision_opinion": "", "disposal_opinion": "", "checkout_data": "2026-12-03",
         "is_repetition": "0", "del_flag": "0"},
        {"id": 304, "supplier_code": SUPPLIER, "supplier_name": SUPPLIER_NAME,
         "supplier_id": 500, "form_no": "R4", "code": "M3", "name": "物料三",
         "defect_level": "A", "poor_number": "1", "final_mode": "退货",
         "decision_opinion": "", "disposal_opinion": "", "checkout_data": "2026-12-03",
         "is_repetition": "0", "del_flag": "0"},
        {"id": 305, "supplier_code": SUPPLIER, "supplier_name": SUPPLIER_NAME,
         "supplier_id": 500, "form_no": "R5", "code": "M1", "name": "物料一",
         "defect_level": "C", "poor_number": "1", "final_mode": "让步接收",
         "decision_opinion": "", "disposal_opinion": "", "checkout_data": "2026-12-03",
         "is_repetition": "0", "del_flag": "1"},
        {"id": 309, "supplier_code": "OTHER", "supplier_name": "其他供应商",
         "supplier_id": 901, "form_no": "R9", "code": "M9", "name": "其他",
         "defect_level": "A", "poor_number": "1", "final_mode": "退货",
         "decision_opinion": "", "disposal_opinion": "", "checkout_data": "2026-12-03",
         "is_repetition": "0", "del_flag": "0"},
    ]


def _snapshot(metrics_payload):
    return {
        "snapshot_date": "2026-12-03",
        "supplier_code": SUPPLIER,
        "supplier_name": SUPPLIER_NAME,
        "metrics_json": json.dumps(metrics_payload, ensure_ascii=False),
        "window_start": "2026-12-03",
        "window_end": "2026-12-03",
        "computed_at": "2026-12-03 23:00:00",
        "weights_version": "1.0",
    }


class FakeDao:
    def __init__(self, *, snapshot_metrics=None, fail_tables=()):
        self.process_params = _process_params()
        self.process_details = _process_details()
        self.delivery = _delivery_rows()
        self.quality = _quality_rows()
        self.rejects = _reject_rows()
        self.inspections = []
        self.snapshot = _snapshot(snapshot_metrics or {})
        self.fail_tables = set(fail_tables)
        self.calls = []

    def query(self, sql, params=None, *, limit=None):
        self.calls.append({"sql": sql, "params": params, "limit": limit})
        for table in self.fail_tables:
            if table in sql:
                raise RuntimeError(f"mock failure: {table}")
        if "jac_supplier_profile_snapshot" in sql:
            return [copy.deepcopy(self.snapshot)]
        if "etl_sync_cursor" in sql or "etl_sync_run" in sql:
            return []
        if "ods_srm_process_param_detail" in sql:
            if params:
                ids = {str(x) for x in params}
                return [copy.deepcopy(r) for r in self.process_details
                        if str(r.get("process_param_id")) in ids]
            return copy.deepcopy(self.process_details)
        if "ods_srm_process_param" in sql:
            return copy.deepcopy(self.process_params)
        if "mes_supplier_delivery" in sql:
            return copy.deepcopy(self.delivery)
        if "ods_srm_quality_issue" in sql:
            return copy.deepcopy(self.quality)
        if "ods_qms_reject_disposition" in sql:
            return copy.deepcopy(self.rejects)
        if "ods_qms_incoming_inspection" in sql:
            return copy.deepcopy(self.inspections)
        if "ods_qms_incoming_badness" in sql:
            return []
        raise AssertionError(f"unexpected sql: {sql}")


@pytest.fixture
def fake_dao(monkeypatch):
    dao = FakeDao()
    monkeypatch.setattr(detail.dao, "query", dao.query)
    return dao


# ── 过程能力 ────────────────────────────────────────────────────────
def test_process_live_metrics_cards_and_detail_tags(fake_dao):
    data = detail.summary(SUPPLIER, dimension="process")
    assert data["dimension"] == "process"
    assert data["metrics"] == {
        "cpk_min": pytest.approx(0.224, abs=0.002),
        "spc_red": 1.0,
        "spc_judge": 1.0,
        "cpk_ok_pct": 25.0,
    }
    cards = {c["key"]: c for c in data["cards"]}
    assert list(cards) == ["cpk_min", "spc_red", "spc_judge", "cpk_ok_pct"]
    assert cards["cpk_min"]["dataset"] == "process_detail"
    assert cards["cpk_min"]["metric"] == "cpk_min"
    assert cards["spc_red"]["value"] == 1.0
    assert cards["cpk_ok_pct"]["value"] == 25.0
    assert [d["key"] for d in data["datasets"]] == ["process_detail", "process_param"]
    assert data["datasets"][0]["rowCount"] == 26
    assert data["datasets"][1]["rowCount"] == 1
    assert [i["key"] for i in data["snapshot"]["comparison"]] == [
        "cpk_min", "spc_red", "spc_judge", "cpk_ok_pct",
    ]
    assert data["definitions"]["fields"]

    rows = detail.records(
        SUPPLIER, dimension="process", dataset="process_detail",
        metric="spc_red", start="2026-12-03", end="2026-12-03",
    )
    assert rows["total"] == 1
    item = rows["items"][0]
    assert item["id"] == 2010  # [10,10,10,10,20] 中 20 越上限
    ctx = item["_drilldown"]
    assert ctx["supplierCode"] == SUPPLIER
    assert ctx["isRed"] is True
    assert ctx["cpk"] is not None
    assert "spc_red" in ctx["metricTags"]

    judge = detail.records(
        SUPPLIER, dimension="process", dataset="process_detail",
        metric="spc_judge", start="2026-12-03", end="2026-12-03",
    )
    assert judge["total"] == 1
    assert judge["items"][0]["id"] == 2021  # 11 点分组中的 30
    assert judge["items"][0]["_drilldown"]["isJudge"] is True

    worst = detail.records(
        SUPPLIER, dimension="process", dataset="process_detail",
        metric="cpk_min", start="2026-12-03", end="2026-12-03",
    )
    assert worst["total"] == 5
    assert all(it["_drilldown"]["isWorstCpkGroup"] for it in worst["items"])

    ok = detail.records(
        SUPPLIER, dimension="process", dataset="process_detail",
        metric="cpk_ok_pct", start="2026-12-03", end="2026-12-03",
    )
    assert ok["total"] == 5 + 5 + 11  # 未达标三组
    param_rows = detail.records(
        SUPPLIER, dimension="process", dataset="process_param",
        start="2026-12-03", end="2026-12-03",
    )
    assert param_rows["total"] == 1
    assert param_rows["items"][0]["id"] == 1001
    with pytest.raises(ApiError) as ei:
        detail.records(SUPPLIER, dimension="process", dataset="process_param",
                       metric="cpk_min", start="2026-12-03", end="2026-12-03")
    assert ei.value.code == ErrorCode.BAD_PARAM


# ── 交付履约 ────────────────────────────────────────────────────────
def test_delivery_live_metrics_cards_and_filters(fake_dao):
    data = detail.summary(SUPPLIER, dimension="delivery")
    assert data["dimension"] == "delivery"
    assert data["metrics"] == {
        "otd_rate": 50.0,
        "avg_delay_days": 0.75,
        "shortage_rate": 1.25,
    }
    assert data["counts"]["rows"] == 4
    assert data["counts"]["onTimeRows"] == 2
    assert data["counts"]["lateRows"] == 2
    cards = {c["key"]: c for c in data["cards"]}
    assert list(cards) == ["otd_rate", "avg_delay_days", "shortage_rate"]
    assert cards["otd_rate"]["numerator"] == 2
    assert cards["otd_rate"]["denominator"] == 4
    assert data["datasets"][0]["key"] == "delivery"
    assert [i["key"] for i in data["snapshot"]["comparison"]] == [
        "otd_rate", "avg_delay_days", "shortage_rate",
    ]

    rows = detail.records(
        SUPPLIER, dimension="delivery", dataset="delivery",
        start="2026-12-03", end="2026-12-03",
    )
    assert rows["total"] == 4
    assert all(it["_drilldown"]["supplierCode"] == SUPPLIER for it in rows["items"])
    late = detail.records(
        SUPPLIER, dimension="delivery", dataset="delivery",
        metric="otd_rate", start="2026-12-03", end="2026-12-03",
    )
    assert {it["delivery_no"] for it in late["items"]} == {"D2", "D4"}
    shortage = detail.records(
        SUPPLIER, dimension="delivery", dataset="delivery",
        metric="shortage_rate", start="2026-12-03", end="2026-12-03",
    )
    assert [it["delivery_no"] for it in shortage["items"]] == ["D2"]


# ── 整改及时率 ──────────────────────────────────────────────────────
def test_rectify_live_metrics_cards_and_filters(fake_dao):
    data = detail.summary(SUPPLIER, dimension="rectify")
    assert data["dimension"] == "rectify"
    assert data["metrics"] == {
        "rw_close_rate": 50.0,
        "rw_overdue": 1.0,
        "rw_8d_ontime_rate": 50.0,
        "rw_recurrence": 1.0,
    }
    cards = {c["key"]: c for c in data["cards"]}
    assert list(cards) == [
        "rw_close_rate", "rw_overdue", "rw_8d_ontime_rate", "rw_recurrence",
    ]
    assert cards["rw_close_rate"]["numerator"] == 2
    assert cards["rw_close_rate"]["denominator"] == 4
    assert cards["rw_recurrence"]["numerator"] == 1
    assert [i["key"] for i in data["snapshot"]["comparison"]] == [
        "rw_close_rate", "rw_overdue", "rw_8d_ontime_rate", "rw_recurrence",
    ]

    rows = detail.records(
        SUPPLIER, dimension="rectify", dataset="quality_issue",
        start="2026-12-03", end="2026-12-03",
    )
    assert rows["total"] == 4
    by_id = {it["id"]: it["_drilldown"] for it in rows["items"]}
    assert by_id[401]["isClosed"] is True
    assert by_id[401]["is8dOntime"] is True
    assert by_id[401]["isRecurrence"] is True
    assert by_id[401]["metricTags"] == ["rw_recurrence"]
    assert by_id[402]["isOverdue"] is True
    assert set(by_id[402]["metricTags"]) == {"rw_close_rate", "rw_overdue", "rw_recurrence"}
    assert by_id[403]["is8dOntime"] is False
    assert by_id[403]["metricTags"] == ["rw_8d_ontime_rate"]
    assert by_id[404]["metricTags"] == ["rw_close_rate"]

    overdue = detail.records(
        SUPPLIER, dimension="rectify", dataset="quality_issue",
        metric="rw_overdue", start="2026-12-03", end="2026-12-03",
    )
    assert [it["id"] for it in overdue["items"]] == [402]
    with pytest.raises(ApiError) as ei:
        detail.records(SUPPLIER, dimension="rectify", dataset="quality_issue",
                       level="A", start="2026-12-03", end="2026-12-03")
    assert ei.value.code == ErrorCode.BAD_PARAM


# ── 变更与索赔 ──────────────────────────────────────────────────────
def test_change_claim_live_metrics_srm_amount_and_filters(fake_dao):
    data = detail.summary(SUPPLIER, dimension="change_claim")
    assert data["dimension"] == "change_claim"
    # R5 已删除不计；R1/R2 让步两批同一物料；R3/R4 退货两批；SRM claim 12000 优先于推导 950
    assert data["metrics"] == {
        "chg_cnt": 2.0,
        "chg_material_cnt": 1.0,
        "claim_cnt": 2.0,
        "claim_amount": 1.2,
    }
    cards = {c["key"]: c for c in data["cards"]}
    assert list(cards) == ["chg_cnt", "chg_material_cnt", "claim_cnt", "claim_amount"]
    assert cards["claim_amount"]["extra"]["claimAmountSource"] == "srm"
    assert cards["chg_cnt"]["numerator"] == 2
    assert data["datasets"][0]["key"] == "reject"
    assert data["datasets"][1]["key"] == "quality_issue"
    assert [i["key"] for i in data["snapshot"]["comparison"]] == [
        "chg_cnt", "chg_material_cnt", "claim_cnt", "claim_amount",
    ]

    reject_rows = detail.records(
        SUPPLIER, dimension="change_claim", dataset="reject",
        start="2026-12-03", end="2026-12-03",
    )
    # R1-R5 均属于 HW0005（R5 已删除仍展示原始行但不带指标标签）；OTHER 行排除
    assert reject_rows["total"] == 5
    by_id = {it["id"]: it["_drilldown"] for it in reject_rows["items"]}
    assert set(by_id) == {301, 302, 303, 304, 305}
    assert by_id[301]["isConcession"] is True
    assert by_id[303]["isReturn"] is True
    assert by_id[304]["estimatedClaimYuan"] == 800.0
    assert by_id[305]["isDeleted"] is True
    assert by_id[305]["metricTags"] == []

    change_rows = detail.records(
        SUPPLIER, dimension="change_claim", dataset="reject",
        metric="chg_cnt", start="2026-12-03", end="2026-12-03",
    )
    assert {it["form_no"] for it in change_rows["items"]} == {"R1", "R2"}
    claim_rows = detail.records(
        SUPPLIER, dimension="change_claim", dataset="reject",
        metric="claim_amount", start="2026-12-03", end="2026-12-03",
    )
    assert {it["form_no"] for it in claim_rows["items"]} == {"R3", "R4"}

    issue_rows = detail.records(
        SUPPLIER, dimension="change_claim", dataset="quality_issue",
        metric="claim_amount", start="2026-12-03", end="2026-12-03",
    )
    assert [it["id"] for it in issue_rows["items"]] == [401]
    assert issue_rows["items"][0]["_drilldown"]["isSrmClaim"] is True
    assert issue_rows["items"][0]["_drilldown"]["isChangeReference"] is True


def test_change_claim_reject_amount_fallback(monkeypatch):
    dao = FakeDao()
    for row in dao.quality:
        row["claim_amount"] = None
    monkeypatch.setattr(detail.dao, "query", dao.query)
    data = detail.summary(SUPPLIER, dimension="change_claim")
    # R3: 3*50=150; R4: 1*800=800; 合计 950 元 = 0.095 万元
    assert data["metrics"]["claim_amount"] == pytest.approx(0.095)
    cards = {c["key"]: c for c in data["cards"]}
    assert cards["claim_amount"]["extra"]["claimAmountSource"] == "reject"
    assert cards["claim_amount"]["extra"]["rejectClaimYuan"] == 950.0


# ── 失败降级 / 导出 ─────────────────────────────────────────────────
def test_dimension_source_failure_degrades_with_warnings(monkeypatch):
    dao = FakeDao(fail_tables={"mes_supplier_delivery"})
    monkeypatch.setattr(detail.dao, "query", dao.query)
    data = detail.summary(SUPPLIER, dimension="delivery")
    assert data["metrics"] == {"otd_rate": None, "avg_delay_days": None, "shortage_rate": None}
    assert any(w["code"] == "delivery_query_failed" for w in data["warnings"])
    assert data["counts"]["existsInWindow"] is False

    dao2 = FakeDao(fail_tables={"ods_srm_process_param_detail"})
    monkeypatch.setattr(detail.dao, "query", dao2.query)
    data2 = detail.summary(SUPPLIER, dimension="process")
    assert data2["metrics"]["cpk_min"] is None
    assert any(w["code"] == "process_details_query_failed" for w in data2["warnings"])


def test_export_csv_for_non_incoming_dimension(fake_dao):
    out = detail.export_csv(
        SUPPLIER, dimension="delivery", dataset="delivery", metric="shortage_rate",
        start="2026-12-03", end="2026-12-03",
    )
    assert out["csv"].startswith("\ufeff")
    rows = list(csv.reader(io.StringIO(out["csv"].lstrip("\ufeff"), newline="")))
    assert rows[0][:len(out["columns"])] == out["columns"]
    assert "_drilldown_supplier_code" in rows[0]
    assert "_drilldown_metric_tags" in rows[0]
    assert "_drilldown_context" in rows[0]
    assert len(rows) == 2
    assert rows[1][rows[0].index("delivery_no")] == "D2"


def test_metrics_rules_match_upstream_expected_values():
    w = metrics.rules.load_weights()
    resolver = metrics.rules.SupplierResolver()
    resolver.learn_rows(_process_params())
    proc = metrics.analyze_process(_process_params(), _process_details(), resolver, w)
    assert proc.metrics[SUPPLIER]["cpk_min"] == pytest.approx(0.224, abs=0.002)
    assert proc.metrics[SUPPLIER]["spc_red"] == 1.0
    assert proc.metrics[SUPPLIER]["spc_judge"] == 1.0
    assert proc.metrics[SUPPLIER]["cpk_ok_pct"] == 25.0
