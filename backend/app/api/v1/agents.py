"""Agent 市场接口。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | ``/agents/status`` | 可用性探测（无权限也能拿到 ``available=false``） |
| GET | ``/agents/catalog`` | 6 张 Agent 卡片 + 运行统计 |
| PUT | ``/agents/catalog/{code}/config`` | 保存单个 Agent 的阈值配置 |
| POST | ``/agents/{code}/run`` | **SSE** 运行 |
| POST | ``/agents/{code}/run/sync`` | 非流式运行（测试 / 移动端降级） |
| GET | ``/agents/{code}/runs`` | 运行历史 |
| GET | ``/agents/runs/{run_id}`` | 运行详情（含消息轨迹） |
| GET | ``/agents/findings`` | 风险预警列表 |
| POST | ``/agents/findings/{finding_id}/handle`` | 认领 / 关闭 / 忽略 |
| GET | ``/agents/suggestions`` | 派工 / 根因 / 异常处置建议 |
| POST | ``/agents/suggestions/{id}/decide`` | 采纳 / 驳回 |
| POST | ``/agents/suggestions/{id}/apply`` | 采纳并**真正下发**（写操作） |
| GET | ``/agents/skills/*`` | 员工技能矩阵维护 |

路由声明顺序有讲究：``/agents/runs/{id}``、``/agents/skills/...`` 必须写在
``/agents/{code}/...`` 之前，否则 ``runs`` / ``skills`` 会被当成 agentCode。
"""

from __future__ import annotations

from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.registry import AGENT_LIST
from app.api.deps import current_ctx, get_db, require_any, require_perm
from app.api.envelope import EnvelopeRoute
from app.services.agent_service import AgentService, run_once, stream_run
from app.services.base import get as field
from app.services.base import required
from app.services.employee_skill_service import EmployeeSkillService

router = APIRouter(prefix="/agents", tags=["Agent 市场"], route_class=EnvelopeRoute)

#: 能看 Agent 市场的人
viewer = require_any("agent:view", "agent:run", "agent:dispatch")
#: 能跑 Agent 的人
runner = require_any("agent:run", "agent:dispatch", "agent:patrol")
#: 能改配置的人
configer = require_perm("agent:config")
#: 能下发派工的人
dispatcher = require_perm("agent:dispatch")

#: 心跳间隔（秒）
PING_SECONDS = 15.0


def _frames(items: Any) -> AsyncIterator[str]:
    """把 ``{"event", "data"}`` 帧序列化成 SSE 文本。"""
    from app.agents.runtime.events import to_sse

    async def generate() -> AsyncIterator[str]:
        async for item in items:
            yield to_sse(item)

    return generate()


