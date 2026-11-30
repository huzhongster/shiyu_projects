# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：节拍、瓶颈与产能分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-oee-analyst",
    "description": '分析工步节拍、工站产量、在制与返修，识别瓶颈和产能缺口；直接给出 OEE 三要素、六大损失、30 天 P5 理想节拍与数据门禁。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
