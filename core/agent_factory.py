# -*- coding: utf-8 -*-
"""代理装配工厂：把 LLM、技能、子代理、中间件、检查点组装成主代理。

与 ``subagents/orchestrator.py`` 的分工：
* ``orchestrator`` 决定**内容**（提示词、工具、子代理清单）；
* 本模块决定**运行环境**（backend、中间件、checkpointer、技能目录）。

返回 ``None`` 表示未能装配（通常是缺 LLM key）。此时 ``/health`` 仍可用、
确定性 API 仍可用，只有 ``/api/chat`` 返回 503 —— 这是刻意的降级设计。
"""
from __future__ import annotations

import logging
from typing import Any

from . import paths
from .llm_runtime import get_llm
from .tool_guard import MAIN_AGENT_MAX_CALLS, ToolBudgetMiddleware

LOGGER = logging.getLogger("mes.agent")

__all__ = ["build_agent", "agent_status", "reset_agent"]


class AgentUnavailable(RuntimeError):
    """装配失败时抛出，路由层转成 503。"""


def _backend() -> Any:
    """文件系统后端。``virtual_mode`` 让模型看到的路径局限在项目内。"""
    try:
        from deepagents.backends import LocalShellBackend

        return LocalShellBackend(
            root_dir=str(paths.PROJECT_ROOT),
            virtual_mode=True,
            timeout=120,
            max_output_bytes=100_000,
            env={
                "FMGMES_DICT": str(
                    paths.SKILL_BASE_DIR / "fmg-mes-dict" / "assets" / "data_dict.json"
                ),
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
            },
            inherit_env=True,
        )
    except Exception:  # pragma: no cover - 后端可选
        LOGGER.warning("LocalShellBackend 不可用，退回内存后端", exc_info=True)
        return None


def _checkpointer() -> Any:
    try:
        from langgraph.checkpoint.memory import InMemorySaver

        return InMemorySaver()
    except Exception:  # pragma: no cover
        LOGGER.warning("InMemorySaver 不可用，将丢失多轮记忆", exc_info=True)
        return None


def build_agent(*, llm: Any = None, skills: list[str] | None = None) -> Any:
    """装配主代理。任何异常都收敛成 ``AgentUnavailable``。"""
    model = llm or get_llm()
    if model is None:
        raise AgentUnavailable("未配置 LLM_API_KEY，无法装配对话代理")

    from subagents.orchestrator import build_orchestrator
    from subagents.registry import load_subagents

    try:
        subagents = load_subagents()
    except Exception as exc:
        raise AgentUnavailable(f"子代理加载失败：{exc}") from exc

    middleware: list[Any] = []
    try:
        from deepagents.middleware import SkillsMiddleware

        middleware.append(
            SkillsMiddleware(
                backend=_backend(),
                sources=[str(paths.SKILL_BASE_DIR)],
            )
        )
    except Exception:
        LOGGER.warning("SkillsMiddleware 不可用，技能仅能通过 run_mes_skill 调用", exc_info=True)
    middleware.append(ToolBudgetMiddleware(max_calls=MAIN_AGENT_MAX_CALLS, max_repeats=2))

    kwargs: dict[str, Any] = {"middleware": middleware}
    backend = _backend()
    if backend is not None:
        kwargs["backend"] = backend
    checkpointer = _checkpointer()
    if checkpointer is not None:
        kwargs["checkpointer"] = checkpointer
    if skills:
        kwargs["skills"] = skills

    try:
        agent = build_orchestrator(model=model, subagents=subagents, **kwargs)
    except Exception as exc:
        raise AgentUnavailable(f"create_deep_agent 失败：{type(exc).__name__}: {exc}") from exc
    LOGGER.info("主代理装配完成：子代理 %d 个，中间件 %d 个", len(subagents), len(middleware))
    return agent


def agent_status(agent: Any, error: str | None = None) -> dict[str, Any]:
    if agent is None:
        return {"ready": False, "error": error or "未装配"}
    graph = getattr(agent, "get_graph", None)
    try:
        node_count = len(graph().nodes) if callable(graph) else None
    except Exception:  # noqa: BLE001
        node_count = None
    return {"ready": True, "graph_nodes": node_count, "type": type(agent).__name__}


def reset_agent(name: str = "agent") -> None:
    from . import app_runtime

    app_runtime.bind(name, None)
