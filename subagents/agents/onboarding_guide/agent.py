# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：MES 数据地图与新人导航。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-onboarding-guide",
    "description": '为新人、实施顾问和交接人员生成 MES 数据地图、术语解释和按角色的学习路径，说明三大业务键如何贯穿模组段与 Pack 线。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
