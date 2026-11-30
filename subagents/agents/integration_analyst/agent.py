# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：接口与数据上报诊断员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-integration-analyst",
    "description": '诊断报工、进出站、工单接收、电芯拉取、AGV、BH 追溯等接口的成功率、积压、重试和单件断点。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
