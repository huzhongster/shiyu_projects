"""Agent 市场服务层：卡片、配置、运行、发现、建议。

分层约定：

* 本服务**不直接调大模型**，全部经 ``AgentExecutor``；
* SSE 流式入口 ``stream_run`` 自己开 ``session_scope()``，因为请求级会话在
  handler 返回时就关掉了（与 ``ai_ask_service.stream_answer`` 同一原因）；
* 任何失败都**不向上抛**给前端，而是落一条 ``FAILED`` 运行 + 返回降级结果，
  保证「AI 挂了页面还能用」。
"""

from __future__ import annotations

import datetime as dt
import json
import time
from typing import Any, AsyncIterator, Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import capability
from app.agents.context import AgentRunContext
from app.agents.registry import AGENT_LIST, AgentSpec, require_spec
from app.agents.runtime import events
from app.core.config import get_settings
from app.core.context import RequestContext, get_ctx, reset_ctx, set_ctx
from app.core.errors import AppError, ErrorCode
from app.core.logging import get_logger
from app.models.agent import (
    AgentCatalog,
    AgentFinding,
    AgentRun,
    AgentSuggestion,
    AgentMessage,
)
from app.models.base import now
from app.services.base import BaseService

logger = get_logger(__name__)

#: 运行状态
RUN_RUNNING = "RUNNING"
RUN_SUCCESS = "SUCCESS"
RUN_FAILED = "FAILED"
RUN_CANCELLED = "CANCELLED"
RUN_WAITING = "WAITING"
RUN_DEGRADED = "DEGRADED"

#: 发现状态
FINDING_OPEN = "OPEN"
FINDING_ACK = "ACK"
FINDING_CLOSED = "CLOSED"
FINDING_IGNORED = "IGNORED"
FINDING_DONE = (FINDING_CLOSED, FINDING_IGNORED)

#: 建议状态
SUGGESTION_PENDING = "PENDING"
SUGGESTION_ACCEPTED = "ACCEPTED"
SUGGESTION_REJECTED = "REJECTED"
SUGGESTION_EXPIRED = "EXPIRED"

#: 非巡检触发（计入配额）
QUOTA_TRIGGERS = ("USER", "API", "SCHEDULE")

MAX_INPUT_CHARS = 2000
MAX_LIMIT = 100


