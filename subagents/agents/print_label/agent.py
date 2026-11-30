# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：打印标签链路诊断员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-print-label",
    "description": '诊断打印任务、模板版本、数据源契约、打印机队列和回执时间线，明确 Success 仅表示已发送，不代表物理出纸。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
