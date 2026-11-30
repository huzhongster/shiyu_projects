# -*- coding: utf-8 -*-
"""服务层：把 ``subagents/tools`` 的确定性能力包装成可被 HTTP / agent 复用的接口。

只做三件事：查目录、校验参数、调用工具并归一化输出。**不含业务规则**——业务
规则在工具本身（且工具的输入输出都有测试）。
"""
from __future__ import annotations

from typing import Any

from core.api_errors import ApiError, ErrorCode

__all__ = ["tool_catalog", "tool_schema", "invoke_tool", "TOOL_NAMES"]


def _registry() -> dict[str, Any]:
    from subagents.tools import TOOL_REGISTRY

    return TOOL_REGISTRY


def tool_catalog() -> list[dict[str, Any]]:
    """工具目录：名称 + 首行说明（供 ``/api/v1/tools`` 与调试页使用）。"""
    items = []
    for name, tool in sorted(_registry().items()):
        description = (tool.description or "").strip().splitlines()
        items.append(
            {
                "name": name,
                "summary": description[0] if description else "",
                "args": sorted((tool.args or {}).keys()),
            }
        )
    return items


def tool_schema(name: str) -> dict[str, Any]:
    tool = _registry().get(name)
    if tool is None:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"未知工具：{name}",
            hint="GET /api/v1/tools 可查看全部工具名",
        )
    return {
        "name": name,
        "description": tool.description or "",
        "args": tool.args or {},
    }


def invoke_tool(name: str, payload: dict[str, Any] | None = None) -> Any:
    """调用一个确定性工具。

    参数校验交给 LangChain 的 ``args_schema``：多余字段直接报错而不是静默丢弃，
    避免前端拼错参数却"看起来成功了"。
    """
    tool = _registry().get(name)
    if tool is None:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"未知工具：{name}",
            hint="GET /api/v1/tools 可查看全部工具名",
        )
    arguments = dict(payload or {})
    allowed = set((tool.args or {}).keys())
    unknown = sorted(set(arguments) - allowed)
    if unknown:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"{name} 不接受的参数：{unknown}",
            hint=f"可用参数：{sorted(allowed)}",
        )
    try:
        result = tool.invoke(arguments)
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001 - 工具内部异常统一转 400/500
        status = 400 if "validation" in type(exc).__name__.lower() else 500
        raise ApiError(
            ErrorCode.BAD_PARAM if status == 400 else ErrorCode.INTERNAL,
            f"{name} 调用失败：{type(exc).__name__}: {exc}",
            hint=f"参数：{sorted(allowed)}",
        ) from exc
    return result


TOOL_NAMES: tuple[str, ...] = tuple(sorted(_registry()))
