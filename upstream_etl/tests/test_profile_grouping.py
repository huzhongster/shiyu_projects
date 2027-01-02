from datetime import date

from profile.config import load_weights
from profile.engine import compute_profile
from profile.grouping import to_five_dims


def _sources():
    return {
        "inspections": [
            {"id": 1, "form_no": "F1", "supplier_code": "HW001", "supplier_name": "示例供应商",
             "final_judgment": "合格", "poor_number": 0, "qualified_number": 100,
             "aog_number": 0, "code": "M1", "inspector_date": "2026-12-20"},
        ],
        "badness": [],
        "process_params": [],
        "process_details": [],
        "quality_issues": [],
        "reject_dispositions": [
            {"id": 11, "form_no": "R1", "supplier_code": "HW001", "supplier_name": "示例供应商",
             "code": "M1", "name": "物料一", "final_mode": "让步接收",
             "decision_opinion": "", "disposal_opinion": "", "poor_number": 2,
             "defect_level": "严重", "checkout_data": "2026-12-20"},
            {"id": 12, "form_no": "R2", "supplier_code": "HW001", "supplier_name": "示例供应商",
             "code": "M2", "name": "物料二", "final_mode": "退货",
             "decision_opinion": "", "disposal_opinion": "", "poor_number": 3,
             "defect_level": "轻微", "checkout_data": "2026-12-21"},
        ],
        "delivery": [{"supplier_code": "HW001", "delay_days": 0, "shortage_qty": 0, "order_qty": 10}],
        "warnings": [], "counts": {}, "delivery_available": True, "delivery_error": None,
    }


def test_five_dims_merge_keeps_total_grade_and_risk():
    weights = load_weights()
    result = compute_profile(
        _sources(), weights, snapshot=date(2026, 12, 25),
        start=date(2026, 11, 28), end=date(2026, 12, 25),
    )
    supplier = result["report"]["suppliers"][0]
    five = to_five_dims(supplier)
    assert [d["code"] for d in five] == [
        "incoming", "process", "delivery", "rectify", "change_claim",
    ]
    assert round(sum(float(d["contribution"] or 0) for d in five), 2) == supplier["total_score"]
    merged = five[-1]
    assert merged["name"] == "变更与索赔"
    assert merged["weight"] == 20.0
    assert [i["key"] for i in merged["indicators"]] == [
        "chg_cnt", "chg_material_cnt", "claim_cnt", "claim_amount",
    ]
    assert [i["weight"] for i in merged["indicators"]] == [35.0, 15.0, 30.0, 20.0]
    assert {i["sourceDim"] for i in merged["indicators"]} == {"change", "claim"}


def test_change_claim_missing_semantics():
    change = {
        "code": "change", "name": "变更频次", "weight": 10, "score": 80.0,
        "contribution": 8.0, "missing": True,
        "indicators": [
            {"key": "chg_cnt", "weight": 70, "value": None, "score": None},
            {"key": "chg_material_cnt", "weight": 30, "value": None, "score": None},
        ],
    }
    claim = {
        "code": "claim", "name": "索赔", "weight": 10, "score": 90.0,
        "contribution": 9.0, "missing": False,
        "indicators": [
            {"key": "claim_cnt", "weight": 60, "value": 1, "score": 85.0},
            {"key": "claim_amount", "weight": 40, "value": 0.0, "score": 100.0},
        ],
    }
    dims = to_five_dims({"dims": [change, claim]})
    assert len(dims) == 1
    merged = dims[0]
    assert merged["code"] == "change_claim"
    assert merged["contribution"] == 17.0
    assert merged["score"] == 85.0
    assert merged["missing"] is False
    assert merged["missingParts"] == ["change"]

    claim["missing"] = True
    only_missing = to_five_dims({"dims": [change, claim]})[0]
    assert only_missing["missing"] is True
    assert only_missing["missingParts"] == ["change", "claim"]
