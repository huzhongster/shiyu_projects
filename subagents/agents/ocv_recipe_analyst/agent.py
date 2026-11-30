# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：OCV 配方与 HSD 分档分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-ocv-recipe-analyst",
    "description": '解读 OCV 电压判定配方、HSD 季节/天数档和参数边界，复算分档结果，但明确哪些判定逻辑是语义还原而非已验证规则。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
