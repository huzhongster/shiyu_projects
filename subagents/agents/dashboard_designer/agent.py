# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：MES 车间看板设计器。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-dashboard-designer",
    "description": '把质量、OEE、追溯、接口或打印需求拆成 KPI、口径、SQL 和浅色车间大屏信息架构，明确哪些指标当前数据无法支撑。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
