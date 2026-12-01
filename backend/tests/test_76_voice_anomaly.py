"""AI 语音报工 / 报异常（AI-011~023）验收。

覆盖三件事：

1. **语义理解层**（``VoiceIntentService``）：返工 vs 不良由大模型直接判定、
   白名单挡幻觉、降级契约只吞 ``FEATURE_DISABLED/EXTERNAL_ERROR/RATE_LIMITED``；
2. **报异常闭环**：一句话 → 5M1E 归类 + 责任人匹配 + 知识推荐 → 确认落成安灯单；
3. **ASR 与音频留痕**：未配置通道必须降级而不是报错，且**默认不存音频**。
"""

from __future__ import annotations

import pytest

import tests.factories as f
from app.core.errors import AppError, ErrorCode
from app.services.anomaly_service import role_label
from app.services.anomaly_taxonomy import (
    CATEGORY_5M1E,
    call_type_of,
    classify,
    is_line_stop,
)
from app.services.voice_intent import VoiceIntentService
from tests.conftest import api_by_role, make_client, run

MISSING_PARAM = 40002
VALIDATION = 40001
INVALID_STATE = 40013
FORBIDDEN = 40302


class _FakeLlm:
    """打桩大模型：只关心 ``chat_json`` 的返回/异常，不关心提示词内容。"""

    def __init__(self, plan=None, *, error: Exception | None = None) -> None:
        self.plan = plan
        self.error = error
        self.calls = 0
        self.messages: list[dict] = []

    async def chat_json(self, messages, **kwargs):
        self.calls += 1
        self.messages = list(messages)
        if self.error is not None:
            raise self.error
        return self.plan


# ===================================================================== 理解层
def test_intent_rework_is_not_good_qty():
    """「返工 2 个」必须落到 reworkQty，绝不能顶替合格数。"""

    async def _case():
        llm = _FakeLlm({"mode": "REPORT", "processName": "打磨", "reworkQty": 2,
                        "confidence": 0.92})
        svc = VoiceIntentService(None, llm=llm)
        pack = await svc.interpret("返工 2 个", mode="REPORT",
                                   context={"processNames": ["打磨", "冲压"]})
        assert pack["source"] == "LLM"
        assert pack["degraded"] is False
        intent = pack["intent"]
        assert intent["reworkQty"] == 2
        assert intent["goodQty"] is None
        assert intent["processName"] == "打磨"

        slots = VoiceIntentService.to_slots(intent)
        assert slots["reworkQty"] == 2
        assert "goodQty" not in slots, "返工数量不得投影成合格数"
        # 提示词里必须带上候选清单，模型才有机会选对
        assert "工序名清单" in llm.messages[-1]["content"]

    run(_case())


def test_intent_rejects_hallucinated_master_data():
    """模型编出来的工序名/不良项一律丢弃并记 warning。"""

    async def _case():
        llm = _FakeLlm({
            "mode": "REPORT",
            "processName": "不存在的工序",
            "defectQty": 2,
            "defectItems": [{"name": "尺寸超差", "qty": 2},
                            {"name": "编出来的毛病", "qty": 1}],
            "confidence": 0.7,
        })
        svc = VoiceIntentService(None, llm=llm)
        pack = await svc.interpret(
            "尺寸超差两个",
            context={
                "processNames": ["打磨"],
                "defects": [{"defectItemId": 7, "name": "尺寸超差"}],
            },
        )
        intent = pack["intent"]
        assert intent["processName"] is None
        assert [row["name"] for row in intent["defectItems"]] == ["尺寸超差"]
        assert intent["defectItems"][0]["defectItemId"] == 7
        joined = " ".join(pack["warnings"])
        assert "不存在的工序" in joined
        assert "编出来的毛病" in joined

    run(_case())


def test_intent_degrades_to_rule_but_keeps_working():
    """大模型不可用 → 规则兜底，仍能识别返工数量。"""

    async def _case():
        llm = _FakeLlm(error=AppError(ErrorCode.FEATURE_DISABLED, "大模型未启用"))
        svc = VoiceIntentService(None, llm=llm)
        pack = await svc.interpret("返工 3 个，冲床异响", context={"processNames": []})
        assert pack["source"] == "RULE"
        assert pack["degraded"] is True
        assert pack["intent"]["reworkQty"] == 3
        assert pack["intent"]["anomaly"]["category5m1e"] == "MACHINE"
        assert pack["warnings"], "降级原因要回传给前端"

    run(_case())


