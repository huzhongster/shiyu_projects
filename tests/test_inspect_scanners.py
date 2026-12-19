# -*- coding: utf-8 -*-
"""tests/test_inspect_scanners.py —— 五个巡检扫描器的纯函数单测。

为什么全部走 ``data=`` / ``loader=`` 注入
    扫描器的价值在于"指标 → 三档等级"的映射规则，而不是它连的哪个库。
    注入假数据后这里可以零依赖、零 DB 地钉死每一条阈值边界，
    真库跑通由 ``tests/test_inspect_api.py`` 与 ``tools/e2e_web.mjs`` 覆盖。

（本项目未安装 pytest_asyncio，用例一律同步。）
"""
from __future__ import annotations

import pytest

from routes.api_v1.envelope import fmt_time, now
from services import inspect_scanners as S

RESULT_KEYS = {"findings", "violations", "scanned", "watermark", "note"}
FINDING_KEYS = {
    "kind", "level", "source", "subject", "title", "detail", "metric", "value",
    "threshold", "rule_code", "rule_name", "bucket", "occurred_at", "payload",
}


# ============================================================
# 通用契约
# ============================================================
def _check_result_shape(res: dict) -> None:
    assert RESULT_KEYS <= set(res), f"扫描结果缺键: {RESULT_KEYS - set(res)}"
    assert isinstance(res["findings"], list)
    for f in res["findings"]:
        assert FINDING_KEYS <= set(f), f"Finding 缺键: {FINDING_KEYS - set(f)}"
        assert f["level"] in S.LEVELS, f"非法等级 {f['level']}"
        assert f["subject"], "Finding 必须有 subject（去重指纹用）"
        assert f["bucket"], "Finding 必须有 bucket（去重时间桶）"


def _spc_rows(values: list[float], start_minute: int = 0) -> list[dict]:
    """造 (ts, measure_value) 升序序列，一分钟一个点。"""
    rows = []
    for i, v in enumerate(values):
        minute = start_minute + i
        ts = f"2026-11-12 {10 + minute // 60:02d}:{minute % 60:02d}:00"
        rows.append({"ts": ts, "measure_value": v})
    return rows


def _loader(values: list[float], **kw):
    rows = _spc_rows(values, **kw)
    return lambda point_id, limit: rows[-limit:]


# ============================================================
# 1) SPC 判异
# ============================================================
def test_scan_spc_flags_single_spike_as_r1():
    vals = [28.00 + (0.01 if i % 2 else -0.01) for i in range(55)] + [33.0]
    res = S.scan_spc({"points": ["MQ-03"]}, loader=_loader(vals))
    _check_result_shape(res)

    rules = {f["rule_code"] for f in res["findings"]}
    assert "R1" in rules, f"3σ 尖峰应触发 R1，实际 {rules}"

    r1 = next(f for f in res["findings"] if f["rule_code"] == "R1")
    assert r1["level"] == "红灯", "R1 缺省应为红灯"
    assert r1["subject"] == "MQ-03"
    assert r1["metric"] == "色差ΔE"
    assert r1["value"] == pytest.approx(33.0, abs=1e-6)
    # 超上限时阈值应取 UCL，而不是 LCL
    assert r1["threshold"] > r1["payload"]["cl"]
    assert r1["occurred_at"] == "2026-11-12 10:55:00"
    assert r1["bucket"] == "2026-11-12T10"

    # violations 是可直接写 jac_spc_violation 的明细行
    assert len(res["violations"]) == len(res["findings"])
    v = res["violations"][0]
    assert set(v) == {"point_id", "param_name", "rule_code", "rule_name",
                      "occurred_at", "sample_value", "severity", "detail"}
    assert v["severity"] in ("alarm", "warn")


def test_scan_spc_custom_level_mapping_wins():
    vals = [28.00 + (0.01 if i % 2 else -0.01) for i in range(55)] + [33.0]
    res = S.scan_spc(
        {"points": ["MQ-03"], "levels": {"R1": "预警"}},
        loader=_loader(vals),
    )
    r1 = next(f for f in res["findings"] if f["rule_code"] == "R1")
    assert r1["level"] == "预警", "params.levels 覆盖缺省映射"


def test_scan_spc_watermark_suppresses_already_reported():
    vals = [28.00 + (0.01 if i % 2 else -0.01) for i in range(55)] + [33.0]
    first = S.scan_spc({"points": ["MQ-03"]}, loader=_loader(vals))
    assert first["findings"]
    assert first["watermark"] == "2026-11-12 10:55:00"

    again = S.scan_spc({"points": ["MQ-03"]}, watermark=first["watermark"],
                       loader=_loader(vals))
    assert again["findings"] == [], "水位线之后没有新样本，不该重复告警"
    assert again["scanned"] > 0, "仍然要报告扫描量（用来区分'没扫'与'没命中'）"


