# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：辅助工艺参数分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-aux-process-analyst",
    "description": '分析 Block 入箱、压胶、蓝膜、水冷板清洗等辅助工艺的行程、压力、速度、位置和结果，处理文本数值转换失败。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
