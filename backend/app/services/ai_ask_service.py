"""智能问数编排。

一次问数 = 卡片装配 → 表召回 → 规划（LLM 非流式）→ 执行 → 叙述（LLM 流式）。

为什么是两次 LLM 调用而不是一次：

* **规划**必须看到表结构和指标口径，但**看不到数据**，所以只能非流式（要解析 JSON）；
* **叙述**必须看到真实数据行，否则模型一定编数字，但这时 SQL 已经跑完，
  可以放心地流式吐字。

两个阶段之间是系统自己的代码（查报表 / 跑 SQL），不经过模型，
所以即使模型胡说，返回的数字也一定是数据库里的。
"""

from __future__ import annotations

import datetime as dt
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Mapping

from app.ai.card_assembler import CardAssembler
from app.ai.prompt import (
    build_static_system,
    narrator_messages,
    planner_messages,
)
from app.ai.router import SchemaRouter
from app.ai.schema_card import SchemaCard
from app.core.context import RequestContext, get_ctx, reset_ctx, set_ctx
from app.core.errors import AppError, ErrorCode
from app.services.base import BaseService
from app.services.llm_client import LlmClient
from app.services.report_query import ReportQueryService
from app.services.reports import catalog as report_catalog
from app.services.reports import get_builder

#: 问题长度上限（防止有人拿长文攻击提示词预算）
MAX_QUESTION_CHARS = 500

#: 展示给前端的最大行数
MAX_DISPLAY_ROWS = 200

#: 单次问数的最长耗时（秒），超时由上层取消
MAX_SECONDS = 60

#: 结果状态
STATUS_OK = "OK"
STATUS_EMPTY = "NO_DATA"
STATUS_UNSUPPORTED = "UNSUPPORTED"
STATUS_ERROR = "ERROR"


@dataclass
class AskOutcome:
    """非流式问数的完整结果。"""

    query_id: str
    question: str
    status: str = STATUS_OK
    plan: dict[str, Any] = field(default_factory=dict)
    columns: list[dict[str, Any]] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    totals: dict[str, Any] = field(default_factory=dict)
    summary: Any = None
    narrative: str = ""
    card_version: str = ""
    scope_key: str = ""
    tables: tuple[str, ...] = ()
    model: str = ""
    elapsed_ms: int = 0
    token_in: int = 0
    token_out: int = 0
    hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "queryId": self.query_id,
            "question": self.question,
            "status": self.status,
            "plan": self.plan,
            "columns": self.columns,
            "rows": self.rows,
            "list": self.rows,
            "rowCount": self.row_count,
            "truncated": self.truncated,
            "totals": self.totals,
            "summary": self.summary,
            "narrative": self.narrative,
            "cardVersion": self.card_version,
            "scopeKey": self.scope_key,
            "tables": list(self.tables),
            "model": self.model,
            "elapsedMs": self.elapsed_ms,
            "tokenIn": self.token_in,
            "tokenOut": self.token_out,
            "hint": self.hint,
        }


