# -*- coding: utf-8 -*-
"""Deep Agents 总编排器。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from subagents.core import config
from subagents.registry import catalog_text, load_subagents
from subagents.tools import DICTIONARY_TOOLS, TOOL_REGISTRY
from subagents.tools.skill_tools import SKILL_TOOLS

PROMPT_PATH = Path(__file__).with_name("orchestrator_prompt.md")

#: 主代理默认工具集。
#:
#: 之前只有两个技能工具，但提示词要求它「先核实表列与口径」「技能失败就改用
#: describe_mes_table 兜底」—— 这些指令当时都是无法执行的。这里把字典工具与
#: 只读查询补齐，业务计算仍然交给子代理（提示词里的路由原则负责约束）。
DEFAULT_TOOLS: Sequence[Any] = tuple(SKILL_TOOLS) + tuple(DICTIONARY_TOOLS) + (
    TOOL_REGISTRY["run_readonly_sql"],
    TOOL_REGISTRY["validate_mes_sql"],
    TOOL_REGISTRY["find_capability"],
    TOOL_REGISTRY["attachment_read"],
)


def build_system_prompt(catalog: str | None = None) -> str:
    base = PROMPT_PATH.read_text(encoding="utf-8")
    return base.replace("{{SUBAGENT_CATALOG}}", catalog or catalog_text())


def build_orchestrator(
    model: str | Any | None = None,
    subagents: list[dict[str, Any]] | None = None,
    tools: Sequence[Any] | None = None,
    system_prompt: str | None = None,
    **kwargs: Any,
):
    """创建 MES 主代理。

    参数：
        model: provider:model 字符串，或任意 LangChain ChatModel；默认读 MES_MODEL。
        subagents: 默认加载全部子代理。
        tools: 默认 ``DEFAULT_TOOLS``（技能工具）；传 ``[]`` 可做纯规划代理。
        system_prompt: 默认读 ``orchestrator_prompt.md`` 并注入子代理目录。
        kwargs: 原样传给 create_deep_agent，例如 middleware、backend、checkpointer。
    """
    from deepagents import create_deep_agent  # 延迟导入，便于离线校验

    return create_deep_agent(
        model=model or config.MODEL,
        tools=list(tools if tools is not None else DEFAULT_TOOLS),
        system_prompt=system_prompt or build_system_prompt(),
        subagents=subagents if subagents is not None else load_subagents(),
        **kwargs,
    )