def test_scan_spc_reports_only_latest_hit_per_rule_per_point():
    """两小时内两次尖峰 → 同规则只留最近一次，避免一段漂移刷出几十条。"""
    vals = [28.00 + (0.01 if i % 2 else -0.01) for i in range(55)] + [33.0] \
        + [28.0] * 3 + [34.0] + [28.0] * 3
    res = S.scan_spc({"points": ["MQ-03"]}, loader=_loader(vals))
    r1s = [f for f in res["findings"] if f["rule_code"] == "R1"]
    assert len(r1s) == 1, f"同点同规则同轮只报一条，实际 {len(r1s)}"
    assert r1s[0]["value"] == pytest.approx(34.0), "保留的是最近一次命中"
    assert r1s[0]["bucket"] == "2026-11-12T10"


def test_scan_spc_insufficient_samples_yields_nothing():
    res = S.scan_spc({"points": ["MQ-03"]}, loader=_loader([28.0, 28.1, 27.9]))
    _check_result_shape(res)
    assert res["findings"] == []
    assert res["violations"] == []


def test_scan_spc_loader_failure_does_not_break_other_points():
    def loader(point_id, limit):
        if point_id == "BAD-01":
            raise RuntimeError("db down")
        return _spc_rows([28.00 + (0.01 if i % 2 else -0.01) for i in range(55)] + [33.0])

    res = S.scan_spc({"points": ["BAD-01", "MQ-03"]}, loader=loader)
    _check_result_shape(res)
    assert res["findings"], "单点失败不应拖垮整轮巡检"
    assert "BAD-01" in res["note"]


# ============================================================
# 2) Cpk 能力
# ============================================================
def _stats(**kw) -> dict[str, dict]:
    base = {"n": 120, "cpk": 2.0, "cp": 2.0, "sd": 0.1, "mean": 28.0,
            "lsl": 25.0, "usl": 31.0, "grade": "A"}
    return {pid: {**base, **v} for pid, v in kw.items()}


def test_scan_cpk_three_tier_thresholds():
    data = _stats(**{
        "P-RED": {"cpk": 0.92},
        "P-JUDGE": {"cpk": 1.20},
        "P-OK": {"cpk": 1.45},
        "P-SHORT": {"cpk": 0.50, "n": 10},
    })
    res = S.scan_cpk({}, stats=data)
    _check_result_shape(res)
    got = {f["subject"]: f for f in res["findings"]}

    assert got["P-RED"]["level"] == "红灯"
    assert got["P-RED"]["threshold"] == pytest.approx(1.0)
    assert got["P-JUDGE"]["level"] == "判异"
    assert got["P-JUDGE"]["threshold"] == pytest.approx(1.33)
    assert "P-OK" not in got, "1.45 高于 1.33 不该告警"
    assert "P-SHORT" not in got, "样本不足 min_n 的点不参与能力判定"
    assert res["scanned"] == 3, "P-SHORT 不计入可评估点位"


def test_scan_cpk_warn_band_is_opt_in():
    data = _stats(**{"P-MID": {"cpk": 1.45}})
    assert S.scan_cpk({}, stats=data)["findings"] == []

    res = S.scan_cpk({"warn_below": 1.67}, stats=data)
    assert res["findings"][0]["level"] == "预警"
    assert res["findings"][0]["threshold"] == pytest.approx(1.67)


def test_scan_cpk_judges_on_index_not_within_cpk():
    """判据必须是 ``index``（保守口径），不能被"看起来很好"的 ``cpk`` 遮住。

    真实回归：``services.quality`` 现在同时给出组内口径 ``cpk`` 与整体口径 ``ppk``。
    巡检若读 ``cpk``，那么 MQ-03（cpk=2.20 / ppk=0.905）这种"漂移型恶化"就不报警，
    而首页红灯列表正因为 ppk<1.33 才列了它 —— 两页会直接矛盾。
    """
    data = _stats(**{"P-DRIFT": {"cpk": 2.20, "ppk": 0.905, "index": 0.905}})
    res = S.scan_cpk({}, stats=data)
    got = {f["subject"]: f for f in res["findings"]}
    assert "P-DRIFT" in got, "index 已低于 1.0，必须红灯"
    assert got["P-DRIFT"]["level"] == "红灯"
    assert got["P-DRIFT"]["value"] == pytest.approx(0.905)


# ============================================================
# 3) 设备健康度
# ============================================================
def _health(rows: list[dict]) -> dict:
    return {"snapshotDate": "2026-11-12", "latest": rows}


def _eq(**kw) -> dict:
    base = {"equipment": "EAU-001", "name": "排风机", "line": "涂装车间", "station": "SPMT02",
            "score": 95.0, "current": 30.0, "threshold": 45.0, "unit": "℃",
            "metric": "轴端温度", "exceeded": False, "cause": ""}
    return {**base, **kw}


def test_scan_equipment_threshold_exceeded_is_red():
    res = S.scan_equipment({}, health=_health([_eq(exceeded=True, current=47.0)]))
    _check_result_shape(res)
    f = res["findings"][0]
    assert f["level"] == "红灯"
    assert f["metric"] == "current_value"
    assert f["value"] == pytest.approx(47.0)
    assert f["threshold"] == pytest.approx(45.0)
    assert f["bucket"] == "2026-11-12"


