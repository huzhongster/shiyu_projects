# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：改表影响面与迁移评估员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-ddl-impact",
    "description": '评估加字段、改类型、下线字段的影响面，输出只读核查、迁移骨架、回滚和上位机/打印契约联动清单。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
