# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：设备状态与上位机版本分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-equipment-analyst",
    "description": '分析设备在线状态、按钮呼叫、上位机发布版本和更新包；明确报警/呼叫表当前为空、没有现场安装版本遥测，OEE 停机改用工序间隔推断。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
