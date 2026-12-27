# -*- coding: utf-8 -*-
"""tests/test_supplier_api.py —— 供应商画像 / SPC / 预警的**在线接口契约**。

前端四个子页（画像、六维穿透、风险预警、SPC 控制图）全部吃这几支接口，
所以这里钉的不是"能返回 200"，而是**页面真正依赖的字段和语义**：

1. ``/supplier/alerts`` 的行必须带推送侧字段（``alertId``/``ruleCode``/
   ``targetDept``/``status``）—— 画像接口内嵌的同名数组是"瘦"的，风险页
   一旦回退到它就会出现整列 ``—``（真出过这个 bug）。
2. 预警级别筛选是**服务端**行为，不是前端过滤：``level=红灯`` 不允许夹带
   判异行。
3. ``/supplier/spc/violations`` 只允许出现 ``SUP-SPC-R1..R8``，且红灯是全
   局 ``红灯`` 判档。
4. ``/supplier/{code}/spc/series`` 的绘图点必须自洽：基线点数等于
   ``book.sampleN``、基线点控制限等于冻结值、点序按时间升序。
5. 缺参时报 40001 ``BAD_PARAM``（带 ``detail``），而不是 500 或裸 422。

全部标 ``slow``：需要活体后端（``python server.py``）。
"""
from __future__ import annotations

import pytest

pytestmark = [pytest.mark.slow]

#: 故事线 S1 的供应商 + 控制图册（宁波紧固件 / 摩擦系数 I-MR）
S1_CODE = "SUP-T2-002"
S1_MATERIAL = "BOM-MQ1-101"
S1_METRIC = "VISCOSITY"


def _data(payload: dict) -> object:
    assert payload.get("code") == 0, f"业务码非 0：{payload}"
    return payload.get("data")


def _rows(payload: dict) -> list:
    data = _data(payload)
    rows = data.get("items") if isinstance(data, dict) else data
    assert isinstance(rows, list), f"取不到行列表：{data!r}"
    return rows


# ============================================================
# 预警列表 / 规则字典
# ============================================================
def test_alerts_carry_push_fields(live):
    status, payload = live.get("/api/v1/supplier/alerts?page_size=20")
    assert status == 200
    rows = _rows(payload)
    assert rows, "预警列表为空，风险页会整页空白"

    meta = payload["meta"]
    assert meta["trace_id"] and meta["query_ms"] >= 0

    row = rows[0]
    for key in (
        "alertId", "ruleCode", "ruleName", "alarmLevel", "status",
        "targetDept", "score", "level", "risk", "dimCode", "metricKey",
    ):
        assert key in row, f"预警行缺字段 {key}：{sorted(row)}"
    assert row["alarmLevel"] in {"红灯", "判异", "预警"}
    assert row["status"] in {"open", "acked", "dispatched", "closed"}
    assert 0 <= row["score"] <= 100
    assert row["risk"] in {"高", "中", "低"}


def test_alert_level_filter_is_server_side(live):
    status, payload = live.get("/api/v1/supplier/alerts?level=%E7%BA%A2%E7%81%AF&page_size=50")
    assert status == 200
    for row in _rows(payload):
        assert row["alarmLevel"] == "红灯", f"{row['alertId']} 不是红灯"


def test_alert_rules_dictionary(live):
    status, payload = live.get("/api/v1/supplier/alert-rules")
    assert status == 200
    data = _data(payload)
    rules = data["items"] if isinstance(data, dict) else data
    assert len(rules) == 19
    codes = {r["code"] for r in rules}
    assert {"SUP-RISK-HIGH", "SUP-CPK-LOW", "SUP-SPC-R1"} <= codes
    sample = rules[0]
    for key in ("code", "name", "dim", "op", "level", "target", "action"):
        assert key in sample, f"规则缺字段 {key}"

    status, payload = live.get("/api/v1/supplier/alert-rules?level=%E7%BA%A2%E7%81%AF")
    assert status == 200
    red = _data(payload)
    red = red["items"] if isinstance(red, dict) else red
    assert red and all(r["level"] == "红灯" for r in red)


# ============================================================
# SPC 判异清单
# ============================================================
def test_spc_violations_are_rules_r1_to_r8(live):
    status, payload = live.get("/api/v1/supplier/spc/violations?limit=50")
    assert status == 200
    rows = _rows(payload)
    assert rows, "判异清单为空，SPC 页的故事线就没了"
    for row in rows:
        assert row["ruleCode"].startswith("SUP-SPC-R")
        assert row["ruleCode"][len("SUP-SPC-"):] in {f"R{i}" for i in range(1, 9)}
        assert row["alarmLevel"] in {"红灯", "判异"}
        assert row["status"] in {"open", "closed"}
        assert isinstance(row["actualValue"], (int, float))
        assert row["materialNo"] and row["metricCode"]
        assert len(row["occurredAt"]) >= 10, "判异必须带发生时间，否则无法定位批次"


