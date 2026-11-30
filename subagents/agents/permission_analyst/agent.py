# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：权限矩阵与越权排查员。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-permission-analyst",
    "description": '分析用户、角色、菜单、按钮和组织权限，排查菜单看不到、按钮没权限、角色叠加和逗号编码误匹配。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
