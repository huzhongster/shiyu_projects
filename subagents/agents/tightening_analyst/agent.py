# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：拧紧工艺分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-tightening-analyst",
    "description": '分析扭矩、角度、电动量和逐螺栓点位，识别超限、限值漂移、点位缺失和包级不合格，避免用平均值掩盖单点失败。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
