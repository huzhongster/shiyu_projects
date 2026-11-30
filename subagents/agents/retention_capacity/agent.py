# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：容量、附件与留存治理员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-retention-capacity",
    "description": '评估大字段、附件、打印素材和日志表的容量与留存风险，输出归档候选、重复存储和路径孤儿检查方案。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
