"""Agent 运行时子包。

* ``model``    —— ``BlacklakeChatModel``：LlmClient ⇄ LangChain 协议翻译；
* ``builder``  —— 按 ``AgentSpec`` 组装 deepagents 图（技能/子代理/中断）；
* ``events``   —— SSE 帧构造；
* ``executor`` —— 跑图、超时、事件流、结果抽取、HITL 中断检测。

导入本包**不会**触发 ``deepagents`` 导入（builder/executor 内部才惰性导入），
所以在 SDK 缺失的环境里 ``from app.agents.runtime import ...`` 依然安全。
"""

from __future__ import annotations

import importlib
from typing import Any

__all__ = [
    "AgentExecutor",
    "BlacklakeChatModel",
    "RunOutcome",
    "events",
]

_LAZY = {
    "AgentExecutor": "app.agents.runtime.executor",
    "RunOutcome": "app.agents.runtime.executor",
    "BlacklakeChatModel": "app.agents.runtime.model",
    "events": "app.agents.runtime.events",
}


def __getattr__(name: str) -> Any:
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module 'app.agents.runtime' has no attribute {name!r}")
    value = getattr(importlib.import_module(module_name), name)
    globals()[name] = value  # 缓存，避免后续反复走 __getattr__
    return value