def test_spc_violation_red_filter(live):
    status, payload = live.get("/api/v1/supplier/spc/violations?alarm_level=%E7%BA%A2%E7%81%AF")
    assert status == 200
    rows = _rows(payload)
    assert rows, "S1 故事线应当有红灯判异"
    assert all(r["alarmLevel"] == "红灯" for r in rows)
    assert any(r["ruleCode"] == "SUP-SPC-R1" for r in rows), "R1 单点超限必须能筛出来"


# ============================================================
# 单册控制图绘图数据
# ============================================================
def test_spc_series_matches_frozen_limits(live):
    path = (
        f"/api/v1/supplier/{S1_CODE}/spc/series"
        f"?material_no={S1_MATERIAL}&metric_code={S1_METRIC}"
    )
    status, payload = live.get(path)
    assert status == 200
    data = _data(payload)

    book, points, stats = data["book"], data["points"], data["stats"]
    assert book["materialNo"] == S1_MATERIAL and book["metricCode"] == S1_METRIC
    assert book["locked"] is True
    assert stats["points"] == len(points)
    assert stats["baseline"] + stats["judge"] == stats["points"]
    assert stats["baseline"] == book["sampleN"], "基线点数必须与冻结期样本量一致"

    xs = [p["x"] for p in points]
    assert xs == sorted(xs), "绘图点必须按时间升序"
    assert len(set(xs)) == len(xs), "时间轴出现重复点"

    baseline = [p for p in points if p["phase"] == "baseline"]
    assert len(baseline) == stats["baseline"]
    for p in baseline:
        assert p["ucl"] == pytest.approx(book["ucl"], abs=1e-4)
        assert p["lcl"] == pytest.approx(book["lcl"], abs=1e-4)

    judge = [p for p in points if p["phase"] == "judge"]
    assert any(p.get("ruleCodes") for p in judge), "判异期至少要有一个判异点"
    assert not any(p.get("ruleCodes") for p in baseline), "基线期只用来定控制限，不该带判异"

    assert stats["runs"] == len(data["runs"])
    assert isinstance(data["note"], str)


def test_spc_series_rejects_missing_params(live):
    status, payload = live.get(f"/api/v1/supplier/{S1_CODE}/spc/series")
    assert status == 400, f"缺参应为 400，实际 {status}"
    assert payload["code"] == 40001
    assert payload["error"]["symbol"] == "BAD_PARAM"
    detail = payload["error"].get("detail")
    assert isinstance(detail, list) and detail, "参数校验必须指出哪个字段缺"


def test_spc_series_unknown_book_is_404(live):
    status, payload = live.get(
        f"/api/v1/supplier/{S1_CODE}/spc/series?material_no=BOM-NOT-EXIST&metric_code=NOPE"
    )
    assert status == 404, f"不存在的控制图册应为 404，实际 {status}"
    assert payload["code"] != 0
    assert payload["error"]["symbol"] == "NOT_FOUND"


# ============================================================
# 单供应商 SPC 汇总
# ============================================================
def test_supplier_spc_summary(live):
    status, payload = live.get(f"/api/v1/supplier/{S1_CODE}/spc")
    assert status == 200
    data = _data(payload)
    assert data["code"] == S1_CODE
    books = data["books"]
    assert books, "S1 至少有一册控制图"
    book = next(b for b in books if b["materialNo"] == S1_MATERIAL and b["metricCode"] == S1_METRIC)
    assert book["chartType"] in {"p", "u", "imr", "xbar_r"}
    assert book["lcl"] <= book["cl"] <= book["ucl"]
    assert book["baselineStart"] < book["baselineEnd"], "基线期必须是一个区间"
    assert isinstance(data["violations"], list)
    stats = data["stats"]
    assert stats["books"] == len(books)
    assert stats["violations"] >= len(data["violations"]), "判异计数不得小于明细条数"


def test_supplier_spc_recompute_is_idempotent(live):
    path = f"/api/v1/supplier/spc/recompute?supplier_code={S1_CODE}"
    s1, p1 = live.post(path, timeout=120.0)
    assert s1 == 200
    d1 = _data(p1)
    s2, p2 = live.post(path, timeout=120.0)
    assert s2 == 200
    d2 = _data(p2)
    assert d2["books"] == d1["books"], "重算不应改变册数"
    assert d2["violations"] == d1["violations"], "重算不应改变判异数"
    assert not d2["failed"], f"重算出现失败项：{d2['failed']}"