def test_intent_does_not_swallow_non_degradable_errors():
    """校验类错误必须照常抛出，不能被降级掩盖。"""

    async def _case():
        llm = _FakeLlm(error=AppError(ErrorCode.VALIDATION, "参数不合法"))
        svc = VoiceIntentService(None, llm=llm)
        with pytest.raises(AppError) as info:
            await svc.interpret("做完了", context={})
        assert info.value.code == ErrorCode.VALIDATION

    run(_case())


def test_intent_empty_text_and_anomaly_mode():
    """空文本不调模型；报异常模式带出 5M1E / 停线判定。"""

    async def _case():
        llm = _FakeLlm({"mode": "ANOMALY",
                        "anomaly": {"symptom": "主轴异响", "isLineStop": True,
                                    "level": "L3"},
                        "confidence": 0.9})
        svc = VoiceIntentService(None, llm=llm)
        empty = await svc.interpret("   ", mode="ANOMALY")
        assert empty["source"] == "NONE" and empty["degraded"] is True
        assert llm.calls == 0

        pack = await svc.interpret("冲床主轴异响，整条线停了", mode="ANOMALY",
                                   context={"processNames": ["冲压"]})
        assert pack["intent"]["mode"] == "ANOMALY"
        assert pack["intent"]["anomaly"]["category5m1e"] == "MACHINE"
        assert pack["intent"]["anomaly"]["isLineStop"] is True
        assert pack["intent"]["anomaly"]["level"] == "L3"

    run(_case())


def test_taxonomy_classification():
    """5M1E 分类、停线判定与 type 反查。"""
    assert classify("钢板没到，缺料")[0] == "MATERIAL"
    assert classify("尺寸超差，量具不准")[0] == "MEASUREMENT"
    assert classify("图纸版本对不上")[0] == "METHOD"
    assert is_line_stop("整条线停了") is True
    assert is_line_stop("这一台有点抖") is False
    # 车间口语里「停机 / 停台」= 该机台停摆，必须算停线信号
    assert is_line_stop("三号机主轴异响，已经停机等维修") is True
    assert is_line_stop("二号机停台了") is True
    assert call_type_of("MACHINE") == "EQUIPMENT"
    assert call_type_of("MEASUREMENT") == "QUALITY"
    assert set(CATEGORY_5M1E) == {"MAN", "MACHINE", "MATERIAL", "METHOD",
                                  "MEASUREMENT", "ENVIRONMENT"}
    # 内部角色码不外泄给工人，未知码原样返回不猜
    assert role_label("R2") == "生产主管"
    assert role_label(" r3 ") == "车间工人"
    assert role_label(None) == ""
    assert role_label("R99") == "R99"


# ===================================================================== 接口层
def test_transcribe_degrades_without_provider():
    """未配置 ASR 通道：返回降级结果而不是 500，且不落盘音频。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R3")
            meta = await api.ok("GET", "/api/v1/voice/meta")
            assert meta["modes"] == ["REPORT", "ANOMALY"]
            assert meta["modeLabels"]["ANOMALY"] == "语音报异常"
            assert meta["anomalyEnabled"] is True
            assert meta["keepAudio"] is False, "默认必须不存音频"

            result = await api.ok(
                "POST", "/api/v1/voice/transcribe",
                files={"file": ("demo.wav", b"\x00" * 512, "audio/wav")},
                data={"mode": "REPORT"},
            )
            assert result["degraded"] is True
            assert result["fallback"], "降级要给出人工兜底通道"
            assert result["reason"]
            assert result["audioKey"] is None

    run(_case())


def test_anomaly_parse_and_confirm_creates_andon():
    """一句话报异常 → 5M1E + 责任人 + 知识 → 确认生成安灯单。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R3")
            reporter_id = f.seed_id("employee")
            parsed = await api.ok(
                "POST", "/api/v1/voice/parse",
                json={"mode": "ANOMALY", "reporterId": reporter_id,
                      "text": "冲床主轴异响，整条线停了"},
            )
            assert parsed["mode"] == "ANOMALY"
            assert parsed["status"] == "PARSED"
            assert parsed["confirmRequired"] is True
            anomaly = parsed["anomaly"]
            assert anomaly["category5m1e"] == "MACHINE"
            assert anomaly["callType"] == "EQUIPMENT"
            assert anomaly["isLineStop"] is True
            assert parsed["intentSource"] in ("LLM", "RULE")
            assert "assignee" in parsed and "knowledge" in parsed

            confirmed = await api.ok(
                "POST", f"/api/v1/voice/logs/{parsed['logId']}/anomaly-confirm",
                json={},
            )
            assert confirmed["status"] == "CONFIRMED"
            assert confirmed["andonId"]
            assert confirmed["category5m1e"] == "MACHINE"
            andon = confirmed["andon"]
            assert andon["type"] == "EQUIPMENT"
            assert andon["category5m1e"] == "MACHINE"
            assert andon["isLineStop"] in (1, True)
            assert andon["voiceLogId"] == parsed["logId"]
            assert andon["symptomKeywords"], "症状关键词要落到安灯单上"

            again = await api.fail(
                "POST", f"/api/v1/voice/logs/{parsed['logId']}/anomaly-confirm",
                INVALID_STATE, json={})
            assert "已生成安灯单" in again["message"]

    run(_case())


