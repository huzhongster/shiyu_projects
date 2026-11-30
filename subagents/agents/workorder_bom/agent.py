# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：工单进度与 BOM 齐套分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-workorder-bom",
    "description": '分析工单计划/已生产、BOM 齐套、物料用量差异和工单接收异常，回答这单做到哪、还缺什么、数量为什么对不上。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
