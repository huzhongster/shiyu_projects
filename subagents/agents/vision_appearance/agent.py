# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：视觉与外观检测分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-vision-appearance",
    "description": '分析相机×程序号×区域 NG、外观尺寸分布、返修前后复测和预警图片配置完整性，禁止编造缺陷分类。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
