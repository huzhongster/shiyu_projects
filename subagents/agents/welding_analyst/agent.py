# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：焊接与焊后质量分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-welding-analyst",
    "description": '联合分析极柱寻址、清洗、焊接功率/速度/压力/保护气和焊后几何，定位虚焊、偏焊及参数漂移。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
