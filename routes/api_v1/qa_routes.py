# -*- coding: utf-8 -*-
"""routes.api_v1.qa_routes —— 知识问答与智能检索（docx 1.5.4）。

## 双通道

* ``POST /qa/ask``  —— 同步一次拿完整答复（前端 ``Qa.vue`` 用这个）
* ``POST /qa/stream`` —— SSE 流式（前端二期切流式时用）

两者共用 ``core.chat_runtime`` 的原语，**不重复实现 Agent 调用**：
``ask`` 走 ``collect_run``（内部吞异常、永不 500），
``stream`` 走 ``iter_events``（13 种事件 ``type``，与 ``/chat/stream`` 完全一致）。

## 与旧端点的关系

``/chat`` ``/chat/stream`` 是 Phase A 之前就有的"裸"接口（无包络、无落库）。
本模块是它们的**规范化版本**：统一 ``{code,data,message,meta}`` 包络、
``X-Role`` 鉴权、对话落 ``jac_conversation`` / ``jac_message``。
旧端点保留不删（避免前端/脚本联调中断），但新代码应只用 ``/qa/*``。

## 答话落库

``jac_conversation`` / ``jac_message``（``db_schema/sql/archive.sql``）在服务启动时
已建表，但 Phase D 才接 DAO。Phase A/B 阶段 ``persisted=false``，
``meta.persist`` 字段会如实标注「未落库」。
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import StreamingResponse

from routes.api_v1.envelope import Timer, new_trace_id, ok
from services import qa as qa_service

router = APIRouter(prefix="/qa", tags=["v1 · qa"])


@router.post("/ask", summary="提问（同步返回完整答复；前端 Qa 页用）")
async def qa_ask(
    question: str = Body(..., embed=True, description="用户问题"),
    conversation_id: str | None = Body(None, embed=True, description="会话 ID；缺省新建"),
    thread_id: str | None = Body(None, embed=True, description="LangGraph thread_id；与 conversation_id 二选一"),
    history: list[dict] | None = Body(
        None, embed=True, description="历史轮次 [{role:'user'|'assistant', content:'...'}]"
    ),
    include_trace: int = Body(0, embed=True, description="1 = 返回 tool_calls / subagent_outputs / debug_events"),
    attachments: list[str] | None = Body(
        None, embed=True, description="上一接口上传得到的 attachmentId 列表（POST /api/v1/attachments）"
    ),
):
    with Timer() as t:
        data = await qa_service.ask(
            question=question,
            conversation_id=conversation_id,
            thread_id=thread_id,
            history=history,
            include_trace=include_trace,
            attachments=attachments,
        )
    return ok(
        data,
        query_ms=t.ms,
        trace_id=new_trace_id(),
        extra_meta={"engine": data.get("engine"), "persist": bool(data.get("persisted"))},
    )


@router.post("/stream", summary="提问（SSE 流式，13 种事件 type 与 /chat/stream 一致）")
async def qa_stream(
    question: str = Body(..., embed=True),
    conversation_id: str | None = Body(None, embed=True),
    thread_id: str | None = Body(None, embed=True),
    history: list[dict] | None = Body(None, embed=True),
    attachments: list[str] | None = Body(
        None, embed=True, description="上一接口上传得到的 attachmentId 列表"
    ),
):
    from core.chat_runtime import sse, sse_headers

    async def _gen():
        async for event in qa_service.stream(
            question=question,
            conversation_id=conversation_id,
            thread_id=thread_id,
            history=history,
            attachments=attachments,
        ):
            yield sse(event)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers=sse_headers(),
    )


@router.get("/suggestions", summary="推荐问句（按当前数据状态动态生成，替换前端静态 QA_DEFAULT）")
def qa_suggestions(
    domain: str | None = Query(None, description="spc / rca / trace / supplier / equipment / rectify"),
    limit: int = Query(6, ge=1, le=20),
):
    with Timer() as t:
        data = qa_service.suggestions(domain=domain, limit=limit)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/feedback", summary="答复质量反馈（有用/无用 + 原因，落 jac_message）")
def qa_feedback(
    request: Request,
    thread_id: str = Body(..., embed=True),
    message_id: int | str | None = Body(None, embed=True, description="assistant 消息 id；缺省取本会话最后一条"),
    helpful: int = Body(1, embed=True, description="1 = 有用，0 = 无用"),
    reason: str | None = Body(None, embed=True),
):
    with Timer() as t:
        data = qa_service.feedback(
            thread_id=thread_id,
            message_id=message_id,
            helpful=helpful,
            reason=reason,
            operator=actor_of(request),
        )
    return ok(
        data,
        query_ms=t.ms,
        trace_id=new_trace_id(),
        extra_meta={"persist": bool(data.get("persisted"))},
    )


@router.get("/health", summary="问答链路自检（LLM key / Agent / 工具 / 子 Agent 计数）")
def qa_health():
    with Timer() as t:
        data = qa_service.health()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())
