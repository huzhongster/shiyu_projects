# -*- coding: utf-8 -*-
"""tests/test_conversation_artifacts.py —— 助手消息级报告/图表产物持久化。"""
from __future__ import annotations

import uuid

import pytest

from services import conversation


@pytest.mark.slow
def test_assistant_artifacts_round_trip():
    tid = f"test-artifacts-{uuid.uuid4().hex[:10]}"
    art = {
        "id": "chart_test_1", "kind": "chart", "format": "echarts",
        "title": "EAU102 轴承温度", "query": {"entity": "d_x", "param": "bearing_temp_c"},
        "summary": {"verdict": "warning", "n": 10}, "status": "ready",
    }
    try:
        mid = conversation.record_assistant(
            tid, "趋势图已生成。",
            artifacts=[art], trace=[], status="ok",
        )
        assert mid > 0
        data = conversation.get_conversation(tid)
        assert data is not None
        msg = next(m for m in data["messages"] if m["role"] == "assistant")
        assert msg["artifacts"][0]["id"] == "chart_test_1"
        assert msg["artifacts"][0]["kind"] == "chart"
    finally:
        conversation.delete(tid, hard=True)
