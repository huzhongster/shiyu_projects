"""Tool 层运行上下文。

Tool 会在两个不同线程里执行（deepagents 的工具节点跑在 LangGraph 的
线程池里），所以不能依赖 FastAPI 的请求级 ``request_context``。这里用
独立的 ContextVar 显式携带租户与操作人，工具内部再自行 ``set_ctx`` 让
Service 层照常读到租户。

设计约束：
* 工具**不共享**会话 —— 每次调用开一个新 Session，避免长事务与脏读；
* 写操作必须显式 ``commit``（``session_scope`` 不自动提交）；
* ``ToolContext`` 是只读数据，不允许工具修改租户/用户。
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestContext, reset_ctx, set_ctx
from app.infra.db import get_session_factory


@dataclass(slots=True)
class ToolContext:
    """一次 Agent 运行期间工具可用的身份信息。"""

    tenant_id: int
    user_id: int | None = None
    agent_code: str = ""
    run_id: int | None = None
    thread_id: str = ""
    #: 运行参数（agent 配置覆盖、目标工单、批量输入等）
    params: dict[str, Any] = field(default_factory=dict)
    #: 运行期收集的副作用记录（供审计落 agent_action_log）
    actions: list[dict[str, Any]] = field(default_factory=list)

    def request_ctx(self) -> RequestContext:
        """构造给 Service 层用的上下文。

        ``is_admin=True`` 是**故意**的：Agent 的可见性由运行前的权限校验
        （``agent:view`` / ``agent:dispatch``）决定，进入工具层后不再做二次
        权限判断 —— 否则 R3 工人问「这张单什么进度」会因为缺报表权限而失败。
        """
        return RequestContext(
            tenant_id=int(self.tenant_id),
            user_id=self.user_id,
            is_admin=True,
            device="AGENT",
            trace_id=f"agent:{self.agent_code}:{self.run_id or 0}",
        )

    def note(self, action: str, target_type: str, target_id: Any = None,
             result: Any = None, ok: bool = True) -> None:
        self.actions.append({
            "action": action,
            "targetType": target_type,
            "targetId": target_id,
            "ok": bool(ok),
            "result": result,
        })


_CURRENT: ContextVar[ToolContext | None] = ContextVar("agent_tool_ctx", default=None)


def set_tool_ctx(ctx: ToolContext) -> Token:
    return _CURRENT.set(ctx)


def reset_tool_ctx(token: Token) -> None:
    _CURRENT.reset(token)


def get_tool_ctx(required: bool = True) -> ToolContext | None:
    ctx = _CURRENT.get()
    if ctx is None and required:
        raise RuntimeError("Agent 工具缺少运行上下文（ToolContext 未设置）")
    return ctx


def current_agent_code() -> str:
    ctx = get_tool_ctx(required=False)
    return ctx.agent_code if ctx else ""


@asynccontextmanager
async def tool_session() -> AsyncIterator[AsyncSession]:
    """开一个只属于本次工具调用的会话，并注入租户上下文。"""
    ctx = get_tool_ctx()
    assert ctx is not None
    factory = get_session_factory()
    request_ctx = ctx.request_ctx()
    token = set_ctx(request_ctx)
    session = factory()
    try:
        yield session
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()
        reset_ctx(token)


@asynccontextmanager
async def tool_write_session() -> AsyncIterator[AsyncSession]:
    """写会话：正常退出时提交，异常时回滚。"""
    ctx = get_tool_ctx()
    assert ctx is not None
    factory = get_session_factory()
    token = set_ctx(ctx.request_ctx())
    session = factory()
    try:
        yield session
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()
        reset_ctx(token)


__all__ = [
    "ToolContext",
    "current_agent_code",
    "get_tool_ctx",
    "reset_tool_ctx",
    "set_tool_ctx",
    "tool_session",
    "tool_write_session",
]
