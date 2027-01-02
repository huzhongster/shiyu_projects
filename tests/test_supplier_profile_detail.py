# -*- coding: utf-8 -*-
"""供应商画像实时钻取服务离线单测（不连库，monkeypatch dao.query）。"""
from __future__ import annotations

import copy
import csv
import io
import json

import pytest

from core.api_errors import ApiError, ErrorCode
from services import supplier_profile_detail as detail
from services import supplier_profile_rules as rules

SUPPLIER = "HW0005"
SUPPLIER_NAME = "上海保隆汽车科技（安徽）有限公司"


def _inspection(
    rid,
    *,
    code=SUPPLIER,
    name=SUPPLIER_NAME,
    form_no,
    judgment,
    poor,
    qualified,
    aog,
    material,
    supplier_id=500,
    local_etl_time=None,
):
    row = {
        "id": rid,
        "form_no": form_no,
        "final_judgment": judgment,
        "supplier_code": code,
        "supplier_name": name,
        "supplier_id": supplier_id,
        "code": material,
        "name": material,
        "delivery_number": f"D{rid}",
        "inspection_number": f"I{rid}",
        "inspector_date": "2026-12-03",
        "created_time": "2026-12-03 08:00:00",
        "poor_number": poor,
        "qualified_number": qualified,
        "aog_number": aog,
        "remark": "首件" if rid == 101 else "",
    }
    if local_etl_time:
        row["local_etl_time"] = local_etl_time
    return row


def _badness_row(rid, fb_id, level, defect_type, *, code=SUPPLIER, name=SUPPLIER_NAME):
    return {
        "id": rid,
        "fb_id": fb_id,
        "supplier_code": code,
        "supplier_name": name,
        "defect_level": level,
        "defect_type": defect_type,
        "bad_qty": 1,
        "bad_entry_time": "2026-12-03 09:00:00",
        "created_time": "2026-12-03 09:00:00",
        "local_etl_time": "2026-12-03 10:00:00",
    }


def _inspection_rows():
    return [
        _inspection(
            101, form_no="F1", judgment="合格", poor=0, qualified=100,
            aog=0, material="MAT-A", local_etl_time="2026-12-03 13:00:00",
        ),
        _inspection(
            102, form_no="F2", judgment="不合格", poor=10, qualified=90,
            aog=5, material="MAT-A",
        ),
        _inspection(
            103, form_no="F3", judgment="不合格", poor=5, qualified=95,
            aog=0, material="MAT-A",
        ),
        _inspection(
            104, form_no="F4", judgment="合格", poor=0, qualified=0,
            aog=50, material="MAT-B",
        ),
        _inspection(
            111, code="HW0009", name="AOG供应商", form_no="G1",
            judgment="合格", poor=0, qualified=0, aog=10, material="MAT-Z",
            supplier_id=900,
        ),
    ]


def _badness_rows():
    return [
        _badness_row(201, 102, "A", "漏气"),
        _badness_row(202, 103, "C", "漏气"),
        _badness_row(203, 102, "致命", "外观"),
        _badness_row(204, 999, "致命", "无关"),
    ]


def _reject_rows():
    return [
        {
            "id": 301,
            "supplier_code": SUPPLIER,
            "supplier_name": SUPPLIER_NAME,
            "supplier_id": 500,
            "defect_level": "A",
            "is_repetition": "1",
            "form_no": "R1",
            "inspection_number": "I1",
            "defect_description": "漏气",
            "checkout_data": "2026-12-03 11:00:00",
            "created_time": "2026-12-03 11:00:00",
        },
        {
            "id": 302,
            "supplier_code": SUPPLIER,
            "supplier_name": SUPPLIER_NAME,
            "supplier_id": 500,
            "defect_level": "C",
            "is_repetition": "0",
            "form_no": "R2",
            "inspection_number": "I2",
            "defect_description": "外观",
            "checkout_data": "2026-12-03 11:30:00",
            "created_time": "2026-12-03 11:30:00",
        },
        {
            "id": 303,
            "supplier_code": None,
            "supplier_name": SUPPLIER_NAME,
            "supplier_id": None,
            "defect_level": "b",
            "is_repetition": False,
            "form_no": "R3",
            "inspection_number": "I3",
            "defect_description": "尺寸",
            "checkout_data": "2026-12-03 12:00:00",
            "created_time": "2026-12-03 12:00:00",
        },
        {
            "id": 304,
            "supplier_code": "OTHER",
            "supplier_name": "其他供应商",
            "supplier_id": 901,
            "defect_level": "A",
            "is_repetition": "1",
            "form_no": "R4",
            "inspection_number": "I4",
            "defect_description": "无关",
            "checkout_data": "2026-12-03 12:30:00",
            "created_time": "2026-12-03 12:30:00",
        },
    ]


def _process_refs():
    return [
        {
            "id": 501,
            "supplier_code": SUPPLIER,
            "supplier_name": SUPPLIER_NAME,
            "supplier_id": 500,
            "check_date": "2026-12-03",
            "local_etl_time": "2026-12-03 09:10:00",
        },
        {
            "id": 502,
            "supplier_code": "HW0009",
            "supplier_name": "AOG供应商",
            "supplier_id": 900,
            "check_date": "2026-12-03",
            "local_etl_time": "2026-12-03 09:20:00",
        },
    ]


