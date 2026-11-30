# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：涂胶工艺分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-gluing-analyst",
    "description": '分析涂胶速度、压力、胶量、温控、边距、胶宽、断胶与轨迹结果，定位程序号和设备造成的胶型异常。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
