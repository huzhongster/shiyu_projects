# -*- coding: utf-8 -*-
"""routes.chat_routes — 对话主链路（/chat、/chat/stream、HITL /api/approve）。

P1-4 从 server.py 抽取，路由/事件协议/归档行为保持逐行一致。
运行期依赖（agent）通过 _agent() 读取，便于测试注入替身。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command
from pydantic import BaseModel, Field

from auth import get_permission_checker, get_tenant_context_from_token
from auth.jwt_handler import get_user_from_token
from core import app_runtime as _rt
from core.artifacts import (
    _build_attachments_directive,
    _build_language_instruction,
    _build_workspace_directive,
    _cleanup_conversation_dirs,
    _collect_artifacts,
    _extract_report_file_paths,
    _is_safe_download_name,
    _normalize_tool_output,
    _parse_tool_output,
    _resolve_request_attachments,
    _resolve_tool_output_path,
)
from core.llm_runtime import LLM_MODEL
from core.paths import (
    DOWNLOAD_ALLOWED_EXTS,
    DOWNLOAD_MIME_TYPES,
    DOWNLOAD_ROOTS,
    PROJECT_ROOT,
    SKILL_BASE_DIR,
    _ARTIFACT_KINDS,
    _TEXT_SCAN_TOOLS,
    _artifact_kind,
    current_download_roots,
    current_project_root,
)
from core.request_context import _build_permission_context
from core.usage_runtime import (
    QuotaExceededError,
    _check_quota_or_raise,
    _finalize_usage_tracking,
    record_model_response,
    start_request_tracking,
)
from db_archive import (
    batch_delete_conversations as archive_batch_delete,
    delete_conversation as archive_delete,
    export_conversation as archive_export,
    get_conversation_messages as archive_get_messages,
    list_conversations as archive_list_conversations,
    save_message as archive_save_message,
)
from routes.chat_portal_routes import get_public_base_url
from tools.intent import detect_intent

router = APIRouter(tags=["对话"])
logger = logging.getLogger("deepagent_plc")


def _agent():
    """运行期取 Agent 实例（测试可通过 monkeypatch server.agent 注入替身）。"""
    return _rt.resolve("agent")

class ChatHistoryItem(BaseModel):
    user: str = Field(..., description="用户历史输入消息")


class ChatRequest(BaseModel):
    query: str = Field(
        ...,
        description="用户当前输入消息",
        examples=[
            "帮我分析一下2026-03-15的报警日志",
            "昨天产线有什么故障？",
            "今天有没有异常事件？"
        ],
    )
    history: list[ChatHistoryItem] | None = Field(
        None,
        description="最近4-5轮对话历史（仅用户输入），按时间从旧到新排列。首轮对话不传此字段或传空数组",
        examples=[[
            {"user": "最近一周内，哪个报警代码出现的次数最多？"},
            {"user": "统计每天分别是多少次"},
            {"user": "最近一周"},
            {"user": "报警次数统计"},
            {"user": "昨天"},
        ]],
    )
    conversation_id: str | None = Field(
        None,
        description="会话ID（优先使用），前端传入则直接使用，不传则回退到 thread_id 或自动生成",
    )
    thread_id: str | None = Field(
        None,
        description="会话线程ID，当 conversation_id 未传入时使用，两者都不传则自动生成",
    )
    language: str | None = Field(
        None,
        description="输出语言：'zh-CN'（中文）或 'en-US'（英文）。不传则默认为中文输出",
        examples=["zh-CN", "en-US"],
    )
    attachments: list[str] | None = Field(
        None,
        description=(
            "随消息发送的上传文件 file_id 列表（来自 POST /api/chat/upload）。"
            "服务端会把文件移入会话目录 data/uploads/{会话ID}/ 并注入路径指令，"
            "供技能脚本/工具直接读取"
        ),
        examples=[["a1b2c3d4e5f6-1001"]],
    )


class ChatResponse(BaseModel):
    answer: str = Field(..., description="助手回复内容")
    elapsed_ms: float = Field(0, description="总耗时（毫秒）")
    thread_id: str = Field("", description="会话线程ID")
    intent: str | None = Field(None, description="识别到的用户意图")
    status: str = Field("ok", description="请求状态")
    tool_calls: list[str] = Field(default_factory=list, description="本次会话调用的工具名称列表")
    llm_call_count: int = Field(0, description="本次会话的 LLM 调用次数")
    tool_call_count: int = Field(0, description="本次会话的工具调用次数")
    event_count: int = Field(0, description="本次会话捕获的事件数量")
    message_count: int = Field(0, description="本次会话解析到的消息数量")
    debug_events: list[dict[str, Any]] = Field(default_factory=list, description="本次会话事件摘要，可用于排查")
    artifacts: list[dict[str, Any]] | None = Field(None, description="本轮生成的结构化产物清单 [{name,ext,kind,size,mtime,path,url,inline_url}]。涵盖 pdf/md/html/png/csv/xlsx/json/log/txt 等类型；kind 区分主报告(report)与辅助产物(image/data/log/md/html)。无产物时为 null")
    metrics: dict[str, int] | None = Field(None, description="报警分析指标：total_events, error_events, alarm_signals")
    subagent_outputs: dict[str, str] = Field(default_factory=dict, description="各子Agent 的分析输出（键=子Agent名称，值=输出文本）")
    token_usage: dict[str, Any] | None = Field(None, description="本次请求真实 LLM token 用量（含缓存命中细分），由 TokenUsageMiddleware 采集")
    efficiency: dict[str, Any] | None = Field(None, description="AI 人效价值：本次会话等效节省工时/价值。含 saved_hours/saved_value/currency/multiplier/hourly_rate/ai_elapsed_ms 等；未启用或无数据时为 null")


@router.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, request: Request):
    """
    处理用户对话请求。

    流程：
    0. 如果 history 不为空，主 Agent 调用 query-rewriter 进行多轮对话改写
    1. 主 Agent 依据技能描述匹配意图，加载对应 SKILL.md 执行（无独立意图识别子Agent）
    2. 调用相应工具/子Agent（根因/客户公司分析/产能/数据分析等）
    3. 返回分析结论（intent 字段由 detect_intent 关键词预判填充）
    """
    t_start = time.time()
    # conversation_id 优先 -> thread_id -> 自动生成
    thread_id = req.conversation_id or req.thread_id or str(uuid.uuid4())

    logger.info("[chat] 收到请求 | thread_id=%s query=%s history_len=%s",
                thread_id, req.query[:80], len(req.history) if req.history else 0)

    # ── 提取用户上下文（从 Authorization header 解析 JWT）──
    user_context: dict[str, Any] = {}
    tenant_context: dict[str, Any] = {}
    auth_header = request.headers.get("Authorization", "")
    # 也支持从 X-Tenant-ID header 显式传入租户ID
    explicit_tenant_id = request.headers.get("X-Tenant-ID", None)
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
        user_info = get_user_from_token(token)
        if user_info:
            user_roles = get_permission_checker().get_user_roles(user_info["user_id"])
            user_context = {
                "user_id": user_info["user_id"],
                "username": user_info["username"],
                "roles": user_roles,
                "ip_address": request.client.host if request.client else "",
            }
            # ── 构建 TenantContext（P0: 多租户上下文）──
            tenant_ctx = get_tenant_context_from_token(
                user_info,
                tenant_id=explicit_tenant_id,
            )
            tenant_context = tenant_ctx.to_dict()
            user_context["tenant_id"] = tenant_ctx.tenant_id
            user_context["tenant_name"] = tenant_ctx.tenant_name

            logger.info("[chat] 用户上下文 | user_id=%s username=%s roles=%s tenant=%s",
                        user_context["user_id"], user_context["username"],
                        user_context["roles"], tenant_ctx.tenant_id)

    # ── 配额前置检查（每日 API 调用次数；匿名无租户跳过；超限 429）──
    try:
        _rt.resolve("_check_quota_or_raise", _check_quota_or_raise)(user_context.get("tenant_id"))
    except QuotaExceededError as _qe:
        raise HTTPException(
            status_code=429,
            detail={"error": "quota_exceeded", "message": str(_qe)},
        )

    # ── 处理上传附件：暂存区 → 会话目录（data/uploads/{thread_id}/）──
    attachment_metas = _resolve_request_attachments(req.attachments, thread_id, user_context.get("user_id"))

    # ── 请求级 token 用量追踪（TokenUsageMiddleware 自动累加，含全部子Agent）──
    _usage_ctx = start_request_tracking(
        user_id=user_context.get("user_id"),
        username=user_context.get("username"),
        endpoint="/chat",
        model=_rt.resolve("LLM_MODEL", LLM_MODEL),
        thread_id=thread_id,
        intent=detect_intent(req.query),
        tenant_id=user_context.get("tenant_id"),
    )

    config = {
        "configurable": {
            "thread_id": thread_id,
            "user_context": user_context,
        },
        "recursion_limit": 9999,
    }

    try:
        # ── 构建消息列表（注入多轮对话历史）──
        # 将客户端传入的 history 格式化为结构化消息（匹配 query-rewriter prompt 格式）
        # 格式：用户历史（最近N轮）：["msg1", "msg2", ...]\n当前输入："currentQuery"
        input_messages: list[HumanMessage] = []
        if req.history:
            recent = [item.user for item in req.history[-5:]]
            history_str = '", "'.join(recent)
            formatted = f'用户历史（最近{len(recent)}轮）：["{history_str}"]\n当前输入："{req.query}"'
            input_messages.append(HumanMessage(content=formatted))
            logger.info("[chat] 注入历史消息 | count=%d formatted_len=%d", len(recent), len(formatted))
        else:
            input_messages.append(HumanMessage(content=req.query))
            logger.info("[chat] 无历史消息，首轮对话")

        # ── 注入语言指令 ──
        _language_instruction = _build_language_instruction(req.language)
        if _language_instruction:
            input_messages.insert(0, HumanMessage(content=_language_instruction))
            logger.info("[chat] 注入语言指令 | language=%s", req.language or "zh-CN")

        # ── 注入权限上下文 ──
        _perm_context = _build_permission_context(user_context)
        if _perm_context:
            input_messages.insert(0, HumanMessage(content=_perm_context))
            logger.info("[chat] 注入权限上下文 | user_id=%s visible_tables_len=%d", 
                        user_context.get("user_id"), len(_perm_context))

        # ── 注入会话工作区指令（产物目录隔离 log/output/{thread_id}/）──
        input_messages.insert(0, HumanMessage(content=_build_workspace_directive(thread_id)))
        logger.info("[chat] 注入工作区指令 | session_dir=log/output/%s/", thread_id)

        # ── 注入上传附件路径指令（供技能脚本/工具读取）──
        if attachment_metas:
            input_messages.insert(0, HumanMessage(content=_build_attachments_directive(attachment_metas, thread_id)))
            logger.info("[chat] 注入附件指令 | count=%d", len(attachment_metas))

        # 调用 Deep Agent（使用 astream_events 捕获中间状态）
        logger.info("[chat] 调用 agent.astream_events | thread_id=%s total_messages=%d", thread_id, len(input_messages))
        t_agent = time.monotonic()
        final_messages = []
        tool_call_count = 0
        llm_call_count = 0
        token_count = 0
        tool_call_names: list[str] = []
        event_summaries: list[dict[str, Any]] = []
        artifact_paths: list[Path] = []  # 工具输出捕获的产物路径（JSON 契约 + 文本扫描）
        metrics: dict[str, int] | None = None
        base_url = get_public_base_url(request)  # 产物链接 host：PUBLIC_BASE_URL > 反代头 > 请求 Host
        active_subagent: str | None = None  # 当前活跃的子Agent 名称
        subagent_outputs: dict[str, str] = {}  # 各子Agent 的输出文本
        _subagent_text_buf: str = ""  # 当前子Agent 的输出缓冲区

        async for event in _agent().astream_events(
            {"messages": input_messages},
            config=config,
            version="v2",
        ):
            kind = event.get("event", "")
            name = event.get("name", "")
            event_data = event.get("data", {})

            # ── LLM 调用开始 ──
            if kind == "on_chat_model_start":
                llm_call_count += 1
                logger.info("[chat] LLM #%d 开始推理 | thread_id=%s", llm_call_count, thread_id)
                event_summaries.append({"event": kind, "name": name, "phase": "start", "timestamp": time.time()})

            # ── LLM 调用结束 ──
            elif kind == "on_chat_model_end":
                output = event_data.get("output", None)
                content_preview = ""
                tool_call_list: list[str] = []
                if output and hasattr(output, "content") and output.content:
                    content_preview = str(output.content)[:200].replace("\n", " ")
                tool_calls_info = ""
                if output and hasattr(output, "tool_calls") and output.tool_calls:
                    tool_call_list = [tc.get("name", "?") for tc in output.tool_calls if isinstance(tc, dict)]
                    tool_calls_info = " tool_calls=" + str(tool_call_list)
                    tool_call_names.extend(tool_call_list)
                logger.info("[chat] LLM #%d 推理完成 | thread_id=%s%s output=%s",
                            llm_call_count, thread_id, tool_calls_info, content_preview)
                event_summaries.append({
                    "event": kind,
                    "name": name,
                    "phase": "end",
                    "tool_calls": tool_call_list,
                    "output_preview": content_preview,
                    "timestamp": time.time(),
                })

            # ── 工具调用开始 ──
            elif kind == "on_tool_start":
                tool_call_count += 1
                tool_input_raw = event_data.get("input", {})
                tool_input = str(tool_input_raw)[:200]
                logger.info("[chat] 工具 #%d 开始 | thread_id=%s tool=%s input=%s",
                            tool_call_count, thread_id, name, tool_input)
                tool_call_names.append(name)
                # ── AI 人效：记录技能起始时刻（供 /by-skill 耗时下钻）──
                _usage_ctx.note_tool_start(event.get("run_id"), name)
                event_summaries.append({"event": kind, "name": name, "input_preview": tool_input, "timestamp": time.time()})

                # ── 检测 task 工具（子Agent 启动）──
                if name == "task" and isinstance(tool_input_raw, dict):
                    subagent_name = tool_input_raw.get("subagent_type", "")
                    if subagent_name:
                        active_subagent = subagent_name
                        _subagent_text_buf = ""
                        logger.info("[chat] subagent_start | thread_id=%s subagent=%s", thread_id, subagent_name)
                        event_summaries.append({"event": "subagent_start", "name": subagent_name, "timestamp": time.time()})

            # ── 工具调用结束 ──
            elif kind == "on_tool_end":
                    output_raw = event_data.get("output", "")
                    output_raw = _normalize_tool_output(output_raw)
                    output_preview = str(output_raw)[:200].replace("\n", " ")
                    logger.info("[chat] 工具 #%d 完成 | thread_id=%s tool=%s output=%s",
                                tool_call_count, thread_id, name, output_preview)
                    # ── AI 人效：累加该技能耗时（办公 Agent 完成任务后自动计入）──
                    _usage_ctx.note_tool_end(event.get("run_id"), name)
                    parsed_out = _parse_tool_output(output_raw)

                    if parsed_out is None and isinstance(output_raw, str):
                        logger.debug("[chat] 工具输出未解析为 JSON | tool=%s output=%s", name, output_preview)

                    if isinstance(parsed_out, dict):
                        mdp = parsed_out.get("md")
                        final_mdp = parsed_out.get("final_md")
                        pdfp = parsed_out.get("pdf")
                        metrics_raw = parsed_out.get("metrics")
                        if isinstance(metrics_raw, dict):
                            metrics = {
                                "total_events": int(metrics_raw.get("total_events", 0)),
                                "error_events": int(metrics_raw.get("error_events", 0)),
                                "alarm_signals": int(metrics_raw.get("alarm_signals", 0)),
                            }

                        # ── JSON 契约产物路径也计入结构化产物清单 ──
                        for _art_raw in (mdp, final_mdp, pdfp):
                            _art_p = _resolve_tool_output_path(_art_raw)
                            if _art_p is not None:
                                artifact_paths.append(_art_p)

                    # ── 兜底：对 execute/bash 等通用 shell 工具输出做纯文本扫描，
                    #    捕获白名单目录内的真实产物文件（含 png/csv 等扩展类型）──
                    if isinstance(output_raw, str) and name in _TEXT_SCAN_TOOLS:
                        scanned = _extract_report_file_paths(output_raw)
                        if scanned:
                            artifact_paths.extend(scanned)

                    event_summaries.append({"event": kind, "name": name, "output_preview": output_preview, "timestamp": time.time()})

                    # ── 检测 task 工具结束（子Agent 完成）──
                    if name == "task" and active_subagent:
                        subagent_name = active_subagent
                        subagent_text = _subagent_text_buf.strip()
                        if subagent_text:
                            subagent_outputs[subagent_name] = subagent_text
                        logger.info("[chat] subagent_end | thread_id=%s subagent=%s output_len=%d",
                                    thread_id, subagent_name, len(subagent_text))
                        event_summaries.append({"event": "subagent_end", "name": subagent_name,
                                                "output_len": len(subagent_text), "timestamp": time.time()})
                        active_subagent = None
                        _subagent_text_buf = ""
            # ── 链/子图 开始（子Agent 切换）──
            elif kind == "on_chain_start":
                logger.info("[chat] 进入子流程 | thread_id=%s name=%s", thread_id, name)
                event_summaries.append({"event": kind, "name": name, "timestamp": time.time()})

            # ── 链/子图 结束 ──
            elif kind == "on_chain_end":
                logger.info("[chat] 退出子流程 | thread_id=%s name=%s", thread_id, name)
                event_summaries.append({"event": kind, "name": name, "timestamp": time.time()})

            # ── 流式 token ──
            elif kind == "on_chat_model_stream":
                chunk = event_data.get("chunk", None)
                if chunk:
                    # 捕获 reasoning_content（DeepSeek thinking 过程）
                    reasoning_text = ""
                    if hasattr(chunk, "additional_kwargs") and chunk.additional_kwargs:
                        reasoning_text = str(chunk.additional_kwargs.get("reasoning_content", ""))
                    elif hasattr(chunk, "reasoning_content"):
                        reasoning_text = str(chunk.reasoning_content or "")
                    if reasoning_text:
                        _subagent_text_buf += reasoning_text

                    if hasattr(chunk, "content") and chunk.content:
                        token_count += 1
                        _subagent_text_buf += str(chunk.content)
                    event_summaries.append({"event": kind, "token_length": len(str(chunk.content)) if hasattr(chunk, "content") and chunk.content else 0,
                                            "subagent": active_subagent, "timestamp": time.time()})

        agent_elapsed = time.monotonic() - t_agent
        logger.info("[chat] agent.astream_events 完成 | thread_id=%s elapsed=%.2fs llm_calls=%d tool_calls=%d tokens=%d",
                    thread_id, agent_elapsed, llm_call_count, tool_call_count, token_count)

        # 需要再次调用 ainvoke 获取最终消息状态
        # astream_events 不直接返回 messages，需要用 get_state 或二次调用
        result_state = await _agent().ainvoke(
            {"messages": []},
            config=config,
        )
        result = result_state if isinstance(result_state, dict) else {}
        messages = result.get("messages", final_messages)
        logger.info("[chat] 提取回复 | thread_id=%s total_messages=%d", thread_id, len(messages))
        answer = ""
        for msg in reversed(messages):
            if isinstance(msg, AIMessage) and msg.content:
                answer = msg.content
                break

        if not answer:
            logger.warning("[chat] 未提取到有效回复 | thread_id=%s", thread_id)
            answer = "抱歉，处理过程中未能生成有效回复，请稍后重试。"

        elapsed_ms = (time.time() - t_start) * 1000
        tool_calls = list(dict.fromkeys(tool_call_names))

        # ── 收集本轮结构化产物清单（会话目录时间窗 + 工具输出捕获）──
        try:
            artifacts = _collect_artifacts(thread_id, base_url, t_start, artifact_paths)
        except Exception as art_err:
            logger.warning("[chat] 产物清单收集失败 | thread_id=%s error=%s", thread_id, art_err)
            artifacts = []

        # ── 用量收尾：快照 → 配额入账 → 落库（明细+日聚合）──
        token_usage = await _finalize_usage_tracking(
            _usage_ctx, status="ok", elapsed_ms=elapsed_ms, thread_id=thread_id,
            intent=detect_intent(req.query),
        )

        # ── 对话归档：保存用户问题 & AI 回复到 MySQL ──
        try:
            user_msg_id = str(uuid.uuid4())
            ai_msg_id = str(uuid.uuid4())
            _user_meta: dict[str, Any] = {"type": "chat", "elapsed_ms": None}
            if attachment_metas:
                _user_meta["attachments"] = attachment_metas
            archive_save_message(
                conversation_id=thread_id,
                message_id=user_msg_id,
                role="user",
                content=req.query,
                metadata=_user_meta,
                user_id=user_context.get("user_id"),
            )
            archive_metadata = {
                "type": "chat",
                "elapsed_ms": round(elapsed_ms, 2),
                "tool_calls": tool_calls,
                "llm_call_count": llm_call_count,
            }
            if token_usage:
                archive_metadata["token_usage"] = token_usage
            # AI 人效价值：每条历史记录关联本次会话的等效节省工时/价值
            if (token_usage or {}).get("efficiency"):
                archive_metadata["efficiency"] = token_usage["efficiency"]
            # 结构化产物清单（pdf/md/html/png/csv 等）写入 metadata，历史详情可直接读取
            if artifacts:
                archive_metadata["artifacts"] = artifacts
            archive_save_message(
                conversation_id=thread_id,
                message_id=ai_msg_id,
                role="assistant",
                content=answer,
                metadata=archive_metadata,
                user_id=user_context.get("user_id"),
            )
            logger.info("[chat] 对话已归档 | thread_id=%s user_msg_id=%s ai_msg_id=%s",
                        thread_id, user_msg_id, ai_msg_id)
        except Exception as archive_err:
            logger.warning("[chat] 对话归档失败（不影响主流程）| thread_id=%s error=%s",
                           thread_id, archive_err)

        logger.info("[chat] 请求完成 | thread_id=%s elapsed=%.0fms answer_len=%d llm_calls=%d tool_calls=%d event_count=%d tokens=%s",
                    thread_id, elapsed_ms, len(answer), llm_call_count, tool_call_count, len(event_summaries),
                    token_usage.get("total_tokens") if token_usage else "n/a")

        return ChatResponse(
            answer=answer,
            elapsed_ms=round(elapsed_ms, 2),
            thread_id=thread_id,
            intent=detect_intent(req.query),
            tool_calls=tool_calls,
            llm_call_count=llm_call_count,
            tool_call_count=tool_call_count,
            event_count=len(event_summaries),
            message_count=len(messages),
            debug_events=event_summaries,
            artifacts=artifacts or None,
            metrics=metrics,
            subagent_outputs=subagent_outputs,
            token_usage=token_usage,
            efficiency=(token_usage or {}).get("efficiency"),
        )

    except Exception as e:
        elapsed_ms = (time.time() - t_start) * 1000
        logger.exception("[chat] 请求异常 | thread_id=%s elapsed=%.0fms error=%s",
                         thread_id, elapsed_ms, e)
        # 异常也要落账：已消耗的部分用量记为 error 行
        try:
            await _finalize_usage_tracking(
                _usage_ctx, status="error", error_msg=str(e),
                elapsed_ms=elapsed_ms, thread_id=thread_id,
            )
        except Exception:  # noqa: BLE001
            pass
        raise HTTPException(
            status_code=500,
            detail={
                "error": str(e),
                "elapsed_ms": round(elapsed_ms, 2),
                "thread_id": thread_id,
            },
        )


@router.post("/chat/stream")
async def chat_stream(req: ChatRequest, request: Request):
    """
    流式对话接口（Server-Sent Events）。

    以 SSE 格式逐步返回 Agent 的处理过程和最终回复。
    """
    # conversation_id 优先 -> thread_id -> 自动生成
    thread_id = req.conversation_id or req.thread_id or str(uuid.uuid4())
    logger.info("[chat/stream] 收到流式请求 | thread_id=%s query=%s", thread_id, req.query[:80])

    # ── 提取用户上下文 ──
    user_context: dict[str, Any] = {}
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
        user_info = get_user_from_token(token)
        if user_info:
            user_context = {
                "user_id": user_info["user_id"],
                "username": user_info["username"],
                "roles": get_permission_checker().get_user_roles(user_info["user_id"]),
                "ip_address": request.client.host if request.client else "",
                "tenant_id": user_info.get("tenant_id"),
            }

    # ── 配额前置检查（超限时以 SSE error 事件返回，HTTP 200）──
    try:
        _rt.resolve("_check_quota_or_raise", _check_quota_or_raise)(user_context.get("tenant_id"))
    except QuotaExceededError as _qe:
        # 注意：except ... as _qe 的变量在块结束即被删除（PEP 3110），
        # 下方闭包生成器在迭代时才执行，必须先把消息拷贝到普通局部变量。
        _quota_err_msg = str(_qe)

        async def _quota_error_stream():
            data = {"type": "error", "error": "quota_exceeded",
                    "message": _quota_err_msg, "thread_id": thread_id}
            yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
        return StreamingResponse(
            _quota_error_stream(), media_type="text/event-stream",
        )

    # ── 处理上传附件：暂存区 → 会话目录（data/uploads/{thread_id}/）──
    attachment_metas = _resolve_request_attachments(req.attachments, thread_id, user_context.get("user_id"))

    config = {
        "configurable": {
            "thread_id": thread_id,
            "user_context": user_context,
        },
        "recursion_limit": 9999,
    }

    async def event_generator():
        # ── 请求级 token 用量追踪：必须在 agent 调用前绑定 ContextVar，
        #    LangGraph 内部 Task 拷贝上下文时才能带上（含全部子Agent 调用）──
        _usage_ctx = start_request_tracking(
            user_id=user_context.get("user_id"),
            username=user_context.get("username"),
            endpoint="/chat/stream",
            model=_rt.resolve("LLM_MODEL", LLM_MODEL),
            thread_id=thread_id,
            intent=detect_intent(req.query),
            tenant_id=user_context.get("tenant_id"),
        )
        t_start = time.time()
        token_count = 0
        tool_call_count = 0
        llm_call_count = 0
        tool_call_names: list[str] = []
        event_summaries: list[dict[str, Any]] = []
        artifact_paths: list[Path] = []  # 工具输出捕获的产物路径（JSON 契约 + 文本扫描）
        metrics: dict[str, int] | None = None
        assembled_text = ""
        base_url = get_public_base_url(request)  # 产物链接 host：PUBLIC_BASE_URL > 反代头 > 请求 Host

        # ── 构建消息列表（注入多轮对话历史）──
        # 格式：用户历史（最近N轮）：["msg1", "msg2", ...]\n当前输入："currentQuery"
        input_messages: list[HumanMessage] = []
        if req.history:
            recent = [item.user for item in req.history[-5:]]
            history_str = '", "'.join(recent)
            formatted = f'用户历史（最近{len(recent)}轮）：["{history_str}"]\n当前输入："{req.query}"'
            input_messages.append(HumanMessage(content=formatted))
            logger.info("[chat/stream] 注入历史消息 | count=%d formatted_len=%d", len(recent), len(formatted))
        else:
            input_messages.append(HumanMessage(content=req.query))

        # ── 注入语言指令 ──
        _language_instruction = _build_language_instruction(req.language)
        if _language_instruction:
            input_messages.insert(0, HumanMessage(content=_language_instruction))
            logger.info("[chat/stream] 注入语言指令 | language=%s", req.language or "zh-CN")

        # ── 注入权限上下文 ──
        _perm_context = _build_permission_context(user_context)
        if _perm_context:
            input_messages.insert(0, HumanMessage(content=_perm_context))
            logger.info("[chat/stream] 注入权限上下文 | user_id=%s", user_context.get("user_id"))

        # ── 注入会话工作区指令（产物目录隔离 log/output/{thread_id}/）──
        input_messages.insert(0, HumanMessage(content=_build_workspace_directive(thread_id)))
        logger.info("[chat/stream] 注入工作区指令 | session_dir=log/output/%s/", thread_id)

        # ── 注入上传附件路径指令（供技能脚本/工具读取）──
        if attachment_metas:
            input_messages.insert(0, HumanMessage(content=_build_attachments_directive(attachment_metas, thread_id)))
            logger.info("[chat/stream] 注入附件指令 | count=%d", len(attachment_metas))

        # ── 保存用户消息到归档 ──
        try:
            _user_meta: dict[str, Any] = {"type": "chat_stream", "elapsed_ms": None}
            if attachment_metas:
                _user_meta["attachments"] = attachment_metas
            archive_save_message(
                conversation_id=thread_id,
                message_id=str(uuid.uuid4()),
                role="user",
                content=req.query,
                metadata=_user_meta,
                user_id=user_context.get("user_id"),
            )
        except Exception as archive_err:
            logger.warning("[chat/stream] 用户消息归档失败 | thread_id=%s error=%s", thread_id, archive_err)

        # ── 进度追踪变量 ──
        current_phase: str = "init"  # init / thinking / tooling / generating / done
        tool_seq: int = 0            # 当前第几个工具调用
        active_subagent: str | None = None  # 当前活跃的子Agent 名称
        subagent_outputs: dict[str, str] = {}  # 各子Agent 的输出文本
        _subagent_text_buf: str = ""  # 当前子Agent 的输出缓冲区

        def _elapsed() -> float:
            return round((time.time() - t_start) * 1000, 1)

        def _emit_log(message: str, level: str = "info", extra: dict | None = None):
            """同时写服务端日志并向客户端推送 type=log 的进度日志事件。

            level 取值: info / warning / error / debug
            返回 SSE data 行，供 `yield` 使用。
            """
            log_fn = {
                "info": logger.info,
                "warning": logger.warning,
                "error": logger.error,
                "debug": logger.debug,
            }.get(level, logger.info)
            log_fn("[chat/stream] %s", message)
            data = {
                "type": "log",
                "level": level,
                "message": message,
                "phase": current_phase,
                "elapsed_ms": _elapsed(),
                "thread_id": thread_id,
                "timestamp": time.time(),
            }
            if extra:
                data.update(extra)
            return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

        def _emit_status(status: str, phase: str = "", extra: dict | None = None):
            """发送状态事件，附带已用时间"""
            data = {
                "type": "status",
                "status": status,
                "elapsed_ms": _elapsed(),
                "phase": phase,
                "thread_id": thread_id,
            }
            if extra:
                data.update(extra)
            return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

        try:
            # ── 发送初始状态 ──
            yield _emit_status("正在接收请求，准备分析...", phase="init")

            yield _emit_log(
                f"开始 agent 事件流 | thread_id={thread_id} total_messages={len(input_messages)}",
                extra={"total_messages": len(input_messages)},
            )
            async for event in _agent().astream_events(
                {"messages": input_messages},
                config=config,
                version="v2",
            ):
                event_type = event.get("event", "")
                event_name = event.get("name", "")
                event_data = event.get("data", {})

                if event_type == "on_chat_model_start":
                    llm_call_count += 1
                    current_phase = "thinking"
                    yield _emit_log(
                        f"LLM 开始推理 | call={llm_call_count} subagent={active_subagent}",
                        extra={"llm_call": llm_call_count, "subagent_name": active_subagent},
                    )
                    event_summaries.append({"event": event_type, "name": event_name, "phase": "start",
                                            "subagent": active_subagent, "timestamp": time.time()})
                    data: dict[str, Any] = {
                        "type": "llm_start",
                        "thread_id": thread_id,
                        "elapsed_ms": _elapsed(),
                        "timestamp": time.time(),
                    }
                    if active_subagent:
                        data["subagent_name"] = active_subagent
                    yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
                    # ── 状态事件：LLM 正在思考 ──
                    if active_subagent:
                        yield _emit_status(
                            f"子Agent「{active_subagent}」正在分析...（第 {llm_call_count} 次推理）",
                            phase="subagent_thinking",
                            extra={"llm_call": llm_call_count, "subagent_name": active_subagent},
                        )
                    else:
                        yield _emit_status(
                            f"LLM 正在分析问题...（第 {llm_call_count} 次推理）",
                            phase="thinking",
                            extra={"llm_call": llm_call_count},
                        )

                elif event_type == "on_chat_model_end":
                    llm_output = event_data.get("output", None)
                    llm_content = ""
                    llm_tool_calls: list[str] = []
                    if llm_output and hasattr(llm_output, "content") and llm_output.content:
                        llm_content = str(llm_output.content)
                    if llm_output and hasattr(llm_output, "tool_calls") and llm_output.tool_calls:
                        llm_tool_calls = [tc.get("name", "?") for tc in llm_output.tool_calls if isinstance(tc, dict)]

                    logger.info("[chat/stream] llm_end | thread_id=%s call=%d subagent=%s content_len=%d tool_calls=%s",
                                thread_id, llm_call_count, active_subagent, len(llm_content), llm_tool_calls)
                    event_summaries.append({"event": event_type, "name": event_name, "phase": "end",
                                            "subagent": active_subagent,
                                            "content_len": len(llm_content),
                                            "tool_calls": llm_tool_calls,
                                            "timestamp": time.time()})
                    yield _emit_log(
                        f"LLM 推理完成 | call={llm_call_count} subagent={active_subagent} "
                        f"content_len={len(llm_content)} tool_calls={llm_tool_calls}",
                        extra={"llm_call": llm_call_count, "subagent_name": active_subagent,
                               "content_len": len(llm_content), "tool_calls": llm_tool_calls},
                    )

                    # ── 子Agent 的 LLM 输出：通过 on_chat_model_end 捕获完整响应 ──
                    if active_subagent and llm_content:
                        content_to_emit = llm_content.strip()
                        # 截断过大的输出（子Agent 可能会返回很长报告，在 subagent_end 中取完整版）
                        if len(content_to_emit) > 3000:
                            content_to_emit = content_to_emit[:3000] + "\n\n...(输出过长已截断，完整内容见后文)"
                        _subagent_text_buf += llm_content
                        subagent_thinking_data: dict[str, Any] = {
                            "type": "subagent_thinking",
                            "subagent_name": active_subagent,
                            "content": content_to_emit,
                            "content_length": len(llm_content),
                            "llm_call": llm_call_count,
                            "elapsed_ms": _elapsed(),
                            "timestamp": time.time(),
                        }
                        yield f"data: {json.dumps(subagent_thinking_data, ensure_ascii=False)}\n\n"

                    data = {
                        "type": "llm_end",
                        "thread_id": thread_id,
                        "elapsed_ms": _elapsed(),
                        "timestamp": time.time(),
                    }
                    if active_subagent:
                        data["subagent_name"] = active_subagent
                    yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

                elif event_type == "on_tool_start":
                    tool_call_count += 1
                    tool_seq += 1
                    current_phase = "tooling"
                    tool_input_raw = event_data.get("input", {})
                    # 提取工具入参（安全截断）
                    tool_input_preview = None
                    if isinstance(tool_input_raw, dict):
                        tool_input_preview = {}
                        for k, v in tool_input_raw.items():
                            sv = str(v)
                            if len(sv) > 200:
                                sv = sv[:200] + "..."
                            tool_input_preview[k] = sv
                    elif isinstance(tool_input_raw, str):
                        tool_input_preview = tool_input_raw[:200]

                    logger.info("[chat/stream] tool_start | thread_id=%s tool=%s seq=%d input=%s",
                                thread_id, event_name, tool_seq, str(tool_input_preview)[:100])
                    tool_call_names.append(event_name)
                    # ── AI 人效：记录技能起始时刻（供 /by-skill 耗时下钻）──
                    _usage_ctx.note_tool_start(event.get("run_id"), event_name)
                    event_summaries.append({"event": event_type, "name": event_name, "timestamp": time.time()})
                    yield _emit_log(
                        f"工具开始 | tool={event_name} seq={tool_seq} input={str(tool_input_preview)[:100]}",
                        extra={"tool_name": event_name, "tool_seq": tool_seq},
                    )
                    data = {
                        "type": "tool_start",
                        "tool_name": event_name,
                        "tool_seq": tool_seq,
                        "tool_input": tool_input_preview,
                        "elapsed_ms": _elapsed(),
                        "timestamp": time.time(),
                    }
                    yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

                    # ── 检测 task 工具调用（子Agent 启动）──
                    if event_name == "task" and isinstance(tool_input_raw, dict):
                        subagent_name = tool_input_raw.get("subagent_type", "")
                        if subagent_name:
                            active_subagent = subagent_name
                            _subagent_text_buf = ""
                            logger.info("[chat/stream] subagent_start | thread_id=%s subagent=%s", thread_id, subagent_name)
                            event_summaries.append({"event": "subagent_start", "name": subagent_name, "timestamp": time.time()})
                            yield _emit_log(
                                f"子Agent 启动 | subagent={subagent_name}",
                                extra={"subagent_name": subagent_name},
                            )
                            subagent_data = {
                                "type": "subagent_start",
                                "subagent_name": subagent_name,
                                "elapsed_ms": _elapsed(),
                                "timestamp": time.time(),
                            }
                            yield f"data: {json.dumps(subagent_data, ensure_ascii=False)}\n\n"
                            # ── 状态事件 ──
                            subagent_label_map = {
                                "query-rewriter": "正在进行多轮对话改写...",
                                "capacity-analysis": "正在执行 OEE 产能效益分析...",
                                "query-complexity-classifier": "正在判断查询复杂度...",
                                "text2sql": "正在将自然语言转换为 SQL...",
                                "complex-query-extractor": "正在提取复杂查询的时间与条件...",
                                "db-fetch": "正在查询数据库并导出数据...",
                            }
                            subagent_desc = subagent_label_map.get(subagent_name, f"正在调用子Agent「{subagent_name}」...")
                            yield _emit_status(
                                f"步骤 {tool_seq}：{subagent_desc}",
                                phase="subagent",
                                extra={
                                    "tool_name": "task",
                                    "subagent_name": subagent_name,
                                    "tool_seq": tool_seq,
                                },
                            )
                    else:
                        # ── 状态事件：工具调用中 ──
                        tool_desc_map = {
                            "analyze_date": "正在读取并分析指定日期的 PLC 报警日志...",
                            "execute_sqls": "正在查询生产数据库...",
                        }
                        tool_desc = tool_desc_map.get(event_name, f"正在执行 {event_name}...")
                        yield _emit_status(
                            f"步骤 {tool_seq}：{tool_desc}",
                            phase="tooling",
                            extra={
                                "tool_name": event_name,
                                "tool_seq": tool_seq,
                                "tool_input": tool_input_preview,
                            },
                        )

                elif event_type == "on_tool_end":
                    output_raw = event_data.get("output", "")
                    output_raw = _normalize_tool_output(output_raw)
                    output_preview = str(output_raw)[:200]
                    logger.info("[chat/stream] tool_end | thread_id=%s tool=%s output=%s", thread_id, event_name, output_preview)
                    # ── AI 人效：累加该技能耗时（办公 Agent 完成任务后自动计入）──
                    _usage_ctx.note_tool_end(event.get("run_id"), event_name)
                    yield _emit_log(
                        f"工具完成 | tool={event_name} output={output_preview}",
                        extra={"tool_name": event_name},
                    )
                    parsed_out = _parse_tool_output(output_raw)
                    if parsed_out is None and isinstance(output_raw, str):
                        logger.debug("[chat/stream] 工具输出未解析为 JSON | tool=%s output=%s", event_name, output_preview)

                    if isinstance(parsed_out, dict):
                        mdp = parsed_out.get("md")
                        final_mdp = parsed_out.get("final_md")
                        pdfp = parsed_out.get("pdf")
                        metrics_raw = parsed_out.get("metrics")
                        if isinstance(metrics_raw, dict):
                            metrics = {
                                "total_events": int(metrics_raw.get("total_events", 0)),
                                "error_events": int(metrics_raw.get("error_events", 0)),
                                "alarm_signals": int(metrics_raw.get("alarm_signals", 0)),
                            }

                        # ── JSON 契约产物路径也计入结构化产物清单 ──
                        for _art_raw in (mdp, final_mdp, pdfp):
                            _art_p = _resolve_tool_output_path(_art_raw)
                            if _art_p is not None:
                                artifact_paths.append(_art_p)

                    # ── 兜底：对 execute/bash 等通用 shell 工具输出做纯文本扫描，
                    #    捕获白名单目录内的真实产物文件（含 png/csv 等扩展类型）──
                    if isinstance(output_raw, str) and event_name in _TEXT_SCAN_TOOLS:
                        scanned = _extract_report_file_paths(output_raw)
                        if scanned:
                            artifact_paths.extend(scanned)

                    event_summaries.append({"event": event_type, "name": event_name, "output_preview": output_preview, "timestamp": time.time()})
                    tool_elapsed = _elapsed()

                    # ── 检测 task 工具结束（子Agent 完成）──
                    if event_name == "task" and active_subagent:
                        subagent_name = active_subagent
                        subagent_text = _subagent_text_buf.strip()
                        if subagent_text:
                            subagent_outputs[subagent_name] = subagent_text
                        logger.info("[chat/stream] subagent_end | thread_id=%s subagent=%s output_len=%d",
                                    thread_id, subagent_name, len(subagent_text))
                        event_summaries.append({"event": "subagent_end", "name": subagent_name,
                                                "output_len": len(subagent_text), "timestamp": time.time()})
                        yield _emit_log(
                            f"子Agent 完成 | subagent={subagent_name} output_len={len(subagent_text)}",
                            extra={"subagent_name": subagent_name, "output_len": len(subagent_text)},
                        )
                        subagent_data = {
                            "type": "subagent_end",
                            "subagent_name": subagent_name,
                            "output": subagent_text[:2000],  # 截断避免过大
                            "output_length": len(subagent_text),
                            "elapsed_ms": tool_elapsed,
                            "timestamp": time.time(),
                        }
                        yield f"data: {json.dumps(subagent_data, ensure_ascii=False)}\n\n"
                        yield _emit_status(
                            f"子Agent「{subagent_name}」分析完成",
                            phase="subagent_done",
                            extra={"subagent_name": subagent_name, "output_length": len(subagent_text)},
                        )
                        active_subagent = None
                        _subagent_text_buf = ""

                    data = {
                        "type": "tool_end",
                        "tool_name": event_name,
                        "output": output_preview,
                        "elapsed_ms": tool_elapsed,
                        "timestamp": time.time(),
                    }
                    yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
                    # ── 状态事件：工具执行完成 ──（非task工具）
                    if event_name != "task":
                        yield _emit_status(
                            f"工具 {event_name} 执行完成（总耗时 {tool_elapsed:.0f}ms），正在汇总结果...",
                            phase="tooling_done",
                            extra={"tool_name": event_name, "tool_elapsed_ms": tool_elapsed},
                        )

                elif event_type == "on_chain_start":
                    logger.info("[chat/stream] chain_start | thread_id=%s name=%s", thread_id, event_name)
                    event_summaries.append({"event": event_type, "name": event_name, "timestamp": time.time()})
                    data = {
                        "type": "chain_start",
                        "name": event_name,
                        "timestamp": time.time(),
                    }
                    yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

                elif event_type == "on_chain_end":
                    logger.info("[chat/stream] chain_end | thread_id=%s name=%s", thread_id, event_name)
                    event_summaries.append({"event": event_type, "name": event_name, "timestamp": time.time()})
                    data = {
                        "type": "chain_end",
                        "name": event_name,
                        "timestamp": time.time(),
                    }
                    yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

                elif event_type == "on_chat_model_stream":
                    chunk = event_data.get("chunk", None)
                    if chunk:
                        # ── 捕获 reasoning_content（DeepSeek thinking 过程）──
                        reasoning_text = ""
                        if hasattr(chunk, "additional_kwargs") and chunk.additional_kwargs:
                            reasoning_text = str(chunk.additional_kwargs.get("reasoning_content", ""))
                        elif hasattr(chunk, "reasoning_content"):
                            reasoning_text = str(chunk.reasoning_content or "")

                        if reasoning_text:
                            # 将推理过程作为独立事件发出
                            token_count += 1
                            try:
                                _subagent_text_buf += reasoning_text
                                assembled_text += reasoning_text
                            except Exception:
                                pass
                            event_summaries.append({"event": "reasoning_token",
                                                    "token_length": len(reasoning_text),
                                                    "subagent": active_subagent,
                                                    "timestamp": time.time()})
                            reasoning_data: dict[str, Any] = {
                                "type": "reasoning",
                                "content": reasoning_text,
                                "elapsed_ms": _elapsed(),
                                "timestamp": time.time(),
                            }
                            if active_subagent:
                                reasoning_data["subagent_name"] = active_subagent
                            yield f"data: {json.dumps(reasoning_data, ensure_ascii=False)}\n\n"

                        if hasattr(chunk, "content") and chunk.content:
                            # 首次收到 token 时发送「正在生成回复」状态
                            if token_count == 0:
                                current_phase = "generating"
                                yield _emit_status("正在生成分析报告...", phase="generating")
                            token_count += 1
                            try:
                                token_text = str(chunk.content)
                                _subagent_text_buf += token_text
                                assembled_text += token_text
                            except Exception:
                                pass
                            event_summaries.append({"event": event_type,
                                                    "token_length": len(str(chunk.content)),
                                                    "subagent": active_subagent,
                                                    "timestamp": time.time()})
                            data: dict[str, Any] = {
                                "type": "token",
                                "content": chunk.content,
                                "elapsed_ms": _elapsed(),
                                "timestamp": time.time(),
                            }
                            if active_subagent:
                                data["subagent_name"] = active_subagent
                            yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

            elapsed_ms = (time.time() - t_start) * 1000
            logger.info("[chat/stream] 流式完成 | thread_id=%s elapsed=%.0fms tokens=%d llm_calls=%d tool_calls=%d events=%d",
                        thread_id, elapsed_ms, token_count, llm_call_count, tool_call_count, len(event_summaries))

            # ── HITL 中断检测：检查 Agent 是否在等待人工确认 ──
            try:
                state = _agent().get_state(config)
                if state and state.tasks:
                    for task in state.tasks:
                        if task.interrupts:
                            for intr in task.interrupts:
                                interrupt_value = intr.value
                                hitl_tool = interrupt_value.get("tool", "?") if isinstance(interrupt_value, dict) else "?"
                                hitl_action = interrupt_value.get("action", "?") if isinstance(interrupt_value, dict) else "?"
                                hitl_args = interrupt_value.get("args", {}) if isinstance(interrupt_value, dict) else {}
                                logger.info("[chat/stream] 检测到 HITL 中断 | thread_id=%s tool=%s action=%s",
                                            thread_id, hitl_tool, hitl_action)
                                interrupt_data = {
                                    "type": "interrupt",
                                    "thread_id": thread_id,
                                    "payload": interrupt_value,
                                    "elapsed_ms": _elapsed(),
                                    "timestamp": time.time(),
                                }
                                yield f"data: {json.dumps(interrupt_data, ensure_ascii=False)}\n\n"
                                # ── 归档 HITL 中断记录：标记该工具触发了人工确认 ──
                                try:
                                    archive_save_message(
                                        conversation_id=thread_id,
                                        message_id=str(uuid.uuid4()),
                                        role="system",
                                        content=(
                                            f"🔐 人工确认请求 | 工具: {hitl_tool} | 操作: {hitl_action}\n"
                                            f"参数: {json.dumps(hitl_args, ensure_ascii=False)}\n"
                                            f"问题: {interrupt_value.get('question', '(无)') if isinstance(interrupt_value, dict) else '(无)'}"
                                        ),
                                        metadata={
                                            "type": "hitl_interrupt",
                                            "tool": hitl_tool,
                                            "action": hitl_action,
                                            "args": hitl_args,
                                            "elapsed_ms": round(elapsed_ms, 2),
                                            "status": "pending",
                                        },
                                        user_id=user_context.get("user_id"),
                                    )
                                    logger.info("[chat/stream] HITL中断已归档 | thread_id=%s tool=%s", thread_id, hitl_tool)
                                except Exception as archive_err:
                                    logger.warning("[chat/stream] HITL中断归档失败 | thread_id=%s error=%s", thread_id, archive_err)
            except Exception as intr_err:
                logger.warning("[chat/stream] HITL 中断检测异常（非致命）| thread_id=%s error=%s", thread_id, intr_err)

            current_phase = "done"
            yield _emit_log(
                f"流式完成 | elapsed={elapsed_ms:.0f}ms tokens={token_count} "
                f"llm_calls={llm_call_count} tool_calls={tool_call_count} events={len(event_summaries)}",
                extra={"token_count": token_count, "llm_call_count": llm_call_count,
                       "tool_call_count": tool_call_count, "event_count": len(event_summaries)},
            )
            # 在完成前先发送组装好的完整文本（若有）
            final_answer = assembled_text
            try:
                data_full = {"type": "full_text", "text": final_answer}
                yield f"data: {json.dumps(data_full, ensure_ascii=False)}\n\n"
            except Exception:
                pass

            # ── 用量收尾：快照 → 配额入账 → 落库（明细+日聚合）+ AI 人效统计 ──
            token_usage = await _finalize_usage_tracking(
                _usage_ctx, status="ok", elapsed_ms=elapsed_ms, thread_id=thread_id,
                intent=detect_intent(req.query),
            )
            # AI 人效价值：本次会话等效节省工时/价值（随 done 事件与归档 metadata 下发）
            _stream_efficiency = (token_usage or {}).get("efficiency")

            # ── 收集本轮结构化产物清单（会话目录时间窗 + 工具输出捕获）──
            try:
                artifacts = _collect_artifacts(thread_id, base_url, t_start, artifact_paths)
            except Exception as art_err:
                logger.warning("[chat/stream] 产物清单收集失败 | thread_id=%s error=%s", thread_id, art_err)
                artifacts = []

            # ── 保存 AI 回复到归档 ──
            if final_answer:
                try:
                    stream_archive_metadata = {
                        "type": "chat_stream",
                        "elapsed_ms": round(elapsed_ms, 2),
                        "tool_calls": list(dict.fromkeys(tool_call_names)),
                        "llm_call_count": llm_call_count,
                    }
                    if token_usage:
                        stream_archive_metadata["token_usage"] = token_usage
                    # AI 人效价值：每条历史记录关联本次会话的等效节省工时/价值
                    _stream_efficiency = (token_usage or {}).get("efficiency")
                    if _stream_efficiency:
                        stream_archive_metadata["efficiency"] = _stream_efficiency
                    # 结构化产物清单（pdf/md/html/png/csv 等）写入 metadata，历史详情可直接读取
                    if artifacts:
                        stream_archive_metadata["artifacts"] = artifacts
                    archive_save_message(
                        conversation_id=thread_id,
                        message_id=str(uuid.uuid4()),
                        role="assistant",
                        content=final_answer,
                        metadata=stream_archive_metadata,
                        user_id=user_context.get("user_id"),
                    )
                    logger.info("[chat/stream] AI回复已归档 | thread_id=%s", thread_id)
                except Exception as archive_err:
                    logger.warning("[chat/stream] AI回复归档失败 | thread_id=%s error=%s", thread_id, archive_err)

            data = {
                "type": "done",
                "elapsed_ms": round(elapsed_ms, 2),
                "thread_id": thread_id,
                "intent": detect_intent(req.query),
                "llm_call_count": llm_call_count,
                "tool_call_count": tool_call_count,
                "tool_calls": list(dict.fromkeys(tool_call_names)),
                "event_count": len(event_summaries),
                "metrics": metrics,
                "subagent_outputs": subagent_outputs,
            }
            if token_usage:
                data["token_usage"] = token_usage
            # AI 人效价值：本次会话等效节省工时/价值（供前端弹「本次节省 X 小时」）
            if _stream_efficiency:
                data["efficiency"] = _stream_efficiency
            # 结构化产物清单（pdf/md/html/png/csv 等，含下载与预览链接）
            if artifacts:
                data["artifacts"] = artifacts
            yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

        except Exception as e:
            elapsed_ms = (time.time() - t_start) * 1000
            logger.exception("[chat/stream] 流式异常 | thread_id=%s elapsed=%.0fms error=%s",
                             thread_id, elapsed_ms, e)
            # 异常也要落账：已消耗的部分用量记为 error 行
            try:
                await _finalize_usage_tracking(
                    _usage_ctx, status="error", error_msg=str(e),
                    elapsed_ms=elapsed_ms, thread_id=thread_id,
                )
            except Exception:  # noqa: BLE001
                pass
            data = {
                "type": "error",
                "error": str(e),
                "thread_id": thread_id,
            }
            yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ============================================================
# HITL 人工审批 API
# ============================================================

class ApproveRequest(BaseModel):
    """人工审批请求体"""
    thread_id: str = Field(..., description="被中断的会话线程ID（与 /chat/stream 返回的 thread_id 一致）")
    decision: str = Field(..., description="审批决定：'approve'（批准执行）或 'reject'（拒绝执行）")
    reason: str = Field("", description="拒绝原因（decision=reject 时可选填写）")


@router.post("/api/approve")
async def approve_interrupt(req: ApproveRequest, request: Request):
    """恢复被 HITL 中断的 Agent 执行。

    当 /chat/stream 返回 type=interrupt 事件时，前端应展示审批界面。
    用户做出决定后，调用此接口恢复 Agent 执行。

    - decision='approve': 批准操作继续执行
    - decision='reject' : 拒绝操作（可附带拒绝原因）

    返回 SSE 流，包含恢复后的 token 输出和最终 done 事件。
    """
    thread_id = req.thread_id
    decision = req.decision.strip().lower()
    reason = req.reason.strip()

    if decision not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="decision 必须是 'approve' 或 'reject'")

    logger.info("[api/approve] 收到审批请求 | thread_id=%s decision=%s reason=%s", thread_id, decision, reason)

    # ── 提取用户上下文（审批人身份，用于用量计费归户）──
    approve_user_context: dict[str, Any] = {}
    _approve_auth = request.headers.get("Authorization", "")
    if _approve_auth.startswith("Bearer "):
        _approve_user = get_user_from_token(_approve_auth[7:])
        if _approve_user:
            approve_user_context = {
                "user_id": _approve_user.get("user_id"),
                "username": _approve_user.get("username"),
                "tenant_id": _approve_user.get("tenant_id"),
            }

    # ── 配额前置检查（HITL 恢复会再次触发 LLM 调用，同样计入配额）──
    try:
        _rt.resolve("_check_quota_or_raise", _check_quota_or_raise)(approve_user_context.get("tenant_id"))
    except QuotaExceededError as _qe:
        raise HTTPException(
            status_code=429,
            detail={"error": "quota_exceeded", "message": str(_qe)},
        )

    config = {"configurable": {"thread_id": thread_id}}

    # ── 从 Agent 状态中提取中断上下文（供归档）──
    hitl_tool = "unknown"
    hitl_action = "unknown"
    hitl_args: dict = {}
    try:
        state = _agent().get_state(config)
        if state and state.tasks:
            for task in state.tasks:
                if task.interrupts:
                    for intr in task.interrupts:
                        intr_val = intr.value
                        if isinstance(intr_val, dict):
                            hitl_tool = intr_val.get("tool", hitl_tool)
                            hitl_action = intr_val.get("action", hitl_action)
                            hitl_args = intr_val.get("args", hitl_args)
                        break
    except Exception as e:
        logger.warning("[api/approve] 无法提取中断上下文 | thread_id=%s error=%s", thread_id, e)

    # ── 保存用户审批决定到对话归档 ──
    try:
        decision_label = "✅ 批准执行" if decision == "approve" else "❌ 拒绝执行"
        decision_content = (
            f"{decision_label}\n"
            f"工具: {hitl_tool} | 操作: {hitl_action}\n"
            f"参数: {json.dumps(hitl_args, ensure_ascii=False)}"
        )
        if decision == "reject" and reason:
            decision_content += f"\n拒绝原因: {reason}"
        archive_save_message(
            conversation_id=thread_id,
            message_id=str(uuid.uuid4()),
            role="user",
            content=decision_content,
            metadata={
                "type": "hitl_decision",
                "decision": decision,
                "tool": hitl_tool,
                "action": hitl_action,
                "args": hitl_args,
                "reason": reason if decision == "reject" else "",
            },
        )
        logger.info("[api/approve] HITL决策已归档 | thread_id=%s decision=%s tool=%s", thread_id, decision, hitl_tool)
    except Exception as archive_err:
        logger.warning("[api/approve] HITL决策归档失败 | thread_id=%s error=%s", thread_id, archive_err)

    # 构造恢复指令
    if decision == "approve":
        resume_value = {"action": "approve"}
    else:
        resume_value = {"action": "reject", "reason": reason or "用户拒绝操作"}

    async def resume_generator():
        t_start = time.time()
        token_count = 0
        assembled_text = ""
        artifact_paths: list[Path] = []  # 工具输出捕获的产物路径（JSON 契约 + 文本扫描）
        base_url = get_public_base_url(request)  # 产物链接 host：PUBLIC_BASE_URL > 反代头 > 请求 Host
        # ── 请求级 token 用量追踪：HITL 恢复引发的模型调用作为独立计费行
        #    （thread_id 关联原对话），经 TokenUsageMiddleware 自动累加 ──
        _usage_ctx = start_request_tracking(
            user_id=approve_user_context.get("user_id"),
            username=approve_user_context.get("username"),
            endpoint="/api/approve",
            model=_rt.resolve("LLM_MODEL", LLM_MODEL),
            thread_id=thread_id,
            intent="hitl_resume",
            tenant_id=approve_user_context.get("tenant_id"),
        )
        try:
            async for event in _agent().astream_events(
                Command(resume=resume_value),
                config=config,
                version="v2",
            ):
                event_type = event.get("event", "")

                if event_type == "on_chat_model_stream":
                    chunk = event.get("data", {}).get("chunk", None)
                    if chunk and hasattr(chunk, "content") and chunk.content:
                        token_count += 1
                        token_text = str(chunk.content)
                        assembled_text += token_text
                        token_data = {
                            "type": "token",
                            "content": token_text,
                            "elapsed_ms": (time.time() - t_start) * 1000,
                            "timestamp": time.time(),
                        }
                        yield f"data: {json.dumps(token_data, ensure_ascii=False)}\n\n"

                elif event_type == "on_tool_end":
                    # ── 与 /chat、/chat/stream 保持一致：扫描工具输出中的 md/pdf 键，
                    #    审批后执行的阶段（如 reschedule）生成的报告也能返回下载链接 ──
                    event_name = event.get("name", "")
                    output_raw = event.get("data", {}).get("output", "")
                    output_raw = _normalize_tool_output(output_raw)
                    parsed_out = _parse_tool_output(output_raw)
                    if isinstance(parsed_out, dict):
                        mdp = parsed_out.get("md")
                        pdfp = parsed_out.get("pdf")
                        # ── JSON 契约产物路径计入结构化产物清单 ──
                        for _art_raw in (mdp, pdfp):
                            _art_p = _resolve_tool_output_path(_art_raw)
                            if _art_p is not None:
                                artifact_paths.append(_art_p)

                    # ── 兜底：对 execute/bash 等通用 shell 工具输出做纯文本扫描，
                    #    捕获白名单目录内的真实产物文件（含 png/csv 等扩展类型）──
                    if isinstance(output_raw, str) and event_name in _TEXT_SCAN_TOOLS:
                        scanned = _extract_report_file_paths(output_raw)
                        if scanned:
                            artifact_paths.extend(scanned)

            logger.info("[api/approve] 恢复执行完成 | thread_id=%s decision=%s tokens=%d",
                        thread_id, decision, token_count)

            final_answer = assembled_text

            # ── 收集本轮结构化产物清单（会话目录时间窗 + 工具输出捕获）──
            try:
                artifacts = _collect_artifacts(thread_id, base_url, t_start, artifact_paths)
            except Exception as art_err:
                logger.warning("[api/approve] 产物清单收集失败 | thread_id=%s error=%s", thread_id, art_err)
                artifacts = []

            # 保存 AI 回复到归档（含完整 HITL 上下文）
            if final_answer:
                try:
                    resume_metadata = {
                        "type": "hitl_resume",
                        "decision": decision,
                        "tool": hitl_tool,
                        "action": hitl_action,
                        "args": hitl_args,
                        "reason": reason if decision == "reject" else "",
                    }
                    if artifacts:
                        resume_metadata["artifacts"] = artifacts
                    archive_save_message(
                        conversation_id=thread_id,
                        message_id=str(uuid.uuid4()),
                        role="assistant",
                        content=final_answer,
                        metadata=resume_metadata,
                    )
                except Exception:
                    pass

            done_data = {
                "type": "done",
                "elapsed_ms": (time.time() - t_start) * 1000,
                "thread_id": thread_id,
                "decision": decision,
            }
            # ── 用量收尾：快照 → 配额入账 → 落库（明细+日聚合）──
            token_usage = await _finalize_usage_tracking(
                _usage_ctx, status="ok",
                elapsed_ms=(time.time() - t_start) * 1000, thread_id=thread_id,
            )
            if token_usage:
                done_data["token_usage"] = token_usage
            # AI 人效价值：审批执行阶段的等效节省工时/价值
            if (token_usage or {}).get("efficiency"):
                done_data["efficiency"] = token_usage["efficiency"]
            if artifacts:
                done_data["artifacts"] = artifacts
            yield f"data: {json.dumps(done_data, ensure_ascii=False)}\n\n"

        except Exception as e:
            logger.exception("[api/approve] 恢复执行异常 | thread_id=%s error=%s", thread_id, e)
            # 异常也要落账：已消耗的部分用量记为 error 行
            try:
                await _finalize_usage_tracking(
                    _usage_ctx, status="error", error_msg=str(e),
                    elapsed_ms=(time.time() - t_start) * 1000, thread_id=thread_id,
                )
            except Exception:  # noqa: BLE001
                pass
            error_data = {
                "type": "error",
                "error": str(e),
                "thread_id": thread_id,
            }
            yield f"data: {json.dumps(error_data, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        resume_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