def _quality_rows():
    return [
        {
            "id": 401,
            "supplier_code": None,
            "supplier_name": None,
            "supplier_id": 500,
            "apply_no": "Q1",
            "issue_date": "2026-12-03",
            "severity": "严重",
            "is_recurring": "1",
            "issue_desc": "漏气整改",
            "create_time": "2026-12-03 14:00:00",
        },
        {
            "id": 402,
            "supplier_code": SUPPLIER,
            "supplier_name": SUPPLIER_NAME,
            "supplier_id": 500,
            "apply_no": "Q2",
            "issue_date": "2026-12-03",
            "severity": "一般",
            "is_recurring": "0",
            "issue_desc": "外观整改",
            "create_time": "2026-12-03 15:00:00",
        },
        {
            "id": 403,
            "supplier_code": "OTHER",
            "supplier_name": "其他供应商",
            "supplier_id": 901,
            "apply_no": "Q3",
            "issue_date": "2026-12-03",
            "severity": "轻微",
            "is_recurring": 0,
            "issue_desc": "无关",
            "create_time": "2026-12-03 16:00:00",
        },
    ]


def _snapshot_row():
    return {
        "snapshot_date": "2026-12-02",
        "supplier_code": SUPPLIER,
        "supplier_name": SUPPLIER_NAME,
        "metrics_json": json.dumps({
            "iqc_pass_rate": 50.0,
            "iqc_ppm": 50000.0,
            "iqc_critical_cnt": 1,
            "iqc_repeat_rate": 100.0,
        }),
        "window_start": "2026-12-03",
        "window_end": "2026-12-03",
        "computed_at": "2026-12-03 23:00:00",
        "weights_version": "1.0",
    }


def _cursor_rows():
    return [{
        "api_key": "qms_incoming",
        "last_end_time": "2026-12-03 12:00:00",
        "last_success_time": "2026-12-03 12:30:00",
        "updated_time": "2026-12-03 12:31:00",
    }]


def _run_rows():
    return [{
        "api_key": "qms_incoming",
        "api_name": "QMS来料",
        "table_name": "ods_qms_incoming_inspection",
        "status": "success",
        "window_end": "2026-12-03 12:00:00",
        "fetched": 5,
        "inserted": 5,
        "finished_time": "2026-12-03 12:30:00",
    }]


class FakeDao:
    def __init__(
        self,
        *,
        inspections=None,
        badness=None,
        rejects=None,
        process_refs=None,
        quality=None,
        snapshots=None,
        cursors=None,
        runs=None,
        fail_tables=(),
    ):
        self.inspections = _inspection_rows() if inspections is None else inspections
        self.badness = _badness_rows() if badness is None else badness
        self.rejects = _reject_rows() if rejects is None else rejects
        self.process_refs = _process_refs() if process_refs is None else process_refs
        self.quality = _quality_rows() if quality is None else quality
        self.snapshots = [_snapshot_row()] if snapshots is None else snapshots
        self.cursors = _cursor_rows() if cursors is None else cursors
        self.runs = _run_rows() if runs is None else runs
        self.fail_tables = set(fail_tables)
        self.calls: list[dict] = []

    def query(self, sql, params=None, *, limit=None):
        self.calls.append({"sql": sql, "params": params, "limit": limit})
        for table in self.fail_tables:
            if table in sql:
                raise RuntimeError(f"mock failure: {table}")
        if "jac_supplier_profile_snapshot" in sql:
            rows = copy.deepcopy(self.snapshots)
            if "snapshot_date = %s" in sql and params:
                sd, code = params
                return [
                    r for r in rows
                    if r.get("snapshot_date") == sd and r.get("supplier_code") == code
                ]
            code = params[0] if params else None
            return [r for r in rows if r.get("supplier_code") == code]
        if "FROM etl_sync_cursor" in sql:
            return copy.deepcopy(self.cursors)
        if "FROM etl_sync_run" in sql:
            return copy.deepcopy(self.runs)
        if "ods_qms_incoming_inspection" in sql:
            return copy.deepcopy(self.inspections)
        if "ods_qms_incoming_badness" in sql:
            return copy.deepcopy(self.badness)
        if "ods_qms_reject_disposition" in sql:
            return copy.deepcopy(self.rejects)
        if "ods_srm_process_param_detail" in sql:
            return []
        if "ods_srm_process_param" in sql:
            return copy.deepcopy(self.process_refs)
        if "ods_srm_quality_issue" in sql:
            return copy.deepcopy(self.quality)
        raise AssertionError(f"unexpected sql: {sql}")


@pytest.fixture
def fake_dao(monkeypatch):
    dao = FakeDao()
    monkeypatch.setattr(detail.dao, "query", dao.query)
    return dao


def _weights_with(**limits):
    w = copy.deepcopy(rules.load_weights())
    w["limits"] = limits
    return w


