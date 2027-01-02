# -*- coding: utf-8 -*-
"""车门拧紧判异根因分析（服务层，假 LLM，不连真实模型）。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from core.api_errors import ApiError
from services import tightening_rootcause as rca


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def invoke(self, messages):
        self.calls.append(messages)
        reply = self.replies.pop(0) if self.replies else "{}"
        return SimpleNamespace(content=reply)


def _fake_graph():
    return {
        "nodes": [
            {"id": "工序:DT-P1", "key": "DT-P1", "name": "前门铰链拧紧", "category": "工序", "code": "DT-P1"},
            {"id": "工位:DS-01", "key": "DS-01", "name": "前门分装工位", "category": "工位", "process": "DT-P1"},
            {"id": "拧紧点:DT-FH-01", "key": "DT-FH-01", "name": "前门铰链上螺栓", "category": "拧紧点"},
            {"id": "拧紧枪:A6830172", "key": "A6830172", "serial": "A6830172",
             "name": "A6830172 · 铰链拧紧枪", "category": "拧紧枪", "model": "ETV STB64", "maxTorque": 70},
            {"id": "拧紧程序:PRG-DH-25", "key": "PRG-DH-25", "name": "铰链终拧程序（25±3Nm）",
             "category": "拧紧程序", "strategy": "twoStage"},
            {"id": "工艺参数:扭矩", "key": "扭矩", "name": "扭矩", "category": "工艺参数", "unit": "Nm"},
            {"id": "失效模式:FM-001", "key": "FM-001", "name": "前门铰链螺栓欠拧（扭矩低于下限）",
             "category": "失效模式", "dim": "参数层", "rpn": 224},
            {"id": "控制措施:FM-001", "key": "FM-001", "name": "锁定工艺程序限值、枪标定与首件确认",
             "category": "控制措施"},
        ],
        "links": [
            {"source": "工序:DT-P1", "target": "工位:DS-01", "type": "HAS_STATION"},
            {"source": "工位:DS-01", "target": "拧紧点:DT-FH-01", "type": "HAS_POINT"},
            {"source": "拧紧点:DT-FH-01", "target": "拧紧枪:A6830172", "type": "USES_TOOL"},
            {"source": "拧紧点:DT-FH-01", "target": "拧紧程序:PRG-DH-25", "type": "USES_PROGRAM"},
            {"source": "拧紧枪:A6830172", "target": "拧紧程序:PRG-DH-25", "type": "OWNS_PROGRAM"},
            {"source": "拧紧程序:PRG-DH-25", "target": "工艺参数:扭矩", "type": "CONTROLS_PARAM"},
            {"source": "失效模式:FM-001", "target": "拧紧枪:A6830172", "type": "AFFECTS"},
            {"source": "失效模式:FM-001", "target": "工序:DT-P1", "type": "OCCURS_IN"},
            {"source": "失效模式:FM-001", "target": "控制措施:FM-001", "type": "MITIGATED_BY"},
        ],
    }


def _fake_fmea():
    return [
        {
            "id": "FM-001", "process": "前门铰链拧紧", "equipment": "A6830172",
            "mode": "前门铰链螺栓欠拧（扭矩低于下限）",
            "cause": "拧紧程序扭矩设定偏低或拧紧枪标定漂移",
            "dim": "参数层", "effect": "铰链夹紧力不足，车门下垂/异响",
            "effectTarget": "质量", "s": 8, "o": 7, "d": 4, "rpn": 224,
            "detect": "终拧扭矩 + 扭矩-角度曲线判定",
            "control": "锁定工艺程序限值、枪标定与首件确认",
        },
        {
            "id": "FM-009", "process": "前门铰链拧紧", "equipment": "A6830172",
            "mode": "拧紧枪标定漂移", "cause": "传感器零点漂移或标定超期",
            "dim": "硬件层", "effect": "批量扭矩测量偏差、误判风险",
            "effectTarget": "质量", "s": 8, "o": 4, "d": 4, "rpn": 128,
            "detect": "每日标准件标定与设备点检", "control": "标定周期管理、异常枪隔离",
        },
        {
            "id": "FM-004", "process": "门锁锁扣拧紧", "equipment": "A7391531",
            "mode": "门锁锁扣螺栓扭矩超差", "cause": "锁扣支架毛刺或夹紧摩擦异常",
            "dim": "工况层", "effect": "门锁啮合困难、异响或松动",
            "effectTarget": "质量", "s": 7, "o": 6, "d": 4, "rpn": 168,
            "detect": "扭矩-角度曲线与终拧扭矩判定", "control": "支架来料毛刺检查、夹具定位复核",
        },
    ]


def _payload(**overrides):
    data = {
        "serial": "A6830172",
        "metric": "torque",
        "ruleCode": "SUP-SPEC-LOW",
        "ruleName": "低于规格下限",
        "level": "判异",
        "startTs": "2026-12-10 09:00:00",
        "endTs": "2026-12-10 09:20:00",
        "windowStart": "2026-12-09 09:00:00",
        "windowEnd": "2026-12-10 09:00:00",
        "peakValue": 9.5,
        "threshold": 20.0,
        "pointCount": 2,
        "jobNos": ["JOB-12"],
        "tool": {"serial": "A6830172", "ip": "172.22.119.66", "unitName": "DR_21R"},
    }
    data.update(overrides)
    return data


def _mock_sources(monkeypatch, *, graph=True, fmea=True, db_row=None):
    if graph:
        monkeypatch.setattr(rca.knowledge_service, "package", lambda **_: _fake_graph())
    if fmea:
        monkeypatch.setattr(rca.fmea_service, "list_records", lambda *a, **k: _fake_fmea())
    monkeypatch.setattr(rca.corr_service, "links_for_anomaly", lambda *a, **k: [])
    monkeypatch.setattr(rca.dao_base, "query_one", lambda *a, **k: db_row)
    monkeypatch.setattr(rca.dao_base, "execute", lambda *a, **k: (_ for _ in ()).throw(AssertionError("analyze must be read-only")))


def _valid_llm_reply(*, summary="测试根因结论"):
    return json.dumps({
        "summary": summary,
        "description": "A6830172 的终拧扭矩低于下限，和 FM-001 的程序限值/标定漂移相关。",
        "rootCause": {
            "title": "程序限值偏低或枪标定漂移",
            "cause": "拧紧程序扭矩设定偏低或枪标定漂移",
            "mechanism": "终拧扭矩低于下限，与 FM-001 对应",
            "dimension": "参数层",
            "confidence": 82,
            "confidenceLabel": "高",
            "evidence": ["FM-001 欠拧", "知识图谱 AFFECTS 关联"],
        },
        "causes": [
            {"rank": 1, "title": "程序限值偏低", "dimension": "参数层",
             "cause": "程序扭矩设定偏低", "confidence": 80,
             "evidence": ["SUP-SPEC-LOW"], "fmIds": ["FM-001"]},
        ],
        "suggestions": [
            {"priority": "P0", "title": "复核程序与标定", "action": "核对程序限值与标定记录",
             "owner": "工艺/设备", "timeline": "立即", "acceptance": "核对记录",
             "rationale": "FM-001"},
        ],
        "impact": "铰链夹紧力不足",
        "riskLevel": "高",
        "dataGaps": ["缺少同期来料批次信息"],
    }, ensure_ascii=False)


def test_snapshot_analysis_builds_trigger_graph_fmea_and_llm_result(monkeypatch):
    _mock_sources(monkeypatch)
    fake = FakeLLM([_valid_llm_reply()])
    out = rca.analyze(_payload(), llm=fake)

    assert out["llmStatus"] == "ok"
    assert out["llmError"] is None
    assert len(fake.calls) == 1
    assert out["anomaly"]["serial"] == "A6830172"
    assert out["anomaly"]["ruleCode"] == "SUP-SPEC-LOW"

    trigger = out["trigger"]
    assert trigger["device"]["serial"] == "A6830172"
    assert trigger["device"]["model"] == "ETV STB64"
    assert trigger["device"]["maxTorque"] == 70
    assert trigger["device"]["ip"] == "172.22.119.66"
    assert trigger["device"]["unitName"] == "DR_21R"
    assert trigger["device"]["name"] == "A6830172 · 铰链拧紧枪"
    assert [p["key"] for p in trigger["device"]["processes"]] == ["DT-P1"]
    assert trigger["time"]["startTs"] == "2026-12-10 09:00:00"
    assert trigger["time"]["jobNos"] == ["JOB-12"]
    assert trigger["phenomenon"]["ruleCode"] == "SUP-SPEC-LOW"
    assert trigger["phenomenon"]["metricLabel"] == "终拧扭矩"
    assert trigger["phenomenon"]["metricUnit"] == "Nm"
    assert trigger["phenomenon"]["value"] == 9.5
    assert trigger["phenomenon"]["threshold"] == 20.0
    assert "SUP-SPEC-LOW" in trigger["description"]

    graph = out["evidence"]["graph"]
    assert graph["found"] is True
    assert any("工序 前门铰链拧紧" in p and "拧紧点" in p for p in graph["paths"])
    assert any("FM-001" in p and "AFFECTS" in p for p in graph["paths"])
    assert graph["failureModeChains"][0]["fmId"] == "FM-001"

    fmea = out["evidence"]["fmea"]
    assert fmea["matchedCount"] == 2
    assert fmea["records"][0]["fmId"] == "FM-001"
    assert fmea["records"][0]["cause"] == "拧紧程序扭矩设定偏低或拧紧枪标定漂移"
    assert any("同枪号 A6830172" in reason for reason in fmea["records"][0]["matchReasons"])

    analysis = out["analysis"]
    assert analysis["source"] == "llm"
    assert analysis["summary"] == "测试根因结论"
    assert analysis["rootCause"]["confidence"] == 82
    assert analysis["rootCause"]["dimension"] == "参数层"
    assert analysis["causes"][0]["fmIds"] == ["FM-001"]
    assert analysis["suggestions"][0]["priority"] == "P0"
    assert "缺少同期来料批次信息" in analysis["dataGaps"]


def test_persisted_anomaly_id_is_resolved_without_mutating_correlations(monkeypatch):
    row = {
        "anomaly_id": "ANM-TS-TEST", "serial": "A6830172", "metric": "torque",
        "rule_code": "SUP-SPEC-LOW", "rule_name": "低于规格下限", "level": "判异",
        "status": "active", "start_ts": "2026-12-10 09:00:00",
        "end_ts": "2026-12-10 09:20:00", "window_start": "2026-12-09 09:00:00",
        "window_end": "2026-12-10 09:00:00", "peak_value": 9.5, "threshold": 20.0,
        "point_count": 2, "indices": "[0,1]", "job_nos": '["JOB-12"]',
        "tool_snapshot": '{"serial":"A6830172","ip":"172.22.119.66","unitName":"DR_21R"}',
        "dedupe_key": "A6830172|torque|SPEC-LOW|2026-12-10 09:00",
        "alarm_id": "ALM-TT-TEST", "ticket_no": "WT-TEST", "suppressed": 0,
        "detected_at": "2026-12-10 09:30:00", "recovered_at": None,
    }
    _mock_sources(monkeypatch, db_row=row)
    called = []
    monkeypatch.setattr(rca.corr_service, "links_for_anomaly", lambda aid: called.append(aid) or [])
    out = rca.analyze({"anomalyId": "ANM-TS-TEST"}, llm=FakeLLM([_valid_llm_reply()]))

    assert called == ["ANM-TS-TEST"]
    assert out["anomaly"]["anomalyId"] == "ANM-TS-TEST"
    assert out["anomaly"]["alarmId"] == "ALM-TT-TEST"
    assert out["anomaly"]["ticketNo"] == "WT-TEST"
    assert out["trigger"]["device"]["ip"] == "172.22.119.66"
    assert out["llmStatus"] == "ok"


def test_llm_invalid_json_is_repaired_once(monkeypatch):
    _mock_sources(monkeypatch)
    fake = FakeLLM(["这不是 JSON", _valid_llm_reply(summary="修复后的结论")])
    out = rca.analyze(_payload(), llm=fake)

    assert out["llmStatus"] == "ok"
    assert len(fake.calls) == 2
    assert out["analysis"]["summary"] == "修复后的结论"


def test_llm_failure_returns_deterministic_fallback(monkeypatch):
    _mock_sources(monkeypatch)
    fake = FakeLLM(["仍然不是 JSON", "还是不合法"])
    out = rca.analyze(_payload(), llm=fake)

    assert out["llmStatus"] == "fallback"
    assert out["llmError"]
    analysis = out["analysis"]
    assert analysis["source"] == "fallback"
    assert "FM-001" in analysis["rootCause"]["title"] or "FM-001" in analysis["summary"]
    assert analysis["rootCause"]["cause"]
    assert analysis["suggestions"]
    assert any("兜底" in gap for gap in analysis["dataGaps"])


def test_llm_exception_returns_fallback(monkeypatch):
    _mock_sources(monkeypatch)

    class BoomLLM:
        def invoke(self, messages):
            raise RuntimeError("upstream timeout")

    out = rca.analyze(_payload(), llm=BoomLLM())
    assert out["llmStatus"] == "fallback"
    assert "upstream timeout" in (out["llmError"] or "")
    assert out["analysis"]["source"] == "fallback"


def test_graph_and_fmea_failure_degrade_gracefully(monkeypatch):
    _mock_sources(monkeypatch, graph=False, fmea=False)
    monkeypatch.setattr(rca.knowledge_service, "package", lambda **_: (_ for _ in ()).throw(RuntimeError("graph down")))
    monkeypatch.setattr(rca.fmea_service, "list_records", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("fmea down")))
    out = rca.analyze(_payload(), llm=FakeLLM([_valid_llm_reply()]))

    assert out["llmStatus"] == "ok"
    assert out["evidence"]["graph"]["available"] is False
    assert out["evidence"]["fmea"]["available"] is False
    assert any("知识图谱" in gap for gap in out["evidence"]["dataGaps"])
    assert any("失效模式库" in gap for gap in out["evidence"]["dataGaps"])
    assert out["trigger"]["device"]["serial"] == "A6830172"


def test_missing_anomaly_info_is_rejected(monkeypatch):
    _mock_sources(monkeypatch)
    with pytest.raises(ApiError):
        rca.analyze({}, llm=FakeLLM([_valid_llm_reply()]))
    with pytest.raises(ApiError):
        rca.analyze({"anomalyId": "ANM-MISSING"}, llm=FakeLLM([_valid_llm_reply()]))


def test_rca_uses_dedicated_short_timeout_llm(monkeypatch):
    """后台根因分析走专用短超时 LLM 实例，不占用主会话 120s×retries。"""
    _mock_sources(monkeypatch)
    called = []
    fake = FakeLLM([_valid_llm_reply(summary="专用实例生成")])
    from core import llm_runtime

    monkeypatch.setattr(llm_runtime, "get_rca_llm",
                        lambda: called.append("rca") or fake)
    monkeypatch.setattr(
        llm_runtime, "get_llm",
        lambda: (_ for _ in ()).throw(AssertionError("不应使用主会话 LLM 实例")),
    )
    out = rca.analyze(_payload())
    assert called == ["rca"]
    assert out["llmStatus"] == "ok"
    assert out["analysis"]["summary"] == "专用实例生成"


def test_rca_timeout_defaults_short_and_honors_env_override(monkeypatch):
    from core import llm_runtime

    monkeypatch.delenv("JAC_TIGHTENING_RCA_LLM_TIMEOUT_S", raising=False)
    old = llm_runtime.LLM_TIMEOUT_S
    try:
        llm_runtime.LLM_TIMEOUT_S = 120.0
        assert llm_runtime._rca_timeout_s() == 45.0
        monkeypatch.setenv("JAC_TIGHTENING_RCA_LLM_TIMEOUT_S", "20")
        assert llm_runtime._rca_timeout_s() == 20.0
        monkeypatch.setenv("JAC_TIGHTENING_RCA_LLM_TIMEOUT_S", "999")
        assert llm_runtime._rca_timeout_s() == 120.0
    finally:
        llm_runtime.LLM_TIMEOUT_S = old
