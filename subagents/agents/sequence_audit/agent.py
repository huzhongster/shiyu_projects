# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：发号器与序列连续性审计员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-sequence-audit",
    "description": '审计 Pack 产线流水号和模组长短码发号器的重号、回退、日切未重置、跨日串号和并发风险。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
