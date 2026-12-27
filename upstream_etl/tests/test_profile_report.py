import csv
import json
from datetime import date
from pathlib import Path

from profile.config import load_weights
from profile.engine import compute_profile
from profile.report import write_outputs
from profile.sources import SourceWarning


def _fake_sources():
    return {
        "inspections": [
            {"id": 1, "form_no": "F1", "supplier_code": "HW001", "supplier_name": "博世",
             "final_judgment": "合格", "poor_number": 0, "qualified_number": 100, "aog_number": 0,
             "code": "M1", "inspector_date": "2026-12-20"},
        ],
        "badness": [],
        "process_params": [],
        "process_details": [],
        "quality_issues": [],
        "reject_dispositions": [],
        "delivery": [
            {"supplier_code": "HW001", "delay_days": 0, "shortage_qty": 0, "order_qty": 50},
        ],
        "warnings": [SourceWarning("demo_warn", "示例告警")],
        "counts": {"inspections": 1, "delivery": 1},
        "delivery_available": True,
        "delivery_error": None,
    }


def test_engine_and_report_outputs(tmp_path: Path):
    weights = load_weights()
    result = compute_profile(
        _fake_sources(), weights, snapshot=date(2026, 12, 25),
        start=date(2026, 11, 28), end=date(2026, 12, 25),
    )
    report = result["report"]
    assert report["supplier_count"] == 1
    s = report["suppliers"][0]
    assert s["supplier_code"] == "HW001"
    assert s["supplier_name"] == "博世"
    assert set(s["missing_dims"]) >= {"process", "rectify", "change", "claim"}
    assert any(w["code"] == "demo_warn" for w in report["warnings"])

    paths = write_outputs(result, tmp_path, dump_events=True, check_sources=True)
    data = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    assert data["window"]["days"] == 28
    assert data["suppliers"][0]["supplier_code"] == "HW001"
    assert Path(paths["sources"]).is_file()

    with Path(paths["summary_csv"]).open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["supplier_code"] == "HW001"
    assert rows[0]["dim_incoming_score"] == "100.0"

    with Path(paths["indicators_csv"]).open(encoding="utf-8-sig") as fh:
        long_rows = list(csv.DictReader(fh))
    assert {r["dim_code"] for r in long_rows} == {"incoming", "process", "delivery", "rectify", "change", "claim"}
    assert rows[0]["ind_iqc_pass_rate"] == "100.0"


def test_engine_supplier_filter_and_missing_filter_warning():
    weights = load_weights()
    res = compute_profile(
        _fake_sources(), weights, snapshot=date(2026, 12, 25),
        start=date(2026, 11, 28), end=date(2026, 12, 25),
        supplier_filter=["hw001"],
    )
    assert [s["supplier_code"] for s in res["report"]["suppliers"]] == ["HW001"]

    res2 = compute_profile(
        _fake_sources(), weights, snapshot=date(2026, 12, 25),
        start=date(2026, 11, 28), end=date(2026, 12, 25),
        supplier_filter=["HW999"],
    )
    assert res2["report"]["supplier_count"] == 0
    assert any(w["code"] == "supplier_filter_not_found" for w in res2["report"]["warnings"])
