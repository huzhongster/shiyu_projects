# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：MES SQL 上线审查员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-sql-reviewer",
    "description": '对 MES SQL 做上线前静态审查：只读边界、真实表列、逐表软删除、字符串状态枚举、首次通过率、父子工步和多螺栓口径。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
