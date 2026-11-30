# -*- coding: utf-8 -*-
"""真实 LLM 端到端（``pytest -m llm``，需要 LLM_API_KEY）。"""
from __future__ import annotations

import pytest

pytestmark = [pytest.mark.llm, pytest.mark.slow]


def test_llm_is_reachable(requires_llm: None) -> None:
    from core.llm_runtime import probe_llm

    result = probe_llm()
    assert result["ok"] is True, result


def test_agent_answers_a_dictionary_question(requires_llm: None) -> None:
    from core.agent_factory import build_agent
    from core.chat_runtime import collect_answer

    agent = build_agent()
    result = collect_answer(agent, "Pack_BatteryScrew 表里扭矩字段叫什么？", thread_id="llm-e2e")
    text = result["text"]
    assert len(text) >= 20, text
    assert "Torque" in text or "扭矩" in text, text[:400]


def test_streaming_route_produces_tokens(requires_llm: None, client) -> None:
    with client.stream("POST", "/chat/stream", json={"message": "你好，简短回答", "thread_id": "llm-sse"}) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        body = "".join(chunk for chunk in response.iter_text())
    assert '"type": "start"' in body
    assert '"type": "done"' in body