class AgentService(BaseService):
    """卡片 / 配置 / 运行记录 / 发现 / 建议。"""

    # ------------------------------------------------------------ 卡片
    async def ensure_catalog(self) -> dict[str, AgentCatalog]:
        """把 registry 里的 6 个 Agent 补齐到 ``agent_catalog``（幂等）。"""
        tenant_id = self.tenant_id
        rows = (
            await self.session.scalars(
                select(AgentCatalog).where(AgentCatalog.tenant_id == tenant_id)
            )
        ).all()
        existing = {row.code: row for row in rows}
        created: list[AgentCatalog] = []
        for spec in AGENT_LIST:
            if spec.code in existing:
                continue
            row = AgentCatalog(
                tenant_id=tenant_id,
                code=spec.code,
                name=spec.name,
                category=spec.category,
                scene=spec.scene,
                enabled=1,
                patrol=1 if spec.patrol else 0,
                sort_no=spec.seq,
                config={},
            )
            self.session.add(row)
            created.append(row)
        if created:
            await self.session.flush()
            for row in created:
                existing[row.code] = row
        return existing

    async def config_of(self, code: str) -> dict[str, Any]:
        spec = require_spec(code)
        rows = await self.ensure_catalog()
        row = rows.get(spec.code)
        return spec.merged_config(row.config if row else None)

    async def save_config(self, code: str, patch: dict[str, Any]) -> dict[str, Any]:
        spec = require_spec(code)
        rows = await self.ensure_catalog()
        row = rows.get(spec.code)
        if row is None:  # pragma: no cover - ensure_catalog 已保证
            raise AppError(ErrorCode.NOT_FOUND, "Agent 不存在")
        merged = spec.merged_config({**(row.config or {}), **(patch or {})})
        overrides = {
            key: value for key, value in merged.items()
            if spec.default_config.get(key) != value
        }
        row.config = overrides
        if "enabled" in (patch or {}):
            row.enabled = 1 if patch["enabled"] else 0
        await self.session.flush()
        return merged

    async def catalog(self) -> list[dict[str, Any]]:
        rows = await self.ensure_catalog()
        open_counts = await self._open_finding_counts()
        pending = await self._pending_suggestion_counts()
        last_runs = await self._last_run_map()
        out: list[dict[str, Any]] = []
        for spec in AGENT_LIST:
            row = rows.get(spec.code)
            config = spec.merged_config(row.config if row else None)
            item = _card(spec, config)
            item.update({
                "enabled": bool(row.enabled) if row else True,
                "runCount": int(row.run_count or 0) if row else 0,
                "lastRunAt": _dt(row.last_run_at) if row else None,
                "openFindings": open_counts.get(spec.code, 0),
                "pendingSuggestions": pending.get(spec.code, 0),
                "lastRun": last_runs.get(spec.code),
            })
            out.append(item)
        return out

    async def status(self) -> dict[str, Any]:
        """可用性探测 —— 前端据此决定卡片是「进入」还是「去配置」。"""
        probe = capability.probe()
        reasons: list[str] = []
        if not probe["available"]:
            reasons.append(f"Agent 运行时不可用：{probe['reason']}")
        if not get_settings().agent_enabled:
            reasons.append("Agent 市场已在系统设置中关闭")
        try:
            from app.services.ai_config_service import AiConfigService

            cfg = await AiConfigService(self.session).resolve()
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取大模型配置失败：%s", exc)
            cfg = {"configured": False, "enabled": False, "model": "", "provider": ""}
        if not cfg.get("configured"):
            reasons.append("大模型未配置")
        elif not cfg.get("enabled"):
            reasons.append("大模型已关闭")
        usage = await self.today_usage()
        return {
            "available": not reasons,
            "runtime": probe.get("runtime") or "",
            "version": probe.get("version") or "",
            "model": cfg.get("model") or "",
            "provider": cfg.get("provider") or "",
            "reasons": reasons,
            "enabled": bool(get_settings().agent_enabled),
            "patrolEnabled": bool(get_settings().agent_patrol_enabled),
            "dailyLimit": int(get_settings().agent_daily_run_limit),
            "todayRuns": usage["runs"],
            "todayTokens": usage["tokens"],
        }

    # ------------------------------------------------------------ 运行
    async def today_usage(self) -> dict[str, int]:
        start = dt.datetime.combine(dt.date.today(), dt.time.min)
        rows = (
            await self.session.execute(
                select(
                    func.count(AgentRun.id),
                    func.coalesce(func.sum(AgentRun.token_in + AgentRun.token_out), 0),
                ).where(
                    AgentRun.tenant_id == self.tenant_id,
                    AgentRun.created_at >= start,
                    AgentRun.trigger.in_(QUOTA_TRIGGERS),
                )
            )
        ).one()
        return {"runs": int(rows[0] or 0), "tokens": int(rows[1] or 0)}

    async def check_quota(self) -> None:
        usage = await self.today_usage()
        limit = int(get_settings().agent_daily_run_limit)
        if limit > 0 and usage["runs"] >= limit:
            raise AppError(
                ErrorCode.RATE_LIMITED,
                f"今日 Agent 调用已达上限（{limit} 次），请明天再试或调整系统设置",
            )

    async def create_run(self, spec: AgentSpec, *, thread: str | None, trigger: str,
                         text: str, params: dict[str, Any],
                         ctx: RequestContext) -> AgentRun:
        run = AgentRun(
            tenant_id=self.tenant_id,
            agent_code=spec.code,
            thread_id=(thread or "")[:64],
            trigger=trigger,
            status=RUN_RUNNING,
            input={"text": text[:MAX_INPUT_CHARS], "params": params or {}},
            operator_id=ctx.user_id,
            operator_name=getattr(ctx, "user_name", None) or None,
            steps=0,
        )
        self.session.add(run)
        await self.session.flush()
        return run

    async def finish_run(self, run: AgentRun, outcome: Any, *, answer: str = "",
                         model: str = "") -> None:
        run.status = outcome.status
        run.output = outcome.payload if isinstance(outcome.payload, (dict, list)) else None
        run.summary = (answer or "")[:500] or None
        run.model = (model or "")[:128] or None
        run.token_in = int(outcome.token_in or 0)
        run.token_out = int(outcome.token_out or 0)
        run.steps = int(outcome.steps or 0)
        run.elapsed_ms = int(outcome.elapsed_ms or 0)
        run.error_code = outcome.error_code
        run.error_message = (outcome.error_message or "")[:500] or None
        run.finished_at = now()
        await self.session.flush()

    async def bump_catalog(self, code: str) -> None:
        rows = await self.ensure_catalog()
        row = rows.get(code)
        if row is not None:
            row.run_count = int(row.run_count or 0) + 1
            row.last_run_at = now()
            await self.session.flush()

    async def runs(self, *, code: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        stmt = select(AgentRun).where(AgentRun.tenant_id == self.tenant_id)
        if code:
            stmt = stmt.where(AgentRun.agent_code == require_spec(code).code)
        stmt = stmt.order_by(AgentRun.id.desc()).limit(_limit(limit))
        rows = (await self.session.scalars(stmt)).all()
        return [_run_payload(row) for row in rows]

    async def run_detail(self, run_id: int) -> dict[str, Any]:
        row = await self.session.scalar(
            select(AgentRun).where(
                AgentRun.tenant_id == self.tenant_id, AgentRun.id == int(run_id)
            )
        )
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "运行记录不存在")
        payload = _run_payload(row)
        messages = (
            await self.session.scalars(
                select(AgentMessage)
                .where(AgentMessage.run_id == row.id)
                .order_by(AgentMessage.seq)
                .limit(200)
            )
        ).all()
        payload["messages"] = [
            {
                "seq": item.seq,
                "role": item.role,
                "content": item.content,
                "toolName": item.tool_name,
                "payload": item.payload,
                "createdAt": _dt(item.created_at),
            }
            for item in messages
        ]
        return payload

    async def save_messages(self, run_id: int, tenant_id: int, thread_id: str,
                            turns: Iterable[dict[str, Any]]) -> None:
        # seq 接在已有轨迹后面：运行开始写 user 轮、结束写 assistant 轮，
        # 两次调用都从 1 开始会让「运行详情」的顺序错乱。
        start = await self.session.scalar(
            select(func.max(AgentMessage.seq)).where(AgentMessage.run_id == run_id)
        )
        seq = int(start or 0)
        for turn in turns:
            seq += 1
            self.session.add(
                AgentMessage(
                    tenant_id=tenant_id,
                    run_id=run_id,
                    thread_id=(thread_id or "")[:64],
                    seq=seq,
                    role=str(turn.get("role") or "assistant")[:16],
                    content=turn.get("content"),
                    tool_name=(turn.get("toolName") or None),
                    payload=turn.get("payload"),
                )
            )
        await self.session.flush()

    # ------------------------------------------------------------ 发现
    async def findings(self, *, code: str | None = None, level: str | None = None,
                       status: str = FINDING_OPEN, limit: int = 50) -> list[dict[str, Any]]:
        stmt = select(AgentFinding).where(AgentFinding.tenant_id == self.tenant_id)
        if code:
            stmt = stmt.where(AgentFinding.agent_code == require_spec(code).code)
        if level:
            stmt = stmt.where(AgentFinding.level == level.upper())
        if status and status != "ALL":
            if status == "DONE":
                stmt = stmt.where(AgentFinding.status.in_(FINDING_DONE))
            else:
                stmt = stmt.where(AgentFinding.status == status.upper())
        stmt = stmt.order_by(AgentFinding.id.desc()).limit(_limit(limit))
        rows = (await self.session.scalars(stmt)).all()
        return [_finding_payload(row) for row in rows]

    async def handle_finding(self, finding_id: int, *, status: str,
                             note: str | None, ctx: RequestContext) -> dict[str, Any]:
        row = await self.session.scalar(
            select(AgentFinding).where(
                AgentFinding.tenant_id == self.tenant_id,
                AgentFinding.id == int(finding_id),
            )
        )
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "预警不存在")
        target = (status or FINDING_ACK).upper()
        if target not in (FINDING_ACK, FINDING_CLOSED, FINDING_IGNORED, FINDING_OPEN):
            raise AppError(ErrorCode.VALIDATION, "不支持的处理动作")
        row.status = target
        row.handled_by = ctx.user_id
        row.handled_name = getattr(ctx, "user_name", None) or None
        row.handled_at = now()
        row.handled_note = (note or "")[:255] or None
        await self.session.flush()
        return _finding_payload(row)

    async def upsert_findings(self, *, code: str, brief_date: dt.date,
                              run_id: int | None,
                              items: Iterable[dict[str, Any]]) -> int:
        """按 ``(agent, finding_key, brief_date)`` 去重写入。"""
        count = 0
        for item in items:
            key = str(item.get("key") or item.get("findingKey") or "").strip()
            if not key:
                continue
            row = await self.session.scalar(
                select(AgentFinding).where(
                    AgentFinding.tenant_id == self.tenant_id,
                    AgentFinding.agent_code == code,
                    AgentFinding.finding_key == key[:128],
                    AgentFinding.brief_date == brief_date,
                )
            )
            fields = {
                "level": str(item.get("level") or "MEDIUM").upper()[:8],
                "category": str(item.get("category") or "OTHER").upper()[:32],
                "title": str(item.get("title") or "")[:255],
                "detail": _text_or_none(item.get("detail")),
                "entity_type": _text_or_none(item.get("entityType"), 32),
                "entity_id": _int_or_none(item.get("entityId")),
                "entity_no": (str(item.get("entityNo"))[:64] if item.get("entityNo") else None),
                "metrics": item.get("metrics") if isinstance(item.get("metrics"), dict) else None,
                "evidence": item.get("evidence") if isinstance(item.get("evidence"), dict) else None,
                "run_id": run_id,
            }
            if row is None:
                self.session.add(AgentFinding(
                    tenant_id=self.tenant_id, agent_code=code,
                    brief_date=brief_date, finding_key=key[:128],
                    status=FINDING_OPEN, **fields,
                ))
            elif row.status not in FINDING_DONE:
                # 同一天重复巡检只刷新内容，不重置人已经处理过的状态
                for name, value in fields.items():
                    setattr(row, name, value)
            count += 1
        if count:
            await self.session.flush()
        return count

    async def upsert_suggestions(self, *, code: str, run_id: int | None,
                                 items: Iterable[dict[str, Any]]) -> int:
        count = 0
        for item in items:
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            self.session.add(AgentSuggestion(
                tenant_id=self.tenant_id,
                agent_code=code,
                run_id=run_id,
                kind=str(item.get("kind") or "DISPATCH").upper()[:24],
                status=SUGGESTION_PENDING,
                title=title[:255],
                summary=_text_or_none(item.get("summary"), 500),
                payload=item.get("payload") if isinstance(item.get("payload"), (dict, list)) else None,
                confidence=_float_or_none(item.get("confidence")),
                ref_type=(item.get("refType") or None),
                ref_id=_int_or_none(item.get("refId")),
                ref_no=(str(item.get("refNo"))[:64] if item.get("refNo") else None),
            ))
            count += 1
        if count:
            await self.session.flush()
        return count

    async def suggestions(self, *, code: str | None = None, status: str = SUGGESTION_PENDING,
                          limit: int = 50) -> list[dict[str, Any]]:
        stmt = select(AgentSuggestion).where(AgentSuggestion.tenant_id == self.tenant_id)
        if code:
            stmt = stmt.where(AgentSuggestion.agent_code == require_spec(code).code)
        if status and status != "ALL":
            stmt = stmt.where(AgentSuggestion.status == status.upper())
        stmt = stmt.order_by(AgentSuggestion.id.desc()).limit(_limit(limit))
        rows = (await self.session.scalars(stmt)).all()
        return [_suggestion_payload(row) for row in rows]

    async def decide_suggestion(self, suggestion_id: int, *, accept: bool,
                                note: str | None, ctx: RequestContext) -> dict[str, Any]:
        row = await self.session.scalar(
            select(AgentSuggestion).where(
                AgentSuggestion.tenant_id == self.tenant_id,
                AgentSuggestion.id == int(suggestion_id),
            )
        )
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "建议不存在")
        if row.status != SUGGESTION_PENDING:
            raise AppError(ErrorCode.INVALID_STATE, "该建议已处理")
        row.decided_by = ctx.user_id
        row.decided_name = getattr(ctx, "user_name", None) or None
        row.decided_at = now()
        row.decided_note = (note or "")[:255] or None
        row.status = SUGGESTION_ACCEPTED if accept else SUGGESTION_REJECTED
        await self.session.flush()
        return _suggestion_payload(row)

    # ------------------------------------------------------------ 内部
    async def _open_finding_counts(self) -> dict[str, int]:
        rows = (
            await self.session.execute(
                select(AgentFinding.agent_code, func.count(AgentFinding.id))
                .where(
                    AgentFinding.tenant_id == self.tenant_id,
                    AgentFinding.status == FINDING_OPEN,
                )
                .group_by(AgentFinding.agent_code)
            )
        ).all()
        return {str(code): int(count or 0) for code, count in rows}

    async def _pending_suggestion_counts(self) -> dict[str, int]:
        rows = (
            await self.session.execute(
                select(AgentSuggestion.agent_code, func.count(AgentSuggestion.id))
                .where(
                    AgentSuggestion.tenant_id == self.tenant_id,
                    AgentSuggestion.status == SUGGESTION_PENDING,
                )
                .group_by(AgentSuggestion.agent_code)
            )
        ).all()
        return {str(code): int(count or 0) for code, count in rows}

    async def _last_run_map(self) -> dict[str, dict[str, Any]]:
        sub = (
            select(
                AgentRun.agent_code,
                func.max(AgentRun.id).label("max_id"),
            )
            .where(AgentRun.tenant_id == self.tenant_id)
            .group_by(AgentRun.agent_code)
            .subquery()
        )
        rows = (
            await self.session.scalars(
                select(AgentRun).join(sub, AgentRun.id == sub.c.max_id)
            )
        ).all()
        return {
            row.agent_code: {
                "id": row.id,
                "status": row.status,
                "createdAt": _dt(row.created_at),
                "summary": (row.summary or "")[:200],
            }
            for row in rows
        }