# ============================================================
# summary
# ============================================================
def test_summary_live_metrics_cards_definitions_and_snapshot(fake_dao):
    data = detail.summary(SUPPLIER)

    assert data["supplier"] == {"code": SUPPLIER, "name": SUPPLIER_NAME}
    # 未给窗口时取快照窗口
    assert data["window"]["start"] == "2026-12-03"
    assert data["window"]["end"] == "2026-12-03"
    assert data["window"]["days"] == 1
    assert data["window"]["source"] == "snapshot"
    assert data["metricSource"] == "live_ods"
    assert data["queryAt"]

    assert data["metrics"] == {
        "iqc_pass_rate": 50.0,
        "iqc_ppm": 50000.0,
        "iqc_critical_cnt": 1.0,
        "iqc_repeat_rate": 100.0,
    }
    counts = data["counts"]
    assert counts["totalLots"] == 4
    assert counts["okLots"] == 2
    assert counts["ngLots"] == 2
    assert counts["poorSum"] == 15.0
    assert counts["qualifiedSum"] == 285.0
    assert counts["aogSum"] == 55.0
    assert counts["units"] == 300.0
    assert counts["usedAog"] is False
    assert counts["criticalLots"] == 1
    assert counts["repeatLots"] == 2
    assert counts["repeatGroups"] == 1
    assert counts["repeatMinLots"] == 2
    assert counts["inspectionRows"] == 4
    assert counts["badnessRows"] == 3
    assert counts["existsInWindow"] is True

    cards = {c["key"]: c for c in data["cards"]}
    assert list(cards) == [
        "iqc_pass_rate", "iqc_ppm", "iqc_critical_cnt", "iqc_repeat_rate",
    ]
    assert cards["iqc_pass_rate"]["value"] == 50.0
    assert cards["iqc_pass_rate"]["unit"] == "%"
    assert cards["iqc_pass_rate"]["numerator"] == 2
    assert cards["iqc_pass_rate"]["denominator"] == 4
    assert cards["iqc_pass_rate"]["numeratorLabel"] == "合格批次"
    assert cards["iqc_pass_rate"]["denominatorLabel"] == "总批次"
    assert cards["iqc_pass_rate"]["formula"]
    assert cards["iqc_pass_rate"]["rule"]
    assert cards["iqc_ppm"]["extra"]["qualifiedSum"] == 285.0
    assert cards["iqc_ppm"]["extra"]["usedAog"] is False
    assert cards["iqc_critical_cnt"]["dataset"] == "badness"
    assert cards["iqc_critical_cnt"]["extra"]["badnessPresent"] is True
    assert cards["iqc_critical_cnt"]["available"] is True
    assert cards["iqc_repeat_rate"]["extra"]["repeatGroups"] == 1

    defs = data["definitions"]
    assert defs["weightsVersion"] == rules.load_weights().get("version")
    assert defs["criticalLevel"] == "致命"
    assert defs["repeatMinLots"] == 2
    assert len(defs["formulas"]) == 4

    diag = data["badnessDiagnostics"]
    assert diag == {
        "rows": 4,
        "matched": 3,
        "unmatched": 1,
        "matchedSupplierRows": 3,
        "badnessPresent": True,
        "unmatchedWarning": True,
    }
    assert any(w["code"] == "badness_unmatched_fb_id" for w in data["warnings"])

    fresh = data["freshness"]
    assert fresh["cursorAvailable"] is True
    assert fresh["runAvailable"] is True
    assert fresh["latestSyncTime"] == "2026-12-03 12:31:00"
    assert fresh["watermarkTime"] == "2026-12-03 12:00:00"
    assert fresh["dataAsOf"] == "2026-12-03 13:00:00"
    assert fresh["cursors"][0]["apiKey"] == "qms_incoming"
    assert fresh["recentRuns"][0]["status"] == "success"
    assert fresh["sources"]["inspection"]["latestEtlTime"] == "2026-12-03 13:00:00"

    snap = data["snapshot"]
    assert snap["available"] is True
    assert snap["snapshotDate"] == "2026-12-02"
    assert snap["sameWindow"] is True
    assert snap["matchesLive"] is True
    assert snap["window"] == {"start": "2026-12-03", "end": "2026-12-03"}
    assert all(item["equal"] is True and item["diff"] == 0 for item in snap["comparison"])
    assert [item["key"] for item in snap["comparison"]] == [
        "iqc_pass_rate", "iqc_ppm", "iqc_critical_cnt", "iqc_repeat_rate",
    ]

    datasets = {d["key"]: d for d in data["datasets"]}
    assert datasets["inspection"]["rowCount"] == 4
    assert datasets["badness"]["rowCount"] == 3
    assert datasets["reject"]["rowCount"] is None
    assert datasets["quality_issue"]["rowCount"] is None
    assert datasets["inspection"]["supportedMetrics"] == [
        "all", "pass_rate", "ppm", "critical", "repeat",
    ]
    assert data["limits"] == {
        "maxRowsPerTable": 200000,
        "maxInQueryIds": 500,
        "maxExportRows": 10000,
    }
    assert data["resolver"]["codeByName"] >= 1
    assert data["resolver"]["codeBySupplierId"] >= 2
    # 快照表只在 summary 中查询；freshness 也读取同步表
    sqls = "\n".join(c["sql"] for c in fake_dao.calls)
    assert "jac_supplier_profile_snapshot" in sqls
    assert "etl_sync_cursor" in sqls and "etl_sync_run" in sqls


