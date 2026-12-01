# -*- coding: utf-8 -*-
"""services.qa —— 质量问数（``/qa/*``）。

## 双引擎，带自证

Agent 不一定永远可用：LLM key 过期、网络抖动、步数耗尽都会让 ``answer`` 变空。
所以 ``/qa/ask`` 的结果里带 ``engine`` 字段：

* ``"agent"``    —— deep agent 正常跑完（``core.chat_runtime.collect_run``）
* ``"fallback"`` —— **SQL 确定性兜底**：按关键字路由到盘点好的 service，
  把真实数字拼成一段结构化答复。兜底不是"抱歉我答不了"，而是换一条
  一定能出数的路径。

前端据此决定是否显示「AI 生成 / 规则生成」角标，用户不会拿到空答复。

## 兜底为什么不编数

``fallback()`` 只调 ``services.*`` 里已经过验证的汇总函数（``overview.kpi`` /
``quality.summary`` / ``alarm.stats`` / ``supplier.alerts`` / ``equipment.health`` /
``trace.lots`` / ``rectify.stats`` / ``iqc.stats``），一个数字都不写死。

## 推荐问句是算出来的

``/qa/suggestions`` 从**当前数据状态**生成：Cpk 最低的点位、还没闭环的告警、
高风险供应商、超出阈值的设备、NG 批次…… 数据一变，问句跟着变。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, AsyncIterator

from core import app_runtime
from core.cache import ttl_cache
from core.locale import tr
from routes.api_v1.envelope import as_float, fmt_time, nn, now
from services import (
    alarm as alarm_service,
    attachment as attachment_service,
    conversation as conversation_service,
    equipment as equipment_service,
    iqc as iqc_service,
    overview as overview_service,
    quality as quality_service,
    rectify as rectify_service,
    spc as spc_service,
    supplier as supplier_service,
    trace as trace_service,
)

logger = logging.getLogger("jac_s800.qa")

__all__ = ["ask", "stream", "fallback", "suggestions", "health", "feedback", "DOMAINS"]

#: 推荐问句可用的业务域
DOMAINS = ("overview", "spc", "rca", "trace", "supplier", "equipment", "rectify", "iqc")

#: 关键字 → 业务域（兜底路由；与 ``chat_runtime.detect_intent`` 的意图标签刻意分开，
#: 后者是给用量统计用的，这里是给"该查哪张表"用的）
_ROUTES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("trace", ("追溯", "批次", "lot", "vin", "影响哪些", "召回", "链路", "上游")),
    ("spc", ("cpk", "ppk", "过程能力", "控制图", "判异", "spc", "规格限", "超差", "控制限")),
    ("supplier", ("供应商", "来料", "iqc", "评级", "降级", "画像", "风险")),
    ("equipment", ("设备", "健康", "温度", "退化", "漂移", "维护", "保养", "tq-")),
    ("rectify", ("整改", "工单", "闭环", "措施", "责任")),
    ("alarm", ("告警", "报警", "红灯", "预警", "处理")),
    ("quality", ("扭矩", "不良", "缺陷", "良率", "nok", "不合格", "返修")),
)


def _text(value: Any) -> str:
    return (nn(value) or "").strip()


def _domain_of(question: str) -> str:
    q = (question or "").lower()
    for domain, words in _ROUTES:
        if any(w in q for w in words):
            return domain
    return "overview"


def _f(value: Any, digits: int = 2) -> str:
    number = as_float(value)
    return "—" if number is None else f"{number:.{digits}f}"


def _chain_step(step: str) -> str:
    """``"名称|说明[|warn]"`` → 可读的一行（``warn`` 是标记位，不是正文）。"""
    parts = [p.strip() for p in str(step).split("|")]
    warn = any(p == "warn" for p in parts[1:])
    body = [p for p in parts if p and p != "warn"]
    text = " —— ".join(body)
    return f"{text} ⚠" if warn else text


# ============================================================
# SQL 确定性兜底
# ============================================================
def fallback(question: str) -> dict[str, Any]:
    """按业务域拼一段**只用真实数据**的答复。永不抛异常。"""
    domain = _domain_of(question)
    lines: list[str] = []

    def section(title: str, body: list[str]) -> None:
        if body:
            lines.append(f"**{title}**")
            lines.extend(f"- {b}" for b in body)

    try:
        if domain == "trace":
            lots = trace_service.lots()
            ng = [x for x in lots if _text(x.get("flag")) != "OK"]
            section(
                "螺栓批次",
                [
                    f"{x['lot']}：{x['vehicles']} 台车 / {x['records']} 条拧紧记录 / 判定 {x['flag']}（{x['supplier']}）"
                    for x in lots[:6]
                ],
            )
            if ng:
                first = ng[0]
                chain = trace_service.batch_chain(first["lot"]).get(first["lot"], [])
                section(
                    f"{first['lot']} 批次链路",
                    [_chain_step(step) for step in chain[:8]],
                )
                section(
                    "建议追问",
                    ["这批螺栓影响了哪些整车？", "该批次的来料检验结论是什么？"],
                )
        elif domain == "spc":
            summary = quality_service.summary()
            low = summary.get("cpkLow") or {}
            section(
                "过程能力（默认 14 天窗口）",
                [
                    f"56 个拧紧点平均 Cpk = {_f(summary.get('cpkAvg'), 3)}，"
                    f"低于 1.33 的有 {summary.get('cpkLowCount', 0)} 个",
                    "最差点位：" + "、".join(f"{k} Cpk={_f(v, 3)}" for k, v in list(low.items())[:5]),
                ],
            )
            stats = spc_service.event_stats()
            section(
                "SPC 判异事件",
                [f"{k} {v} 条" for k, v in stats.items()],
            )
        elif domain == "supplier":
            alerts = supplier_service.alerts()
            items = alerts.get("items") or []
            section(
                "供应商风险",
                [
                    f"{x['name']}（{x['code']}）风险 {x['risk']}，质量分 {_f(x['score'], 1)}，"
                    f"异常 {x['abnormal']} 次 / SPC 关联 {x['spc']} 条"
                    for x in items[:5]
                ],
            )
            dist = supplier_service.risk_distribution()
            section("风险分布", [f"{k}：{json.dumps(v, ensure_ascii=False)}" for k, v in list(dist.items())[:1]])
        elif domain == "equipment":
            payload = equipment_service.health()
            latest = payload.get("latest") or []
            focus = payload.get("focus") or {}
            section(
                "设备健康度",
                [
                    f"{x['equipment']}（{x['name']}）健康分 {_f(x['score'], 1)}，"
                    f"{x['metric']} 当前 {_f(x['current'])} / 阈值 {_f(x['threshold'])}"
                    for x in latest[:3]
                ],
            )
            if focus:
                section(
                    f"重点设备 {focus.get('equipment')}",
                    [
                        f"退化指标 {focus.get('metric')}，当前 {_f(focus.get('current'))}"
                        f"（阈值 {_f(focus.get('threshold'))}，超限 {focus.get('exceeded')}）",
                        f"维护窗口 {focus.get('maintain')}，推测原因 {focus.get('cause')}，"
                        f"置信度 {_f(focus.get('confidence'))}",
                    ],
                )
        elif domain == "rectify":
            stats = rectify_service.stats()
            section(
                "整改工单",
                [
                    f"共 {stats['total']} 单，已闭环 {stats['closed']} 单（闭环率 {_f(stats['closeRate'], 1)}%），"
                    f"在办 {stats['open']} 单",
                    "来源分布：" + "、".join(f"{k} {v}" for k, v in stats["bySource"].items()),
                ],
            )
            items, _ = rectify_service.listing(status="进行中")
            if items:
                section(
                    "在办工单",
                    [f"{x['rw']}（{x['dept']} {x['person']}）：{x['problem']}" for x in items[:3]],
                )
        elif domain == "alarm":
            stats = alarm_service.stats()
            section(
                "告警总览",
                [
                    f"共 {stats['total']} 条（故事级 {stats['story']} / 事件级 {stats['event']}）",
                    "级别分布：" + "、".join(f"{k} {v}" for k, v in stats["levels"].items()),
                    "处置状态：" + "、".join(f"{k} {v}" for k, v in stats["statuses"].items()),
                ],
            )
            items, _total = alarm_service.listing(days=30)
            section("最近告警", [f"{x['id']} {x['level']} {x['title']}（{x['time']}）" for x in items[:3]])
        elif domain == "quality":
            kpi = overview_service.kpi()
            section(
                "拧紧质量",
                [
                    f"{kpi['vehicles']} 台车 / {kpi['tightenRecords']} 条拧紧记录",
                    f"合格 {kpi['okCount']} 条，NOK {kpi['nokCount']} 条，合格率 {_f(kpi['okRate'])}%",
                    f"缺陷事件 {kpi['defectCount']} 起，整改工单闭环 {kpi['rwClosed']} / 在办 {kpi['rwOpen']}",
                ],
            )
        else:
            kpi = overview_service.kpi()
            section(
                "质量总览",
                [
                    f"车辆 {kpi['vehicles']} 台，拧紧记录 {kpi['tightenRecords']} 条，"
                    f"合格率 {_f(kpi['okRate'])}%",
                    f"Cpk 均值 {_f(kpi['cpkAvg'], 3)}，低于 1.33 的点位 {kpi.get('cpkLowCount', 0)} 个",
                    f"SPC 事件 {kpi['spc']['total']} 条，最低设备健康分 {_f(kpi['minHealth'], 1)}",
                ],
            )
    except Exception as e:  # noqa: BLE001 —— 兜底路径本身也不许炸
        logger.warning("[qa.fallback] 取数失败 | domain=%s | %s: %s", domain, type(e).__name__, e)
        return {
            "answer": f"（数据服务暂时不可用：{type(e).__name__}。请稍后重试或换一个问法。）",
            "domain": domain,
        }

    if not lines:
        return {"answer": "（没有匹配到可回答的数据域，请换个问法，例如「哪些点位 Cpk 最低」。）", "domain": domain}

    lines.append("")
    lines.append("> 本答复由规则引擎基于业务库实时汇总生成（Agent 不可用时的兜底路径）。")
    return {"answer": "\n".join(lines), "domain": domain}


# ============================================================
# Agent 主路径
# ============================================================
# ============================================================
# 附件上下文（问答附件：图片 → 视觉模型，文档 → 解析器）
# ============================================================
def _compose_prompt(question: str, ctx: dict[str, Any] | None) -> str:
    """把附件上下文拼到用户问题前面。

    为什么拼在 HumanMessage 里而不是塞 system prompt：附件是**本轮**事实，
    system prompt 是**全局**规则；而且这样历史轮次里的附件不会反复生效。
    """
    text = str((ctx or {}).get("text") or "").strip()
    if not text:
        return question
    return f"{text}\n\n## 用户问题\n{question}"


def _recent_prompt(thread_id: str, *, exclude: list[str]) -> str:
    """本轮没传附件时，把同会话最近 2 小时的附件摘要当参考（追问场景）。"""
    try:
        if not attachment_service.limits().get("recent_context", True):
            return ""
        return attachment_service.recent_context(thread_id, exclude=exclude, max_chars=800)
    except Exception as e:  # noqa: BLE001 - 附件历史只是辅助，失败即忽略
        logger.debug("[qa] 附件历史摘要跳过 | tid=%s | %s", thread_id, e)
        return ""


async def _build_attachment_ctx(
    tid: str, attachments: list[str] | None, question: str,
) -> dict[str, Any] | None:
    """解析本轮附件（线程内跑，因为 doc_parse/视觉调用都是阻塞的）。"""
    ids = [str(a or "").strip() for a in (attachments or []) if str(a or "").strip()]
    if not ids:
        return None
    try:
        ctx = await asyncio.to_thread(attachment_service.build_context, tid, ids, question)
    except Exception as e:  # noqa: BLE001 - 附件失效不能把问答也搞挂
        logger.warning("[qa] 附件上下文构建失败 | tid=%s | %s: %s", tid, type(e).__name__, e)
        return None
    return ctx or None


async def ask(
    *,
    question: str,
    conversation_id: str | None = None,
    thread_id: str | None = None,
    history: list[dict[str, Any]] | None = None,
    include_trace: int = 0,
    persist: bool = True,
    attachments: list[str] | None = None,
) -> dict[str, Any]:
    """``POST /qa/ask`` 的业务实现（Agent 优先，失败转兜底）。"""
    from core import chat_runtime

    t0 = time.monotonic()
    question = _text(question)
    intent = chat_runtime.detect_intent(question)
    tid = chat_runtime.resolve_thread_id(thread_id, conversation_id)
    agent = chat_runtime.resolve_agent()

    ctx = await _build_attachment_ctx(tid, attachments, question)
    prompt = _compose_prompt(question, ctx)

    payload: dict[str, Any] = {
        "question": question,
        "threadId": tid,
        "intent": intent,
        "domain": _domain_of(question),
        "engine": "fallback",
        "answer": "",
        "elapsedMs": 0.0,
        "toolCalls": [],
        "subagents": {},
        "attachments": list((ctx or {}).get("items") or []),
        "error": None,
        "persisted": False,
        "generatedAt": fmt_time(now()),
    }

    if not str((ctx or {}).get("text") or "").strip():
        recent = await asyncio.to_thread(_recent_prompt, tid, exclude=[])
        if recent:
            prompt = _compose_prompt(question, {"text": recent})

    if agent is not None:
        try:
            messages = chat_runtime.build_messages(history, prompt)
            config = chat_runtime.graph_config(tid)
            run = await chat_runtime.collect_run(
                agent, messages, config, thread_id=tid, intent=intent
            )
            payload["toolCalls"] = list(run.tool_calls)
            payload["subagents"] = dict(run.subagents)
            payload["error"] = run.error
            if run.answer and not run.error:
                payload.update(engine="agent", answer=run.answer)
        except Exception as e:  # noqa: BLE001
            logger.exception("[qa.ask] Agent 调度失败，转兜底")
            payload["error"] = f"{type(e).__name__}: {e}"

    if not payload["answer"]:
        fb = fallback(question)
        payload["answer"] = fb["answer"]
        payload["domain"] = fb.get("domain") or payload["domain"]
        if payload["engine"] != "agent":
            payload["engine"] = "fallback"

    payload["elapsedMs"] = round((time.monotonic() - t0) * 1000, 2)
    subagents_snapshot = dict(payload.get("subagents") or {})
    if not include_trace:
        payload.pop("subagents", None)
    if persist:
        # 归档是 best-effort：写库失败只影响 persisted 标记，不影响答复
        try:
            payload["persisted"] = bool(
                await asyncio.to_thread(
                    conversation_service.record_turn,
                    tid,
                    question,
                    payload["answer"],
                    engine=payload["engine"],
                    tool_calls=list(dict.fromkeys(payload["toolCalls"])),
                    subagents=subagents_snapshot,
                    attachments=list((ctx or {}).get("items") or []),
                    status="error" if payload["error"] else "ok",
                )
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[qa.ask] 会话归档异常 | tid=%s | %s: %s", tid, type(e).__name__, e)
    return payload


async def stream(
    *,
    question: str,
    conversation_id: str | None = None,
    thread_id: str | None = None,
    history: list[dict[str, Any]] | None = None,
    attachments: list[str] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """``POST /qa/stream`` 的事件源（路由负责转成 SSE 帧）。

    与 ``/chat/stream`` 同一套 ``type``：``status / token / tool_start / tool_end /
    subagent_start / subagent_end / full_text / done``，另加 ``log``（LLM 推理轮次）。
    Agent 不可用时直接推 ``status(fallback)`` + ``full_text`` 兜底答复，前端只认
    ``full_text`` 也能渲染。

    为了让前端把「执行过程」渲染成可展开的时间线，每个事件都带足元数据：

    * ``tool_start`` —— ``tool_name`` / ``message`` / ``input`` / ``skill``（仅
      ``run_skill``，把技能名提出来单独展示）/ ``depth``（1 = 子 Agent 内部调用）/ ``elapsed_ms``
    * ``tool_end`` —— 真实 ``elapsed_ms``（工具开始到结束的墙钟差，不是 0）/
      ``output``（返回预览）/ ``depth``
    * ``subagent_start`` / ``subagent_end`` —— ``subagent_name`` / 人话描述 /
      ``elapsed_ms`` / ``output_len`` / ``output``
    * 所有工具 / 子 Agent 事件都带 ``at_ms``（距请求开始的绝对偏移）。同一轮里模型会
      并行发多个同名工具（例如两个 ``mes_sql``），框架给的 ``run_id`` 在同一个节点内
      是共享的、不能用来配对，所以前端靠「最早开始的那个同名步骤」+ ``at_ms`` 差值
      算每一步的耗时。
    """
    from core import chat_runtime

    t0 = time.monotonic()
    question = _text(question)
    tid = chat_runtime.resolve_thread_id(thread_id, conversation_id)
    agent = chat_runtime.resolve_agent()

    async def _persist(answer: str, *, engine: str, status: str = "ok",
                       calls: list[str] | None = None,
                       subs: dict[str, str] | None = None) -> bool:
        """把助手答复落库（best-effort，异常不外抛）。"""
        try:
            return bool(
                await asyncio.to_thread(
                    conversation_service.record_assistant,
                    tid, answer, engine=engine, tool_calls=calls or [],
                    subagents=subs or {}, status=status,
                )
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[qa.stream] 归档异常 | tid=%s | %s: %s", tid, type(e).__name__, e)
            return False

    # 附件先解析（阻塞工作放线程），拿到摘要后再拼 Prompt；解析事件在 status 之后推，
    # 这样前端先把气泡建起来，再把「附件解析」作为第一个步骤补进去，时间线不会错位。
    ctx = await _build_attachment_ctx(tid, attachments, question)
    ctx_items = list((ctx or {}).get("items") or [])
    prompt = _compose_prompt(question, ctx)
    if not str((ctx or {}).get("text") or "").strip():
        recent = await asyncio.to_thread(
            _recent_prompt, tid, exclude=[str(i.get("attachmentId")) for i in ctx_items]
        )
        if recent:
            prompt = _compose_prompt(question, {"text": recent})

    # 用户消息先落库，前端下次从会话详情恢复时顺序才是 user → assistant
    try:
        await asyncio.to_thread(
            conversation_service.record_user, tid, question, attachments=ctx_items
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("[qa.stream] 用户消息归档异常 | tid=%s | %s: %s", tid, type(e).__name__, e)

    yield {
        "type": "status",
        "phase": "thinking",
        "message": tr("正在检索业务数据…", "Retrieving business data…"),
        "thread_id": tid,
    }

    def _ms() -> float:
        """距请求开始的毫秒数（前端用它排时间线，不自己算时钟）。"""
        return round((time.monotonic() - t0) * 1000, 2)

    # 附件解析结果作为第一组步骤事件（前端 pushStep({kind:'attach'})）
    for event in (ctx or {}).get("events") or []:
        yield {**event, "at_ms": _ms()}

    if agent is None:
        fb = fallback(question)
        yield {
            "type": "status",
            "phase": "fallback",
            "message": tr("Agent 未就绪，使用规则引擎", "Agent not ready — using the rule engine"),
        }
        yield {"type": "full_text", "text": fb["answer"]}
        persisted = await _persist(fb["answer"], engine="fallback")
        yield {
            "type": "done",
            "thread_id": tid,
            "engine": "fallback",
            "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
            "tool_calls": [],
            "subagent_outputs": {},
            "persisted": persisted,
        }
        return

    messages = chat_runtime.build_messages(history, prompt)
    config = chat_runtime.graph_config(tid)
    current: list[str] = []          # 当前段正文
    segments: list[str] = []         # 历史段（每次调工具切一段）
    tool_calls: list[str] = []
    subagents: dict[str, str] = {}
    active_sub: str | None = None
    sub_buf: list[str] = []
    # 同一轮里模型会并行发多个同名工具（例如两个 mes_sql），所以按名字存「队列」，
    # 结束事件按先进先出取走最早那个起点；单个 float 会被后一个覆盖，先结束的
    # 那次再取就拿到 None（时长丢失）。同时事件里带 ``at_ms``（请求开始的绝对
    # 偏移），前端可以自己配对算差值，不依赖两端拿到同一个 id。
    tool_started_at: dict[str, list[float]] = {}
    llm_calls = 0

    try:
        async for event in chat_runtime.iter_events(agent, messages, config):
            kind = event.get("event", "")
            name = event.get("name", "")
            data = event.get("data", {}) or {}
            if kind == "on_chat_model_start":
                # 子 Agent 内部的推理轮次不单独播，否则时间线里全是噪声；
                # 计数也只数播出去的，避免前端看到「第 1、2、4 次」这种断号
                if not active_sub:
                    llm_calls += 1
                    yield {
                        "type": "log",
                        "message": tr(
                            f"LLM 第 {llm_calls} 次推理",
                            f"LLM reasoning round {llm_calls}",
                        ),
                        "at_ms": _ms(),
                    }
            elif kind == "on_tool_start":
                text = "".join(current).strip()
                if text:
                    segments.append(text)
                    current = []
                tool_calls.append(name)
                tool_started_at.setdefault(name, []).append(time.monotonic())
                payload = data.get("input") or {}
                if name == "task" and isinstance(payload, dict):
                    active_sub = _text(payload.get("subagent_type")) or None
                    sub_buf = []
                    yield {
                        "type": "subagent_start",
                        "subagent_name": active_sub,
                        "message": chat_runtime.subagent_desc(active_sub or ""),
                        "at_ms": _ms(),
                    }
                else:
                    yield {
                        "type": "tool_start",
                        "tool_name": name,
                        "message": chat_runtime.tool_desc(name),
                        "input": chat_runtime.preview(payload, 200),
                        # run_skill 的 payload 里带技能目录名，单独拎出来，
                        # 前端才能显示「技能 jac-mysql-skill」而不是笼统的 run_skill
                        "skill": _text(payload.get("skill")) if isinstance(payload, dict) else "",
                        # 1 = 子 Agent 内部发起的调用，前端缩进展示
                        "depth": 1 if active_sub else 0,
                        "at_ms": _ms(),
                    }
            elif kind == "on_tool_end":
                queue = tool_started_at.get(name) or []
                started = queue.pop(0) if queue else None
                lasted = round((time.monotonic() - started) * 1000, 2) if started else None
                if name == "task" and active_sub:
                    text = "".join(sub_buf).strip()
                    if text:
                        subagents[active_sub] = text
                    yield {
                        "type": "subagent_end",
                        "subagent_name": active_sub,
                        "output_len": len(text),
                        "output": text[:400],
                        "elapsed_ms": lasted if lasted is not None else _ms(),
                        "at_ms": _ms(),
                    }
                    active_sub, sub_buf = None, []
                else:
                    yield {
                        "type": "tool_end",
                        "tool_name": name,
                        "elapsed_ms": lasted,
                        "output": chat_runtime.preview(data.get("output"), 300),
                        "depth": 1 if active_sub else 0,
                        "at_ms": _ms(),
                    }
            elif kind == "on_chat_model_stream":
                chunk = data.get("chunk")
                if chunk is None:
                    continue
                text = chat_runtime.reasoning_of(chunk) + str(getattr(chunk, "content", "") or "")
                if not text:
                    continue
                if active_sub:
                    sub_buf.append(text)
                else:
                    current.append(text)
                    yield {"type": "token", "content": text}
    except Exception as e:  # noqa: BLE001
        logger.exception("[qa.stream] 事件流中断")
        fb = fallback(question)
        yield {
            "type": "status",
            "phase": "fallback",
            "message": tr(
                f"{type(e).__name__}：转规则引擎",
                f"{type(e).__name__}: falling back to the rule engine",
            ),
        }
        yield {"type": "full_text", "text": fb["answer"]}
        persisted = await _persist(
            fb["answer"], engine="fallback", status="error",
            calls=list(dict.fromkeys(tool_calls)), subs=subagents,
        )
        yield {
            "type": "done",
            "thread_id": tid,
            "engine": "fallback",
            "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
            "tool_calls": list(dict.fromkeys(tool_calls)),
            "subagent_outputs": subagents,
            "persisted": persisted,
        }
        return

    answer = chat_runtime.pick_final("".join(current), segments)
    if not answer:
        answer = fallback(question)["answer"]
    yield {"type": "full_text", "text": answer}
    persisted = await _persist(
        answer, engine="agent", calls=list(dict.fromkeys(tool_calls)), subs=subagents,
    )
    yield {
        "type": "done",
        "thread_id": tid,
        "engine": "agent",
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
        "tool_calls": list(dict.fromkeys(tool_calls)),
        "subagent_outputs": subagents,
        "persisted": persisted,
    }


# ============================================================
# 推荐问句
# ============================================================
@ttl_cache(300, name="services.qa.suggest_candidates")
def _candidates() -> list[dict[str, Any]]:
    """从当前数据状态生成候选问句（每条都指向一个真实存在的异常/事实）。

    每条候选同时带中英两份文案：缓存是**语言无关**的（``@ttl_cache`` 不带 key），
    若按请求语言生成就会出现「先请求 en 的用户把中文文案缓存给后来者」，
    所以两种语言都在这里算好，到 ``suggestions()`` 出包时再二选一。
    """
    out: list[dict[str, Any]] = []

    def add(domain: str, text: str, reason: str, text_en: str = "", reason_en: str = "") -> None:
        if text and all(x["text"] != text for x in out):
            out.append(
                {
                    "domain": domain,
                    "text": text,
                    "reason": reason,
                    "textEn": text_en or text,
                    "reasonEn": reason_en or reason,
                }
            )

    try:
        kpi = overview_service.kpi()
        add(
            "overview",
            f"当前 {kpi['vehicles']} 台车的整体拧紧合格率 {kpi['okRate']}% 处于什么水平？",
            "总览 KPI",
            f"With {kpi['vehicles']} vehicles produced, how good is the overall "
            f"tightening pass rate of {kpi['okRate']}%?",
            "Overview KPI",
        )
        low = kpi.get("cpkLow") or {}
        for point, value in list(low.items())[:2]:
            add(
                "spc",
                f"{point} 的 Cpk 只有 {value:.3f}，主要是什么原因？",
                "Cpk 低于 1.33",
                f"The Cpk of {point} is only {value:.3f} — what is the main cause?",
                "Cpk below 1.33",
            )
    except Exception:  # noqa: BLE001
        pass

    try:
        stats = alarm_service.stats()
        items, _total = alarm_service.listing(days=30)
        hot = next((x for x in items if x.get("status") != "已闭环"), None)
        if hot:
            add(
                "rca",
                f"{hot['id']}（{hot['title']}）的根因链路和整改动作是什么？",
                "未闭环告警",
                f"What is the root-cause chain and corrective action for {hot['id']} "
                f"({hot['title']})?",
                "Open alarm",
            )
        add(
            "alarm",
            f"当前 {stats['total']} 条告警里红灯和判异分别有几条？",
            "告警分级",
            f"Of the {stats['total']} alarms right now, how many are red alerts and "
            f"how many are SPC violations?",
            "Alarm grading",
        )
    except Exception:  # noqa: BLE001
        pass

    try:
        lots = trace_service.lots()
        ng = next((x for x in lots if _text(x.get("flag")) != "OK"), None)
        if ng:
            add(
                "trace",
                f"{ng['lot']} 这批螺栓影响到哪些整车？需要召回吗？",
                "NG 批次",
                f"Which vehicles are affected by lot {ng['lot']} of bolts? Is a recall needed?",
                "NG lot",
            )
    except Exception:  # noqa: BLE001
        pass

    try:
        alerts = supplier_service.alerts().get("items") or []
        if alerts:
            top = alerts[0]
            add(
                "supplier",
                f"{top['name']} 被判定为「{top['risk']}」风险，哪些物料和批次受影响？",
                "高风险供应商",
                f"{top['name']} is rated '{top['risk']}' risk — which materials and lots "
                f"are affected?",
                "High-risk supplier",
            )
    except Exception:  # noqa: BLE001
        pass

    try:
        payload = equipment_service.health()
        focus = payload.get("focus") or {}
        if focus:
            unit = _text(focus.get("unit"))
            add(
                "equipment",
                f"{focus['equipment']} 的{focus['metric']} 已达到 {focus['current']}{unit}"
                f"（阈值 {focus['threshold']}{unit}），什么时候需要停机保养？",
                "设备指标超阈值",
                f"The {focus['metric']} of {focus['equipment']} has reached "
                f"{focus['current']}{unit} (threshold {focus['threshold']}{unit}) — "
                f"when should it be taken down for maintenance?",
                "Equipment metric over threshold",
            )
    except Exception:  # noqa: BLE001
        pass

    try:
        stats = rectify_service.stats()
        if stats.get("open"):
            add(
                "rectify",
                f"还有 {stats['open']} 张整改工单没闭环，卡在哪个环节？",
                "在办工单",
                f"{stats['open']} corrective work orders are still open — which step are "
                f"they stuck at?",
                "Open work orders",
            )
    except Exception:  # noqa: BLE001
        pass

    try:
        iqc = iqc_service.stats()
        if iqc.get("ng"):
            add(
                "iqc",
                f"IQC 有 {iqc['ng']} 单不合格，都是哪些检验项和批次？",
                "来料不合格",
                f"IQC has {iqc['ng']} nonconforming lots — which inspection items and lots "
                f"are they?",
                "Incoming nonconformance",
            )
    except Exception:  # noqa: BLE001
        pass

    try:
        fm = sorted(
            __import__("services.knowledge", fromlist=["fmea"]).fmea(),
            key=lambda x: -x["rpn"],
        )[:1]
        for item in fm:
            add(
                "rca",
                f"FMEA 里 RPN={item['rpn']} 的「{item['mode']}」应该怎么预防？",
                "最高 RPN 失效模式",
                f"How should '{item['mode']}' (RPN={item['rpn']} in FMEA) be prevented?",
                "Highest-RPN failure mode",
            )
    except Exception:  # noqa: BLE001
        pass

    return out


def suggestions(*, domain: str | None = None, limit: int = 6) -> dict[str, Any]:
    """``GET /qa/suggestions`` —— 按业务域过滤的推荐问句（按请求语言出文案）。"""
    items = _candidates()
    want = _text(domain) or None
    if want:
        scoped = [x for x in items if x["domain"] == want]
        # 指定域没有素材时退回全域，避免前端出现空白推荐区
        items = scoped or items
    size = max(1, min(int(limit or 6), 20))
    picked = [
        {
            "id": f"QA-{i + 1:02d}",
            "domain": item["domain"],
            "text": tr(item["text"], item.get("textEn") or item["text"]),
            "reason": tr(item["reason"], item.get("reasonEn") or item["reason"]),
        }
        for i, item in enumerate(items[:size])
    ]
    return {
        "items": picked,
        "total": len(picked),
        "domain": want,
        "domains": list(DOMAINS),
        "generatedAt": fmt_time(now()),
    }


# ============================================================
# 自检 / 反馈
# ============================================================
def health() -> dict[str, Any]:
    """``GET /qa/health`` —— LLM / Agent / 工具 / 子 Agent 的真实就绪状态。"""
    out: dict[str, Any] = {
        "agent": False,
        "llm": {},
        "tools": 0,
        "subagents": 0,
        "fallbackReady": False,
        "generatedAt": fmt_time(now()),
    }
    try:
        out["agent"] = app_runtime.resolve("agent") is not None
    except Exception:  # noqa: BLE001
        out["agent"] = False
    try:
        from core import llm_runtime

        info = llm_runtime.describe()
        out["llm"] = {
            "configured": bool(info.get("api_key_configured")),
            "model": info.get("model"),
            "baseUrl": info.get("base_url"),
            "apiKeyMasked": info.get("api_key_masked"),
        }
    except Exception as e:  # noqa: BLE001
        out["llm"] = {"configured": False, "error": f"{type(e).__name__}: {e}"}
    try:
        from prompts import tools as prompt_tools

        out["tools"] = len(getattr(prompt_tools, "TOOL_LABELS", {}) or {})
        out["subagents"] = len(getattr(prompt_tools, "SUBAGENT_LABELS", {}) or {})
    except Exception:  # noqa: BLE001
        pass
    try:
        out["fallbackReady"] = bool(suggestions(limit=1).get("items"))
    except Exception:  # noqa: BLE001
        out["fallbackReady"] = False
    out["ok"] = bool(out["agent"] or out["fallbackReady"])
    out["engine"] = "agent" if out["agent"] else ("fallback" if out["fallbackReady"] else "none")
    return out


def feedback(
    *,
    thread_id: str,
    message_id: str | None = None,
    helpful: int = 1,
    reason: str | None = None,
    operator: str | None = None,
) -> dict[str, Any]:
    """``POST /qa/feedback`` —— 落到日志 + 返回归档形状。

    ``jac_agent.jac_message`` 表已建但 Phase D 才接 DAO，这里先把反馈写进结构化
    日志（可直接被 ``tools/report_regression.py`` 之外的脚本采集），并如实返回
    ``persisted: False``。
    """
    record = {
        "threadId": _text(thread_id),
        "messageId": _text(message_id) or None,
        "helpful": bool(int(helpful or 0)),
        "reason": _text(reason) or None,
        "operator": _text(operator) or None,
        "at": fmt_time(now()),
    }
    logger.info("[qa.feedback] %s", json.dumps(record, ensure_ascii=False))
    return {**record, "persisted": False, "generatedAt": fmt_time(now())}
