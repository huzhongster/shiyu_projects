# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：MES 数据字典管家。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-data-steward",
    "description": '定位 MES 表、字段、主键、软删除列和候选关系，回答数据在哪、字段什么意思、改动会影响谁；所有数据事实的入口代理。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
