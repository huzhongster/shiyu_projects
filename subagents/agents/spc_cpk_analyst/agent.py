# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：SPC 与过程能力分析员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-spc-cpk-analyst",
    "description": '对扭矩、涂胶、焊接、尺寸等连续参数计算 Cp/Cpk、分布、分组比较和趋势，严格区分单边/双边规格与混批样本。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
