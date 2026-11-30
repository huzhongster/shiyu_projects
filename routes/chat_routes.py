# -*- coding: utf-8 -*-
"""对话接口：SSE 流式 + 非流式 + 会话历史。

**只有这一组接口依赖 LLM**。代理未装配（无密钥）时返回 503
``AGENT_UNAVAILABLE``，其余接口照常工作。

SSE 事件共 13 类，定义在 ``core.chat_runtime.EventType``：``start / step /
token / tool_start / tool_end / subagent_start / subagent_end / usage / message
/ error / done / heartbeat / meta``。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, AsyncIterator

from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ai_efficiency import service as efficiency_service
from core import app_lifecycle, attachment_parse, attachment_store, chat_runtime, chat_trace
from core import intent as intent_module
from core.api_errors import ApiError, ErrorCode
from core.config_manager import get_llm_config
from services import report_service, usage_store

LOGGER = logging.getLogger("mes.chat")
router = APIRouter(prefix="/chat", tags=["chat"])


class ChatBody(BaseModel):
    message: str = Field(
        "", max_length=4000,
        description="用户问题；允许为空（只发附件时由服务端补默认问句）",
    )
    thread_id: str = Field("default", max_length=80, description="会话 id，传相同值可续聊")
    history: list[dict[str, str]] = Field(
        default_factory=list, description="额外的历史消息（一般不传，服务端有落盘）"
    )
    attachments: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="已上传附件的 file_id 或旧版 stored_name（单轮最多 20 个）；留空则注入本会话最近附件的摘要",
    )


def _track_efficiency(
    *,
    usage_id: int,
    request_id: str,
    thread_id: str,
    endpoint: str,
    intent: str,
    skill_name: str,
    elapsed_ms: int,
    ok: bool,
) -> None:
    """把这一轮对话折算成人效记录。

    ``event_id`` 优先用用量账本的行号（``usage:123``）—— 两个账本一一对应，
    回填/重跑靠它幂等；账本写失败时退化成 ``usage:<request_id>``。
    整个函数在 ``save_record`` 里已吞异常，这里不再包一层。
    """
    efficiency_service.save_record(
        event_id=f"usage:{usage_id}" if usage_id else f"usage:{request_id}",
        source_type="conversation",
        ai_elapsed_ms=elapsed_ms,
        intent=intent,
        skill_name=skill_name,
        endpoint=endpoint,
        thread_id=thread_id,
        request_id=request_id,
        status="ok" if ok else "failed",
        metadata={"usage_id": usage_id, "endpoint": endpoint, "kind": "chat"},
    )


def _attachment_context(thread_id: str, refs: list[str], question: str) -> dict[str, Any]:
    """构建本轮附件上下文（摘要 + 活跃白名单）。

    - 显式传了附件：解析摘要，缺文件/解析失败都以「未找到/失败」写在 Prompt 里；
    - 没传附件：只注入最近 2 小时附件的摘要，不把历史全文重新塞一遍。
    """
    try:
        if refs:
            return attachment_parse.build_context(thread_id, refs, question=question)
        cfg = attachment_store.limits()
        if bool(cfg.get("recent_context", True)):
            recent = attachment_parse.recent_context(
                thread_id,
                max_chars=int(cfg.get("recent_context_chars") or 800),
                hours=float(cfg.get("recent_context_hours") or 2),
            )
            if recent:
                return {
                    "text": recent, "events": [], "items": [], "missing": [], "chars": len(recent),
                }
    except Exception as exc:  # noqa: BLE001 - 附件上下文失败不该拖垮整轮问答
        LOGGER.warning(
            "[attachment] 构建附件上下文失败（忽略附件内容）| error=%s: %s",
            type(exc).__name__, exc,
        )
    return {"text": "", "events": [], "items": [], "missing": [], "chars": 0}


def _user_content(message: str, items: list[dict[str, Any]]) -> str:
    """附件-only 时给用户消息补一个可读正文，保证会话标题/轨迹不空白。"""
    text = (message or "").strip()
    if text:
        return text
    names = [str(item.get("name") or "") for item in items if item.get("name")]
    if not names:
        return "（空提问）"
    return "请分析我上传的附件：" + "、".join(names)


def _history(thread_id: str, limit: int = 20) -> list[dict[str, str]]:
    """把落盘的会话历史转成消息列表（只取 user/assistant 文本）。"""
    records = app_lifecycle.read_session(thread_id, limit=limit)
    messages: list[dict[str, str]] = []
    for record in records[-limit:]:
        role = record.get("role")
        content = (record.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            messages.append({"role": role, "content": content})
    return messages


@router.get("/health", summary="对话子服务状态")
def chat_health() -> dict[str, Any]:
    from core.app_runtime import resolve

    agent = resolve("agent")
    return {
        "ready": agent is not None,
        "model": get_llm_config().get("model"),
        "error": resolve("agent_error"),
        "sessions": len(list(app_lifecycle.iter_session_ids())),
    }


@router.post("/stream", summary="SSE 流式对话")
async def chat_stream(body: ChatBody) -> StreamingResponse:
    agent = app_lifecycle.require_agent()
    model_name = str(get_llm_config().get("model") or "")
    if not body.message.strip() and not body.attachments:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            "消息和附件不能同时为空",
            hint="输入问题，或先上传一个附件再发送",
        )
    history = body.history or _history(body.thread_id)
    attachment_ctx = _attachment_context(body.thread_id, body.attachments, body.message)
    ctx_text = str(attachment_ctx.get("text") or "").strip()
    message = f"{ctx_text}\n\n{body.message}".strip() if ctx_text else body.message
    used = attachment_ctx.get("items") or []
    user_content = _user_content(body.message, used)
    # 一次请求一个 id：用量账本、人效记录、日志都能对齐到同一次问答
    request_id = uuid.uuid4().hex
    intent = intent_module.detect_intent(user_content)
    LOGGER.info(
        "对话开始 | endpoint=/chat/stream | thread=%s | intent=%s | attachments=%d | "
        "history=%d | message_chars=%d | rid=%s",
        body.thread_id, intent, len(used), len(history), len(user_content), request_id,
    )
    app_lifecycle.append_record(
        body.thread_id, "user", user_content, **({"attachments": used} if used else {})
    )

    async def events() -> AsyncIterator[bytes]:
        answer: list[str] = []
        failed = False
        error_note = ""
        # 真实技能名（run_mes_skill 的 skill 参数）；找不到时才退回首个工具名。
        skill_name = ""
        first_tool_name = ""
        # 用量账本：流里顺手累计，结束时一次落盘（record 不会抛异常）
        stats = {
            "llm_calls": 0,
            "tool_calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "elapsed_ms": 0,
        }
        # 执行过程：逐帧记一份，随 assistant 记录一起落盘，刷新后还能看
        recorder = chat_trace.TraceRecorder(model=model_name)
        attachment_events = list(attachment_ctx.get("events") or [])
        first_frame = True
        report_artifacts: list[dict[str, Any]] = []
        report_warning: str | None = None
        try:
            async for event in chat_runtime.stream_answer(
                agent,
                message,
                thread_id=body.thread_id,
                history=history,
                model_name=model_name,
            ):
                recorder.on_event(event)
                kind = event.get("type")
                if kind == chat_runtime.EventType.TOKEN:
                    if event.get("reset"):
                        answer.clear()      # 旁白轮被撤回，归档只保留最终答案
                    else:
                        answer.append(str(event.get("text") or ""))
                elif kind == chat_runtime.EventType.MESSAGE:
                    if not answer:
                        answer.append(str(event.get("text") or ""))
                elif kind == chat_runtime.EventType.ERROR:
                    failed = True
                    error_note = str(event.get("message") or "stream error")[:200]
                elif kind == chat_runtime.EventType.STEP:
                    # llm 轮的 running 帧 = 一次模型调用（done 帧是结算，不重复计）
                    if event.get("kind") == "llm" and event.get("state") == "running":
                        stats["llm_calls"] += 1
                elif kind == chat_runtime.EventType.TOOL_START:
                    stats["tool_calls"] += 1
                    tool_name = str(event.get("name") or "")
                    if not first_tool_name:
                        first_tool_name = tool_name
                    # 人效的 by_skill 系数键是 fmg-mes-*，不是 run_mes_skill 这类
                    # 工具名；从工具入参里取真实技能名。
                    if tool_name == "run_mes_skill" and not skill_name:
                        try:
                            args = json.loads(str(event.get("args") or "{}"))
                        except (TypeError, ValueError, json.JSONDecodeError):
                            args = {}
                        candidate = str((args or {}).get("skill") or "").strip()
                        if candidate:
                            skill_name = candidate
                elif kind == chat_runtime.EventType.USAGE:
                    stats["prompt_tokens"] = int(event.get("input_tokens") or 0)
                    stats["completion_tokens"] = int(event.get("output_tokens") or 0)
                    stats["total_tokens"] = int(event.get("total_tokens") or 0)
                elif kind == chat_runtime.EventType.DONE:
                    stats["elapsed_ms"] = int(event.get("at_ms") or 0)
                    # 回答已经完整：按意图判断是否交付报告文件。PDF 渲染在线程池里，
                    # 不阻塞同进程其它 SSE；失败只降级为 Markdown。
                    final_text = "".join(answer).strip()
                    try:
                        if not failed and report_service.should_generate(
                            user_content, final_text, intent
                        ):
                            report = await run_in_threadpool(
                                report_service.create_report,
                                body.thread_id, "", final_text,
                                model=model_name, user_text=user_content,
                            )
                            report_artifacts = list(report.get("artifacts") or [])
                            report_warning = report.get("warning")
                    except Exception as exc:  # noqa: BLE001 - 报告失败不影响回答
                        LOGGER.warning(
                            "[report] 生成失败（忽略）| thread=%s error=%s: %s",
                            body.thread_id, type(exc).__name__, exc,
                        )
                    if report_artifacts:
                        # 沿用现有 meta 事件，不新增第 14 类 SSE 契约
                        yield chat_runtime.sse_pack({
                            "type": chat_runtime.EventType.META,
                            "kind": "artifacts",
                            "artifacts": report_artifacts,
                            "warning": report_warning,
                            "thread_id": body.thread_id,
                        }).encode("utf-8")
                        event["artifacts"] = report_artifacts
                        if report_warning:
                            event["report_warning"] = report_warning
                yield chat_runtime.sse_pack(event).encode("utf-8")
                # 附件解析结果挂到现有 meta 事件上，不新增第 14 类 SSE 契约。
                # 放在首个事件（start）之后，前端状态机已经就绪。
                if first_frame:
                    first_frame = False
                    for attachment_event in attachment_events:
                        yield chat_runtime.sse_pack({
                            "type": chat_runtime.EventType.META,
                            "kind": "attachment_parse",
                            "attachment": attachment_event,
                        }).encode("utf-8")
        except asyncio.CancelledError:  # 客户端断开
            failed = True
            error_note = "client_disconnected"
            LOGGER.info("客户端断开 | thread=%s", body.thread_id)
            raise
        finally:
            text = "".join(answer).strip()
            if text:
                extras: dict[str, Any] = {"failed": failed, "trace": recorder.snapshot()}
                if report_artifacts:
                    extras["artifacts"] = report_artifacts
                if report_warning:
                    extras["report_warning"] = report_warning
                app_lifecycle.append_record(
                    body.thread_id, "assistant", text, **extras,
                )
            usage_id = usage_store.record(
                thread_id=body.thread_id,
                kind="chat",
                model=model_name,
                prompt_tokens=stats["prompt_tokens"],
                completion_tokens=stats["completion_tokens"],
                total_tokens=stats["total_tokens"],
                elapsed_ms=stats["elapsed_ms"],
                tool_calls=stats["tool_calls"],
                llm_calls=stats["llm_calls"],
                steps=stats["llm_calls"] + stats["tool_calls"],
                ok=not failed,
                error=error_note,
                message_chars=len(user_content),
                answer_chars=len(text),
                request_id=request_id,
                endpoint="/chat/stream",
                intent=intent,
            )
            _track_efficiency(
                usage_id=usage_id,
                request_id=request_id,
                thread_id=body.thread_id,
                endpoint="/chat/stream",
                intent=intent,
                skill_name=skill_name or first_tool_name,
                elapsed_ms=stats["elapsed_ms"],
                ok=not failed,
            )
            LOGGER.info(
                "对话结束 | endpoint=/chat/stream | thread=%s | ok=%s | answer_chars=%d | "
                "elapsed_ms=%s | llm_calls=%s | tool_calls=%s | artifacts=%d | rid=%s",
                body.thread_id, not failed, len(text), stats["elapsed_ms"],
                stats["llm_calls"], stats["tool_calls"], len(report_artifacts), request_id,
            )

    return StreamingResponse(
        events(), media_type=f"{chat_runtime.SSE_MEDIA_TYPE}; charset=utf-8",
        headers=chat_runtime.sse_headers(),
    )


@router.post("", summary="非流式对话（调试用，长任务仍建议用 SSE）")
async def chat(body: ChatBody) -> dict[str, Any]:
    agent = app_lifecycle.require_agent()
    model_name = str(get_llm_config().get("model") or "")
    if not body.message.strip() and not body.attachments:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            "消息和附件不能同时为空",
            hint="输入问题，或先上传一个附件再发送",
        )
    history = body.history or _history(body.thread_id)
    attachment_ctx = _attachment_context(body.thread_id, body.attachments, body.message)
    ctx_text = str(attachment_ctx.get("text") or "").strip()
    message = f"{ctx_text}\n\n{body.message}".strip() if ctx_text else body.message
    used = attachment_ctx.get("items") or []
    user_content = _user_content(body.message, used)
    request_id = uuid.uuid4().hex
    intent = intent_module.detect_intent(user_content)
    LOGGER.info(
        "对话开始 | endpoint=/chat | thread=%s | intent=%s | attachments=%d | "
        "history=%d | message_chars=%d | rid=%s",
        body.thread_id, intent, len(used), len(history), len(user_content), request_id,
    )
    started = time.monotonic()
    try:
        result = await asyncio.to_thread(
            chat_runtime.collect_answer,
            agent,
            message,
            thread_id=body.thread_id,
            history=history,
        )
    except Exception as exc:
        failed_ms = int((time.monotonic() - started) * 1000)
        usage_id = usage_store.record(
            thread_id=body.thread_id,
            kind="chat_sync",
            model=model_name,
            elapsed_ms=failed_ms,
            ok=False,
            error=str(exc)[:200],
            message_chars=len(user_content),
            request_id=request_id,
            endpoint="/chat",
            intent=intent,
        )
        _track_efficiency(
            usage_id=usage_id,
            request_id=request_id,
            thread_id=body.thread_id,
            endpoint="/chat",
            intent=intent,
            skill_name="",
            elapsed_ms=failed_ms,
            ok=False,
        )
        raise
    elapsed_ms = int((time.monotonic() - started) * 1000)
    text = result.get("text") or ""
    usage = result.get("usage") or {}
    app_lifecycle.append_record(
        body.thread_id, "user", user_content, **({"attachments": used} if used else {})
    )
    trace = chat_trace.empty_trace(
        model=model_name, elapsed_ms=elapsed_ms, chars=len(text)
    )
    trace["usage"] = {
        key: int(usage.get(key) or 0)
        for key in ("input_tokens", "output_tokens", "total_tokens")
        if usage.get(key) is not None
    }
    report_artifacts = []
    report_warning = None
    try:
        if report_service.should_generate(user_content, text, intent):
            report = await run_in_threadpool(
                report_service.create_report,
                body.thread_id, "", text,
                model=model_name, user_text=user_content,
            )
            report_artifacts = list(report.get("artifacts") or [])
            report_warning = report.get("warning")
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning(
            "[report] 非流式生成失败（忽略）| thread=%s error=%s: %s",
            body.thread_id, type(exc).__name__, exc,
        )
    assistant_extras: dict[str, Any] = {"trace": trace}
    if report_artifacts:
        assistant_extras["artifacts"] = report_artifacts
    if report_warning:
        assistant_extras["report_warning"] = report_warning
    app_lifecycle.append_record(body.thread_id, "assistant", text, **assistant_extras)
    usage_id = usage_store.record(
        thread_id=body.thread_id,
        kind="chat_sync",
        model=model_name,
        prompt_tokens=usage.get("input_tokens") or 0,
        completion_tokens=usage.get("output_tokens") or 0,
        total_tokens=usage.get("total_tokens") or 0,
        elapsed_ms=elapsed_ms,
        ok=True,
        message_chars=len(user_content),
        answer_chars=len(text),
        request_id=request_id,
        endpoint="/chat",
        intent=intent,
    )
    _track_efficiency(
        usage_id=usage_id,
        request_id=request_id,
        thread_id=body.thread_id,
        endpoint="/chat",
        intent=intent,
        skill_name="",
        elapsed_ms=elapsed_ms,
        ok=True,
    )
    LOGGER.info(
        "对话结束 | endpoint=/chat | thread=%s | ok=True | answer_chars=%d | "
        "elapsed_ms=%d | artifacts=%d | rid=%s",
        body.thread_id, len(text), elapsed_ms, len(report_artifacts), request_id,
    )
    return {
        "thread_id": body.thread_id,
        "text": text,
        "usage": usage,
        "elapsed_ms": elapsed_ms,
        "attachments": used,
        "artifacts": report_artifacts,
        "report_warning": report_warning,
    }


@router.get("/sessions", summary="会话列表（最近在前）")
def sessions(limit: int = 50) -> dict[str, Any]:
    items = app_lifecycle.list_sessions(limit=limit)
    return {"total": len(items), "items": items}


@router.get("/sessions/{thread_id}", summary="单个会话的历史记录")
def session_detail(thread_id: str, limit: int = 200) -> dict[str, Any]:
    records = app_lifecycle.read_session(thread_id, limit=limit)
    return {
        "thread_id": thread_id,
        "count": len(records),
        "items": records,
        "jsonl": str(app_lifecycle.session_path(thread_id)),
    }


def register(app) -> None:  # pragma: no cover - 便捷注册（server.py 用）
    app.include_router(router)


def dump_event(event: dict[str, Any]) -> str:  # pragma: no cover - 调试辅助
    return json.dumps(event, ensure_ascii=False, default=str)
