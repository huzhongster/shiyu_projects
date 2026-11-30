# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：MES 数据质量稽核员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-data-quality-auditor",
    "description": '执行孤儿键、重复业务键、时间倒挂、状态矛盾、空值异常、软删除残留和跨表数量不一致等数据质量稽核。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
