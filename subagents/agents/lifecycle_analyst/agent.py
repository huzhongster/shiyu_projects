# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：工步生命周期与返修链分析。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-lifecycle-analyst",
    "description": '分析工序工步执行、父子层级、重复进站、返修/复测/重做、悬空工步和节拍异常，防止把父子工步混算。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