# ---------------------------------------------------------------- 流式执行
async def stream_run(*, code: str, text: str, params: dict[str, Any] | None = None,
                     thread: str | None = None, trigger: str = "USER",
                     ctx: RequestContext | None = None) -> AsyncIterator[dict[str, Any]]:
    """跑一次 Agent，产出事件帧，并把结果落库。

    **必须**自己有会话：调用方是 SSE handler，请求级会话已关闭。
    """
    from app.infra.db import session_scope

    spec = require_spec(code)
    context = ctx or get_ctx()
    question = (text or "").strip()
    if not question and not spec.chat:
        question = {
            "risk_patrol": "请巡检当前所有风险信号并输出结论。",
            "morning_brief": "请生成今日晨会简报。",
            "dispatch": "请给出待派工任务的派工建议。",
            "root_cause": "请对当前逾期与不良最高的工单做根因分析。",
            "exception_flow": "请处理当前未闭环异常并给出升级建议。",
        }.get(spec.code, "请给出当前情况。")
    if len(question) > MAX_INPUT_CHARS:
        question = question[:MAX_INPUT_CHARS]

    settings = get_settings()
    if not settings.agent_enabled:
        yield events.error("Agent 市场已关闭", code=int(ErrorCode.FEATURE_DISABLED))
        yield events.done(None, status_text=RUN_FAILED)
        return

    # SSE 的每一帧都在新 Task 里跑，Task 拿的是上下文副本；这里设一次，
    # 服务层与工具层就能读到租户与操作人。reset 失败直接忽略（副本会随生成器丢弃）。
    token = set_ctx(context)
    started = time.monotonic()
    run_id: int | None = None
    tenant_id = int(context.tenant_id or 1)
    try:
        async with session_scope() as session:
            service = AgentService(session)
            try:
                await service.check_quota()
                run = await service.create_run(
                    spec, thread=thread, trigger=trigger, text=question,
                    params=params or {}, ctx=context,
                )
                run_id = run.id
                await _emit_run_start(service, run, spec)
                await session.commit()
            except AppError as exc:
                await session.rollback()
                yield events.error(exc.message, code=int(exc.code))
                yield events.done(None, status_text=RUN_FAILED)
                return

            run_ctx = AgentRunContext(
                spec=spec, tenant_id=tenant_id, user_id=context.user_id,
                run_id=run_id, thread=thread, params=params or {},
                config=await service.config_of(spec.code),
            )

            outcome = None
            try:
                # 边跑边转发过程帧：用户要看见「正在查什么、调了哪个工具」，
                # 只回最终结论会让长任务看起来像卡住。
                from app.agents.runtime.executor import (
                    FORWARD_EVENTS,
                    RunOutcome,
                    absorb,
                )

                executor = _build_executor(run_ctx)
                outcome = RunOutcome()
                async for item in executor.astream(question):
                    if item.get("event") in FORWARD_EVENTS:
                        yield item
                    else:
                        absorb(outcome, item)
            except AppError as exc:
                outcome = None
                yield events.error(exc.message, code=int(exc.code))
            except Exception as exc:  # noqa: BLE001
                logger.exception("agent 执行异常：%s", spec.code)
                outcome = None
                yield events.error(f"Agent 执行异常：{type(exc).__name__}",
                                   code=int(ErrorCode.INTERNAL))

            if outcome is not None:
                try:
                    await _persist(service, spec, run, outcome, run_ctx)
                    await session.commit()
                except Exception as exc:  # noqa: BLE001
                    logger.exception("agent 结果落库失败：%s", spec.code)
                    await session.rollback()
                    yield events.error(f"结果保存失败：{type(exc).__name__}",
                                       code=int(ErrorCode.INTERNAL))

                if outcome.interrupts:
                    yield events.interrupt(outcome.interrupts)
                elif outcome.status in (RUN_FAILED, RUN_DEGRADED):
                    yield events.error(outcome.error_message or "Agent 未产出结果",
                                       code=outcome.error_code or int(ErrorCode.INTERNAL))
                    # 降级时模型原文往往仍可读，一并下发，别让用户白等一次。
                    yield events.result(outcome.payload, answer=outcome.answer)
                else:
                    yield events.result(outcome.payload, answer=outcome.answer)
                yield events.done(run_id, status_text=outcome.status,
                                  elapsed_ms=outcome.elapsed_ms, steps=outcome.steps,
                                  tokenIn=outcome.token_in, tokenOut=outcome.token_out)
    finally:
        try:
            reset_ctx(token)
        except ValueError:  # pragma: no cover - 跨 Task 副本，见上
            pass
    logger.info("agent run 结束：code=%s run=%s 用时 %dms", spec.code, run_id,
                int((time.monotonic() - started) * 1000))


