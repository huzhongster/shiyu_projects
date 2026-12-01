"""运行时能力探测：``deepagents`` 装了没、能不用。

为什么单独一个模块：``deepagents`` 会连带拖进 ``langchain_anthropic``、
``anthropic``、``langchain_google_genai``、``wcmatch`` 等一串依赖。生产镜像
为了瘦身完全可以不装（此时 Agent 市场降级为「未部署」），但**应用本身必须
照常启动**。所以这里用 ``importlib.util.find_spec`` 做**惰性**探测：

* 不在 ``app.main`` 的 import 链上导入 ``deepagents``；
* 探测失败只返回 ``available=False`` + 原因，不抛异常；
* 探测结果进程内缓存（``find_spec`` 不便宜，而且装了就不会中途卸掉）。

``APP_AGENT_RUNTIME=stub`` 时也可以强制走规则降级路径（测试与演示用）。
"""

from __future__ import annotations

import importlib
import importlib.util
from functools import lru_cache
from typing import Any

from app.core.config import get_settings

#: ``deepagents`` 真正 import 时需要一起就位的传递依赖。
#: 少任何一个都会在 ``import deepagents.graph`` 时炸掉（实测：``langchain_anthropic``
#: 是 ``graph.py`` 的模块级导入，缺它连 ``create_deep_agent`` 都拿不到）。
_REQUIRED = ("deepagents", "langchain", "langchain_core", "langgraph")
#: 只在真正构建图时才需要的可选依赖，缺了只降级不报错
_OPTIONAL = ("langchain_anthropic", "langchain_openai")


def _missing(module_name: str) -> str:
    try:
        return "" if importlib.util.find_spec(module_name) is not None else module_name
    except (ImportError, ValueError, AttributeError):  # pragma: no cover - 罕见的坏包
        return module_name


@lru_cache(maxsize=1)
def probe() -> dict[str, Any]:
    """探测一次并缓存。返回 ``{available, runtime, version, reason, missing}``。"""
    settings = get_settings()
    runtime = (settings.agent_runtime or "deepagents").strip().lower()
    missing = [_missing(name) for name in _REQUIRED]
    missing = [name for name in missing if name]

    if runtime == "stub":
        return {
            "available": False,
            "runtime": "stub",
            "version": "",
            "reason": "已配置为规则降级模式（APP_AGENT_RUNTIME=stub）",
            "missing": [],
        }
    if missing:
        return {
            "available": False,
            "runtime": runtime,
            "version": "",
            "reason": f"缺少 Python 依赖：{', '.join(missing)}",
            "missing": missing,
        }

    version = ""
    try:
        module = importlib.import_module("deepagents")
        version = str(getattr(module, "__version__", "") or "")
        # 真正的可用性判据：create_deep_agent 能被取到
        if not hasattr(module, "create_deep_agent"):
            raise AttributeError("deepagents 里没有 create_deep_agent")
    except Exception as exc:  # noqa: BLE001 - 探测绝不冒泡
        return {
            "available": False,
            "runtime": runtime,
            "version": version,
            "reason": f"deepagents 导入失败：{type(exc).__name__}: {exc}",
            "missing": ["deepagents"],
        }

    return {
        "available": True,
        "runtime": runtime,
        "version": version,
        "reason": "",
        "missing": [],
    }


def reset_cache() -> None:
    """测试用：故意改配置后需要重新探测。"""
    probe.cache_clear()


def agent_available() -> bool:
    """业务侧唯一入口：``settings.agent_enabled`` 与运行时就绪的合取。"""
    if not get_settings().agent_enabled:
        return False
    return bool(probe()["available"])


def require_runtime() -> dict[str, Any]:
    """在真正要跑 Agent 前调用，不可用时抛 ``FEATURE_DISABLED``。"""
    from app.core.errors import AppError, ErrorCode

    settings = get_settings()
    if not settings.agent_enabled:
        raise AppError(
            ErrorCode.FEATURE_DISABLED,
            "Agent 市场未启用",
            detail={"hint": "请设置 APP_AGENT_ENABLED=1 后重启服务"},
        )
    info = probe()
    if not info["available"]:
        raise AppError(
            ErrorCode.FEATURE_DISABLED,
            f"Agent 运行时不可用：{info['reason']}",
            detail={"hint": "请安装 deepagents（见 backend/pyproject.toml 的 agents extra）"},
        )
    return info


__all__ = ["probe", "reset_cache", "agent_available", "require_runtime"]
