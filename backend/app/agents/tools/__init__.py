"""Agent 工具层。

* ``context``  —— 运行上下文（租户/操作人/run_id）与会话工厂；
* ``facts``    —— 只读取数（首页口径、工单、质量、产能、安灯）；
* ``evidence`` —— 5M1E 证据与派工取数/打分；
* ``estimator``—— 完工时间预估（确定性算法）；
* ``actions``  —— 写操作（派工采纳、异常升级），幂等 + 审计；
* ``catalog``  —— 把上面这些包装成 LangChain 工具并对外暴露注册表。

``catalog`` **不在包初始化时导入** —— 它依赖 ``langchain_core``，而
``app.agents.capability`` 需要在没有 SDK 的环境里也能正常 import。
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "AgentFacts",
    "AgentEvidence",
    "FinishEstimator",
    "ToolContext",
    "build_tools",
    "tool_session",
    "tool_write_session",
]


def __getattr__(name: str) -> Any:  # 惰性导出，避免硬依赖
    if name in ("AgentFacts",):
        from app.agents.tools.facts import AgentFacts

        return AgentFacts
    if name in ("AgentEvidence",):
        from app.agents.tools.evidence import AgentEvidence

        return AgentEvidence
    if name in ("FinishEstimator",):
        from app.agents.tools.estimator import FinishEstimator

        return FinishEstimator
    if name == "ToolContext":
        from app.agents.tools.context import ToolContext

        return ToolContext
    if name in ("tool_session", "tool_write_session"):
        from app.agents.tools import context as _context

        return getattr(_context, name)
    if name in ("build_tools", "TOOLS", "WRITE_TOOLS"):
        from app.agents.tools import catalog as _catalog

        return getattr(_catalog, name)
    raise AttributeError(f"module 'app.agents.tools' has no attribute {name!r}")