async def _emit_run_start(service: AgentService, run: AgentRun, spec: AgentSpec) -> None:
    """运行开始就落一条记录并累加计数，前端刷新能看到进行中的任务。"""
    await service.bump_catalog(spec.code)
    await service.save_messages(run.id, run.tenant_id, run.thread_id, [
        {"role": "user", "content": str((run.input or {}).get("text") or "")[:2000]},
    ])


def _build_executor(run_ctx: AgentRunContext) -> Any:
    from app.agents.runtime.builder import build_checkpointer
    from app.agents.runtime.executor import AgentExecutor

    capability.require_runtime()
    return AgentExecutor(run_ctx.spec, run_ctx.tool_context(),
                         checkpointer=_checkpointer_singleton(build_checkpointer))


_CHECKPOINTER: Any = None


def _checkpointer_singleton(factory: Any = None) -> Any:
    """进程级检查点：对话型 Agent 靠它跨轮记忆，每轮重建会丢上下文。"""
    global _CHECKPOINTER
    if _CHECKPOINTER is None and factory is not None:
        _CHECKPOINTER = factory()
    return _CHECKPOINTER


async def _persist(service: AgentService, spec: AgentSpec, run: AgentRun,
                   outcome: Any, run_ctx: AgentRunContext) -> None:
    await service.finish_run(run, outcome, answer=outcome.answer,
                             model=getattr(outcome, "model", "") or "")
    payload = outcome.payload if isinstance(outcome.payload, dict) else {}
    brief_date = dt.date.today()
    await service.upsert_findings(
        code=spec.code, brief_date=brief_date, run_id=run.id,
        items=payload.get("findings") or (),
    )
    await service.upsert_suggestions(
        code=spec.code, run_id=run.id, items=payload.get("suggestions") or (),
    )
    turns: list[dict[str, Any]] = []
    for call in run_ctx.tool_context().actions[-20:]:
        name = str(call.get("targetId") or "tool")
        ok = call.get("ok") is not False
        detail = call.get("result")
        content = f"{name} · {'成功' if ok else '失败'}"
        if isinstance(detail, str) and detail.strip():
            content += f" · {detail.strip()}"
        turns.append({"role": "tool", "toolName": name,
                      "content": content[:2000], "payload": call})
    if outcome.answer:
        turns.append({"role": "assistant", "content": outcome.answer[:8000]})
    if turns:
        await service.save_messages(run.id, run.tenant_id, run.thread_id, turns)


