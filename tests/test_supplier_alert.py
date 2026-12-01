# -*- coding: utf-8 -*-
"""tests/test_supplier_alert.py —— 供应商预警的**规则引擎与推送幂等**。

这组用例回答一个问题：**"异常真的会自动推到责任人手上吗，会不会重复推？"**

钉住的性质
----------
1. 规则字典可加载且自洽：19 条、编码唯一、``op`` 都在实现的支持集里。
2. SPC 规则码两侧归一：判异明细给 ``SUP-SPC-R1``、字典里写 ``R1``，不归一
   就永远命中不了 —— 这种错配不会报错，只会静默少推预警。
3. 二级阈值抬档：``Cpk < 1.33`` 判异、``< 1.0`` 抬成红灯，且只出一条记录。
4. 命中清单红灯在前：推送正文的"主规则"取第一条，排序错了会把轻微问题
   当主因推给质量部。
5. 干净供应商不许出红灯（误报比漏报更容易毁掉演示）。
6. ``push`` 按 ``alert_id={date}-{code}`` 幂等：同一期重扫不能刷出两条推送。
7. ``close_superseded`` 只动历史快照：当期预警必须人工处置，不能被下一轮
   扫描自动关掉（那等于把问题藏起来）。

前 5 条零依赖；后 2 条需要归档库（``jac_agent``），不可达时 skip。
"""
from __future__ import annotations

import json

import pytest

from services import supplier_alert as A

#: 测试专用供应商编码（用例结束会删干净，不污染演示数据）
TEST_CODE = "SUP-TEST-ALERT"

#: 一条"哪里都不好"的供应商卡：高风险 + 一票否决 + 评级暴跌 + Cpk 极低
BAD_CARD = {
    "code": TEST_CODE,
    "name": "测试用供应商",
    "score": 51.9,
    "prevScore": 70.8,
    "grade": "E",
    "gradeLabel": "淘汰",
    "risk": "高",
    "riskScore": 55.8,
    "veto": True,
    "childScore": 30.0,
    "metrics": {"cpk_min": 0.48, "spc_red": 3, "iqc_critical_cnt": 1},
}

#: 各项都健康的供应商卡
GOOD_CARD = {
    "code": "SUP-TEST-GOOD",
    "name": "健康供应商",
    "score": 96.0,
    "prevScore": 95.0,
    "grade": "A",
    "gradeLabel": "优秀",
    "risk": "低",
    "riskScore": 4.0,
    "veto": False,
    "childScore": 95.0,
    "metrics": {
        "cpk_min": 1.8, "spc_red": 0, "spc_judge": 0, "rw_overdue": 0,
        "cert_days_left": 300, "iqc_pass_rate": 99.8, "otd_rate": 99.0,
        "iqc_critical_cnt": 0,
    },
}


# ============================================================
# 1) 规则字典
# ============================================================
def test_rules_dictionary_is_consistent():
    rules = A.rules()
    assert len(rules) == 19, f"规则条数变了：{len(rules)}"
    codes = [r["code"] for r in rules]
    assert len(set(codes)) == len(codes), "规则编码重复"
    assert all(r["name"] and r["target"] for r in rules), "规则缺名称 / 责任人部门"
    assert {r["level"] for r in rules} <= {"红灯", "判异", "预警"}
    assert {r["op"] for r in rules} <= {"eq", "ne", "gt", "gte", "lt", "lte", "in", "drop"}
    assert sum(r["push"] for r in rules) > 0, "至少要有一条自动推送规则"


def test_spc_rules_are_declared():
    codes = {r["code"] for r in A.rules()}
    assert {"SUP-SPC-R%d" % i for i in range(1, 9)} <= codes
    for rule in A.rules():
        if rule["code"].startswith("SUP-SPC-"):
            assert rule["metric"] == "spc_rules"
            assert rule["op"] == "in", "SPC 规则靠集合匹配，不能写成数值比较"


# ============================================================
# 2) 规则码归一
# ============================================================
def test_bare_rule_strips_prefix():
    assert A._bare_rule("SUP-SPC-R1") == "R1"
    assert A._bare_rule("SUP-RISK-HIGH") == "RISK-HIGH"
    assert A._bare_rule("R1") == "R1"
    assert A._bare_rule(None) == ""


def test_in_op_matches_across_prefix_forms():
    """字典写 R1、明细给 SUP-SPC-R1，两向都要能命中。"""
    assert A._cmp("in", ["SUP-SPC-R1"], "R1") is True
    assert A._cmp("in", ["R1"], "SUP-SPC-R1") is True
    assert A._cmp("in", ["SUP-SPC-R2"], "R1") is False
    assert A._cmp("in", [], "R1") is False


def test_cmp_returns_false_when_value_missing():
    assert A._cmp("lt", None, 1.33) is False, "无数据不能算命中"
    assert A._cmp("drop", "E", 1) is False, "drop 由 _grade_drop 处理"


