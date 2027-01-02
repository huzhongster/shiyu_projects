# -*- coding: utf-8 -*-
"""供应商画像来料口径（与 upstream_etl 对齐）离线单测。"""
from __future__ import annotations

import pytest

from services import supplier_profile_rules as rules


def _insp(
    rid,
    *,
    code="HW0005",
    name="测试供应商",
    form_no=None,
    judgment="合格",
    poor=0,
    qualified=100,
    aog=0,
    material="MAT-A",
    date="2026-12-03",
):
    return {
        "id": rid,
        "form_no": form_no if form_no is not None else f"F{rid}",
        "final_judgment": judgment,
        "supplier_code": code,
        "supplier_name": name,
        "code": material,
        "name": material,
        "poor_number": poor,
        "qualified_number": qualified,
        "aog_number": aog,
        "inspector_date": date,
    }


def _bad(rid, fb_id, level="致命", dtype="漏气", *, code="HW0005", name="测试供应商"):
    return {
        "id": rid,
        "fb_id": fb_id,
        "defect_level": level,
        "defect_type": dtype,
        "supplier_code": code,
        "supplier_name": name,
    }


def _weights():
    return rules.load_weights()


def test_norm_code_and_name():
    assert rules.norm_code("  hw0005 ") == "HW0005"
    assert rules.norm_code("") is None
    assert rules.norm_code("none") is None
    assert rules.norm_code("-") is None
    assert rules.norm_name(" 上海 保隆 ") == "上海保隆"
    assert rules.norm_name("   ") is None


def test_judge_ok_ng_takes_precedence_and_unknown():
    ok = ["合格", "OK"]
    ng = ["不合格", "NG"]
    assert rules.judge_ok("合格", ok, ng) is True
    assert rules.judge_ok("不合格", ok, ng) is False
    assert rules.judge_ok("NG", ok, ng) is False
    assert rules.judge_ok("", ok, ng) is None
    assert rules.judge_ok("待定", ok, ng) is None


def test_analyze_incoming_lot_aggregation_and_diagnostics():
    w = _weights()
    resolver = rules.SupplierResolver()
    inspections = [
        _insp(101, form_no="F1", judgment="合格", poor=0, qualified=100),
        # 同一批次两条检验：一条合格一条不合格 → 整批不合格
        _insp(102, form_no="F2", judgment="合格", poor=4, qualified=46),
        _insp(103, form_no="F2", judgment="不合格", poor=6, qualified=44),
        _insp(104, form_no=None, judgment="", poor=0, qualified=0, aog=0),
    ]
    badness = [
        _bad(201, 102, "A", "漏气"),     # A → 致命
        _bad(202, 103, "c", "漏气"),     # c → 轻微，重复组与 F2 同 material+defect
        _bad(203, 104, "", "漏气"),       # 空等级不致命；与 F2 形成重复组
        _bad(204, 999, "致命", "无关"),   # 无法关联 → unmatched，不归属供应商
    ]
    resolver.learn_rows(inspections)
    analysis = rules.analyze_incoming(inspections, badness, resolver, w)

    metrics, meta = rules.compute_incoming(inspections, badness, resolver, w)
    assert metrics == analysis.metrics
    assert meta["diag"]["badness"] == {"badness_rows": 4, "matched": 3, "unmatched": 1}
    assert meta["diag"]["suppliers"] == 1

    m = metrics["HW0005"]
    # 3 批：F1 合格、F2 不合格、104 无判定按不合格；合格率 1/3
    assert m["iqc_pass_rate"] == 33.33
    # 不合格数量 10，合格数量 190，检验数量 200 → 50000 PPM
    assert m["iqc_ppm"] == 50000.0
    # A 归一为致命，F2 含致命缺陷；空等级不算致命
    assert m["iqc_critical_cnt"] == 1
    # 不合格批次 F2/F104 同属（MAT-A, 漏气）组，2 个重复 lot ⇒ 100%
    assert m["iqc_repeat_rate"] == 100.0

    facts = analysis.lot_facts["HW0005"]
    assert facts["totalLots"] == 3
    assert facts["okLots"] == 1
    assert facts["ngLots"] == 2
    assert facts["poorSum"] == 10.0
    assert facts["qualifiedSum"] == 190.0
    assert facts["repeatMinLots"] == 2
    assert analysis.is_critical_lot("HW0005", "HW0005\u0001F2")
    assert analysis.is_repeat_lot("HW0005", "HW0005\u0001F2")
    assert analysis.bad_diag["matched"] == 3
    assert analysis.badness_present is True


