# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：AGV 与台车周转分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-intralogistics",
    "description": '分析 AGV 搬运请求、伪成功、台车占用冲突、运输等待和工站停滞，定位物流对产线节拍的影响。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
