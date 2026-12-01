"""Agent 运行上下文。

与 ``tools.context.ToolContext`` 的关系：本模块负责**从 HTTP 请求/调度任务
推导**出一个运行上下文（租户、操作人、线程、配置覆盖），
``ToolContext`` 是它在工具层的投影。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from app.agents.registry import AgentSpec
from app.agents.tools.context import ToolContext


def thread_id_for(tenant_id: int, agent_code: str, thread: str | None) -> str:
    """线程 id 规则：``{tenant}:{agent}:{外部 thread 或随机}``。

    带上 tenant 前缀是必须的 —— 检查点是进程级共享的，不带租户会让两个租户
    看到彼此的对话历史。
    """
    key = (thread or "").strip() or uuid.uuid4().hex
    return f"{int(tenant_id)}:{agent_code}:{key[:64]}"


@dataclass(slots=True)
class AgentRunContext:
    spec: AgentSpec
    tenant_id: int
    user_id: int | None = None
    run_id: int | None = None
    thread: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    #: 该 agent 的生效配置（registry 默认值 + 库里的覆盖）
    config: dict[str, Any] = field(default_factory=dict)
    #: 冻结的线程 id：``thread`` 为空时``thread_id_for`` 会随机生成，
    #: 若每次访问都重算，检查点线程与落库线程就会对不上（多轮对话丢上下文）。
    _thread_id: str = field(default="", init=False, repr=False)
    #: 工具上下文只建一次 —— 执行器往里记的动作台账要能被落库阶段看到。
    _tool_ctx: ToolContext | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self._thread_id = thread_id_for(self.tenant_id, self.spec.code, self.thread)

    @property
    def thread_id(self) -> str:
        return self._thread_id

    def tool_context(self) -> ToolContext:
        if self._tool_ctx is None:
            self._tool_ctx = ToolContext(
                tenant_id=self.tenant_id,
                user_id=self.user_id,
                agent_code=self.spec.code,
                run_id=self.run_id,
                thread_id=self._thread_id,
                params={**self.config, **self.params},
            )
        return self._tool_ctx

    def link(self, entity_id: Any = None) -> str:
        base = f"/agent/{self.spec.page_id}"
        return f"{base}?id={entity_id}" if entity_id else base


__all__ = ["AgentRunContext", "thread_id_for"]