def test_summary_snapshot_diff_and_window_mismatch(monkeypatch):
    row = _snapshot_row()
    row["metrics_json"] = json.dumps({
        "iqc_pass_rate": 90.0,
        "iqc_ppm": 1000.0,
        "iqc_critical_cnt": 0,
        "iqc_repeat_rate": 0,
    })
    row["window_start"] = "2026-12-01"
    row["window_end"] = "2026-12-02"
    dao = FakeDao(snapshots=[row])
    monkeypatch.setattr(detail.dao, "query", dao.query)

    data = detail.summary(
        SUPPLIER, start="2026-12-02", end="2026-12-03",
    )
    snap = data["snapshot"]
    assert snap["available"] is True
    assert snap["sameWindow"] is False
    assert data["window"] == {
        "start": "2026-12-02", "end": "2026-12-03", "days": 2,
        "source": "explicit",
    }
    assert snap["matchesLive"] is False
    comp = {item["key"]: item for item in snap["comparison"]}
    assert comp["iqc_pass_rate"]["liveValue"] == 50.0
    assert comp["iqc_pass_rate"]["snapshotValue"] == 90.0
    assert comp["iqc_pass_rate"]["diff"] == -40.0
    assert comp["iqc_pass_rate"]["equal"] is False
    assert comp["iqc_ppm"]["diff"] == 49000.0
    assert comp["iqc_critical_cnt"]["diff"] == 1.0
    assert comp["iqc_repeat_rate"]["diff"] == 100.0


def test_summary_explicit_snapshot_date_missing_and_snapshot_table_failure(monkeypatch):
    dao = FakeDao(snapshots=[])
    monkeypatch.setattr(detail.dao, "query", dao.query)
    data = detail.summary(
        SUPPLIER, start="2026-12-03", end="2026-12-03",
        snapshot_date="2026-12-01",
    )
    assert data["snapshot"]["available"] is False
    assert data["snapshot"]["reason"] == "snapshot_not_found"
    assert data["window"]["source"] == "explicit"
    snap_call = [c for c in dao.calls if "jac_supplier_profile_snapshot" in c["sql"]]
    assert snap_call and snap_call[0]["params"] == ("2026-12-01", SUPPLIER)

    dao2 = FakeDao(fail_tables={"jac_supplier_profile_snapshot"})
    monkeypatch.setattr(detail.dao, "query", dao2.query)
    data2 = detail.summary(SUPPLIER, start="2026-12-03", end="2026-12-03")
    assert data2["snapshot"]["available"] is False
    assert data2["snapshot"]["reason"] == "snapshot_unavailable"


def test_summary_aog_fallback_for_supplier(monkeypatch):
    dao = FakeDao(snapshots=[])
    monkeypatch.setattr(detail.dao, "query", dao.query)
    data = detail.summary("HW0009", start="2026-12-03", end="2026-12-03")
    assert data["supplier"]["code"] == "HW0009"
    assert data["supplier"]["name"] == "AOG供应商"
    assert data["metrics"]["iqc_pass_rate"] == 100.0
    assert data["metrics"]["iqc_ppm"] == 0.0
    assert data["counts"]["units"] == 10.0
    assert data["counts"]["usedAog"] is True
    # 窗口内该供应商无检验行以外的 badness 归属
    assert data["metrics"]["iqc_critical_cnt"] == 0.0
    assert data["metrics"]["iqc_repeat_rate"] == 0.0
    assert data["snapshot"]["available"] is False


def test_summary_empty_badness_nulls_critical_and_repeat(monkeypatch):
    dao = FakeDao(badness=[])
    monkeypatch.setattr(detail.dao, "query", dao.query)
    data = detail.summary(SUPPLIER, start="2026-12-03", end="2026-12-03")
    assert data["metrics"]["iqc_pass_rate"] == 50.0
    assert data["metrics"]["iqc_ppm"] == 50000.0
    assert data["metrics"]["iqc_critical_cnt"] is None
    assert data["metrics"]["iqc_repeat_rate"] is None
    cards = {c["key"]: c for c in data["cards"]}
    assert cards["iqc_critical_cnt"]["available"] is False
    assert cards["iqc_critical_cnt"]["extra"]["badnessPresent"] is False
    assert cards["iqc_repeat_rate"]["available"] is False
    assert data["badnessDiagnostics"]["badnessPresent"] is False
    assert data["badnessDiagnostics"]["unmatchedWarning"] is False
    assert not any(w["code"] == "badness_unmatched_fb_id" for w in data["warnings"])


def test_summary_not_found_supplier_warning_and_freshness_degrade(monkeypatch):
    dao = FakeDao(fail_tables={"etl_sync_cursor", "etl_sync_run"})
    monkeypatch.setattr(detail.dao, "query", dao.query)
    data = detail.summary("NOPE", start="2026-12-03", end="2026-12-03")
    assert data["counts"]["existsInWindow"] is False
    assert any(w["code"] == "supplier_not_found_in_incoming" for w in data["warnings"])
    assert data["freshness"]["cursorAvailable"] is False
    assert data["freshness"]["runAvailable"] is False
    assert data["freshness"]["cursors"] == []
    assert data["freshness"]["recentRuns"] == []


def test_summary_source_failure_and_truncation_warnings(monkeypatch):
    dao = FakeDao(fail_tables={"ods_qms_incoming_badness"})
    monkeypatch.setattr(detail.dao, "query", dao.query)
    data = detail.summary(SUPPLIER, start="2026-12-03", end="2026-12-03")
    assert any(w["code"] == "badness_query_failed" for w in data["warnings"])
    assert data["sources"]["badness"]["status"] == "failed"
    assert data["sources"]["badness"]["rows"] == 0
    assert data["metrics"]["iqc_critical_cnt"] is None

    dao2 = FakeDao()
    monkeypatch.setattr(detail.dao, "query", dao2.query)
    data2 = detail.summary(
        SUPPLIER, start="2026-12-03", end="2026-12-03",
        weights=_weights_with(max_rows_per_table=2),
    )
    codes = {w["code"] for w in data2["warnings"]}
    assert "inspections_truncated" in codes
    assert "badness_truncated" in codes
    assert data2["sources"]["inspections"]["truncated"] is True
    assert data2["limits"]["maxRowsPerTable"] == 2
    # 上限传给 SQL
    insp_calls = [c for c in dao2.calls if "ods_qms_incoming_inspection" in c["sql"]]
    assert insp_calls[0]["limit"] == 2