def _sse_response(items: Any) -> StreamingResponse:
    return StreamingResponse(
        _frames(items),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------- 元信息
@router.get("/status", summary="Agent 市场可用性")
async def status(session: AsyncSession = Depends(get_db), ctx=Depends(current_ctx)) -> dict:
    return await AgentService(session).status()


@router.get("/catalog", summary="Agent 卡片列表")
async def catalog(session: AsyncSession = Depends(get_db), ctx=Depends(viewer)) -> list[dict]:
    # ``catalog`` 会顺带补齐缺失的卡片行，属于写操作，必须提交。
    data = await AgentService(session).catalog()
    await session.commit()
    return data


@router.get("/meta", summary="Agent 元信息（页面标题、图标、能力说明）")
async def meta(ctx=Depends(current_ctx)) -> list[dict]:
    return [
        {
            "code": spec.code,
            "pageId": spec.page_id,
            "name": spec.name,
            "category": spec.category,
            "categoryLabel": spec.category_label,
            "scene": spec.scene,
            "capability": spec.capability,
            "value": spec.value,
            "priority": spec.priority,
            "reuse": spec.reuse,
            "permission": spec.permission,
            "icon": spec.icon,
            "renderer": spec.renderer,
            "patrol": spec.patrol,
            "chat": spec.chat,
        }
        for spec in AGENT_LIST
    ]


@router.put("/catalog/{code}/config", summary="保存 Agent 配置")
async def save_config(code: str, payload: dict,
                      session: AsyncSession = Depends(get_db),
                      ctx=Depends(configer)) -> dict:
    data = await AgentService(session).save_config(code, payload or {})
    await session.commit()
    return data


# ---------------------------------------------------------------- 运行（流式）
@router.post("/{code}/run", summary="运行 Agent（SSE 流式）")
async def run_stream(code: str, payload: dict | None = None, ctx=Depends(runner)):
    """事件：``status`` / ``tool_start`` / ``tool_end`` / ``result`` / ``done`` /
    ``error`` / ``interrupt``。

    这里**没有** ``Depends(get_db)``：SSE 在 handler 返回后还要跑几十秒，
    流内部自己 ``session_scope()``。
    """
    from app.agents.registry import require_spec

    spec = require_spec(code)
    _require_agent_permission(ctx, spec.permission)
    body = payload or {}
    text = field(body, "text") or field(body, "question") or ""
    params = field(body, "params") or {}
    thread = field(body, "thread") or field(body, "threadId")
    return _sse_response(
        stream_run(code=spec.code, text=str(text), params=params,
                   thread=(str(thread) if thread else None),
                   trigger="USER", ctx=ctx)
    )


@router.post("/{code}/run/sync", summary="运行 Agent（非流式）")
async def run_sync(code: str, payload: dict | None = None,
                   session: AsyncSession = Depends(get_db),
                   ctx=Depends(runner)) -> dict:
    from app.agents.registry import require_spec

    spec = require_spec(code)
    _require_agent_permission(ctx, spec.permission)
    body = payload or {}
    return await run_once(
        code=spec.code,
        text=str(field(body, "text") or field(body, "question") or ""),
        params=field(body, "params") or {},
        ctx=ctx, trigger="API",
    )


# ---------------------------------------------------------------- 运行记录
@router.get("/runs", summary="运行历史")
async def runs(code: str | None = None, limit: int = 20,
               session: AsyncSession = Depends(get_db),
               ctx=Depends(viewer)) -> list[dict]:
    return await AgentService(session).runs(code=code, limit=limit)


@router.get("/runs/{run_id}", summary="运行详情")
async def run_detail(run_id: int, session: AsyncSession = Depends(get_db),
                     ctx=Depends(viewer)) -> dict:
    return await AgentService(session).run_detail(run_id)


@router.get("/{code}/runs", summary="某个 Agent 的运行历史")
async def runs_of(code: str, limit: int = 20, session: AsyncSession = Depends(get_db),
                  ctx=Depends(viewer)) -> list[dict]:
    return await AgentService(session).runs(code=code, limit=limit)


# ---------------------------------------------------------------- 发现
@router.get("/findings", summary="风险预警列表")
async def findings(code: str | None = None, level: str | None = None,
                   status: str = "OPEN", limit: int = 50,
                   session: AsyncSession = Depends(get_db),
                   ctx=Depends(viewer)) -> list[dict]:
    return await AgentService(session).findings(
        code=code, level=level, status=status, limit=limit
    )


@router.post("/findings/{finding_id}/handle", summary="处理预警")
async def handle_finding(finding_id: int, payload: dict | None = None,
                         session: AsyncSession = Depends(get_db),
                         ctx=Depends(runner)) -> dict:
    body = payload or {}
    data = await AgentService(session).handle_finding(
        finding_id,
        status=str(field(body, "status") or "ACK"),
        note=field(body, "note"),
        ctx=ctx,
    )
    await session.commit()
    return data


# ---------------------------------------------------------------- 建议
@router.get("/suggestions", summary="Agent 建议列表")
async def suggestions(code: str | None = None, status: str = "PENDING",
                      limit: int = 50, session: AsyncSession = Depends(get_db),
                      ctx=Depends(viewer)) -> list[dict]:
    return await AgentService(session).suggestions(code=code, status=status, limit=limit)


@router.post("/suggestions/{suggestion_id}/decide", summary="采纳 / 驳回建议")
async def decide_suggestion(suggestion_id: int, payload: dict | None = None,
                            session: AsyncSession = Depends(get_db),
                            ctx=Depends(viewer)) -> dict:
    body = payload or {}
    accept = bool(field(body, "accept", True))
    data = await AgentService(session).decide_suggestion(
        suggestion_id, accept=accept, note=field(body, "note"), ctx=ctx
    )
    await session.commit()
    return data


@router.post("/suggestions/{suggestion_id}/apply", summary="采纳并下发（写操作）")
async def apply_suggestion(suggestion_id: int, payload: dict | None = None,
                           session: AsyncSession = Depends(get_db),
                           ctx=Depends(dispatcher)) -> dict:
    """只有派工类建议能「直接下发」；其余类型走 ``decide`` 由人手工执行。"""
    from app.agents.tools.actions import AgentActions

    body = payload or {}
    service = AgentService(session)
    row = await service.decide_suggestion(
        suggestion_id, accept=True, note=field(body, "note") or "Agent 市场一键采纳",
        ctx=ctx,
    )
    if row["kind"] != "DISPATCH":
        await session.commit()
        return {**row, "applied": [], "skipped": [], "note": "该类型建议需要人工执行"}
    items = (row.get("payload") or {}).get("items") or []
    actions = AgentActions(
        session, int(getattr(ctx, "tenant_id", 1) or 1),
        agent_code=row["agentCode"], run_id=row.get("runId"),
        operator_id=getattr(ctx, "user_id", None),
        operator_name=None,
    )
    result = await actions.apply_dispatch_plan(
        items, idempotency_key=f"suggestion:{suggestion_id}", note="Agent 市场采纳"
    )
    await session.commit()
    return {**row, **result}


# ---------------------------------------------------------------- 技能矩阵
@router.get("/skills/processes", summary="工序选项")
async def skill_processes(session: AsyncSession = Depends(get_db),
                          ctx=Depends(viewer)) -> list[dict]:
    return await EmployeeSkillService(session).processes()


@router.get("/skills/employees", summary="员工及其技能")
async def skill_employees(keyword: str | None = None, limit: int = 100,
                          session: AsyncSession = Depends(get_db),
                          ctx=Depends(viewer)) -> list[dict]:
    return await EmployeeSkillService(session).employees(keyword=keyword, limit=limit)


@router.get("/skills/employees/{employee_id}", summary="单个员工的技能")
async def skill_of(employee_id: int, session: AsyncSession = Depends(get_db),
                   ctx=Depends(viewer)) -> dict:
    return await EmployeeSkillService(session).of_employee(employee_id)


@router.put("/skills/employees/{employee_id}", summary="覆盖保存员工技能")
async def skill_save(employee_id: int, payload: dict,
                     session: AsyncSession = Depends(get_db),
                     ctx=Depends(require_any("agent:dispatch", "agent:config"))) -> dict:
    items = required(payload or {}, "skills", "技能列表")
    if not isinstance(items, list):
        items = []
    data = await EmployeeSkillService(session).replace(employee_id, items)
    await session.commit()
    return data


# ---------------------------------------------------------------- 内部
def _require_agent_permission(ctx: Any, permission: str) -> None:
    """单个 Agent 的专属权限（派工要 ``agent:dispatch``）。

    统一用 40302，与 ``require_perm`` 保持一致的错误码。
    """
    from app.core.errors import AppError, ErrorCode

    if getattr(ctx, "is_admin", False):
        return
    perms = set(getattr(ctx, "permissions", ()) or ())
    if "*" in perms or permission in perms:
        return
    raise AppError(ErrorCode.FORBIDDEN_PERMISSION, f"缺少权限：{permission}")


__all__ = ["router"]
