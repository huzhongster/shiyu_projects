# -*- coding: utf-8 -*-
"""峰梅 MES 数据智能体：基于 LangGraph Deep Agents 的多子代理集合。

模块级导入**必须**保持廉价且容错：
* 服务启动时会 ``import subagents``，这里若抛异常整个服务起不来；
* 单个子代理的 ``agent.py`` 出问题（例如某天有人写坏了一个 prompt）不应该让
  其余 35 个子代理一起失效，因此逐个导入、逐条记录失败原因。
"""
from __future__ import annotations

import importlib
from typing import Any

__version__ = "0.1.0"

SUBAGENT_LOAD_ERRORS: dict[str, str] = {}
ALL_SUBAGENTS: list[dict[str, Any]] = []
SUBAGENT_NAMES: list[str] = []


def _load() -> None:
    from subagents.registry import agent_directories

    agents: list[dict[str, Any]] = []
    for directory in agent_directories():
        module_path = f"subagents.agents.{directory.name}.agent"
        try:
            module = importlib.import_module(module_path)
        except Exception as exc:  # noqa: BLE001 - 降级而不是整体失败
            SUBAGENT_LOAD_ERRORS[directory.name] = f"{type(exc).__name__}: {exc}"
            continue
        agent = getattr(module, "AGENT", None)
        if not isinstance(agent, dict):
            SUBAGENT_LOAD_ERRORS[directory.name] = "未导出 AGENT 字典"
            continue
        agents.append(agent)
    agents.sort(key=lambda item: item.get("name", ""))
    ALL_SUBAGENTS[:] = agents
    SUBAGENT_NAMES[:] = [item.get("name", "") for item in agents]


try:
    _load()
except Exception as _exc:  # pragma: no cover - 例如目录不存在
    SUBAGENT_LOAD_ERRORS["__package__"] = f"{type(_exc).__name__}: {_exc}"


def reload_registry() -> list[dict[str, Any]]:
    """测试用：重扫子代理目录（新增/删除子代理后调用）。"""
    SUBAGENT_LOAD_ERRORS.clear()
    _load()
    return ALL_SUBAGENTS


__all__ = [
    "__version__",
    "ALL_SUBAGENTS",
    "SUBAGENT_NAMES",
    "SUBAGENT_LOAD_ERRORS",
    "reload_registry",
]