# ============================================================
# records
# ============================================================
def _records(dao, code=SUPPLIER, **kwargs):
    kwargs.setdefault("start", "2026-12-03")
    kwargs.setdefault("end", "2026-12-03")
    return detail.records(code, **kwargs)


def test_records_inspection_raw_fields_columns_order_and_pagination(fake_dao):
    p1 = _records(fake_dao, page=1, page_size=2)
    assert p1["dataset"] == "inspection"
    assert p1["datasetLabel"] == "来料检验主表"
    assert p1["table"] == "ods_qms_incoming_inspection"
    assert p1["metric"] == "all"
    assert p1["requestedMetric"] == "all"
    assert p1["metricSource"] == "live_ods"
    assert p1["supplier"] == {"code": SUPPLIER, "name": SUPPLIER_NAME}
    assert p1["window"] == {
        "start": "2026-12-03", "end": "2026-12-03", "days": 1, "source": "explicit",
    }
    assert p1["total"] == 4
    assert p1["page"] == 1 and p1["pageSize"] == 2 and p1["totalPages"] == 2
    # 原始列顺序保持首个匹配行的插入顺序
    assert p1["columns"] == list(_inspection_rows()[0].keys())
    assert [it["id"] for it in p1["items"]] == [104, 103]
    for item in p1["items"]:
        raw_keys = [k for k in item.keys() if k != "_drilldown"]
        assert set(raw_keys) <= set(p1["columns"])
        assert item["_drilldown"]["dataset"] == "inspection"
        assert item["_drilldown"]["rawTable"] == "ods_qms_incoming_inspection"
        assert item["_drilldown"]["supplierCode"] == SUPPLIER
    assert p1["items"][1]["_drilldown"]["lotIsNg"] is True
    assert p1["items"][1]["_drilldown"]["isRepeatLot"] is True
    assert p1["items"][1]["_drilldown"]["hasCriticalDefect"] is False
    assert p1["items"][1]["_drilldown"]["defectLevels"] == ["轻微"]
    assert p1["items"][1]["_drilldown"]["defectTypes"] == ["漏气"]
    assert p1["items"][1]["_drilldown"]["metricTags"] == [
        "pass_rate", "ppm", "repeat",
    ]
    assert p1["items"][1]["_drilldown"]["badnessRowsInLot"] == 1
    assert p1["items"][1]["_drilldown"]["linkedBadnessRows"] == 1
    assert p1["items"][0]["_drilldown"]["metricTags"] == []

    p2 = _records(fake_dao, page=2, page_size=2)
    assert p2["page"] == 2 and p2["totalPages"] == 2
    assert [it["id"] for it in p2["items"]] == [102, 101]
    row102 = p2["items"][0]["_drilldown"]
    assert row102["lotIsNg"] is True
    assert row102["hasCriticalDefect"] is True
    assert row102["isRepeatLot"] is True
    assert row102["defectLevels"] == ["致命"]
    assert row102["defectTypes"] == ["外观", "漏气"]
    assert [g["defectType"] for g in row102["repeatGroups"]] == ["漏气"]
    assert row102["repeatGroups"][0]["lotCount"] == 2
    assert row102["badnessRowsInLot"] == 2
    assert row102["linkedBadnessRows"] == 2
    assert row102["metricTags"] == ["pass_rate", "ppm", "critical", "repeat"]

    p3 = _records(fake_dao, page=9, page_size=2)
    assert p3["items"] == [] and p3["page"] == 9 and p3["totalPages"] == 2

    # 排序 asc/desc
    asc = _records(fake_dao, order="asc")
    assert [it["id"] for it in asc["items"]] == [101, 102, 103, 104]
    desc = _records(fake_dao, order="desc")
    assert [it["id"] for it in desc["items"]] == [104, 103, 102, 101]
    assert any(w["code"] == "badness_unmatched_fb_id" for w in p1["warnings"])
    assert p1["badnessDiagnostics"]["unmatched"] == 1
    assert p1["datasets"][0]["rowCount"] == 4  # 当前数据集返回过滤前总数
    # records 未请求快照对比，但缺省日期时仍会读快照
    assert not any(
        "jac_supplier_profile_snapshot" in c["sql"] for c in fake_dao.calls
    )


