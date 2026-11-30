# -*- coding: utf-8 -*-
"""``/api/oee/*`` 的契约测试（长城 ``oee.ts`` 同形）。

长城那套 OEE 页面**永远是 blocked**（没有计数器，只展示「缺什么」）。
华翔这边真的算得出来，所以除了字段名，这里还额外钉住三条数值不变量：

1. ``0 <= value <= 1`` —— 旧 ``/api/v1/dashboard`` 会把开动率算成 158.6 %，
   根因是分母只取单班 12 h。新口径分母是 24 h 日历时间，必须 ≤ 1。
2. ``oee.value == availability * performance * quality``（舍入误差内）。
3. 损失树按时长排序时，单一节点不得超过窗口本身。

读库的用例标 ``@pytest.mark.db``。
"""
from __future__ import annotations

from typing import Any

import pytest

WINDOW = {"start": "2026-11-01", "stop": "2026-11-25 23:59:59"}

GATE_KEYS = {
    "value",
    "text",
    "allowed",
    "reason",
    "elementsReady",
    "elementsMeasured",
    "elementsTotal",
    "blockers",
}
ELEMENT_KEYS = {
    "id",
    "name",
    "status",
    "statusText",
    "source",
    "sourceText",
    "value",
    "proxyValue",
    "formula",
    "needs",
    "have",
    "missing",
    "unlock",
}
AVAILABILITY_KEYS = {"value", "runSec", "downSec", "windowSec", "expr", "source", "confidence", "note"}
LOSS_NODE_KEYS = {
    "no",
    "code",
    "name",
    "element",
    "elementName",
    "quantified",
    "attributed",
    "sec",
    "hours",
    "text",
    "count",
    "reason",
}
EVENT_KEYS = {
    "seq",
    "startMs",
    "endMs",
    "start",
    "end",
    "readSec",
    "idleSec",
    "idleText",
    "ratioToMedian",
    "samples",
    "bucket",
    "bucketLabel",
    "loss",
    "counted",
    "bucketCounts",
    "shift",
    "shiftSplit",
    "reasonCode",
    "reasonLabel",
    "source",
    "confidence",
    "note",
}
TOTALS_KEYS = {"count", "allCount", "seconds", "hours", "text", "byBucket", "byShift"}
MTBF_KEYS = {
    "ok",
    "count",
    "downSec",
    "runSec",
    "windowSec",
    "mtbfSec",
    "mttrSec",
    "mtbfHours",
    "mttrMin",
    "source",
    "confidence",
    "device",
}
BUCKETS = {"long", "mid", "short", "micro"}


def _ok(client: Any, path: str, **params: Any) -> dict[str, Any]:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# /readiness                                                                  #
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_readiness_shape(client: Any, requires_db: Any) -> None:
    payload = _ok(client, "/api/oee/readiness", **WINDOW)

    gate = payload["oee"]
    assert GATE_KEYS <= set(gate)
    assert isinstance(gate["allowed"], bool)
    assert gate["elementsTotal"] == 3
    assert gate["text"]

    elements = payload["elements"]
    assert [item["id"] for item in elements] == [
        "oee.availability",
        "oee.performance",
        "oee.quality",
    ]
    for item in elements:
        assert ELEMENT_KEYS <= set(item), f"缺字段 {ELEMENT_KEYS - set(item)}"
        # 前端 ELEMENT_STATUS_TYPE 只认这三个值，多一个就渲染成空白
        assert item["status"] in ("ready", "partial", "blocked")
        assert item["statusText"] and item["sourceText"]
        if item["value"] is not None:
            assert 0.0 <= item["value"] <= 1.0, item["value"]

    availability = payload["availability"]
    assert AVAILABILITY_KEYS <= set(availability)
    assert 0.0 <= availability["value"] <= 1.0
    assert availability["windowSec"] > 0
    assert availability["runSec"] + availability["downSec"] == pytest.approx(
        availability["windowSec"], abs=1.0
    )

    window = payload["window"]
    assert window["windowSec"] > 0
    assert window["start"].startswith("2026-11-01")

    assert isinstance(payload["caveats"], list) and payload["caveats"]
    assert payload["device"]


@pytest.mark.db
def test_quality_uses_business_result_not_lifecycle(client: Any, requires_db: Any) -> None:
    """真实数据的 lifecycle.Result=2 不能当 NG，质量率要取业务表末次判定。"""
    payload = _ok(client, "/api/oee/readiness", device="P0260A", **WINDOW)
    production = payload["production"]
    quality = next(item for item in payload["elements"] if item["id"] == "oee.quality")

    assert production["quality_source"] == "business"
    assert production["good"] > 0
    assert production["bad"] >= 0
    assert production["good"] + production["bad"] <= production["output"]
    assert "Pack_BatteryScrew" in quality["sourceText"]
    assert quality["value"] is not None and quality["value"] > 0.9


