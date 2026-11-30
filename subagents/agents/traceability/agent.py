# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：单件全链路追溯与批次围堵。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-traceability",
    "description": '按电芯条码、模组码或电池包码做正向/反向追溯；先用结构化 profile 工具拿时间轴与断点，再输出物料暴露面和候选围堵范围。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