# ============================================================
# 3) 命中清单
# ============================================================
def test_bad_supplier_hits_expected_rules():
    hits = A.evaluate(BAD_CARD, prev_grade="B")
    codes = [h["ruleCode"] for h in hits]
    assert "SUP-RISK-HIGH" in codes
    assert "SUP-CPK-LOW" in codes
    assert "SUP-GRADE-DROP" in codes, "E vs B 掉了 3 档"
    assert "SUP-SCORE-DROP" in codes, "51.9 vs 70.8 掉了 18.9 分"
    assert "SUP-PENETRATION" in codes, "子件 30 分 < 60"
    assert hits[0]["alarmLevel"] == "红灯", "红灯必须排在前面（推送正文取首条）"
    assert all(h["alarmLevel"] == "红灯" for h in hits[:2])


def test_cpk_escalates_to_red_at_1_0():
    hits = {h["ruleCode"]: h for h in A.evaluate(BAD_CARD)}
    cpk = hits["SUP-CPK-LOW"]
    assert cpk["alarmLevel"] == "红灯", "Cpk < 1.0 必须抬档到红灯"
    assert float(cpk["threshold"]) == pytest.approx(1.0)
    assert cpk["metricValue"] == pytest.approx(0.48)

    mild = dict(BAD_CARD, metrics={"cpk_min": 1.2})
    mild_hits = {h["ruleCode"]: h for h in A.evaluate(mild)}
    assert mild_hits["SUP-CPK-LOW"]["alarmLevel"] == "判异", "1.0 ≤ Cpk < 1.33 只判异"


def test_spc_rule_codes_flow_through_evaluate():
    hits = A.evaluate(BAD_CARD, spc_rules=["SUP-SPC-R1", "R5"])
    levels = {h["ruleCode"]: h["alarmLevel"] for h in hits}
    assert levels.get("SUP-SPC-R1") == "红灯"
    assert levels.get("SUP-SPC-R5") == "判异"


def test_good_supplier_has_no_red():
    hits = A.evaluate(GOOD_CARD)
    assert [h["ruleCode"] for h in hits if h["alarmLevel"] == "红灯"] == []
    assert "SUP-RISK-HIGH" not in [h["ruleCode"] for h in hits]


def test_only_push_filters_non_push_rules():
    all_hits = A.evaluate(BAD_CARD)
    push_hits = A.evaluate(BAD_CARD, only_push=True)
    assert push_hits, "至少要命中一条可推送规则"
    assert all(h["push"] == 1 for h in push_hits)
    assert len(push_hits) < len(all_hits), "存在 push=0 的规则才谈得上过滤"


def test_summary_matches_rules():
    out = A.summary()
    rules = A.rules()
    assert out["total"] == len(rules)
    assert sum(out["byLevel"].values()) == len(rules)
    assert sum(out["byDim"].values()) == len(rules)


def test_rules_file_is_valid_json():
    payload = json.loads(A.RULES_FILE.read_text(encoding="utf-8"))
    assert isinstance(payload, dict) and isinstance(payload.get("rules"), list)


# ============================================================
# 6/7) 推送幂等与闭环边界（需要归档库）
# ============================================================
@pytest.fixture()
def archive():
    """归档库（``jac_agent``）句柄，用完删掉测试行。"""
    from dao import base as dao

    try:
        dao.query("SELECT alert_id FROM jac_supplier_alert LIMIT 1")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"归档库不可达：{type(e).__name__}: {e}")
    yield dao
    dao.execute("DELETE FROM jac_supplier_alert WHERE supplier_code=%s", [TEST_CODE])


@pytest.mark.slow
def test_push_is_idempotent_by_alert_id(archive):
    from services import supplier_score as svc_score

    date_part = str(svc_score.latest_snapshot())
    hits = A.evaluate(BAD_CARD)
    assert hits

    first = A.push(BAD_CARD, hits, date_part=date_part)
    assert first["alert_id"] == f"{date_part}-{TEST_CODE}"
    n1 = archive.count("jac_supplier_alert", "supplier_code=%s", [TEST_CODE])

    second = A.push(BAD_CARD, hits, date_part=date_part)
    n2 = archive.count("jac_supplier_alert", "supplier_code=%s", [TEST_CODE])

    assert n1 == n2 == 1, f"同一期重扫不应新增推送（{n1} → {n2}）"
    assert second["fingerprint"] == first["fingerprint"]
    assert second["title"] == first["title"]

    row = archive.query_one(
        "SELECT alert_id, status, target_person, rule_code, snapshot_date "
        "FROM jac_supplier_alert WHERE alert_id=%s",
        [first["alert_id"]],
    )
    assert row and row["status"] == "open"
    assert row["rule_code"] == hits[0]["ruleCode"], "主规则取排序后的第一条（红灯优先）"
    assert row["rule_code"] in {"SUP-CPK-LOW", "SUP-RISK-HIGH"}


@pytest.mark.slow
def test_close_superseded_leaves_current_period_open(archive):
    """当期预警不能被"下一轮扫描"自动闭环。"""
    from services import supplier_score as svc_score

    date_part = str(svc_score.latest_snapshot())
    hits = A.evaluate(BAD_CARD)
    A.push(BAD_CARD, hits, date_part=date_part)

    A.close_superseded(date_part)

    row = archive.query_one(
        "SELECT status FROM jac_supplier_alert WHERE supplier_code=%s", [TEST_CODE]
    )
    assert row and row["status"] == "open", f"当期预警被自动关闭了：{row}"