def test_analyze_incoming_no_badness_nulls_critical_and_repeat():
    w = _weights()
    inspections = [
        _insp(1, form_no="F1", judgment="合格", poor=0, qualified=10),
        _insp(2, form_no="F2", judgment="不合格", poor=2, qualified=8),
    ]
    resolver = rules.SupplierResolver()
    resolver.learn_rows(inspections)
    analysis = rules.analyze_incoming(inspections, [], resolver, w)
    m = analysis.metrics["HW0005"]
    assert m["iqc_pass_rate"] == 50.0
    assert m["iqc_ppm"] == 100000.0
    assert m["iqc_critical_cnt"] is None
    assert m["iqc_repeat_rate"] is None
    assert analysis.badness_present is False
    assert analysis.bad_diag == {"badness_rows": 0, "matched": 0, "unmatched": 0}


def test_analyze_incoming_aog_fallback_only_when_units_zero():
    w = _weights()
    inspections = [
        _insp(1, code="S1", form_no="F1", judgment="合格", poor=0, qualified=0, aog=10),
        _insp(2, code="S2", form_no="F2", judgment="合格", poor=0, qualified=4, aog=10),
    ]
    resolver = rules.SupplierResolver()
    resolver.learn_rows(inspections)
    analysis = rules.analyze_incoming(inspections, [], resolver, w)
    f1 = analysis.lot_facts["S1"]
    assert f1["units"] == 10.0 and f1["usedAog"] is True
    assert analysis.metrics["S1"]["iqc_ppm"] == 0.0
    f2 = analysis.lot_facts["S2"]
    assert f2["units"] == 4.0 and f2["usedAog"] is False


def test_analyze_incoming_zero_denominator_gives_null_ppm():
    w = _weights()
    inspections = [_insp(1, form_no="F1", judgment="不合格", poor=0, qualified=0, aog=0)]
    resolver = rules.SupplierResolver()
    resolver.learn_rows(inspections)
    analysis = rules.analyze_incoming(inspections, [], resolver, w)
    assert analysis.metrics["HW0005"]["iqc_ppm"] is None


def test_supplier_resolution_learns_from_multiple_sources():
    resolver = rules.SupplierResolver()
    resolver.learn_rows([
        {"supplier_code": None, "supplier_name": "仅名称供应商", "supplier_id": 9},
        {"supplier_code": "HW0005", "supplier_name": "上海 保隆", "supplier_id": 500},
        {"supplier_code": None, "supplier_name": "别名", "supplier_id": None},
    ])
    code, name = resolver.resolve({"supplier_name": "上海保隆"}, table="t")
    assert code == "HW0005" and name == "上海 保隆"
    code, _ = resolver.resolve({"supplier_id": 500}, table="t")
    assert code == "HW0005"
    code, _ = resolver.resolve({"supplier_id": "", "supplier_name": "未知"}, table="t")
    assert code == "unresolved:未知"


def test_defect_type_of_defaults_to_unknown():
    assert rules.defect_type_of({"defect_type": "  "}) == "未知"
    assert rules.defect_type_of({"defect_type": " 毛刺 "}) == "毛刺"
    assert rules.defect_type_of({}) == "未知"


def test_incoming_definitions_shape():
    defs = rules.incoming_definitions(_weights())
    assert defs["weightsVersion"]
    assert defs["criticalLevel"] == "致命"
    assert defs["repeatMinLots"] == 2
    assert defs["useAogWhenZero"] is True
    assert set(defs["defectLevelMap"]) >= {"致命", "A", "严重", "轻微"}
    keys = [f["key"] for f in defs["formulas"]]
    assert keys == [
        "iqc_pass_rate", "iqc_ppm", "iqc_critical_cnt", "iqc_repeat_rate",
    ]
    for item in defs["formulas"]:
        assert item["formula"] and item["rule"]
    assert [i["key"] for i in defs["indicators"]] == keys


def test_profile_config_error_when_missing(tmp_path):
    with pytest.raises(rules.ProfileConfigError):
        rules.load_weights(tmp_path / "missing.json")
