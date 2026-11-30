# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：条码与铭牌规则解析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-barcode-rule-analyst",
    "description": '解析电池包条码、日期段、43 倍率字符和铭牌分段规则，校验长度与位置，但不在缺少规则数据时虚构校验位结论。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