async def run_once(*, code: str, text: str = "", params: dict[str, Any] | None = None,
                   ctx: RequestContext | None = None, trigger: str = "API") -> dict[str, Any]:
    """非流式入口（巡检 / 测试 / 移动端降级）。"""
    last: dict[str, Any] = {}
    async for item in stream_run(code=code, text=text, params=params, trigger=trigger,
                                 ctx=ctx):
        last = item
    return last


# ---------------------------------------------------------------- 序列化
def _card(spec: AgentSpec, config: dict[str, Any]) -> dict[str, Any]:
    from app.agents.registry import catalog_payload

    return catalog_payload(spec, config)


def _run_payload(row: AgentRun) -> dict[str, Any]:
    return {
        "id": row.id,
        "agentCode": row.agent_code,
        "threadId": row.thread_id,
        "trigger": row.trigger,
        "status": row.status,
        "input": row.input,
        "output": row.output,
        "summary": row.summary,
        "model": row.model,
        "tokenIn": row.token_in,
        "tokenOut": row.token_out,
        "steps": row.steps,
        "elapsedMs": row.elapsed_ms,
        "errorCode": row.error_code,
        "errorMessage": row.error_message,
        "operatorName": row.operator_name,
        "finishedAt": _dt(row.finished_at),
        "createdAt": _dt(row.created_at),
    }


