from datetime import date

from profile import metrics as M
from profile.config import load_weights
from profile.identity import SupplierResolver, norm_code, norm_name


def test_identity_normalizes_and_maps_by_id_and_name():
    assert norm_code(" hw001 ") == "HW001"
    assert norm_name(" 博 世 ") == "博世"
    r = SupplierResolver()
    r.learn_rows([{"supplier_code": "HW001", "supplier_name": "博世", "supplier_id": 354126}])
    assert r.resolve({"supplier_name": "博世"}) == ("HW001", "博世")
    assert r.resolve({"supplier_id": 354126}) == ("HW001", "博世")
    code, _ = r.resolve({"supplier_name": "未知厂"}, table="t")
    assert code.startswith("unresolved:")
    assert r.unresolved


def test_incoming_metrics():
    weights = load_weights()
    r = SupplierResolver()
    inspections = [
        {"id": 1, "form_no": "F1", "supplier_code": "HW001", "supplier_name": "A",
         "final_judgment": "合格", "poor_number": 0, "qualified_number": 100, "aog_number": 0, "code": "M1"},
        {"id": 2, "form_no": "F2", "supplier_code": "HW001", "supplier_name": "A",
         "final_judgment": "不合格", "poor_number": 10, "qualified_number": 90, "aog_number": 0, "code": "M1"},
        {"id": 3, "form_no": "F3", "supplier_code": "HW001", "supplier_name": "A",
         "final_judgment": "不合格", "poor_number": 5, "qualified_number": 95, "aog_number": 0, "code": "M1"},
    ]
    badness = [
        {"fb_id": 2, "defect_type": "尺寸", "defect_level": "A", "poor_number": 10},
        {"fb_id": 3, "defect_type": "尺寸", "defect_level": "C", "poor_number": 5},
    ]
    out, meta = M.compute_incoming(inspections, badness, r, weights)
    m = out["HW001"]
    assert m["iqc_pass_rate"] == round(1 / 3 * 100, 2)
    assert m["iqc_ppm"] == round(15 / 300 * 1_000_000, 2)
    assert m["iqc_critical_cnt"] == 1.0  # 仅 F2 有致命(A)
    # 两个 NG 批次同物料同缺陷类型 → 均算重复
    assert m["iqc_repeat_rate"] == 100.0
    assert meta["diag"]["badness"]["matched"] == 2


def test_incoming_missing_returns_none_when_no_badness():
    weights = load_weights()
    r = SupplierResolver()
    inspections = [
        {"id": 1, "form_no": "F1", "supplier_code": "HW001", "final_judgment": "合格",
         "poor_number": 0, "qualified_number": 100},
    ]
    out, _ = M.compute_incoming(inspections, [], r, weights)
    assert out["HW001"]["iqc_critical_cnt"] is None
    assert out["HW001"]["iqc_repeat_rate"] is None
    assert out["HW001"]["iqc_pass_rate"] == 100.0


def test_process_metrics_cpk_and_red():
    weights = load_weights()
    r = SupplierResolver()
    params = [{"id": 10, "supplier_code": "HW001", "supplier_name": "A", "bom_code": "B1"}]
    # 19 个在 5 附近 + 1 个 20 超上限；20 同时超出均值 3σ → spc_red=1, spc_judge≥1
    vals = [5.0] * 19 + [20.0]
    details = []
    for i, v in enumerate(vals):
        details.append({
            "id": i, "process_param_id": 10, "check_item_name": "尺寸A", "detect_value": v,
            "lower_limit": 0, "upper_limit": 10, "check_conclusion": "合格",
        })
    out, _ = M.compute_process(params, details, r, weights)
    m = out["HW001"]
    assert m["spc_red"] == 1.0
    assert m["cpk_min"] is not None and m["cpk_min"] < 1.33
    assert m["cpk_ok_pct"] == 0.0
    assert m["spc_judge"] >= 1.0


def test_delivery_metrics():
    rows = [
        {"supplier_code": "hw001", "delay_days": 0, "shortage_qty": 0, "order_qty": 100},
        {"supplier_code": "hw001", "delay_days": 4, "shortage_qty": 2, "order_qty": 100},
    ]
    out = M.compute_delivery(rows)
    m = out["HW001"]
    assert m["otd_rate"] == 50.0
    assert m["avg_delay_days"] == 2.0
    assert m["shortage_rate"] == 1.0


def test_rectify_metrics():
    weights = load_weights()
    r = SupplierResolver()
    r.learn(code="HW001", name="A", supplier_id=717)
    issues = [
        {"id": 1, "supplier_id": 717, "problem_code": "P1", "status": "2",
         "required_date": "2026-12-20", "actual_completion_time": "2026-12-19", "d8_summary_date": "2026-12-21"},
        {"id": 2, "supplier_id": 717, "problem_code": "P1", "status": "1",
         "required_date": "2026-12-20", "actual_completion_time": None, "d8_summary_date": "2026-12-21"},
        {"id": 3, "supplier_id": 717, "problem_code": "P2", "status": "1",
         "required_date": "2026-12-21", "actual_completion_time": None, "d8_summary_date": "2026-12-22"},
    ]
    out, _ = M.compute_rectify(issues, r, date(2026, 12, 25), weights)
    m = out["HW001"]
    assert m["rw_close_rate"] == round(1 / 3 * 100, 2)
    assert m["rw_overdue"] == 2.0
    assert m["rw_8d_ontime_rate"] == 100.0
    assert m["rw_recurrence"] == 1.0  # P1 出现 2 次


def test_change_and_claim_from_reject_disposition():
    weights = load_weights()
    r = SupplierResolver()
    r.learn(code="HW001", name="A")
    rejects = [
        {"id": 1, "form_no": "R1", "supplier_code": "HW001", "final_mode": "让步接收",
         "disposal_opinion": "让步接收", "decision_opinion": "同意", "code": "M1",
         "defect_level": "B", "poor_number": "2", "checkout_number": "J1", "checkout_data": "2026-12-10"},
        {"id": 2, "form_no": "R2", "supplier_code": "HW001", "final_mode": "退货",
         "disposal_opinion": "退货", "decision_opinion": "不同意", "code": "M1",
         "defect_level": "B", "poor_number": "4", "checkout_number": "J2", "checkout_data": "2026-12-11"},
    ]
    inspections = []
    issues = [
        {"id": 9, "supplier_id": None, "problem_code": "ECN-1", "title": "变更申请",
         "problem_scenario": "工程变更", "claim_amount": None, "issue_date": "2026-12-12"},
    ]
    out, meta = M.compute_change_and_claim(rejects, issues, inspections, r, date(2026, 12, 25), weights)
    m = out["HW001"]
    assert m["chg_cnt"] == 1.0
    assert m["chg_material_cnt"] == 1.0
    assert m["claim_cnt"] == 1.0
    # B→严重→200 元/件，4 件 → 800 元 → 0.08 万元
    assert m["claim_amount"] == round(4 * 200 / 10000.0, 4)
    assert meta["change_events"] and meta["claim_events"]


def test_claim_prefers_srm_amount():
    weights = load_weights()
    r = SupplierResolver()
    r.learn(code="HW001", name="A", supplier_id=717)
    issues = [
        {"id": 9, "supplier_id": 717, "problem_code": "P1", "title": "", "problem_scenario": "",
         "claim_amount": 50000, "issue_date": "2026-12-12"},
    ]
    out, _ = M.compute_change_and_claim([], issues, [], r, date(2026, 12, 25), weights)
    assert out["HW001"]["claim_amount"] == round(50000 / 10000.0, 4)
