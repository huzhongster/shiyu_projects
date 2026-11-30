# -*- coding: utf-8 -*-
"""Deep Agents 声明式子代理：MES CRUD 脚手架生成器。"""
from pathlib import Path

from .tools import TOOLS

PROMPT = Path(__file__).with_name("prompt.md").read_text(encoding="utf-8")

AGENT = {
    "name": "mes-schema-scaffolder",
    "description": '按真实表结构生成实体、仓储 SQL 和 Vue 表单 schema，自动处理主键、自增、可空、软删除和审计字段。',
    "system_prompt": PROMPT,
    "tools": list(TOOLS),
}

__all__ = ["AGENT", "PROMPT"]