@pytest.mark.db
def test_performance_uses_30d_p5_cycle(client: Any, requires_db: Any) -> None:
    """性能率的理想节拍应取近 30 天整包循环 P5，而不是配置 720 s。"""
    payload = _ok(client, "/api/oee/readiness", device="P0260A", **WINDOW)
    prepare = payload["prepare"]
    performance = next(item for item in payload["elements"] if item["id"] == "oee.performance")

    assert prepare["taktSource"] == "30d_p5"
    assert prepare["idealCycle"]["samples"] >= 30
    assert prepare["taktSec"] != pytest.approx(720.0)
    assert performance["status"] == "ready"
    assert "P5" in performance["sourceText"]
    assert any("P5" in line for line in performance["have"])


@pytest.mark.db
def test_readiness_oee_is_product_of_elements(client: Any, requires_db: Any) -> None:
    """A × P × Q 必须自洽 —— 三个数字都给前端画了环比柱，对不上会被当场发现。"""
    payload = _ok(client, "/api/oee/readiness", **WINDOW)
    values = {item["id"]: item["value"] for item in payload["elements"]}
    availability = payload["availability"]["value"]

    assert values["oee.availability"] == pytest.approx(availability, abs=1e-4)
    if payload["oee"]["allowed"]:
        product = (
            values["oee.availability"] * values["oee.performance"] * values["oee.quality"]
        )
        assert payload["oee"]["value"] == pytest.approx(product, abs=1e-4)
        assert 0.0 <= payload["oee"]["value"] <= 1.0
    else:  # pragma: no cover - 现有 mock 数据是可输出的
        assert payload["oee"]["value"] is None
        assert payload["oee"]["blockers"]


# --------------------------------------------------------------------------- #
# /loss-tree                                                                  #
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_loss_tree_six_nodes(client: Any, requires_db: Any) -> None:
    payload = _ok(client, "/api/oee/loss-tree", **WINDOW)
    assert payload["ok"] is True

    nodes = payload["nodes"]
    assert [node["no"] for node in nodes] == [1, 2, 3, 4, 5, 6]
    assert len({node["code"] for node in nodes}) == 6
    assert payload["quantifiedCount"] == sum(1 for node in nodes if node["quantified"])
    # 报警表为空时，计划/故障停机没有数据源，只能是「不可量化」；不能
    # 要求 5 项都有秒数，否则等于允许把「不知道」写成 0 s。
    if payload.get("source") == "mes":
        assert payload["quantifiedCount"] >= 5, "报警源可用时除启动损失外都应能定量"
    else:
        assert payload["quantifiedCount"] >= 3, "推断停机关闭时至少小停机/速度/质量可定量"
        assert not nodes[0]["quantified"] and not nodes[1]["quantified"]

    window_sec = None
    readiness = _ok(client, "/api/oee/readiness", **WINDOW)
    window_sec = readiness["window"]["windowSec"]

    for node in nodes:
        assert LOSS_NODE_KEYS <= set(node)
        assert node["name"] and node["elementName"]
        assert node["element"] in ("oee.availability", "oee.performance", "oee.quality")
        assert isinstance(node["quantified"], bool)
        if node["quantified"]:
            assert node["sec"] is not None and node["sec"] >= 0
            # 单个损失节点不可能超过整个窗口 —— 早期版本这里出过 579 h
            assert node["sec"] <= window_sec + 1.0, f"节点 {node['name']} 秒数 {node['sec']} 超过窗口"
            assert node["hours"] == pytest.approx(node["sec"] / 3600.0, abs=0.02)
        else:
            assert node["sec"] is None
            assert node["reason"], "不可定量的节点必须给出原因"

    groups = payload["groups"]
    assert {group["element"] for group in groups} == {
        "oee.availability",
        "oee.performance",
        "oee.quality",
    }
    for group in groups:
        assert group["name"] and group["text"]
        assert len(group["nodes"]) >= 1

    assert 0.0 <= payload["coverage"] <= 1.0
    assert payload["caveat"]


# --------------------------------------------------------------------------- #
# /unlock 与 /gap                                                             #
# --------------------------------------------------------------------------- #
def test_unlock_payload(client: Any) -> None:
    payload = _ok(client, "/api/oee/unlock")
    assert isinstance(payload["oeeAllowed"], bool)
    assert isinstance(payload["reason"], str)

    elements = payload["elements"]
    assert [item["id"] for item in elements] == [
        "oee.availability",
        "oee.performance",
        "oee.quality",
    ]
    for item in elements:
        assert item["name"] and item["need"]
        assert item["status"] in ("ready", "partial", "blocked")
        assert isinstance(item["missing"], list)
        assert isinstance(item["unlock"], list)
        if item["status"] != "ready":
            assert item["missing"], "未就绪必须说明缺什么"

    order = payload["order"]
    assert [step["step"] for step in order] == list(range(1, len(order) + 1))
    for step in order:
        assert step["name"] and step["gain"]
    assert payload["orderNote"] and payload["note"]


