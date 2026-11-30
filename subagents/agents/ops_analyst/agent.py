# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：生产运营分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-ops-analyst",
    "description": (
        "回答生产计划达成、欠产、按时收尾、节拍瓶颈、停机时长结构、改善优先级、"
        "OEE 三要素与质量总览；对算不出来的指标只说明缺什么，不用其它字段凑近似值。"
    ),
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