def test_records_inspection_metric_ng_level_and_q_filters(fake_dao):
    critical = _records(fake_dao, metric="critical")
    assert critical["metric"] == "critical"
    assert [it["id"] for it in critical["items"]] == [102]

    alias = _records(fake_dao, metric="iqc_critical_cnt")
    assert alias["metric"] == "critical" and alias["requestedMetric"] == "iqc_critical_cnt"
    assert alias["total"] == 1

    ppm = _records(fake_dao, metric="ppm")
    assert [it["id"] for it in ppm["items"]] == [103, 102]
    repeat = _records(fake_dao, metric="repeat")
    assert [it["id"] for it in repeat["items"]] == [103, 102]
    pass_rate = _records(fake_dao, metric="pass_rate")
    assert [it["id"] for it in pass_rate["items"]] == [103, 102]

    ng_only = _records(fake_dao, ng_only=True)
    assert [it["id"] for it in ng_only["items"]] == [103, 102]
    assert ng_only["filters"]["ngOnly"] is True
    assert ng_only["filters"]["ngOnlyApplied"] is True

    lvl = _records(fake_dao, level="A")
    assert [it["id"] for it in lvl["items"]] == [102]
    assert lvl["filters"]["level"] == "致命"
    assert lvl["filters"]["levelRaw"] == "A"
    lvl_c = _records(fake_dao, level="C")
    assert [it["id"] for it in lvl_c["items"]] == [103]

    q_form = _records(fake_dao, q="f3")
    assert [it["id"] for it in q_form["items"]] == [103]
    q_material = _records(fake_dao, q="mat-a")
    assert [it["id"] for it in q_material["items"]] == [103, 102, 101]
    assert _records(fake_dao, q="无匹配关键字")["items"] == []

    # 组合筛选
    combo = _records(fake_dao, metric="ppm", ng_only=True, level="严重")
    assert combo["items"] == []

    # 过滤后分页
    page = _records(fake_dao, q="MAT-A", page=2, page_size=2)
    assert page["total"] == 3 and page["totalPages"] == 2
    assert [it["id"] for it in page["items"]] == [101]


def test_records_badness_dataset_facts_and_linked_inspection(fake_dao):
    data = _records(fake_dao, dataset="badness", metric="all")
    assert data["dataset"] == "badness"
    assert data["datasetLabel"] == "来料不良明细"
    assert data["total"] == 3
    assert [it["id"] for it in data["items"]] == [203, 202, 201]
    assert data["columns"] == list(_badness_rows()[0].keys())
    assert all(set(it.keys()) - {"_drilldown"} <= set(data["columns"]) for it in data["items"])
    for item in data["items"]:
        assert item["_drilldown"]["matched"] is True
        assert item["_drilldown"]["supplierCode"] == SUPPLIER
        assert item["_drilldown"]["linkedInspection"] is not None
        assert item["_drilldown"]["linkedInspection"]["id"] in (102, 103)
    by_id = {it["id"]: it for it in data["items"]}
    assert by_id[201]["_drilldown"]["normalizedLevel"] == "致命"
    assert by_id[201]["_drilldown"]["isCritical"] is True
    assert by_id[201]["_drilldown"]["isRepeatLot"] is True
    assert by_id[201]["_drilldown"]["metricTags"] == [
        "pass_rate", "ppm", "critical", "repeat",
    ]
    assert by_id[201]["_drilldown"]["linkedInspection"]["id"] == 102
    assert by_id[202]["_drilldown"]["normalizedLevel"] == "轻微"
    assert by_id[202]["_drilldown"]["isCritical"] is False
    assert by_id[202]["_drilldown"]["metricTags"] == [
        "pass_rate", "ppm", "repeat",
    ]
    assert by_id[203]["_drilldown"]["normalizedLevel"] == "致命"
    assert by_id[203]["_drilldown"]["isCritical"] is True

    assert [it["id"] for it in _records(fake_dao, dataset="badness", metric="critical")["items"]] == [203, 201]
    assert [it["id"] for it in _records(fake_dao, dataset="badness", metric="repeat")["items"]] == [203, 202, 201]
    assert [it["id"] for it in _records(fake_dao, dataset="badness", level="C")["items"]] == [202]
    assert [it["id"] for it in _records(fake_dao, dataset="badness", q="F3")["items"]] == [202]
    assert _records(fake_dao, dataset="badness", ng_only=True)["total"] == 3
    # unmatched 行不归属任何供应商
    assert all(it["id"] != 204 for it in _records(fake_dao, dataset="badness")["items"])


def test_records_reject_dataset_facts_and_filters(monkeypatch):
    dao = FakeDao()
    monkeypatch.setattr(detail.dao, "query", dao.query)
    data = _records(dao, dataset="reject")
    assert data["dataset"] == "reject"
    assert data["datasetLabel"] == "不合格品处置单"
    assert data["total"] == 3
    assert [it["id"] for it in data["items"]] == [303, 302, 301]
    by_id = {it["id"]: it for it in data["items"]}
    assert by_id[301]["_drilldown"]["normalizedLevel"] == "致命"
    assert by_id[301]["_drilldown"]["isCritical"] is True
    assert by_id[301]["_drilldown"]["isRepeat"] is True
    assert by_id[301]["_drilldown"]["metricTags"] == ["critical", "repeat"]
    assert by_id[302]["_drilldown"]["normalizedLevel"] == "轻微"
    assert by_id[303]["_drilldown"]["supplierCode"] == SUPPLIER
    assert by_id[303]["_drilldown"]["normalizedLevel"] == "严重"
    assert by_id[303]["_drilldown"]["isCritical"] is False
    assert data["filters"]["ngOnlyApplied"] is False

    crit = _records(dao, dataset="reject", metric="critical")
    assert [it["id"] for it in crit["items"]] == [301]
    rep = _records(dao, dataset="reject", metric="repeat")
    assert [it["id"] for it in rep["items"]] == [301]
    lvl_b = _records(dao, dataset="reject", level="B")
    assert [it["id"] for it in lvl_b["items"]] == [303]
    # reject 不支持 pass_rate/ppm
    with pytest.raises(ApiError) as ei:
        _records(dao, dataset="reject", metric="ppm")
    assert ei.value.code == ErrorCode.BAD_PARAM
    # reject 忽略 ng_only
    ignored = _records(dao, dataset="reject", ng_only=True)
    assert ignored["total"] == 3
    assert ignored["filters"]["ngOnlyApplied"] is False


