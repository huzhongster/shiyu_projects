# -*- coding: utf-8 -*-
"""routes.chat_routes — 对话主链路（POST /chat、POST /chat/stream）。

本模块只做两件事：**把用户问题喂给 Agent**、**把 Agent 的过程与结论吐回客户端**。
业务能力全部在 Agent / 子 Agent / 工具 / 技能里，本层不解释任何业务语义。

与 deepagent_plc 的差异
-----------------------
====================  ==========================================================
源实现                 本项目处理
====================  ==========================================================
JWT 鉴权 / 多租户        **删除**（内网单实例部署，无用户体系；归档 user_id 恒 NULL）
配额前置检查             **删除**（无租户 ⇒ 无配额）
权限上下文注入           **删除**（无表级权限，无 ``_build_permission_context``）
HITL ``/api/approve``    **删除**（工具集不含 interrupt 型工具，无人工确认环节）
``text2sql`` 子 Agent    替换为 ``subagents.SUBAGENT_LABELS``（本项目的 6 个子 Agent）
硬编码工具话术           替换为 ``tools.server_tools.TOOL_LABELS``
``chain_start``/``chain_end``  不再下发（单次对话会抛出上百条，前端无法消费），
                        仅在服务端 ``event_summaries`` 中保留用于排障
====================  ==========================================================

SSE 事件契约（``POST /chat/stream``，每行 ``data: {json}\\n\\n``）
---------------------------------------------------------------
固定会出现的事件类型（13 种）：
``status`` / ``log`` / ``llm_start`` / ``llm_end`` / ``tool_start`` / ``tool_end`` /
``subagent_start`` / ``subagent_thinking`` / ``subagent_end`` / ``token`` /
``full_text`` / ``done`` / ``error``

条件事件：

``done.conclusion_status`` —— 本次分析的结论状态（运行时证据判定，仅服务端诊断），
含 ``status``（``valid`` / ``partial`` / ``no_valid_conclusion`` / ``unknown``）、
``answer_status``、``trigger_codes``、``reasons``、``evidence``。
``/chat`` 响应里同名对象语义一致。

``reasoning`` —— 仅当模型返回 ``reasoning_content``（DeepSeek thinking）时下发。
本项目 ``core/llm_runtime`` 显式关闭 thinking（``extra_body.thinking.type=disabled``），
因此实际不会出现；保留该分支只为换模型后无需改协议。

终止语义：一次请求**必然**以 ``done`` 或 ``error`` 结束，客户端据此关闭连接。
``done.thread_id`` 一定已写入 ``conversation_archive``，可直接用于历史查询。
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel, Field

from core import app_runtime as _rt
from core import attachment_parse as _ap
from core.answer_policy import clean_answer
from core.conclusion_guard import (
    observe_subagent_result,
    observe_tool_result,
    summarize_conclusion,
)
from core.artifacts import (
    build_attachments_directive,
    build_language_instruction,
    build_workspace_directive,
    collect_artifacts,
    extract_report_file_paths,
    normalize_tool_output,
    parse_tool_output,
    resolve_request_attachments,
    resolve_tool_output_path,
)
from core.llm_runtime import LLM_MODEL
from core.paths import _TEXT_SCAN_TOOLS
from core.usage_runtime import _finalize_usage_tracking, start_request_tracking
from db_archive import save_message as archive_save_message
from routes.chat_portal_routes import get_public_base_url
from subagents import SUBAGENT_LABELS
from tools.intent import detect_intent
from tools.server_tools import TOOL_LABELS

router = APIRouter(tags=["对话"])
logger = logging.getLogger("changcheng_agent")

# 归档用 user_id：本项目无用户体系，恒为 NULL（匿名）
_USER_ID: int | None = None

# 子 Agent 输出在 subagent_end 事件中的截断长度（完整文本见归档）
_SUBAGENT_EMIT_LIMIT = 2000
# 子 Agent 单次 LLM 输出的截断长度（仅影响实时推送，不影响归档）
_SUBAGENT_THINKING_LIMIT = 3000


def _agent():
    """运行期取 Agent 实例（测试可通过 app_runtime.bind 注入替身）。"""
    agent = _rt.resolve("agent", None)
    if agent is None:
        raise HTTPException(
            status_code=503,
            detail="Agent 尚未初始化（服务可能仍在启动，请稍后重试）",
        )
    return agent


# ============================================================
# 请求 / 响应模型
# ============================================================

class ChatHistoryItem(BaseModel):
    user: str = Field(..., description="用户历史输入消息")


class ChatRequest(BaseModel):
    query: str = Field(
        ...,
        description="用户当前输入消息",
        examples=[
            "PW_T_CYC 循环时间最近一天的分布怎么样",
            "算一下 11#布勒压铸机的 Cpk",
            "为什么循环时间在逐步变长",
            "生成一份 2026-08-01 的设备体检报告",
        ],
    )
    history: list[ChatHistoryItem] | None = Field(
        None,
        description=(
            "最近 4~5 轮对话历史（仅用户输入），按时间从旧到新排列。"
            "首轮对话不传此字段或传空数组。服务端只取最近 5 轮，"
            "并与当前输入拼成改写指令交给 query-rewriter 子 Agent"
        ),
        examples=[[
            {"user": "11#布勒压铸机的循环时间怎么样"},
            {"user": "那白班和夜班有差别吗"},
            {"user": "算一下过程能力"},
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
            "随消息发送的上传文件 file_id 列表（来自 POST /api/portal/upload）。"
            "服务端会把文件移入会话目录 data/uploads/{会话ID}/ 并注入路径指令，"
            "供技能脚本/工具直接读取"
        ),
        examples=[["a1b2c3d4e5f6-1001"]],
    )


class ChatResponse(BaseModel):
    answer: str = Field(..., description="助手回复内容")
    elapsed_ms: float = Field(0, description="总耗时（毫秒）")
    thread_id: str = Field("", description="会话线程ID")
    intent: str | None = Field(None, description="关键词预判的用户意图（见 tools/intent.py）")
    status: str = Field("ok", description="请求状态")
    tool_calls: list[str] = Field(default_factory=list, description="本次会话调用的工具名称列表（去重保序）")
    llm_call_count: int = Field(0, description="本次会话的 LLM 调用次数")
    tool_call_count: int = Field(0, description="本次会话的工具调用次数")
    event_count: int = Field(0, description="本次会话捕获的事件数量")
    message_count: int = Field(0, description="本次会话解析到的消息数量")
    debug_events: list[dict[str, Any]] = Field(default_factory=list, description="本次会话事件摘要，可用于排查")
    artifacts: list[dict[str, Any]] | None = Field(
        None,
        description=(
            "本轮生成的结构化产物清单 [{name,ext,kind,size,mtime,path,url,inline_url}]。"
            "涵盖 md/html/png/csv/xlsx/json/log/txt 等类型；"
            "kind 区分主报告(report)与辅助产物(image/data/log/md/html)。无产物时为 null"
        ),
    )
    metrics: dict[str, Any] | None = Field(
        None, description="工具输出中携带的 metrics 字典（工具未返回该键时为 null）")
    subagent_outputs: dict[str, str] = Field(
        default_factory=dict, description="各子Agent 的分析输出（键=子Agent名称，值=输出文本）")
    conclusion_status: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "本次分析的结论状态（运行时证据判定）。含 status="
            "valid|partial|no_valid_conclusion|unknown、answer_status、trigger_codes、"
            "reasons、evidence。status=unknown 表示没有足够证据判断，不代表结论合格"
        ),
    )
    token_usage: dict[str, Any] | None = Field(
        None, description="本次请求真实 LLM token 用量（含缓存命中细分），由 TokenUsageMiddleware 采集")
    efficiency: dict[str, Any] | None = Field(
        None,
        description=(
            "AI 人效价值：本次会话等效节省工时/价值。含 "
            "saved_hours/saved_value/currency/multiplier/hourly_rate/ai_elapsed_ms 等；"
            "未启用或无数据时为 null"
        ),
    )


# ============================================================
# 内部辅助
# ============================================================

def _build_input_messages(
    req: ChatRequest,
    thread_id: str,
    attachment_metas: list[dict[str, Any]],
    tag: str,
    attachment_ctx: dict[str, Any] | None = None,
) -> list[HumanMessage]:
    """构造注入 Agent 的消息列表（历史 → 语言 → 工作区 → 附件，逆序 insert 保证顺序）。

    注入顺序（列表首元素最先被模型看到）：
        附件解析内容 → 附件路径指令 → 会话工作区指令 → 语言指令 → 历史/当前输入

    附件内容放在最前面是刻意的：模型对开头最敏感，附件里的数字/表格如果不先
    出现，很容易被后续的长指令淹没，转而自己去猜或去查库。
    """
    input_messages: list[HumanMessage] = []

    # ── ① 多轮历史 + 当前输入（query-rewriter 依赖该格式）──
    # 格式：用户历史（最近N轮）：["msg1", "msg2"]\n当前输入："currentQuery"
    if req.history:
        recent = [item.user for item in req.history[-5:]]
        history_str = '", "'.join(recent)
        formatted = (
            f'用户历史（最近{len(recent)}轮）：["{history_str}"]\n'
            f'当前输入："{req.query}"'
        )
        input_messages.append(HumanMessage(content=formatted))
        logger.info("[%s] 注入历史消息 | count=%d formatted_len=%d",
                    tag, len(recent), len(formatted))
    else:
        input_messages.append(HumanMessage(content=req.query))
        logger.info("[%s] 无历史消息，首轮对话", tag)

    # ── ② 语言指令 ──
    language_instruction = build_language_instruction(req.language)
    if language_instruction:
        input_messages.insert(0, HumanMessage(content=language_instruction))

    # ── ③ 会话工作区指令（产物目录隔离 log/output/{thread_id}/）──
    input_messages.insert(0, HumanMessage(content=build_workspace_directive(thread_id)))

    # ── ④ 上传附件路径指令（供技能脚本/工具读取）──
    if attachment_metas:
        input_messages.insert(
            0, HumanMessage(content=build_attachments_directive(attachment_metas, thread_id)))
        logger.info("[%s] 注入附件指令 | count=%d", tag, len(attachment_metas))

    # ── ⑤ 附件解析内容（最后插入 = 排在最前，优先于一切指令）──
    ctx_text = str((attachment_ctx or {}).get("text") or "").strip()
    if ctx_text:
        input_messages.insert(0, HumanMessage(content=ctx_text))
        logger.info("[%s] 注入附件解析内容 | chars=%d", tag, len(ctx_text))
    else:
        # 本轮没带新附件：补一段「本会话此前上传过的附件摘要」，否则用户追问
        # 「第 3 张表第 50 行是多少」时模型连文件名都想不起来。
        try:
            recent = _ap.recent_context(thread_id)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[%s] 近期附件摘要构建失败：%s", tag, exc)
            recent = ""
        if recent:
            input_messages.insert(0, HumanMessage(content=recent))
            logger.info("[%s] 注入近期附件摘要 | chars=%d", tag, len(recent))

    return input_messages


def _attachment_context(thread_id: str, attachment_metas: list[dict[str, Any]],
                        question: str = "") -> dict[str, Any]:
    """根据本轮附件拼解析上下文（失败不阻断对话）。

    ``resolve_request_attachments`` 已经完成「暂存区 → 会话目录」的搬运，这里只
    负责从库里取解析摘要拼 Prompt，并把附件身份注册到 ``attachment_parse._ACTIVE``
    （否则后轮的 ``attachment_read`` 会被当成越权读取）。
    """
    ids = [str(m.get("file_id")) for m in attachment_metas if m.get("file_id")]
    if not ids:
        return {"text": "", "events": [], "items": [], "missing": [], "chars": 0}
    try:
        return _ap.build_context(thread_id, ids, question=question)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[attachment] 构建附件上下文失败（忽略附件内容）| error=%s: %s",
                       type(exc).__name__, exc)
        return {"text": "", "events": [], "items": [], "missing": ids, "chars": 0}


def _scan_tool_output(
    name: str,
    output_raw: Any,
    artifact_paths: list[Path],
) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
    """解析一次工具输出，收集产物路径与 metrics。

    Returns:
        ``(输出预览, metrics 或 None, 解析出的 JSON dict 或 None)``

    产物捕获有两条互补通道：
      ① 工具输出的 JSON 契约键 ``md`` / ``final_md`` / ``pdf`` / ``html`` / ``markdown``；
      ② ``execute``/``bash`` 等通用 shell 工具的纯文本输出中出现的白名单目录内真实文件。

    契约键为什么这么多：不同工具/技能库的字段命名并不统一，
    ``finalize_report`` 返回 ``md``+``html``，``cc_report.finalize()`` 返回 ``markdown``，
    旧工具沿用 ``final_md``/``pdf``。只认其中几个就会让另一批工具的产物静默丢失。
    """
    output_raw = normalize_tool_output(output_raw)
    output_preview = str(output_raw)[:200].replace("\n", " ")
    parsed = parse_tool_output(output_raw)
    metrics: dict[str, Any] | None = None

    if isinstance(parsed, dict):
        for key in ("md", "final_md", "pdf", "html", "markdown"):
            path = resolve_tool_output_path(parsed.get(key))
            if path is not None:
                artifact_paths.append(path)
        if isinstance(parsed.get("metrics"), dict):
            metrics = parsed["metrics"]
    elif isinstance(output_raw, str):
        logger.debug("[tool] 输出未解析为 JSON | tool=%s preview=%s", name, output_preview)

    # ② 文本扫描兜底（png/csv 等非契约产物）
    if isinstance(output_raw, str) and name in _TEXT_SCAN_TOOLS:
        scanned = extract_report_file_paths(output_raw)
        if scanned:
            artifact_paths.extend(scanned)

    return output_preview, metrics, parsed


def _subagent_desc(name: str) -> str:
    """子 Agent 的中文进度文案（来自 subagents.SUBAGENT_LABELS）。"""
    return SUBAGENT_LABELS.get(name, f"正在调用子Agent「{name}」...")


def _tool_desc(name: str) -> str:
    """工具的中文进度文案（来自 tools.server_tools.TOOL_LABELS）。"""
    return TOOL_LABELS.get(name, f"正在执行 {name}...")


def _archive(
    thread_id: str,
    role: str,
    content: str,
    metadata: dict[str, Any],
    tag: str,
) -> None:
    """写对话归档（失败只告警，绝不影响主流程）。"""
    try:
        archive_save_message(
            conversation_id=thread_id,
            message_id=str(uuid.uuid4()),
            role=role,
            content=content,
            metadata=metadata,
            user_id=_USER_ID,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("[%s] 对话归档失败（不影响主流程）| thread_id=%s role=%s error=%s",
                       tag, thread_id, role, e)


# ============================================================
# POST /chat —— 一次性返回
# ============================================================

@router.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, request: Request):
    """处理用户对话请求（非流式，等 Agent 跑完一次性返回）。

    流程：
    0. 若带 history，主 Agent 先调 query-rewriter 子 Agent 做多轮改写
    1. 主 Agent 依据技能描述匹配意图，按需 ``task`` 派发子 Agent
    2. 子 Agent 调工具/技能（取数、统计、能力指数、控制图、报告…）
    3. 汇总为一段结论返回；``intent`` 字段由关键词预判填充，仅供参考

    注意：本接口**不产生 SSE**，过程信息在 ``debug_events`` / ``subagent_outputs`` 中。
    需要实时进度请用 ``POST /chat/stream``。
    """
    t_start = time.time()
    thread_id = req.conversation_id or req.thread_id or str(uuid.uuid4())
    logger.info("[chat] 收到请求 | thread_id=%s query=%s history_len=%s",
                thread_id, req.query[:80], len(req.history) if req.history else 0)

    # ── 处理上传附件：暂存区 → 会话目录（data/uploads/{thread_id}/）──
    attachment_metas = resolve_request_attachments(req.attachments, thread_id, _USER_ID)
    attachment_ctx = _attachment_context(thread_id, attachment_metas, req.query)

    # ── 请求级 token 用量追踪（TokenUsageMiddleware 自动累加，含全部子Agent）──
    _usage_ctx = start_request_tracking(
        endpoint="/chat",
        model=_rt.resolve("LLM_MODEL", LLM_MODEL),
        thread_id=thread_id,
        intent=detect_intent(req.query),
    )

    config = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": 9999,
    }

    try:
        input_messages = _build_input_messages(
            req, thread_id, attachment_metas, "chat", attachment_ctx)

        logger.info("[chat] 调用 agent.astream_events | thread_id=%s total_messages=%d",
                    thread_id, len(input_messages))
        t_agent = time.monotonic()
        llm_call_count = 0
        tool_call_count = 0
        token_count = 0
        tool_call_names: list[str] = []
        event_summaries: list[dict[str, Any]] = []
        artifact_paths: list[Path] = []
        metrics: dict[str, Any] | None = None
        base_url = get_public_base_url(request)
        active_subagent: str | None = None
        subagent_outputs: dict[str, str] = {}
        _subagent_text_buf: str = ""
        runtime_observations: list[Any] = []
        tool_inputs: dict[str, dict[str, Any]] = {}

        async for event in _agent().astream_events(
            {"messages": input_messages}, config=config, version="v2",
        ):
            kind = event.get("event", "")
            name = event.get("name", "")
            event_data = event.get("data", {})

            # ── LLM 调用开始 ──
            if kind == "on_chat_model_start":
                llm_call_count += 1
                logger.info("[chat] LLM #%d 开始推理 | thread_id=%s subagent=%s",
                            llm_call_count, thread_id, active_subagent)
                event_summaries.append({"event": kind, "name": name, "phase": "start",
                                        "subagent": active_subagent, "timestamp": time.time()})

            # ── LLM 调用结束 ──
            elif kind == "on_chat_model_end":
                output = event_data.get("output", None)
                content_preview = ""
                tool_call_list: list[str] = []
                if output and getattr(output, "content", None):
                    content_preview = str(output.content)[:200].replace("\n", " ")
                if output and getattr(output, "tool_calls", None):
                    tool_call_list = [tc.get("name", "?")
                                      for tc in output.tool_calls if isinstance(tc, dict)]
                    tool_call_names.extend(tool_call_list)
                logger.info("[chat] LLM #%d 推理完成 | thread_id=%s tool_calls=%s output=%s",
                            llm_call_count, thread_id, tool_call_list, content_preview)
                event_summaries.append({
                    "event": kind, "name": name, "phase": "end",
                    "subagent": active_subagent,
                    "tool_calls": tool_call_list,
                    "output_preview": content_preview,
                    "timestamp": time.time(),
                })

            # ── 工具调用开始 ──
            elif kind == "on_tool_start":
                tool_call_count += 1
                tool_input_raw = event_data.get("input", {})
                if isinstance(tool_input_raw, dict):
                    tool_inputs[str(event.get("run_id") or "")] = tool_input_raw
                tool_input = str(tool_input_raw)[:200]
                logger.info("[chat] 工具 #%d 开始 | thread_id=%s tool=%s input=%s",
                            tool_call_count, thread_id, name, tool_input)
                tool_call_names.append(name)
                _usage_ctx.note_tool_start(event.get("run_id"), name)
                event_summaries.append({"event": kind, "name": name,
                                        "input_preview": tool_input, "timestamp": time.time()})

                # ── task 工具 = 子 Agent 启动 ──
                if name == "task" and isinstance(tool_input_raw, dict):
                    subagent_name = tool_input_raw.get("subagent_type", "")
                    if subagent_name:
                        active_subagent = subagent_name
                        _subagent_text_buf = ""
                        logger.info("[chat] subagent_start | thread_id=%s subagent=%s",
                                    thread_id, subagent_name)
                        event_summaries.append({"event": "subagent_start", "name": subagent_name,
                                                "timestamp": time.time()})

            # ── 工具调用结束 ──
            elif kind == "on_tool_end":
                output_preview, tool_metrics, parsed = _scan_tool_output(
                    name, event_data.get("output", ""), artifact_paths)
                if tool_metrics is not None:
                    metrics = tool_metrics
                runtime_observations.append(
                    observe_tool_result(
                        name,
                        event_data.get("output", ""),
                        parsed,
                        tool_inputs.get(str(event.get("run_id") or "")),
                    )
                )
                _usage_ctx.note_tool_end(event.get("run_id"), name)
                logger.info("[chat] 工具 #%d 完成 | thread_id=%s tool=%s output=%s",
                            tool_call_count, thread_id, name, output_preview)
                event_summaries.append({"event": kind, "name": name,
                                        "output_preview": output_preview,
                                        "timestamp": time.time()})

                # ── task 工具结束 = 子 Agent 完成 ──
                if name == "task" and active_subagent:
                    subagent_name = active_subagent
                    subagent_text = _subagent_text_buf.strip()
                    if subagent_text:
                        subagent_outputs[subagent_name] = subagent_text
                    runtime_observations.append(
                        observe_subagent_result(subagent_name, subagent_text)
                    )
                    logger.info("[chat] subagent_end | thread_id=%s subagent=%s output_len=%d",
                                thread_id, subagent_name, len(subagent_text))
                    event_summaries.append({"event": "subagent_end", "name": subagent_name,
                                            "output_len": len(subagent_text),
                                            "timestamp": time.time()})
                    active_subagent = None
                    _subagent_text_buf = ""

            # ── 链/子图 开始结束（仅排障，不下发） ──
            elif kind in ("on_chain_start", "on_chain_end"):
                event_summaries.append({"event": kind, "name": name, "timestamp": time.time()})

            # ── 流式 token（此处只用于累积子 Agent 文本） ──
            elif kind == "on_chat_model_stream":
                chunk = event_data.get("chunk", None)
                if chunk:
                    reasoning_text = ""
                    if getattr(chunk, "additional_kwargs", None):
                        reasoning_text = str(chunk.additional_kwargs.get("reasoning_content", ""))
                    elif hasattr(chunk, "reasoning_content"):
                        reasoning_text = str(chunk.reasoning_content or "")
                    if reasoning_text:
                        _subagent_text_buf += reasoning_text
                    if getattr(chunk, "content", None):
                        token_count += 1
                        _subagent_text_buf += str(chunk.content)

        agent_elapsed = time.monotonic() - t_agent
        logger.info("[chat] agent 事件流完成 | thread_id=%s elapsed=%.2fs llm_calls=%d "
                    "tool_calls=%d tokens=%d",
                    thread_id, agent_elapsed, llm_call_count, tool_call_count, token_count)

        # ── 再次 ainvoke 取最终消息状态（astream_events 不直接返回 messages）──
        result_state = await _agent().ainvoke({"messages": []}, config=config)
        result = result_state if isinstance(result_state, dict) else {}
        messages = result.get("messages", [])
        answer = ""
        for msg in reversed(messages):
            if isinstance(msg, AIMessage) and msg.content:
                answer = msg.content
                break
        if not answer:
            logger.warning("[chat] 未提取到有效回复 | thread_id=%s", thread_id)
            answer = "抱歉，处理过程中未能生成有效回复，请稍后重试。"

        # ── 结论状态（运行时候诊断）+ 最终回答清理 ──
        conclusion_status = summarize_conclusion(runtime_observations, answer=answer)
        answer = clean_answer(answer)
        logger.info("[chat] 结论状态 | thread_id=%s status=%s codes=%s",
                    thread_id, conclusion_status.get("status"),
                    conclusion_status.get("trigger_codes"))

        elapsed_ms = (time.time() - t_start) * 1000
        tool_calls = list(dict.fromkeys(tool_call_names))

        # ── 收集本轮结构化产物清单（会话目录时间窗 + 工具输出捕获）──
        try:
            artifacts = collect_artifacts(thread_id, base_url, t_start, artifact_paths)
        except Exception as art_err:  # noqa: BLE001
            logger.warning("[chat] 产物清单收集失败 | thread_id=%s error=%s", thread_id, art_err)
            artifacts = []

        # ── 用量收尾：快照 → 落库（明细 + 日聚合）→ 人效价值 ──
        token_usage = await _finalize_usage_tracking(
            _usage_ctx, status="ok", elapsed_ms=elapsed_ms, thread_id=thread_id,
            intent=detect_intent(req.query),
        )

        # ── 对话归档：用户问题 + AI 回复 ──
        user_meta: dict[str, Any] = {"type": "chat", "elapsed_ms": None}
        archived_atts = attachment_ctx.get("items") or attachment_metas
        if archived_atts:
            user_meta["attachments"] = archived_atts
        _archive(thread_id, "user", req.query, user_meta, "chat")

        assistant_meta: dict[str, Any] = {
            "type": "chat",
            "elapsed_ms": round(elapsed_ms, 2),
            "tool_calls": tool_calls,
            "llm_call_count": llm_call_count,
        }
        if token_usage:
            assistant_meta["token_usage"] = token_usage
        if (token_usage or {}).get("efficiency"):
            assistant_meta["efficiency"] = token_usage["efficiency"]
        if artifacts:
            assistant_meta["artifacts"] = artifacts
        assistant_meta["conclusion_status"] = conclusion_status
        _archive(thread_id, "assistant", answer, assistant_meta, "chat")

        logger.info("[chat] 请求完成 | thread_id=%s elapsed=%.0fms answer_len=%d "
                    "llm_calls=%d tool_calls=%d event_count=%d tokens=%s",
                    thread_id, elapsed_ms, len(answer), llm_call_count, tool_call_count,
                    len(event_summaries),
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
            conclusion_status=conclusion_status,
            token_usage=token_usage,
            efficiency=(token_usage or {}).get("efficiency"),
        )

    except Exception as e:  # noqa: BLE001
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
            detail={"error": str(e), "elapsed_ms": round(elapsed_ms, 2),
                    "thread_id": thread_id},
        )


# ============================================================
# POST /chat/stream —— SSE 流式返回
# ============================================================

@router.post("/chat/stream")
async def chat_stream(req: ChatRequest, request: Request):
    """流式对话接口（Server-Sent Events）。

    以 SSE 逐步返回 Agent 的处理过程与最终回复。事件类型见模块文档。

    实现要点：
      * 所有进度事件的 ``elapsed_ms`` 都是**相对本次请求开始**的毫秒数；
      * ``tool_seq`` 是本次请求内工具调用的序号（从 1 开始）；
      * 子 Agent 的正文通过 ``subagent_thinking`` 实时推送（单次上限 3 KB），
        完整文本在 ``subagent_end`` 的 ``output_length`` 中给出长度、归档里存全文；
      * ``token`` 事件同时包含主 Agent 与子 Agent 的输出，前端需按
        ``subagent_name`` 是否存在来区分归属。
    """
    thread_id = req.conversation_id or req.thread_id or str(uuid.uuid4())
    logger.info("[chat/stream] 收到流式请求 | thread_id=%s query=%s",
                thread_id, req.query[:80])

    attachment_metas = resolve_request_attachments(req.attachments, thread_id, _USER_ID)
    attachment_ctx = _attachment_context(thread_id, attachment_metas, req.query)
    intent = detect_intent(req.query)

    config = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": 9999,
    }

    async def event_generator():
        # ── 请求级 token 用量追踪：必须在 agent 调用前绑定 ContextVar，
        #    LangGraph 内部 Task 拷贝上下文时才能带上（含全部子Agent 调用）──
        _usage_ctx = start_request_tracking(
            endpoint="/chat/stream",
            model=_rt.resolve("LLM_MODEL", LLM_MODEL),
            thread_id=thread_id,
            intent=intent,
        )
        t_start = time.time()
        llm_call_count = 0
        tool_call_count = 0
        token_count = 0
        tool_call_names: list[str] = []
        event_summaries: list[dict[str, Any]] = []
        artifact_paths: list[Path] = []
        metrics: dict[str, Any] | None = None
        assembled_text = ""
        last_main_final_content = ""
        base_url = get_public_base_url(request)

        # ── 进度状态 ──
        current_phase: str = "init"  # init / thinking / tooling / generating / done
        tool_seq: int = 0
        active_subagent: str | None = None
        subagent_outputs: dict[str, str] = {}
        _subagent_text_buf: str = ""
        runtime_observations: list[Any] = []
        tool_inputs: dict[str, dict[str, Any]] = {}

        def _elapsed() -> float:
            return round((time.time() - t_start) * 1000, 1)

        def _emit_log(message: str, level: str = "info",
                      extra: dict | None = None) -> str:
            """同时写服务端日志 + 推送 ``type=log`` 进度日志事件，返回 SSE data 行。"""
            log_fn = {
                "info": logger.info,
                "warning": logger.warning,
                "error": logger.error,
                "debug": logger.debug,
            }.get(level, logger.info)
            log_fn("[chat/stream] %s", message)
            data: dict[str, Any] = {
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

        def _emit_status(status: str, phase: str = "",
                         extra: dict | None = None) -> str:
            """推送 ``type=status`` 人类可读状态（前端可直接展示为进度条文案）。"""
            data: dict[str, Any] = {
                "type": "status",
                "status": status,
                "elapsed_ms": _elapsed(),
                "phase": phase,
                "thread_id": thread_id,
            }
            if extra:
                data.update(extra)
            return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

        def _emit(payload: dict[str, Any]) -> str:
            """推送任意业务事件。"""
            return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

        try:
            # ── 初始状态 ──
            yield _emit_status("正在接收请求，准备分析...", phase="init")

            # ── 附件解析结果（先于一切 LLM 事件，前端据此渲染附件气泡）──
            for ev in (attachment_ctx or {}).get("events") or []:
                payload = dict(ev)
                payload.update({
                    "thread_id": thread_id,
                    "elapsed_ms": _elapsed(),
                    "timestamp": time.time(),
                })
                yield _emit(payload)
            if attachment_ctx and attachment_ctx.get("missing"):
                yield _emit_log(
                    "部分附件未找到或不属于本会话，已忽略：" + "、".join(attachment_ctx["missing"]),
                    level="warning",
                )
            if attachment_ctx and attachment_ctx.get("chars"):
                yield _emit_log(
                    f"已注入附件解析内容 | chars={attachment_ctx['chars']}",
                    extra={"attachment_chars": attachment_ctx["chars"]},
                )

            input_messages = _build_input_messages(
                req, thread_id, attachment_metas, "chat/stream", attachment_ctx)
            yield _emit_log(
                f"开始 agent 事件流 | thread_id={thread_id} total_messages={len(input_messages)}",
                extra={"total_messages": len(input_messages)},
            )

            # ── 用户消息先归档（即使后续失败也能在历史中看到提问）──
            user_meta: dict[str, Any] = {"type": "chat_stream", "elapsed_ms": None}
            archived_atts = (attachment_ctx or {}).get("items") or attachment_metas
            if archived_atts:
                user_meta["attachments"] = archived_atts
            _archive(thread_id, "user", req.query, user_meta, "chat/stream")

            async for event in _agent().astream_events(
                {"messages": input_messages}, config=config, version="v2",
            ):
                event_type = event.get("event", "")
                event_name = event.get("name", "")
                event_data = event.get("data", {})

                # ══════════ LLM 开始 ══════════
                if event_type == "on_chat_model_start":
                    llm_call_count += 1
                    current_phase = "thinking"
                    yield _emit_log(
                        f"LLM 开始推理 | call={llm_call_count} subagent={active_subagent}",
                        extra={"llm_call": llm_call_count,
                               "subagent_name": active_subagent},
                    )
                    event_summaries.append({"event": event_type, "name": event_name,
                                            "phase": "start", "subagent": active_subagent,
                                            "timestamp": time.time()})
                    payload: dict[str, Any] = {
                        "type": "llm_start",
                        "thread_id": thread_id,
                        "elapsed_ms": _elapsed(),
                        "timestamp": time.time(),
                    }
                    if active_subagent:
                        payload["subagent_name"] = active_subagent
                    yield _emit(payload)

                    if active_subagent:
                        yield _emit_status(
                            f"子Agent「{active_subagent}」正在分析...（第 {llm_call_count} 次推理）",
                            phase="subagent_thinking",
                            extra={"llm_call": llm_call_count,
                                   "subagent_name": active_subagent},
                        )
                    else:
                        yield _emit_status(
                            f"LLM 正在分析问题...（第 {llm_call_count} 次推理）",
                            phase="thinking",
                            extra={"llm_call": llm_call_count},
                        )

                # ══════════ LLM 结束 ══════════
                elif event_type == "on_chat_model_end":
                    llm_output = event_data.get("output", None)
                    llm_content = ""
                    llm_tool_calls: list[str] = []
                    if llm_output and getattr(llm_output, "content", None):
                        llm_content = str(llm_output.content)
                    if llm_output and getattr(llm_output, "tool_calls", None):
                        llm_tool_calls = [tc.get("name", "?")
                                          for tc in llm_output.tool_calls if isinstance(tc, dict)]
                    # 主 Agent 的最终消息 = 没有工具调用的那次 LLM 输出；
                    # 用它作为 full_text/归档/补充段提取的权威文本，避免中间话术与子 Agent 正文混入。
                    if not active_subagent and llm_content and not llm_tool_calls:
                        last_main_final_content = str(llm_content)

                    logger.info("[chat/stream] llm_end | thread_id=%s call=%d subagent=%s "
                                "content_len=%d tool_calls=%s",
                                thread_id, llm_call_count, active_subagent,
                                len(llm_content), llm_tool_calls)
                    event_summaries.append({"event": event_type, "name": event_name,
                                            "phase": "end", "subagent": active_subagent,
                                            "content_len": len(llm_content),
                                            "tool_calls": llm_tool_calls,
                                            "timestamp": time.time()})
                    yield _emit_log(
                        f"LLM 推理完成 | call={llm_call_count} subagent={active_subagent} "
                        f"content_len={len(llm_content)} tool_calls={llm_tool_calls}",
                        extra={"llm_call": llm_call_count,
                               "subagent_name": active_subagent,
                               "content_len": len(llm_content),
                               "tool_calls": llm_tool_calls},
                    )

                    # ── 子 Agent 的完整响应：实时回推 + 累积缓冲 ──
                    if active_subagent and llm_content:
                        emit_content = llm_content.strip()
                        if len(emit_content) > _SUBAGENT_THINKING_LIMIT:
                            emit_content = (emit_content[:_SUBAGENT_THINKING_LIMIT]
                                            + "\n\n...(输出过长已截断，完整内容见后文)")
                        _subagent_text_buf += llm_content
                        yield _emit({
                            "type": "subagent_thinking",
                            "subagent_name": active_subagent,
                            "content": emit_content,
                            "content_length": len(llm_content),
                            "llm_call": llm_call_count,
                            "elapsed_ms": _elapsed(),
                            "timestamp": time.time(),
                        })

                    payload = {
                        "type": "llm_end",
                        "thread_id": thread_id,
                        "elapsed_ms": _elapsed(),
                        "timestamp": time.time(),
                    }
                    if active_subagent:
                        payload["subagent_name"] = active_subagent
                    yield _emit(payload)

                # ══════════ 工具开始 ══════════
                elif event_type == "on_tool_start":
                    tool_call_count += 1
                    tool_seq += 1
                    current_phase = "tooling"
                    tool_input_raw = event_data.get("input", {})
                    if isinstance(tool_input_raw, dict):
                        tool_inputs[str(event.get("run_id") or "")] = tool_input_raw
                    tool_input_preview: Any = None
                    if isinstance(tool_input_raw, dict):
                        tool_input_preview = {}
                        for k, v in tool_input_raw.items():
                            sv = str(v)
                            tool_input_preview[k] = sv[:200] + "..." if len(sv) > 200 else sv
                    elif isinstance(tool_input_raw, str):
                        tool_input_preview = tool_input_raw[:200]

                    logger.info("[chat/stream] tool_start | thread_id=%s tool=%s seq=%d input=%s",
                                thread_id, event_name, tool_seq,
                                str(tool_input_preview)[:100])
                    tool_call_names.append(event_name)
                    _usage_ctx.note_tool_start(event.get("run_id"), event_name)
                    event_summaries.append({"event": event_type, "name": event_name,
                                            "timestamp": time.time()})
                    yield _emit_log(
                        f"工具开始 | tool={event_name} seq={tool_seq} "
                        f"input={str(tool_input_preview)[:100]}",
                        extra={"tool_name": event_name, "tool_seq": tool_seq},
                    )
                    yield _emit({
                        "type": "tool_start",
                        "tool_name": event_name,
                        "tool_seq": tool_seq,
                        "tool_input": tool_input_preview,
                        "elapsed_ms": _elapsed(),
                        "timestamp": time.time(),
                    })

                    # ── task 工具 = 子 Agent 启动 ──
                    if event_name == "task" and isinstance(tool_input_raw, dict):
                        subagent_name = tool_input_raw.get("subagent_type", "")
                        if subagent_name:
                            active_subagent = subagent_name
                            _subagent_text_buf = ""
                            logger.info("[chat/stream] subagent_start | thread_id=%s subagent=%s",
                                        thread_id, subagent_name)
                            event_summaries.append({"event": "subagent_start",
                                                    "name": subagent_name,
                                                    "timestamp": time.time()})
                            yield _emit_log(
                                f"子Agent 启动 | subagent={subagent_name}",
                                extra={"subagent_name": subagent_name},
                            )
                            yield _emit({
                                "type": "subagent_start",
                                "subagent_name": subagent_name,
                                "elapsed_ms": _elapsed(),
                                "timestamp": time.time(),
                            })
                            yield _emit_status(
                                f"步骤 {tool_seq}：{_subagent_desc(subagent_name)}",
                                phase="subagent",
                                extra={"tool_name": "task",
                                       "subagent_name": subagent_name,
                                       "tool_seq": tool_seq},
                            )
                    else:
                        yield _emit_status(
                            f"步骤 {tool_seq}：{_tool_desc(event_name)}",
                            phase="tooling",
                            extra={"tool_name": event_name, "tool_seq": tool_seq,
                                   "tool_input": tool_input_preview},
                        )

                # ══════════ 工具结束 ══════════
                elif event_type == "on_tool_end":
                    output_preview, tool_metrics, parsed = _scan_tool_output(
                        event_name, event_data.get("output", ""), artifact_paths)
                    if tool_metrics is not None:
                        metrics = tool_metrics
                    runtime_observations.append(
                        observe_tool_result(
                            event_name,
                            event_data.get("output", ""),
                            parsed,
                            tool_inputs.get(str(event.get("run_id") or "")),
                        )
                    )
                    _usage_ctx.note_tool_end(event.get("run_id"), event_name)
                    logger.info("[chat/stream] tool_end | thread_id=%s tool=%s output=%s",
                                thread_id, event_name, output_preview)
                    yield _emit_log(
                        f"工具完成 | tool={event_name} output={output_preview}",
                        extra={"tool_name": event_name},
                    )
                    event_summaries.append({"event": event_type, "name": event_name,
                                            "output_preview": output_preview,
                                            "timestamp": time.time()})
                    tool_elapsed = _elapsed()

                    # ── task 工具结束 = 子 Agent 完成 ──
                    if event_name == "task" and active_subagent:
                        subagent_name = active_subagent
                        subagent_text = _subagent_text_buf.strip()
                        if subagent_text:
                            subagent_outputs[subagent_name] = subagent_text
                        logger.info("[chat/stream] subagent_end | thread_id=%s subagent=%s "
                                    "output_len=%d",
                                    thread_id, subagent_name, len(subagent_text))
                        event_summaries.append({"event": "subagent_end", "name": subagent_name,
                                                "output_len": len(subagent_text),
                                                "timestamp": time.time()})
                        yield _emit_log(
                            f"子Agent 完成 | subagent={subagent_name} "
                            f"output_len={len(subagent_text)}",
                            extra={"subagent_name": subagent_name,
                                   "output_len": len(subagent_text)},
                        )
                        yield _emit({
                            "type": "subagent_end",
                            "subagent_name": subagent_name,
                            "output": subagent_text[:_SUBAGENT_EMIT_LIMIT],
                            "output_length": len(subagent_text),
                            "elapsed_ms": tool_elapsed,
                            "timestamp": time.time(),
                        })
                        yield _emit_status(
                            f"子Agent「{subagent_name}」分析完成",
                            phase="subagent_done",
                            extra={"subagent_name": subagent_name,
                                   "output_length": len(subagent_text)},
                        )
                        active_subagent = None
                        _subagent_text_buf = ""

                    yield _emit({
                        "type": "tool_end",
                        "tool_name": event_name,
                        "output": output_preview,
                        "elapsed_ms": tool_elapsed,
                        "timestamp": time.time(),
                    })
                    if event_name != "task":
                        yield _emit_status(
                            f"工具 {event_name} 执行完成（总耗时 {tool_elapsed:.0f}ms），"
                            f"正在汇总结果...",
                            phase="tooling_done",
                            extra={"tool_name": event_name,
                                   "tool_elapsed_ms": tool_elapsed},
                        )

                # ══════════ 链/子图（仅服务端留痕，不下发） ══════════
                elif event_type in ("on_chain_start", "on_chain_end"):
                    event_summaries.append({"event": event_type, "name": event_name,
                                            "timestamp": time.time()})

                # ══════════ 流式 token ══════════
                elif event_type == "on_chat_model_stream":
                    chunk = event_data.get("chunk", None)
                    if not chunk:
                        continue

                    # ── 推理过程（DeepSeek thinking；本项目已关闭，保留兼容）──
                    reasoning_text = ""
                    if getattr(chunk, "additional_kwargs", None):
                        reasoning_text = str(
                            chunk.additional_kwargs.get("reasoning_content", ""))
                    elif hasattr(chunk, "reasoning_content"):
                        reasoning_text = str(chunk.reasoning_content or "")
                    if reasoning_text:
                        token_count += 1
                        if active_subagent:
                            _subagent_text_buf += reasoning_text
                        event_summaries.append({"event": "reasoning_token",
                                                "token_length": len(reasoning_text),
                                                "subagent": active_subagent,
                                                "timestamp": time.time()})
                        reasoning_payload: dict[str, Any] = {
                            "type": "reasoning",
                            "content": reasoning_text,
                            "elapsed_ms": _elapsed(),
                            "timestamp": time.time(),
                        }
                        if active_subagent:
                            reasoning_payload["subagent_name"] = active_subagent
                        yield _emit(reasoning_payload)

                    # ── 正文 token ──
                    if getattr(chunk, "content", None):
                        if token_count == 0:
                            current_phase = "generating"
                            yield _emit_status("正在生成分析结论...", phase="generating")
                        token_count += 1
                        token_text = str(chunk.content)
                        # 主 Agent 正文与子 Agent 正文分开累积：
                        # assembled_text 只保留主 Agent，避免 full_text/补充段取错来源。
                        if active_subagent:
                            _subagent_text_buf += token_text
                        else:
                            assembled_text += token_text
                        event_summaries.append({"event": event_type,
                                                "token_length": len(token_text),
                                                "subagent": active_subagent,
                                                "timestamp": time.time()})
                        token_payload: dict[str, Any] = {
                            "type": "token",
                            "content": chunk.content,
                            "elapsed_ms": _elapsed(),
                            "timestamp": time.time(),
                        }
                        if active_subagent:
                            token_payload["subagent_name"] = active_subagent
                        yield _emit(token_payload)

            elapsed_ms = (time.time() - t_start) * 1000
            logger.info("[chat/stream] 流式完成 | thread_id=%s elapsed=%.0fms tokens=%d "
                        "llm_calls=%d tool_calls=%d events=%d",
                        thread_id, elapsed_ms, token_count, llm_call_count,
                        tool_call_count, len(event_summaries))

            current_phase = "done"
            yield _emit_log(
                f"流式完成 | elapsed={elapsed_ms:.0f}ms tokens={token_count} "
                f"llm_calls={llm_call_count} tool_calls={tool_call_count} "
                f"events={len(event_summaries)}",
                extra={"token_count": token_count,
                       "llm_call_count": llm_call_count,
                       "tool_call_count": tool_call_count,
                       "event_count": len(event_summaries)},
            )

            # ── 完整文本（主 Agent 最终回答，不含子 Agent / 推理正文）──
            final_answer = (last_main_final_content or assembled_text).strip()
            if not final_answer:
                logger.warning("[chat/stream] 未提取到主 Agent 有效回复 | thread_id=%s",
                               thread_id)
                final_answer = "抱歉，处理过程中未能生成有效回复，请稍后重试。"

            # ── 结论状态（运行时诊断）+ 最终回答清理 ──
            conclusion_status = summarize_conclusion(
                runtime_observations, answer=final_answer)
            final_answer = clean_answer(final_answer)
            logger.info("[chat/stream] 结论状态 | thread_id=%s status=%s codes=%s",
                        thread_id, conclusion_status.get("status"),
                        conclusion_status.get("trigger_codes"))

            yield _emit({"type": "full_text", "text": final_answer})

            # ── 用量收尾：快照 → 落库（明细 + 日聚合）→ 人效价值 ──
            token_usage = await _finalize_usage_tracking(
                _usage_ctx, status="ok", elapsed_ms=elapsed_ms,
                thread_id=thread_id, intent=intent,
            )
            stream_efficiency = (token_usage or {}).get("efficiency")

            # ── 产物清单 ──
            try:
                artifacts = collect_artifacts(thread_id, base_url, t_start, artifact_paths)
            except Exception as art_err:  # noqa: BLE001
                logger.warning("[chat/stream] 产物清单收集失败 | thread_id=%s error=%s",
                               thread_id, art_err)
                artifacts = []

            # ── AI 回复归档 ──
            if final_answer:
                assistant_meta: dict[str, Any] = {
                    "type": "chat_stream",
                    "elapsed_ms": round(elapsed_ms, 2),
                    "tool_calls": list(dict.fromkeys(tool_call_names)),
                    "llm_call_count": llm_call_count,
                }
                if token_usage:
                    assistant_meta["token_usage"] = token_usage
                if stream_efficiency:
                    assistant_meta["efficiency"] = stream_efficiency
                if artifacts:
                    assistant_meta["artifacts"] = artifacts
                assistant_meta["conclusion_status"] = conclusion_status
                _archive(thread_id, "assistant", final_answer, assistant_meta, "chat/stream")

            done_payload: dict[str, Any] = {
                "type": "done",
                "elapsed_ms": round(elapsed_ms, 2),
                "thread_id": thread_id,
                "intent": intent,
                "llm_call_count": llm_call_count,
                "tool_call_count": tool_call_count,
                "tool_calls": list(dict.fromkeys(tool_call_names)),
                "event_count": len(event_summaries),
                "metrics": metrics,
                "subagent_outputs": subagent_outputs,
                "conclusion_status": conclusion_status,
            }
            if token_usage:
                done_payload["token_usage"] = token_usage
            if stream_efficiency:
                done_payload["efficiency"] = stream_efficiency
            if artifacts:
                done_payload["artifacts"] = artifacts
            yield _emit(done_payload)

        except Exception as e:  # noqa: BLE001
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
            yield _emit({"type": "error", "error": str(e), "thread_id": thread_id})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
