# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：物料绑定与批次消耗分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-material-bind",
    "description": '分析 Pack/模组物料绑定、解绑、批次消耗、有效期和断料风险，回答这批料用在哪、还能用多久、账实为何不符。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