def _finding_payload(row: AgentFinding) -> dict[str, Any]:
    return {
        "id": row.id,
        "agentCode": row.agent_code,
        "runId": row.run_id,
        "briefDate": row.brief_date.isoformat() if row.brief_date else None,
        "findingKey": row.finding_key,
        "level": row.level,
        "category": row.category,
        "title": row.title,
        "detail": row.detail,
        "entityType": row.entity_type,
        "entityId": row.entity_id,
        "entityNo": row.entity_no,
        "metrics": row.metrics,
        "evidence": row.evidence,
        "status": row.status,
        "handledBy": row.handled_by,
        "handledName": row.handled_name,
        "handledAt": _dt(row.handled_at),
        "handledNote": row.handled_note,
        "createdAt": _dt(row.created_at),
    }


def _suggestion_payload(row: AgentSuggestion) -> dict[str, Any]:
    return {
        "id": row.id,
        "agentCode": row.agent_code,
        "runId": row.run_id,
        "kind": row.kind,
        "status": row.status,
        "title": row.title,
        "summary": row.summary,
        "payload": row.payload,
        "confidence": row.confidence,
        "refType": row.ref_type,
        "refId": row.ref_id,
        "refNo": row.ref_no,
        "decidedBy": row.decided_by,
        "decidedName": row.decided_name,
        "decidedAt": _dt(row.decided_at),
        "decidedNote": row.decided_note,
        "createdAt": _dt(row.created_at),
    }