def _clean_question(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        raise AppError(
            ErrorCode.VALIDATION,
            "请输入要问的问题",
            detail={"field": "question"},
            errors=[{"field": "question", "message": "请输入要问的问题"}],
        )
    if len(text) > MAX_QUESTION_CHARS:
        raise AppError(
            ErrorCode.VALIDATION,
            f"问题太长了，请控制在 {MAX_QUESTION_CHARS} 字以内",
            detail={"field": "question", "max": MAX_QUESTION_CHARS},
        )
    return text


class AiAskService(BaseService):
    """智能问数服务。"""

    def __init__(self, session, *, llm: LlmClient | None = None) -> None:
        super().__init__(session)
        self.llm = llm or LlmClient(session)

    # ------------------------------------------------------------------ 卡片
    async def card(self) -> SchemaCard:
        return await CardAssembler(self.session).assemble(self.tenant_id)

    async def schema(self) -> dict[str, Any]:
        card = await self.card()
        if not card.version:
            raise AppError(
                ErrorCode.FEATURE_DISABLED,
                "智能问数尚未初始化：服务端缺少 schema 卡片",
                detail={"hint": "请运维执行 python -m tools.build_schema_card"},
            )
        data = card.describe()
        data["reports"] = report_catalog()
        data["suggestions"] = self.suggestions_for(card)
        return data

    # ------------------------------------------------------------------ 建议
    @staticmethod
    def suggestions_for(card: SchemaCard) -> list[str]:
        """非 LLM 的推荐问句：有自定义字段就顺带展示出来。"""
        base = [
            "本月产量是多少？",
            "最近 30 天良率怎么样？",
            "哪个不良项最多？",
            "现在有多少在制品？",
            "哪些工单快要延期了？",
            "上个月每个员工的计件工资是多少？",
        ]
        extra: list[str] = []
        for table in card.tables.values():
            for item in table.custom_fields():
                if len(extra) >= 3:
                    break
                extra.append(f"按{item.label}看本月的产量")
        return (extra + base)[:8]

    async def suggestions(self) -> list[str]:
        return self.suggestions_for(await self.card())

    # ------------------------------------------------------------------ 规划
    async def plan(self, question: str, card: SchemaCard):
        route = SchemaRouter(card).pick(question)
        messages = planner_messages(
            card, question, tables=route.tables, today=dt.date.today().isoformat()
        )
        plan = await self.llm.chat_json(messages, temperature=0.0)
        return plan, route.tables

    # ------------------------------------------------------------------ 执行
    async def _run_report(self, code: str, params: Mapping[str, Any] | None) -> dict:
        key = str(code or "").upper()
        if get_builder(key) is None:
            raise AppError(
                ErrorCode.NOT_FOUND,
                f"没有这张报表：{key}",
                detail={"code": key, "available": [item["code"] for item in report_catalog()]},
            )
        return await ReportQueryService(self.session).query(key, dict(params or {}))

    @staticmethod
    def _slice(envelope: Mapping[str, Any]) -> tuple[list[dict], list[dict], int, bool]:
        columns = list(envelope.get("columns") or [])
        rows = list(envelope.get("rows") or envelope.get("list") or [])
        row_count = int(envelope.get("total") or len(rows))
        truncated = row_count > len(rows)
        return columns, rows[:MAX_DISPLAY_ROWS], row_count, truncated

    # ------------------------------------------------------------------ 非流式
    async def ask(self, question: Any) -> dict:
        started = time.perf_counter()
        text = _clean_question(question)
        outcome = AskOutcome(query_id=uuid.uuid4().hex, question=text)

        card = await self.card()
        outcome.card_version = card.version
        outcome.scope_key = card.scope_key
        if not card.version:
            raise AppError(
                ErrorCode.FEATURE_DISABLED,
                "智能问数尚未初始化：服务端缺少 schema 卡片",
                detail={"hint": "请运维执行 python -m tools.build_schema_card"},
            )

        outcome.tables = SchemaRouter(card).pick(text).tables
        messages = planner_messages(
            card, text, tables=outcome.tables, today=dt.date.today().isoformat()
        )
        plan = await self.llm.chat_json(messages, temperature=0.0)
        outcome.plan = plan
        outcome.model = (await self.llm.config()).model

        tool = str(plan.get("tool") or "").lower()
        if tool != "report":
            outcome.status = STATUS_UNSUPPORTED
            outcome.narrative = self._unsupported_narrative(tool)
            outcome.hint = "可以试试换一种问法，或直接打开「报表」菜单"
            outcome.elapsed_ms = int((time.perf_counter() - started) * 1000)
            return outcome.to_dict()

        envelope = await self._run_report(str(plan.get("code") or ""), plan.get("params"))
        columns, rows, row_count, truncated = self._slice(envelope)
        outcome.columns = columns
        outcome.rows = rows
        outcome.row_count = row_count
        outcome.truncated = truncated
        outcome.totals = dict(envelope.get("totals") or {})
        outcome.summary = envelope.get("summary")
        outcome.status = STATUS_OK if rows else STATUS_EMPTY

        reply = await self.llm.chat(
            narrator_messages(
                text,
                plan=plan,
                columns=columns,
                rows=rows,
                summary=outcome.summary,
                totals=outcome.totals,
                truncated=truncated,
            ),
            temperature=0.3,
            max_tokens=600,
        )
        outcome.narrative = reply.content.strip()
        outcome.token_in = reply.prompt_tokens
        outcome.token_out = reply.completion_tokens
        outcome.elapsed_ms = int((time.perf_counter() - started) * 1000)
        return outcome.to_dict()

    # ------------------------------------------------------------------ 流式
    async def ask_events(self, question: Any) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """产出 ``(event, data)`` 序列，由接口层编码成 SSE。"""
        started = time.perf_counter()
        try:
            text = _clean_question(question)
        except AppError as exc:
            yield "error", {"code": exc.code.value, "message": exc.message, "hint": ""}
            return

        query_id = uuid.uuid4().hex
        try:
            card = await self.card()
            if not card.version:
                raise AppError(
                    ErrorCode.FEATURE_DISABLED,
                    "智能问数尚未初始化：服务端缺少 schema 卡片",
                    detail={"hint": "请运维执行 python -m tools.build_schema_card"},
                )
            yield "meta", {
                "queryId": query_id,
                "cardVersion": card.version,
                "scopeKey": card.scope_key,
            }

            route = SchemaRouter(card).pick(text)
            config = await self.llm.config()
            yield "meta", {
                "queryId": query_id,
                "cardVersion": card.version,
                "scopeKey": card.scope_key,
                "tables": list(route.tables),
                "model": config.model,
            }

            plan = await self.llm.chat_json(
                planner_messages(
                    card,
                    text,
                    tables=route.tables,
                    today=dt.date.today().isoformat(),
                ),
                temperature=0.0,
            )
            yield "plan", plan

            tool = str(plan.get("tool") or "").lower()
            if tool != "report":
                yield "token", {"text": self._unsupported_narrative(tool)}
                yield "done", {
                    "queryId": query_id,
                    "status": STATUS_UNSUPPORTED,
                    "elapsedMs": int((time.perf_counter() - started) * 1000),
                    "tokenIn": 0,
                    "tokenOut": 0,
                }
                return

            envelope = await self._run_report(str(plan.get("code") or ""), plan.get("params"))
            columns, rows, row_count, truncated = self._slice(envelope)
            totals = dict(envelope.get("totals") or {})
            yield "rows", {
                "columns": columns,
                "rows": rows,
                "rowCount": row_count,
                "truncated": truncated,
                "totals": totals,
                "summary": envelope.get("summary"),
                "status": STATUS_OK if rows else STATUS_EMPTY,
            }

            token_out = 0
            async for chunk in self.llm.chat_stream(
                narrator_messages(
                    text,
                    plan=plan,
                    columns=columns,
                    rows=rows,
                    summary=envelope.get("summary"),
                    totals=totals,
                    truncated=truncated,
                ),
                temperature=0.3,
                max_tokens=600,
            ):
                if not chunk:
                    continue
                token_out += 1
                yield "token", {"text": chunk}

            yield "done", {
                "queryId": query_id,
                "status": STATUS_OK if rows else STATUS_EMPTY,
                "elapsedMs": int((time.perf_counter() - started) * 1000),
                "tokenIn": 0,
                "tokenOut": token_out,
            }
        except AppError as exc:
            yield "error", {
                "queryId": query_id,
                "code": int(exc.code),
                "message": exc.message,
                "hint": str((exc.detail or {}).get("hint") or ""),
            }
        except Exception as exc:  # pragma: no cover - 兜底，别让流断在半截
            yield "error", {
                "queryId": query_id,
                "code": int(ErrorCode.INTERNAL),
                "message": f"智能问数出错了：{type(exc).__name__}",
                "hint": "请稍后重试，或换一种问法",
            }

    # ------------------------------------------------------------------ 其它
    @staticmethod
    def _unsupported_narrative(tool: str) -> str:
        if tool == "sql":
            return (
                "这个问题需要跨表自由组合查询，当前版本还没有开放这项能力。"
                "你可以把问题拆成「产量」「良率」「工资」「库存」这类单主题的问法再问我一次。"
            )
        return (
            "我暂时没找到合适的数据来源来回答这个问题。"
            "可以试试问：本月产量、最近 30 天良率、哪个不良项最多。"
        )

    def static_system(self, card: SchemaCard) -> str:
        """调试用：返回实际发给模型的静态段。"""
        return build_static_system(card)


async def stream_answer(
    question: Any,
    *,
    ctx: RequestContext | None = None,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """开自己的会话跑完整个流 —— **不要**把请求级 ``Depends(get_db)`` 带进来。

    请求的依赖在 handler 返回时就关了会话，而 SSE 在那之后还要跑几秒。
    """
    from app.infra.db import session_scope

    # 之所以要 set_ctx：SSE 的生成器由 _with_ping 逐帧驱动，每次 __anext__() 都会
    # 新建一个 Task，而 Task 拿到的是上下文的**副本** —— 所以这里设的值不会漏到
    # 请求上下文里，也不会被回收；反过来，token 是在某个副本里创建的，在另一个副本
    # 里 reset 会抛 ValueError，故 reset 失败就直接忽略（副本随生成器结束丢弃）。
    token = set_ctx(ctx) if ctx is not None else None
    try:
        async with session_scope() as session:
            service = AiAskService(session)
            async for event in service.ask_events(question):
                yield event
    finally:
        if token is not None:
            try:
                reset_ctx(token)
            except ValueError:  # pragma: no cover - 跨 Task 副本，见上
                pass


async def answer_once(question: Any) -> dict:
    """``session_scope`` 版本的同步问数（供非流式接口与测试调用）。"""
    from app.infra.db import session_scope

    async with session_scope() as session:
        return await AiAskService(session).ask(question)


def current_ctx_snapshot() -> RequestContext:
    """把当前请求上下文复制一份，供后台生成器使用。"""
    return get_ctx()


__all__ = [
    "AiAskService",
    "AskOutcome",
    "MAX_QUESTION_CHARS",
    "STATUS_EMPTY",
    "STATUS_ERROR",
    "STATUS_OK",
    "STATUS_UNSUPPORTED",
    "answer_once",
    "current_ctx_snapshot",
    "stream_answer",
]