def test_records_quality_issue_dataset_and_level_rejection(monkeypatch):
    dao = FakeDao()
    monkeypatch.setattr(detail.dao, "query", dao.query)
    data = _records(dao, dataset="quality_issue")
    assert data["dataset"] == "quality_issue"
    assert data["datasetLabel"] == "质量改进问题单"
    assert data["total"] == 2
    assert [it["id"] for it in data["items"]] == [402, 401]
    by_id = {it["id"]: it for it in data["items"]}
    # supplier_id 500 通过 inspections 学到的映射解析
    assert by_id[401]["_drilldown"]["supplierCode"] == SUPPLIER
    assert by_id[401]["_drilldown"]["applyNo"] == "Q1"
    assert by_id[401]["_drilldown"]["isRecurring"] is True
    assert by_id[401]["_drilldown"]["severity"] == "严重"
    assert by_id[402]["_drilldown"]["isRecurring"] is False
    assert _records(dao, dataset="quality_issue", q="Q2")["total"] == 1
    with pytest.raises(ApiError) as ei:
        _records(dao, dataset="quality_issue", metric="pass_rate")
    assert ei.value.code == ErrorCode.BAD_PARAM
    with pytest.raises(ApiError) as ei2:
        _records(dao, dataset="quality_issue", level="严重")
    assert ei2.value.code == ErrorCode.BAD_PARAM
    with pytest.raises(ApiError):
        _records(dao, dataset="quality_issue", metric="critical")


def test_records_invalid_params(fake_dao):
    with pytest.raises(ApiError) as ei:
        detail.records("", start="2026-12-03", end="2026-12-03")
    assert ei.value.code == ErrorCode.BAD_PARAM
    with pytest.raises(ApiError) as ei:
        _records(fake_dao, dataset="nope")
    assert ei.value.code == ErrorCode.BAD_PARAM
    with pytest.raises(ApiError) as ei:
        _records(fake_dao, metric="unknown")
    assert ei.value.code == ErrorCode.BAD_PARAM
    with pytest.raises(ApiError) as ei:
        _records(fake_dao, metric="critical", dataset="quality_issue")
    assert ei.value.code == ErrorCode.BAD_PARAM
    with pytest.raises(ApiError) as ei:
        _records(fake_dao, order="sideways")
    assert ei.value.code == ErrorCode.BAD_PARAM
    with pytest.raises(ApiError) as ei:
        _records(fake_dao, q="x" * (detail.MAX_Q_LENGTH + 1))
    assert ei.value.code == ErrorCode.BAD_PARAM
    with pytest.raises(ApiError) as ei:
        _records(fake_dao, level="x" * (detail.MAX_LEVEL_LENGTH + 1))
    assert ei.value.code == ErrorCode.BAD_PARAM
    with pytest.raises(ApiError) as ei:
        _records(fake_dao, start="2026/12/03")
    assert ei.value.code == ErrorCode.BAD_PARAM
    with pytest.raises(ApiError) as ei:
        _records(fake_dao, start="2026-12-04", end="2026-12-03")
    assert ei.value.code == ErrorCode.BAD_TIME_RANGE
    with pytest.raises(ApiError) as ei:
        detail.records(SUPPLIER, start="2026-12-03", end="2026-12-03", page="abc")
    assert ei.value.code == ErrorCode.BAD_PARAM


def test_records_pagination_clamping_and_missing_snapshot_ok(monkeypatch):
    dao = FakeDao()
    monkeypatch.setattr(detail.dao, "query", dao.query)
    data = detail.records(
        SUPPLIER, start="2026-12-03", end="2026-12-03",
        page=0, page_size=9999,
    )
    assert data["page"] == 1
    assert data["pageSize"] == detail.MAX_PAGE_SIZE
    data0 = detail.records(
        SUPPLIER, start="2026-12-03", end="2026-12-03",
        page=1, page_size=0,
    )
    assert data0["pageSize"] == 1
    # 未显式给日期时读快照拿窗口
    with_win = detail.records(SUPPLIER, dataset="inspection")
    assert with_win["window"]["start"] == "2026-12-03"
    assert with_win["window"]["source"] == "snapshot"
    assert any("jac_supplier_profile_snapshot" in c["sql"] for c in dao.calls)


def test_records_source_failure_still_returns_warning(monkeypatch):
    dao = FakeDao(fail_tables={"ods_qms_incoming_badness"})
    monkeypatch.setattr(detail.dao, "query", dao.query)
    data = _records(dao, dataset="inspection")
    assert data["total"] == 4
    assert any(w["code"] == "badness_query_failed" for w in data["warnings"])
    assert data["badnessDiagnostics"]["badnessPresent"] is False
    assert data["badnessDiagnostics"]["rows"] == 0


