"""AI 智能问数接口。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | ``/ai/ask`` | SSE 流式问数（主路径） |
| POST | ``/ai/ask/sync`` | 非流式问数（移动端 / 降级 / 测试） |
| GET | ``/ai/schema`` | 当前租户装配后的有效卡片 |
| GET | ``/ai/suggestions`` | 推荐问句（不调大模型） |

流式接口**不能用** ``EnvelopeRoute`` 包装：``app/api/envelope.py`` 会去读
``response.body`` 并把 JSON 再包一层，``StreamingResponse`` 没有 ``body``，
且 SSE 必须原样透传。这里通过 ``media_type="text/event-stream"`` 让包装器跳过。

也不用 ``EventSource``：``app/api/deps.py`` 只认 ``Authorization`` 头，
浏览器原生 EventSource 传不了头，前端改用 ``fetch`` + ``ReadableStream``。
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_ctx, get_db, require_any
from app.api.envelope import EnvelopeRoute
from app.services.ai_ask_service import AiAskService, stream_answer
from app.services.base import required

router = APIRouter(prefix="/ai", tags=["AI 智能问数"], route_class=EnvelopeRoute)

#: 能看报表的人就能问数；后续把 ``ai:ask`` 种进权限表后可单独收紧
asker = require_any("ai:ask", "report:view")

#: 心跳间隔（秒）—— 防止反向代理在模型思考期间掐断连接
PING_SECONDS = 15.0


def _frame(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _with_ping(
    source: AsyncIterator[tuple[str, dict[str, Any]]],
    interval: float = PING_SECONDS,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """给慢阶段插心跳。

    不能直接在 ``source`` 上 ``asyncio.wait_for`` —— 超时会取消底层生成器，
    整个流就废了。所以把 ``__anext__`` 提成一个任务，超时只发心跳不动它。
    """
    iterator = source.__aiter__()
    pending: asyncio.Future | None = None
    try:
        while True:
            if pending is None:
                pending = asyncio.ensure_future(iterator.__anext__())
            done, _ = await asyncio.wait({pending}, timeout=interval)
            if not done:
                yield "ping", {"ts": int(time.monotonic())}
                continue
            task, pending = pending, None
            try:
                event = task.result()
            except StopAsyncIteration:
                return
            yield event
    finally:
        if pending is not None and not pending.done():
            pending.cancel()


@router.post("/ask", summary="智能问数（SSE 流式）")
async def ask_stream(payload: dict, ctx=Depends(asker)):
    """流式问数。事件：``meta`` / ``plan`` / ``rows`` / ``token`` / ``done`` / ``error`` / ``ping``。

    注意这里**没有** ``Depends(get_db)``：SSE 会在 handler 返回之后继续跑几秒，
    请求级会话那时已经关了，所以流内部自己 ``session_scope()``。
    """
    question = required(payload, "question", "问题")

    async def generate() -> AsyncIterator[str]:
        async for event, data in _with_ping(stream_answer(question, ctx=ctx)):
            yield _frame(event, data)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/ask/sync", summary="智能问数（非流式）")
async def ask_sync(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx=Depends(asker),
) -> dict:
    question = required(payload, "question", "问题")
    return await AiAskService(session).ask(question)


@router.get("/schema", summary="当前租户的智能问数数据字典")
async def schema(
    session: AsyncSession = Depends(get_db),
    ctx=Depends(asker),
) -> dict:
    return await AiAskService(session).schema()


@router.get("/suggestions", summary="推荐问句")
async def suggestions(
    session: AsyncSession = Depends(get_db),
    ctx=Depends(asker),
) -> list[str]:
    return await AiAskService(session).suggestions()


@router.get("/status", summary="智能问数可用性")
async def status(
    session: AsyncSession = Depends(get_db),
    ctx=Depends(current_ctx),
) -> dict:
    """前端进入页面时探一次，决定要不要显示入口。

    不依赖 ``ai:ask``：没权限也要能拿到 ``available=false`` 而不是 403。
    """
    from app.ai.card_assembler import CardAssembler
    from app.services.ai_config_service import AiConfigService

    card = await CardAssembler(session).assemble(ctx.tenant_id or 1)
    config = await AiConfigService(session).resolve()
    permissions = set(getattr(ctx, "permissions", ()) or ())
    allowed = bool(getattr(ctx, "is_admin", False)) or bool(
        permissions & {"ai:ask", "report:view"}
    )
    reasons: list[str] = []
    if not card.version:
        reasons.append("服务端缺少 schema 卡片")
    if not config.get("configured"):
        reasons.append("大模型未配置")
    elif not config.get("enabled"):
        reasons.append("大模型已关闭")
    return {
        "available": allowed and not reasons,
        "allowed": allowed,
        "cardVersion": card.version,
        "tableCount": len(card.tables),
        "model": config.get("model") or "",
        "provider": config.get("provider") or "",
        "reasons": reasons,
    }
