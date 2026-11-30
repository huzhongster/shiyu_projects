# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：电芯来料与模组段分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-module-cell-analyst",
    "description": '分析电芯来料、OCV、模组绑定、模组过站和工艺参数，回答一个模组用了哪些电芯、来料分布是否异常。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