@pytest.mark.parametrize("kpi", ["oee", "availability", "performance", "quality", "NOPE"])
def test_gap_payload(client: Any, kpi: str) -> None:
    payload = _ok(client, "/api/oee/gap", kpi=kpi)
    meta = payload["kpi"]
    assert {"id", "label", "status", "source"} <= set(meta)
    assert isinstance(meta["integer_output_allowed"], bool)
    assert meta["integer_output_reason"]

    for row in payload["requirements"]:
        assert row["name"] and row["action"]
        assert row["status"] in ("ready", "partial", "blocked")
        assert row["severity"] in ("high", "medium", "low")
        assert row["pri"] in ("P0", "P1", "P2")
    # 长城 ``OeeGap.blocking_components: Record<string, unknown>``，是字典不是数组
    assert isinstance(payload["blocking_components"], dict)
    assert isinstance(payload["satisfied"], list)
    assert isinstance(payload["unlock"], list)


# --------------------------------------------------------------------------- #
# /downtime/*                                                                 #
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_downtime_events(client: Any, requires_db: Any) -> None:
    payload = _ok(client, "/api/oee/downtime/events", **WINDOW)
    assert payload["device"]
    assert payload["source"] in ("mes", "cycle", "inferred")
    assert payload["medianCycleSec"] is None or payload["medianCycleSec"] > 0

    events = payload["events"]
    assert events, "25 天窗口内必然有停机事件"
    previous = -1.0
    for event in events:
        assert EVENT_KEYS <= set(event), f"缺字段 {EVENT_KEYS - set(event)}"
        assert event["startMs"] <= event["endMs"]
        assert event["startMs"] >= previous, "事件必须按时间升序"
        previous = event["startMs"]
        assert event["idleSec"] <= event["readSec"] + 1e-6, "停机时长不能超过跨越时长"
        assert event["bucket"] in BUCKETS
        assert event["bucketLabel"]
        assert event["shift"] in ("A", "B")
        assert isinstance(event["counted"], bool)
        # bucketCounted 只有长/中停参与 OEE 扣减
        assert event["bucketCounts"] is (event["bucket"] in ("long", "mid"))
        assert event["loss"]
        if event["reasonCode"]:
            assert event["reasonLabel"]
        split_total = sum(part["sec"] for part in event["shiftSplit"])
        assert split_total == pytest.approx(event["readSec"], rel=0.01, abs=1.0)
        assert all(part["shift"] in ("A", "B") for part in event["shiftSplit"])

    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))


@pytest.mark.db
def test_downtime_summary_totals_match_events(client: Any, requires_db: Any) -> None:
    summary = _ok(client, "/api/oee/downtime/summary", **WINDOW)
    totals = summary["totals"]
    assert TOTALS_KEYS <= set(totals)
    assert totals["count"] <= totals["allCount"]

    for bucket in totals["byBucket"]:
        assert bucket["code"] in BUCKETS
        assert bucket["label"]
        assert bucket["count"] >= 0 and bucket["sec"] >= 0
    assert sum(bucket["count"] for bucket in totals["byBucket"]) == totals["allCount"]
    assert sum(bucket["sec"] for bucket in totals["byBucket"]) == pytest.approx(
        totals["seconds"], rel=0.01
    )

    for shift in totals["byShift"]:
        assert shift["shift"] in ("A", "B")
        assert shift["label"]
    assert sum(shift["count"] for shift in totals["byShift"]) == totals["allCount"]

    quality = summary["quality"]
    assert quality["rawCount"] >= totals["allCount"]
    assert quality["windowSec"] > 0
    assert quality["ratioNote"]

    impact = summary["impact"]
    # basis 是自由文本，页面直接拼进「基准 {{ impact.basis }}」这句话
    assert impact["basis"] in ("takt", "median_cycle", "cycle")
    assert impact["basisSec"] > 0
    assert impact["lostCycles"] >= 0
    assert len(impact["byBucket"]) == len(totals["byBucket"])


@pytest.mark.db
def test_downtime_mtbf(client: Any, requires_db: Any) -> None:
    payload = _ok(client, "/api/oee/downtime/mtbf", **WINDOW)
    assert MTBF_KEYS <= set(payload)
    assert payload["ok"] is True
    assert payload["device"]
    assert payload["count"] > 0
    assert payload["runSec"] > 0 and payload["windowSec"] > 0
    assert payload["mtbfSec"] > 0
    assert payload["mttrSec"] > 0
    assert payload["mtbfHours"] == pytest.approx(payload["mtbfSec"] / 3600.0, abs=0.02)
    assert payload["mttrMin"] == pytest.approx(payload["mttrSec"] / 60.0, abs=0.1)
    assert payload["confidence"] in ("high", "medium", "low")


@pytest.mark.db
def test_downtime_device_override(client: Any, requires_db: Any) -> None:
    """``device`` 传具体工位要生效，传 ``auto``/``line`` 要回落到默认工位。"""
    specific = _ok(client, "/api/oee/downtime/summary", device="P0260A", **WINDOW)
    assert specific["device"] == "P0260A"

    auto = _ok(client, "/api/oee/downtime/summary", device="auto", **WINDOW)
    assert auto["device"] and auto["device"] != "auto"