def _dt(value: dt.datetime | None) -> str | None:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else None


def _limit(value: int | None, default: int = 50) -> int:
    try:
        number = int(value or default)
    except (TypeError, ValueError):
        number = default
    return max(1, min(MAX_LIMIT, number))


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _text_or_none(value: Any, limit: int | None = None) -> str | None:
    """把模型可能给出的结构化字段压成文本。

    ``detail`` / ``summary`` 这类列是 ``Text``，而大模型经常直接给一个对象。
    不转换会让整个 ``_persist`` 在写库时报 ``ProgrammingError``，进而把一次
    本来成功的运行记成「结果保存失败」。
    """
    if value is None or isinstance(value, str):
        text = value
    elif isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, default=str)
    else:
        text = str(value)
    return text[:limit] if (text is not None and limit) else text


__all__ = [
    "AgentService",
    "FINDING_ACK",
    "FINDING_CLOSED",
    "FINDING_IGNORED",
    "FINDING_OPEN",
    "MAX_INPUT_CHARS",
    "RUN_DEGRADED",
    "RUN_FAILED",
    "RUN_RUNNING",
    "RUN_SUCCESS",
    "RUN_WAITING",
    "SUGGESTION_ACCEPTED",
    "SUGGESTION_PENDING",
    "SUGGESTION_REJECTED",
    "run_once",
    "stream_run",
]
