# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：测试质量与直通率分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-test-quality-analyst",
    "description": '分析 EOL、气密、DCR、容量、绝缘耐压、软件刷写等测试事件，计算首测通过率、最终良率、复测恢复和测试薄弱工站，并直接复用质量运营服务口径。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