# ============================================================
# export_csv
# ============================================================
def _parse_csv(csv_text):
    body = csv_text.lstrip("\ufeff")
    return list(csv.reader(io.StringIO(body, newline="")))


def test_export_csv_bom_crlf_columns_and_context(fake_dao):
    out = detail.export_csv(
        SUPPLIER, dataset="inspection", metric="pass_rate",
        start="2026-12-03", end="2026-12-03",
    )
    assert out["csv"].startswith("\ufeff")
    assert "\r\n" in out["csv"]
    raw_cols = list(_inspection_rows()[0].keys())
    assert out["columns"] == raw_cols
    assert out["exportColumns"] == raw_cols + [
        "_drilldown_supplier_code",
        "_drilldown_lot_key",
        "_drilldown_lot_is_ng",
        "_drilldown_normalized_level",
        "_drilldown_is_critical",
        "_drilldown_is_repeat_lot",
        "_drilldown_metric_tags",
        "_drilldown_inspection_id",
    ]
    assert out["total"] == 2 and out["exported"] == 2
    assert out["truncated"] is False
    assert out["filename"] == (
        f"供应商_{SUPPLIER}_批次合格率_2026-12-03_2026-12-03.csv"
    )
    assert out["asciiFilename"] == (
        f"supplier_{SUPPLIER}_pass_rate_2026-12-03_2026-12-03.csv"
    )
    rows = _parse_csv(out["csv"])
    assert rows[0] == out["exportColumns"]
    assert len(rows) == 3
    by_id = {r[out["exportColumns"].index("id")]: r for r in rows[1:]}
    assert set(by_id) == {"102", "103"}
    r102 = by_id["102"]
    assert r102[out["exportColumns"].index("_drilldown_supplier_code")] == SUPPLIER
    assert r102[out["exportColumns"].index("_drilldown_lot_is_ng")] == "true"
    assert r102[out["exportColumns"].index("_drilldown_is_critical")] == "true"
    assert r102[out["exportColumns"].index("_drilldown_is_repeat_lot")] == "true"
    assert r102[out["exportColumns"].index("_drilldown_metric_tags")] == (
        "pass_rate|ppm|critical|repeat"
    )
    r103 = by_id["103"]
    assert r103[out["exportColumns"].index("_drilldown_normalized_level")] == ""
    assert r103[out["exportColumns"].index("_drilldown_metric_tags")] == (
        "pass_rate|ppm|repeat"
    )


def test_export_csv_badness_truncation_and_filters(fake_dao):
    out = detail.export_csv(
        SUPPLIER, dataset="badness", metric="critical",
        start="2026-12-03", end="2026-12-03",
        max_export_rows=1,
    )
    assert out["total"] == 2
    assert out["exported"] == 1
    assert out["truncated"] is True
    assert any(w["code"] == "export_truncated" for w in out["warnings"])
    assert out["filename"].startswith(f"供应商_{SUPPLIER}_致命缺陷数_")
    assert "_drilldown_normalized_level" in out["exportColumns"]
    assert "_drilldown_is_critical" in out["exportColumns"]
    rows = _parse_csv(out["csv"])
    assert len(rows) == 2
    # critical 明细两行都是致命级别；截断仅保留第一条（按 id 倒序 203）
    crit_idx = out["exportColumns"].index("_drilldown_is_critical")
    assert rows[1][crit_idx] == "true"
    assert rows[1][out["exportColumns"].index("id")] == "203"

    bad_all = detail.export_csv(
        SUPPLIER, dataset="badness", metric="all",
        start="2026-12-03", end="2026-12-03",
    )
    assert bad_all["total"] == 3
    assert bad_all["filename"].startswith(
        f"供应商_{SUPPLIER}_来料不良明细_"
    )
    # 对象值（linkedInspection 仅存在于页面事实中，不在导出列）与字段一致性
    assert bad_all["exported"] == 3


def test_export_csv_rejects_unsupported_metric(fake_dao):
    with pytest.raises(ApiError) as ei:
        detail.export_csv(
            SUPPLIER, dataset="reject", metric="ppm",
            start="2026-12-03", end="2026-12-03",
        )
    assert ei.value.code == ErrorCode.BAD_PARAM


def test_incoming_reference_query_does_not_select_missing_reject_supplier_id(monkeypatch):
    """生产 ods_qms_reject_disposition 没有 supplier_id 列，参考查询不得 SELECT 它。"""
    fake = FakeDao()
    real_query = fake.query

    def guarded_query(sql, params=None, *, limit=None):
        if "ods_qms_reject_disposition" in sql and "supplier_id" in sql:
            raise RuntimeError('Column "supplier_id" does not exist')
        return real_query(sql, params, limit=limit)

    monkeypatch.setattr(detail.dao, "query", guarded_query)
    data = detail.summary(SUPPLIER)
    codes = {w.get("code") for w in data.get("warnings") or []}
    assert "reject_refs_query_failed" not in codes
    reject_sql = [
        c["sql"] for c in fake.calls
        if "ods_qms_reject_disposition" in c["sql"]
    ]
    assert reject_sql and all("supplier_id" not in sql for sql in reject_sql)
    # 过程参数表仍有 supplier_id 时继续保留 id→code 解析能力
    proc_sql = [
        c["sql"] for c in fake.calls
        if "ods_srm_process_param " in c["sql"] and "detail" not in c["sql"]
    ]
    assert proc_sql and any("supplier_id" in sql for sql in proc_sql)