def test_scan_equipment_score_bands():
    res = S.scan_equipment({}, health=_health([
        _eq(equipment="A", score=65.0),
        _eq(equipment="B", score=75.0),
        _eq(equipment="C", score=95.0),
    ]))
    _check_result_shape(res)
    got = {f["subject"]: f for f in res["findings"]}
    assert got["A"]["level"] == "判异"
    assert got["A"]["metric"] == "health_score"
    assert got["B"]["level"] == "预警"
    assert "C" not in got


def test_scan_equipment_empty_snapshot_reports_note():
    res = S.scan_equipment({}, health=_health([]))
    _check_result_shape(res)
    assert res["findings"] == []
    assert res["note"], "空快照要给出说明，不能静默当成'全部健康'"


# ============================================================
# 4) 整改超期
# ============================================================
def _rect(rw: str, plan: str, *, status: str = "进行中", closed: bool = False,
          overdue: bool = False) -> dict:
    return {"rw": rw, "source": "SPC判异", "problem": "膜厚偏低", "dept": "质量部",
            "person": "张三", "create": "2026-11-01", "measure": "调整程序",
            "plan": plan, "actual": None, "status": status, "verify": None,
            "kb": "否", "closed": closed, "overdue": overdue}


def test_scan_rectify_overdue_and_due_soon():
    today = fmt_time(now())[:10]
    y, m, d = (int(x) for x in today.split("-"))
    from datetime import date, timedelta

    past = (date(y, m, d) - timedelta(days=3)).isoformat()
    soon = (date(y, m, d) + timedelta(days=1)).isoformat()
    far = (date(y, m, d) + timedelta(days=10)).isoformat()

    rows = [
        _rect("RW-OLD", past, overdue=True),
        _rect("RW-SOON", soon),
        _rect("RW-FAR", far),
        _rect("RW-DONE", past, status="已闭环", closed=True),
    ]
    res = S.scan_rectify({}, rows=rows)
    _check_result_shape(res)
    got = {f["subject"]: f for f in res["findings"]}

    assert got["RW-OLD"]["level"] == "红灯"
    assert got["RW-OLD"]["metric"] == "overdue_days"
    assert got["RW-OLD"]["value"] == pytest.approx(3.0)
    assert got["RW-SOON"]["level"] == "预警"
    assert "RW-FAR" not in got
    assert "RW-DONE" not in got, "已闭环工单不参与超期巡检"
    assert res["scanned"] == 3


# ============================================================
# 5) 供应商风险
# ============================================================
def _sup(code: str, risk: str) -> dict:
    return {"code": code, "name": f"供应商{code}", "risk": risk, "score": 68.0,
            "abnormal": 4, "spc": 2, "stop": 30, "rpn": 120.0,
            "date": "2026-11-12", "alertId": f"2026-11-12-{code}"}


def test_scan_supplier_maps_risk_levels():
    data = {"date": "2026-11-12", "items": [
        _sup("S-HIGH", "高"), _sup("S-MID", "中"), _sup("S-LOW", "低"),
    ]}
    res = S.scan_supplier({}, data=data)
    _check_result_shape(res)
    got = {f["subject"]: f for f in res["findings"]}

    assert got["S-HIGH"]["level"] == "红灯"
    assert got["S-HIGH"]["payload"]["push"] is True, "高风险的才触发推送"
    assert got["S-MID"]["level"] == "预警"
    assert got["S-MID"]["payload"]["push"] is False
    assert "S-LOW" not in got
    assert res["scanned"] == 3


def test_scan_supplier_level_override():
    data = {"date": "2026-11-12", "items": [_sup("S-HIGH", "高")]}
    res = S.scan_supplier({"high_level": "判异"}, data=data)
    assert res["findings"][0]["level"] == "判异"


def test_scan_supplier_rejects_unknown_level():
    data = {"date": "2026-11-12", "items": [_sup("S-HIGH", "高")]}
    res = S.scan_supplier({"high_level": "灾难"}, data=data)
    assert res["findings"][0]["level"] == "红灯", "非法等级回落到缺省"


# ============================================================
# 6) 派生工具
# ============================================================
def test_bucket_helpers():
    assert S._hour_bucket("2026-11-12 09:35:00") == "2026-11-12T09"
    assert S._day_bucket("2026-11-12 09:35:00") == "2026-11-12"
    assert S._day_bucket("2026-11-12") == "2026-11-12"
    assert S._hour_bucket(None) == ""


def test_days_between():
    assert S._days_between("2026-11-01", "2026-11-11") == 10
    assert S._days_between("2026-11-11", "2026-11-01") == -10
    assert S._days_between("", "2026-11-01") is None
    assert S._days_between("2026-11-01", "not-a-date") is None


def test_scanner_registry_covers_all_task_kinds():
    assert set(S.SCANNERS) == {"spc", "cpk", "equipment", "health_daily_etl",
                            "rectify", "supplier", "supplier_spc", "ts_limit",
                            "ts_anomaly", "ts_snapshot", "ts_summary"}
