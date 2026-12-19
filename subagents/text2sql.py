"""
Text2SQL 子Agent — 自然语言转 SQL（动态 Schema 注入版本）
===========================================================
将用户自然语言查询转换为可执行 SQL 语句列表。

架构改进 (P1):
  - 不再硬编码 dict/*.json 文件内容
  - 改为从 SchemaRegistry + DynamicPromptGenerator 动态生成表结构信息
  - 支持按租户注入不同数据源的表结构
  - 保持向后兼容的模块级 TEXT2SQL_SUBAGENT（使用 "default" 租户）
"""

from __future__ import annotations

import logging
from typing import Any

from deepagents.middleware.subagents import SubAgent
from core.prompt_generator import DynamicPromptGenerator, get_prompt_generator
from core.schema_registry import get_schema_registry
from prompts import load_prompt

logger = logging.getLogger("deepagent_plc.subagents.text2sql")

# 基础 Prompt（不含表结构信息）
_BASE_PROMPT = load_prompt("text2sql_prompt.md")


def _build_system_prompt(tenant_id: str = "default") -> str:
    """动态构建 Text2SQL 的 System Prompt（含该租户的表结构信息）。"""
    gen = get_prompt_generator()
    return gen.generate_full_text2sql_prompt(
        tenant_id=tenant_id,
        base_prompt=_BASE_PROMPT,
    )


def get_text2sql_subagent(tenant_id: str = "default") -> SubAgent:
    """
    获取指定租户的 Text2SQL 子Agent。

    不同租户看到的表结构不同，因此需要按 tenant_id 动态生成。

    Args:
        tenant_id: 租户 ID

    Returns:
        包含该租户表结构信息的 SubAgent 字典
    """
    prompt = _build_system_prompt(tenant_id)
    return {
        "name": "text2sql",
        "description": (
            "将用户自然语言查询转换为可执行 SQL 语句列表，"
            "以自然语言或清晰的 SQL 语句块方式输出，供 db-fetch 子Agent 执行。"
        ),
        "system_prompt": prompt,
    }


# ── 向后兼容：模块级常量（使用 "default" 租户） ──

TEXT2SQL_SUBAGENT: SubAgent = get_text2sql_subagent("default")

logger.info("Text2SQL 子Agent 已初始化（动态 Schema，默认租户）")