def test_anomaly_confirm_requires_category_and_symptom():
    """缺类别/缺描述必须拦在落库之前。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R3")
            reporter_id = f.seed_id("employee")
            blank = await api.ok(
                "POST", "/api/v1/voice/parse",
                json={"mode": "ANOMALY", "reporterId": reporter_id, "text": ""},
            )
            assert blank["status"] == "NEED_INFO"
            assert blank["questions"], "缺信息要给追问项"

            await api.fail(
                "POST", f"/api/v1/voice/logs/{blank['logId']}/anomaly-confirm",
                MISSING_PARAM,
                json={"category5m1e": "NOT_A_CATEGORY", "symptom": "没料了"})

    run(_case())


def test_knowledge_suggest_by_text():
    """边说话边出历史处置建议。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R3")
            result = await api.ok("GET", "/api/v1/voice/knowledge/suggest",
                                  params={"text": "冲床异响，停机了"})
            assert result["category5m1e"] == "MACHINE"
            assert result["keywords"], "关键词要能提取出来"
            assert "items" in result

    run(_case())


def test_assign_rules_crud_and_permissions():
    """责任人规则：内置规则自动就绪；R2 可维护，R3 只看。"""

    async def _case():
        async with make_client() as client:
            worker = await api_by_role(client, "R3")
            manager = await api_by_role(client, "R2")

            listing = await worker.ok("GET", "/api/v1/andon/assign-rules")
            names = [item["name"] for item in listing["items"]]
            assert len(names) >= 6, "内置 5M1E 规则应随种子数据就绪"
            assert any("设备" in name for name in names)
            assert listing["categories"]

            meta = await worker.ok("GET", "/api/v1/andon/assign-rules/meta")
            assert {"DEVICE_OWNER", "TEAM_LEADER", "ROLE"} <= {
                item["value"] for item in meta["source"]}
            assert "MEASUREMENT" in {item["value"] for item in meta["category"]}

            created = await manager.ok(
                "POST", "/api/v1/andon/assign-rules",
                json={"name": "外观问题 → 质检",
                      "category5m1e": "MEASUREMENT",
                      "assigneeSource": "ROLE",
                      "assigneeRole": "R5",
                      "priority": 5},
            )
            assert created["category5m1e"] == "MEASUREMENT"
            assert created["assigneeSourceLabel"] == "角色成员"

            updated = await manager.ok(
                "PUT", f"/api/v1/andon/assign-rules/{created['id']}",
                json={"priority": 8, "enabled": False},
            )
            assert updated["priority"] == 8
            assert updated["enabled"] is False

            deleted = await manager.ok(
                "DELETE", f"/api/v1/andon/assign-rules/{created['id']}")
            assert deleted["deleted"] is True

            await worker.fail(
                "POST", "/api/v1/andon/assign-rules", FORBIDDEN,
                json={"name": "工人不许建", "assigneeSource": "ROLE"})

            await manager.fail(
                "POST", "/api/v1/andon/assign-rules", VALIDATION,
                json={"name": "错分类", "category5m1e": "WRONG"})

    run(_case())


def test_andon_call_exposes_5m1e_fields():
    """安灯详情要能读出 5M1E 与责任人，前端才能展示归因。"""

    async def _case():
        async with make_client() as client:
            worker = await api_by_role(client, "R3")
            created = await worker.ok(
                "POST", "/api/v1/andon",
                json={"type": "MATERIAL", "title": "钢板没到",
                      "category5m1e": "MATERIAL", "symptomKeywords": ["缺料"],
                      "assigneeName": "赵六"},
            )
            assert created["category5m1e"] == "MATERIAL"
            assert created["categoryLabel"] == "料"
            assert created["symptomKeywords"] == ["缺料"]
            detail = await worker.ok("GET", f"/api/v1/andon/{created['id']}")
            assert detail["category5m1e"] == "MATERIAL"
            assert detail["assigneeName"] == "赵六"

    run(_case())
