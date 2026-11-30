# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：交接班生产摘要员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-shift-handover",
    "description": '按班次汇总产量、直通率、NG Top、卡站、设备异常、接口积压和待处理事项，生成可交接的结构化摘要。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
