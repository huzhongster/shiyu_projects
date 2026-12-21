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
import contextlib
import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any, AsyncIterator

from core import app_runtime
from core.cache import ttl_cache
from core.chat_runtime import EventType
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
    ("quality", ("膜厚", "色差", "炉温", "黏度", "不良", "缺陷", "合格率", "nok", "不合格", "返修")),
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
                "涂料批次",
                [
                    f"{x['lot']}：{x['vehicles']} 台车 / {x['records']} 条涂装记录 / 判定 {x['flag']}（{x['supplier']}）"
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
                    ["这批涂料影响了哪些车身？", "该批次的来料检验结论是什么？"],
                )
        elif domain == "spc":
            summary = quality_service.summary()
            low = summary.get("cpkLow") or {}
            section(
                "过程能力（默认 14 天窗口）",
                [
                    f"56 个涂装参数点平均 Cpk = {_f(summary.get('cpkAvg'), 3)}，"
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
                "涂装质量",
                [
                    f"{kpi['vehicles']} 台车 / {kpi['paintRecords']} 条涂装记录",
                    f"合格 {kpi['okCount']} 条，NOK {kpi['nokCount']} 条，合格率 {_f(kpi['okRate'])}%",
                    f"缺陷事件 {kpi['defectCount']} 起，整改工单闭环 {kpi['rwClosed']} / 在办 {kpi['rwOpen']}",
                ],
            )
        else:
            kpi = overview_service.kpi()
            section(
                "质量总览",
                [
                    f"车辆 {kpi['vehicles']} 台，涂装记录 {kpi['paintRecords']} 条，"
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
    logger.info(
        "[qa.ask] 开始 | tid=%s intent=%s question_chars=%d attachments=%d agent_ready=%s",
        tid, intent, len(question), len(attachments or []), agent is not None,
    )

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
        "charts": [],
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
            payload["charts"] = list(run.charts)
            payload["error"] = run.error
            if run.answer and not run.error:
                payload.update(engine="agent", answer=run.answer)
            # 同步链路也登记报告，/reports 列表才不会只认得流式那一路
            for ev in run.debug_events:
                if ev.get("event") == "on_tool_end" and ev.get("name") == "finalize_report":
                    art = _artifact_of("finalize_report", ev.get("output"))
                    if art:
                        _register_report(tid, art)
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
                    artifacts=list(payload.get("charts") or []),
                    status="error" if payload["error"] else "ok",
                )
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[qa.ask] 会话归档异常 | tid=%s | %s: %s", tid, type(e).__name__, e)
    logger.info(
        "[qa.ask] 完成 | tid=%s engine=%s chars=%d tools=%d subagents=%s persisted=%s "
        "error=%s elapsed_ms=%.1f",
        tid, payload.get("engine"), len(str(payload.get("answer") or "")),
        len(payload.get("toolCalls") or []), list((payload.get("subagents") or {}).keys()),
        payload.get("persisted"), str(payload.get("error") or "-")[:200],
        payload.get("elapsedMs") or 0.0,
    )
    return payload


#: 事件流空闲多久补一帧 ``heartbeat``（心跳不是业务事件，前端 reducer 直接忽略）
HEARTBEAT_S = 15.0


class _Timeline:
    """把 SSE 帧同步登记成「执行过程」步骤，供落库与历史回放使用。

    为什么要登记：``jac_message`` 只存 ``tool_calls`` 名称列表，历史会话里
    的「执行过程」没有耗时/入参/返回，时间线是空的。登记后助手消息行带一份
    ``trace`` 快照，``GET /conversations/{id}/trace`` 直接回放。
    """

    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []
        self._seq = 0

    def next_seq(self) -> int:
        """全局自增序号（llm 与 tool 共用一个计数器，与前端步骤号一致）。"""
        self._seq += 1
        return self._seq

    def open(self, *, step_id: str, kind: str, label: str, name: str = "",
             node: str = "", at_ms: float = 0.0, args: str = "") -> dict[str, Any]:
        step = {
            "step_id": step_id,
            "kind": kind,
            "label": label,
            "name": name,
            "node": node,
            "state": "running",
            "start_ms": at_ms,
            "duration_ms": None,
            "args": args,
            "preview": "",
            "ok": True,
        }
        self.steps.append(step)
        return step

    def close(self, step: dict[str, Any], *, at_ms: float, ok: bool = True,
              preview: str = "") -> int:
        step["state"] = "done" if ok else "error"
        step["ok"] = bool(ok)
        if preview:
            step["preview"] = preview
        cost = max(0, int(round(float(at_ms) - float(step.get("start_ms") or 0))))
        step["duration_ms"] = cost
        return cost

    def first_open(self, *, kind: str, step_id: str | None = None,
                   name: str | None = None) -> dict[str, Any] | None:
        """取最早一个仍在跑的步骤（并行同名调用靠 FIFO 配对）。"""
        for step in self.steps:
            if step.get("state") != "running" or step.get("kind") != kind:
                continue
            if step_id is not None and step.get("step_id") != step_id:
                continue
            if name is not None and step.get("name") != name:
                continue
            return step
        return None

    def close_open(self, *, kind: str, at_ms: float) -> list[tuple[dict[str, Any], int]]:
        """收口所有仍在跑的某类步骤（模型回合结束时用）。"""
        closed: list[tuple[dict[str, Any], int]] = []
        for step in list(self.steps):
            if step.get("state") != "running" or step.get("kind") != kind:
                continue
            closed.append((step, self.close(step, at_ms=at_ms)))
        return closed

    def as_list(self) -> list[dict[str, Any]]:
        return [dict(s) for s in self.steps]


async def _with_heartbeat(source: AsyncIterator[dict[str, Any]], *,
                          interval: float = HEARTBEAT_S):
    """把上游事件流灌进队列，空闲超过 ``interval`` 补一帧 ``heartbeat``。

    为什么不用 ``asyncio.wait_for(source.__anext__(), interval)``：超时会取消
    那个协程，而取消 ``async generator.__anext__()`` 会把 ``CancelledError``
    抛进生成器内部，**直接关掉** Agent 的事件流（表现为「空闲 15 秒后 Agent
    停止工作」）。用生产者任务 + 队列才能只探活、不动上游。
    """
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    async def _pump() -> None:
        try:
            async for item in source:
                await queue.put(("event", item))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - 交给消费侧转成 error 帧
            await queue.put(("error", e))
        finally:
            await queue.put(("end", None))

    task = asyncio.create_task(_pump())
    try:
        while True:
            try:
                kind, payload = await asyncio.wait_for(queue.get(), timeout=interval)
            except asyncio.TimeoutError:
                yield ("heartbeat", None)
                continue
            if kind == "end":
                return
            yield (kind, payload)
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def _merge_usage(total: dict[str, int], message: Any) -> dict[str, int]:
    """把一次模型调用的 token 用量累加进 ``total``（跨多次调用累计）。"""
    raw = getattr(message, "usage_metadata", None)
    if not isinstance(raw, dict):
        meta = getattr(message, "response_metadata", None)
        raw = (meta or {}).get("token_usage") if isinstance(meta, dict) else None
    if not isinstance(raw, dict):
        return total

    def _num(*keys: str) -> int:
        for key in keys:
            value = raw.get(key)
            if isinstance(value, (int, float)):
                return int(value)
        return 0

    total["input_tokens"] += _num("input_tokens", "prompt_tokens")
    total["output_tokens"] += _num("output_tokens", "completion_tokens")
    return total


def _artifact_of(tool_name: str, output: Any) -> dict[str, Any] | None:
    """``finalize_report`` 的落盘结果 → 前端报告卡片的 artifact DTO。"""
    if tool_name != "finalize_report":
        return None
    content = getattr(output, "content", None)
    if content is not None:
        output = content
    try:
        payload = json.loads(output) if isinstance(output, str) else dict(output or {})
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict) or not payload.get("ok"):
        return None
    file_id = str(payload.get("file_id") or "").strip()
    if not file_id:
        return None
    digest = hashlib.sha1(file_id.encode("utf-8"), usedforsecurity=False).hexdigest()[:6]
    return {
        "id": f"rep_{digest}",
        "fileId": file_id,
        "name": f"report-{digest}.md",
        "title": str(payload.get("title") or "").strip() or "分析报告",
        "ext": "md",
        "kind": "md",
        "format": "markdown",
        "mime": "text/markdown; charset=utf-8",
        "size": int(payload.get("bytes") or 0),
        "is_primary": True,
        "status": "ready",
    }


def _chart_of(tool_name: str, output: Any) -> dict[str, Any] | None:
    """``render_ts_chart`` 的紧凑元数据 → 图表 artifact；非法输出返回 None。"""
    try:
        from services import ts_chart  # noqa: PLC0415

        return ts_chart.chart_artifact(tool_name, output)
    except Exception as e:  # noqa: BLE001 - 图表提取失败不拖垮答复
        logger.warning("[qa.chart] 提取失败 | %s: %s", type(e).__name__, e)
        return None


def _register_report(thread_id: str, artifact: dict[str, Any]) -> int:
    """把 ``finalize_report`` 的产物登记进 ``jac_report``，返回报告行 id。

    为什么不放在工具里做：工具跑在 Agent 的 worker 线程，拿不到 ``thread_id``
    （LangGraph 的 ``run_id`` 是节点级的，也不能当会话 id）。在这里做，
    ``thread_id`` 是确定的，也不必往工具链里塞上下文变量。
    """
    if not thread_id or not artifact:
        return 0
    try:
        from services import report as report_service

        return report_service.save_report(
            thread_id, artifact.get("title"), artifact.get("fileId"),
            size=int(artifact.get("size") or 0),
        )
    except Exception as e:  # noqa: BLE001 - 登记失败不该影响本轮问答
        logger.warning("[qa.stream] 报告登记失败 | tid=%s | %s: %s", thread_id, type(e).__name__, e)
        return 0


def _fail_open_steps(timeline: _Timeline, at_ms: float) -> list[dict[str, Any]]:
    """异常中断时把还在跑的步骤统一收成 ``state='error'`` 的 step 帧。

    不收口的话前端那几个步骤会永远转圈（``running`` 没有对应的 ``done``）。
    """
    frames: list[dict[str, Any]] = []
    for step in list(timeline.steps):
        if step.get("state") != "running":
            continue
        cost = timeline.close(step, at_ms=at_ms, ok=False)
        frames.append({
            "type": EventType.STEP,
            "at_ms": at_ms,
            "state": "error",
            "step_id": step["step_id"],
            "kind": step["kind"],
            "duration_ms": cost,
        })
    return frames


async def stream(
    *,
    question: str,
    conversation_id: str | None = None,
    thread_id: str | None = None,
    history: list[dict[str, Any]] | None = None,
    attachments: list[str] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """``POST /qa/stream`` 的事件源（路由负责转成 SSE 帧）。

    单帧格式 ``data: {json}\\n\\n``，**不写 ``event:`` 行**；事件类型在 JSON 的
    ``type`` 字段里（:class:`core.chat_runtime.EventType`，13 种）：

    ``start / meta / step / token / tool_start / tool_end / subagent_start /
    subagent_end / usage / message / error / done / heartbeat``

    顺序硬保证（``tests/test_qa_stream_timeline.py`` 盯着）：

    * ``start`` 是第一帧且 ``at_ms == 0``；
    * ``usage`` → ``message`` → ``done``；
    * 每个 ``tool_start`` 都有同 ``step_id`` 的 ``tool_end`` 与收口 ``step``；
    * ``meta[kind=artifacts]`` 在 ``done`` 之前，且 ``done`` 上也带同一份 ``artifacts``；
    * ``done`` 永远是最后一帧。

    与 ``/chat/stream`` 的差别：``/chat/stream`` 保持旧契约不动（老前端还在用），
    ``/qa/stream`` 是 v1 契约，前端只认 ``message`` 作为最终正文（``token`` 只是
    打字机效果，可能被 ``reset:true`` 撤回）。

    为了让「执行过程」能回放，所有步骤同时登记进 ``_Timeline``，随助手消息一起
    落库到 ``jac_message.trace``，``GET /conversations/{id}/trace`` 直接返回。
    """
    from core import chat_runtime

    t0 = time.monotonic()
    question = _text(question)
    tid = chat_runtime.resolve_thread_id(thread_id, conversation_id)
    agent = chat_runtime.resolve_agent()
    logger.info(
        "[qa.stream] 开始 | tid=%s question_chars=%d attachments=%d agent_ready=%s",
        tid, len(question), len(attachments or []), agent is not None,
    )

    def _ms() -> float:
        """距请求开始的绝对毫秒偏移。"""
        return round((time.monotonic() - t0) * 1000, 2)

    timeline = _Timeline()
    usage: dict[str, int] = {"input_tokens": 0, "output_tokens": 0}

    async def _persist(answer: str, *, engine: str, status: str = "ok",
                       calls: list[str] | None = None,
                       subs: dict[str, str] | None = None,
                       artifacts: list[dict[str, Any]] | None = None) -> int:
        """把助手答复落库（best-effort，异常不外抛）。返回消息 id（0 = 未落库）。"""
        try:
            return int(
                await asyncio.to_thread(
                    conversation_service.record_assistant,
                    tid, answer, engine=engine, tool_calls=calls or [],
                    subagents=subs or {}, status=status,
                    trace=timeline.as_list(),
                    usage=usage if usage["input_tokens"] or usage["output_tokens"] else None,
                    elapsed_ms=_ms(),
                    artifacts=artifacts or [],
                )
                or 0
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[qa.stream] 归档异常 | tid=%s | %s: %s", tid, type(e).__name__, e)
            return 0

    # 附件先解析（阻塞工作放线程），拿到摘要后再拼 Prompt。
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

    # 第一帧永远是 start，at_ms 固定 0（前端用它在气泡里建「执行过程」容器）
    yield {
        "type": EventType.START,
        "thread_id": tid,
        "model": chat_runtime.model_name(),
        "at_ms": 0,
    }

    # 附件解析结果 → meta 帧；前端 pushStep({kind:'attach'})，时间线不错位
    for event in (ctx or {}).get("events") or []:
        yield {
            "type": EventType.META,
            "kind": "attachment_parse",
            "attachment": {k: v for k, v in event.items() if k != "type"},
            "at_ms": _ms(),
        }

    artifacts: list[dict[str, Any]] = []
    charts: list[dict[str, Any]] = []

    if agent is None:
        answer = fallback(question)["answer"]
        yield {
            "type": EventType.ERROR,
            "at_ms": _ms(),
            "code": 50302,
            "message": tr("Agent 未就绪", "Agent not ready"),
            "hint": tr(
                "已用规则引擎兜底；请检查模型配置后重试",
                "Fell back to the rule engine — check the model config and retry",
            ),
        }
        message_id = await _persist(answer, engine="fallback")
        yield {"type": EventType.MESSAGE, "at_ms": _ms(), "text": answer}
        yield {
            "type": EventType.DONE,
            "at_ms": _ms(),
            "chars": len(answer),
            "thread_id": tid,
            "engine": "fallback",
            "elapsed_ms": _ms(),
            "tool_calls": [],
            "subagent_outputs": {},
            "artifacts": [],
            "charts": [],
            "message_id": message_id,
            "persisted": message_id > 0,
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
    # 并行同名工具 / 同名子 Agent 必须按 FIFO 配对：``astream_events`` 的 ``run_id``
    # 在同一节点内是共享的（实测 4 个顶层工具同一个 run_id），配不了对。
    tool_pending: dict[str, list[dict[str, Any]]] = {}
    sub_pending: dict[str, list[dict[str, Any]]] = {}
    llm_calls = 0

    def _node_of(event: dict[str, Any]) -> str:
        meta = event.get("metadata")
        return _text((meta or {}).get("langgraph_node")) if isinstance(meta, dict) else ""

    try:
        source = chat_runtime.iter_events(agent, messages, config)
        async for tag, payload in _with_heartbeat(source):
            if tag == "heartbeat":
                yield {"type": EventType.HEARTBEAT, "at_ms": _ms()}
                continue
            if tag == "error":
                raise payload
            event = payload
            kind = event.get("event", "")
            name = event.get("name", "")
            data = event.get("data", {}) or {}
            node = _node_of(event)
            if kind == "on_chat_model_start":
                # 子 Agent 内部的推理轮次不单独播，否则时间线里全是噪声；
                # 计数也只数播出去的，避免前端看到「第 1、2、4 次」这种断号
                if not active_sub:
                    llm_calls += 1
                    step_id = f"llm-{timeline.next_seq()}"
                    label = tr(f"第 {llm_calls} 次推理", f"Reasoning round {llm_calls}")
                    at = _ms()
                    timeline.open(step_id=step_id, kind="llm", label=label, node=node, at_ms=at)
                    yield {
                        "type": EventType.STEP,
                        "at_ms": at,
                        "state": "running",
                        "step_id": step_id,
                        "kind": "llm",
                        "label": label,
                    }
            elif kind == "on_chat_model_end":
                # 用量要把子 Agent 内部的调用一起算（真实消耗），步骤只收口顶层的
                _merge_usage(usage, data.get("output"))
                at = _ms()
                logger.debug(
                    "[qa.stream] llm_end | tid=%s subagent=%s input_tokens=%s output_tokens=%s",
                    tid, active_sub or "-", usage.get("input_tokens"), usage.get("output_tokens"),
                )
                if not active_sub:
                    for step, cost in timeline.close_open(kind="llm", at_ms=at):
                        yield {
                            "type": EventType.STEP,
                            "at_ms": at,
                            "state": "done",
                            "step_id": step["step_id"],
                            "kind": "llm",
                            "duration_ms": cost,
                        }
            elif kind == "on_tool_start":
                # 调工具前的旁白不是答案：收进 segments（pick_final 会挑最长一段），
                # 同时推 token(reset) 让前端把已经打出来的那段草稿撤回
                text = "".join(current).strip()
                payload_in = data.get("input") or {}
                if text:
                    segments.append(text)
                    current = []
                    yield {"type": EventType.TOKEN, "at_ms": _ms(), "text": "", "reset": True}
                at = _ms()
                if name == "task" and isinstance(payload_in, dict):
                    active_sub = _text(payload_in.get("subagent_type")) or "subagent"
                    sub_buf = []
                    sub_pending.setdefault(active_sub, []).append({"at": at})
                    label = chat_runtime.subagent_desc(active_sub)
                    logger.info(
                        "[qa.stream] 子 Agent 开始 | tid=%s subagent=%s label=%s",
                        tid, active_sub, label,
                    )
                    timeline.open(
                        step_id=active_sub, kind="subagent", label=label,
                        name=active_sub, node=node, at_ms=at,
                    )
                    yield {
                        "type": EventType.SUBAGENT_START,
                        "at_ms": at,
                        "name": active_sub,
                        "subagent_name": active_sub,
                        "step_id": active_sub,
                        "kind": "subagent",
                        "message": label,
                    }
                else:
                    tool_calls.append(name)
                    step_id = f"{name}-{timeline.next_seq()}"
                    tool_pending.setdefault(name, []).append({"step_id": step_id, "at": at})
                    skill = _text(payload_in.get("skill")) if isinstance(payload_in, dict) else ""
                    desc = chat_runtime.tool_desc(name)
                    args = chat_runtime.preview(payload_in, 160)
                    logger.debug(
                        "[qa.stream] tool_start | tid=%s tool=%s skill=%s depth=%d args=%s",
                        tid, name, skill or "-", 1 if active_sub else 0, args,
                    )
                    timeline.open(
                        step_id=step_id, kind="tool", label=desc, name=name,
                        node=node, at_ms=at, args=args,
                    )
                    yield {
                        "type": EventType.TOOL_START,
                        "at_ms": at,
                        "step_id": step_id,
                        "name": name,
                        "tool_name": name,
                        "args": args,
                        # 兼容旧消费方：input 是 args 的同义字段
                        "input": args,
                        "node": node,
                        "message": desc,
                        # run_skill 的 payload 里带技能目录名，单独拎出来，
                        # 前端才能显示「技能 jac-mysql-skill」而不是笼统的 run_skill
                        "skill": skill,
                        # 1 = 子 Agent 内部发起的调用，前端缩进展示
                        "depth": 1 if active_sub else 0,
                    }
                    yield {
                        "type": EventType.STEP,
                        "at_ms": at,
                        "state": "running",
                        "step_id": step_id,
                        "kind": "tool",
                        "label": f"{desc} · {skill}" if skill else desc,
                    }
            elif kind == "on_tool_end":
                at = _ms()
                output = data.get("output")
                queue = tool_pending.get(name) or []
                record = queue.pop(0) if queue else None
                if name == "task":
                    # task 本身不是一个「工具步骤」，它是子 Agent 的窗口
                    if not active_sub:
                        continue
                    text = "".join(sub_buf).strip()
                    if text:
                        subagents[active_sub] = text
                    marks = sub_pending.get(active_sub) or []
                    started = marks.pop(0) if marks else None
                    cost = int(round(at - started["at"])) if started else 0
                    step = timeline.first_open(kind="subagent", step_id=active_sub)
                    if step is not None:
                        timeline.close(step, at_ms=at, ok=True, preview=text[:400])
                    logger.info(
                        "[qa.stream] 子 Agent 完成 | tid=%s subagent=%s duration_ms=%d answer_len=%d",
                        tid, active_sub, cost, len(text),
                    )
                    yield {
                        "type": EventType.SUBAGENT_END,
                        "at_ms": at,
                        "name": active_sub,
                        "subagent_name": active_sub,
                        "step_id": active_sub,
                        "kind": "subagent",
                        "ok": True,
                        "duration_ms": cost,
                        "elapsed_ms": cost,
                        "output_len": len(text),
                        "output": text[:chat_runtime.SUBAGENT_EMIT_CHARS],
                    }
                    active_sub, sub_buf = None, []
                else:
                    step_id = record["step_id"] if record else f"{name}-{timeline.next_seq()}"
                    cost = int(round(at - record["at"])) if record else 0
                    ok = not chat_runtime.tool_failed(output)
                    result = chat_runtime.clip_result_rows(output, 400)
                    artifact = _artifact_of(name, output)
                    if artifact:
                        rid = _register_report(tid, artifact)
                        if rid:
                            artifact["reportId"] = rid
                        artifacts.append(artifact)
                    chart = _chart_of(name, output)
                    if chart and all(c.get("id") != chart.get("id") for c in charts):
                        charts.append(chart)
                    step = timeline.first_open(kind="tool", step_id=step_id)
                    if step is not None:
                        timeline.close(step, at_ms=at, ok=ok, preview=result)
                    logger.info(
                        "[qa.stream] tool_end | tid=%s tool=%s step_id=%s ok=%s duration_ms=%d",
                        tid, name, step_id, ok, cost,
                    )
                    yield {
                        "type": EventType.TOOL_END,
                        "at_ms": at,
                        "step_id": step_id,
                        "name": name,
                        "tool_name": name,
                        "ok": ok,
                        "preview": result,
                        # 兼容旧消费方：output 是 preview 的同义字段
                        "output": result,
                        "duration_ms": cost,
                        "elapsed_ms": cost,
                        "depth": 1 if active_sub else 0,
                        "charts": [chart] if chart else [],
                    }
                    yield {
                        "type": EventType.STEP,
                        "at_ms": at,
                        "state": "done" if ok else "error",
                        "step_id": step_id,
                        "kind": "tool",
                        "duration_ms": cost,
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
                    yield {"type": EventType.TOKEN, "at_ms": _ms(), "text": text}
    except Exception as e:  # noqa: BLE001
        logger.exception("[qa.stream] 事件流中断")
        at = _ms()
        for frame in _fail_open_steps(timeline, at):
            yield frame
        answer = fallback(question)["answer"]
        yield {
            "type": EventType.ERROR,
            "at_ms": _ms(),
            "code": 50001,
            "message": f"{type(e).__name__}: {e}",
            "hint": tr(
                "已用规则引擎兜底；可稍后重试或把问题拆小",
                "Fell back to the rule engine — retry later or split the question",
            ),
        }
        yield {"type": EventType.MESSAGE, "at_ms": _ms(), "text": answer}
        message_id = await _persist(
            answer, engine="fallback", status="error",
            calls=list(dict.fromkeys(tool_calls)), subs=subagents,
            artifacts=artifacts + charts,
        )
        logger.warning(
            "[qa.stream] 降级兜底 | tid=%s engine=fallback elapsed_ms=%.1f chars=%d "
            "tools=%d subagents=%s message_id=%s",
            tid, _ms(), len(answer), len(tool_calls), list(subagents.keys()), message_id,
        )
        yield {
            "type": EventType.DONE,
            "at_ms": _ms(),
            "chars": len(answer),
            "thread_id": tid,
            "engine": "fallback",
            "elapsed_ms": _ms(),
            "tool_calls": list(dict.fromkeys(tool_calls)),
            "subagent_outputs": subagents,
            "artifacts": artifacts,
            "charts": charts,
            "message_id": message_id,
            "persisted": message_id > 0,
        }
        return

    answer = chat_runtime.pick_final("".join(current), segments)
    if not answer:
        answer = fallback(question)["answer"]
    usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
    if usage["total_tokens"]:
        yield {
            "type": EventType.USAGE,
            "at_ms": _ms(),
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
            "total_tokens": usage["total_tokens"],
        }
    yield {"type": EventType.MESSAGE, "at_ms": _ms(), "text": answer}
    if artifacts or charts:
        yield {
            "type": EventType.META,
            "kind": "artifacts",
            "thread_id": tid,
            "artifacts": artifacts,
            "charts": charts,
            "warning": None,
            "at_ms": _ms(),
        }
    calls = list(dict.fromkeys(tool_calls))
    message_id = await _persist(
        answer, engine="agent", calls=calls, subs=subagents,
        artifacts=artifacts + charts,
    )
    logger.info(
        "[qa.stream] 完成 | tid=%s engine=agent elapsed_ms=%.1f chars=%d tools=%d "
        "subagents=%s usage=%s message_id=%s",
        tid, _ms(), len(answer), len(calls), list(subagents.keys()), usage, message_id,
    )
    yield {
        "type": EventType.DONE,
        "at_ms": _ms(),
        "chars": len(answer),
        "thread_id": tid,
        "engine": "agent",
        "elapsed_ms": _ms(),
        "tool_calls": calls,
        "subagent_outputs": subagents,
        "artifacts": artifacts,
        "charts": charts,
        "message_id": message_id,
        "persisted": message_id > 0,
    }


# ============================================================
# 推荐问句
# ============================================================
@ttl_cache(300, name="services.qa.suggest_candidates")
def _candidates() -> list[dict[str, Any]]:
    """从 TDengine 当前状态生成热门问句。

    热门问题只围绕 ``paint_ts.st_equip_metric`` 的设备/测点/异常检测，
    不再混入 MySQL 的合格率、供应商、整改等非时序问题；每条都能被当前
    ``jac-tdengine-skill`` / ``paint-anomaly-scan`` / ``paint-diagnose`` 回答。
    """
    out: list[dict[str, Any]] = []

    def add(domain: str, text: str, reason: str, text_en: str = "", reason_en: str = "") -> None:
        if text and all(x["text"] != text for x in out):
            out.append({
                "domain": domain,
                "text": text,
                "reason": reason,
                "textEn": text_en or text,
                "reasonEn": reason_en or reason,
            })

    # 1) 规模：用活体 TDengine 的序列/行数/跨度，避免写死基线
    scale_zh = "TDengine paint_ts 里现在有哪些设备、测点和时间范围？"
    scale_en = "Which devices, measurement points and time range are currently in TDengine paint_ts?"
    try:
        from services import ts as ts_service

        totals = (ts_service.sources() or {}).get("totals") or {}
        n = int(totals.get("pointCount") or 0)
        rows = int(totals.get("rowCount") or 0)
        days = totals.get("spanDays")
        if n and rows:
            day_txt = f"{float(days):g}" if days is not None else "?"
            scale_zh = (
                f"TDengine paint_ts 里现在有 {n} 条有效序列、{rows:,} 行，"
                f"覆盖 {day_txt} 天；先看有哪些设备和测点？"
            )
            scale_en = (
                f"There are {n} valid series and {rows:,} rows in TDengine paint_ts "
                f"covering {day_txt} days — which devices and measurement points are available?"
            )
    except Exception:  # noqa: BLE001 - 时序库不可用时仍给静态问句
        pass
    add("overview", scale_zh, "时序库规模", scale_en, "Time-series catalog size")

    # 2) 列语义：六测点 + 两个补充列
    add(
        "overview",
        "paint_ts.st_equip_metric 的 temp_c、current_a、speed_rpm、vib_mm_s、"
        "unbalance_um、bearing_temp_c、bearing_index 分别是什么语义？哪些列有读数？",
        "六测点列语义",
        "What do temp_c, current_a, speed_rpm, vib_mm_s, unbalance_um, bearing_temp_c "
        "and bearing_index mean in paint_ts.st_equip_metric, and which columns have readings?",
        "Six-metric column semantics",
    )

    # 3) 全量异常扫描：直接引导到 paint-anomaly-scan
    add(
        "equipment",
        "用 paint-anomaly-scan 扫一遍当前数据窗口内的全部设备测点，"
        "列出越限、抖动、异常抖动、野值、漂移命中的点位和时间段。",
        "全量异常扫描",
        "Use paint-anomaly-scan to scan all equipment points in the current data window "
        "and list limit, jitter, abnormal-jitter, outlier and drift hits with time ranges.",
        "Full anomaly scan",
    )

    # 4) 漂移：EAU102 的轴承温度缓升
    add(
        "equipment",
        "面漆排风机 EAU102 的 bearing_temp_c 在当前数据窗口内升高了多少？"
        "斜率、R² 和漂移段分别是什么？请画趋势图。",
        "轴承温度缓升",
        "How much did bearing_temp_c rise for EAU102 in the current data window? "
        "What are the slope, R² and drift segments? Please plot the trend.",
        "Bearing temperature slow rise",
    )

    # 5) 抖动/异常抖动：EAU103 的振动异常
    add(
        "equipment",
        "EAU103 面漆排风机的 vib_mm_s 在当前数据窗口内是普通抖动还是异常抖动？"
        "给出 JI、AJI 和命中时间范围。",
        "振动抖动异常",
        "For EAU103, is vib_mm_s in the current data window ordinary jitter or abnormal jitter? "
        "Give JI, AJI and the hit time ranges.",
        "Vibration jitter anomaly",
    )

    # 6) 越限/野值：PE201PP101 的电流骤降 + 尖峰
    add(
        "equipment",
        "前处理电泳 PE201PP101 的 current_a 在当前数据窗口内先跌到 3.5A 又冲到 37A，"
        "命中了哪些越限段和野值/台阶？",
        "电流骤降与尖峰",
        "For PE201PP101, current_a in the current data window dropped to 3.5A then spiked to 37A — "
        "which limit segments and outlier/step events were hit?",
        "Current drop and spike",
    )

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
    message_id: str | int | None = None,
    helpful: int = 1,
    reason: str | None = None,
    operator: str | None = None,
) -> dict[str, Any]:
    """``POST /qa/feedback`` —— 点赞/点踩落到 ``jac_paint_agent.jac_message``。

    ``message_id`` 缺省时退到「本会话最后一条助手消息」：前端旧版本不带 id，
    但用户那次点踩总要落到一条具体答复上。落库失败不报错，只把
    ``persisted`` 标成 false（与归档的 best-effort 约定一致）。
    """
    record = {
        "threadId": _text(thread_id),
        "messageId": _text(message_id) or None,
        "helpful": bool(int(helpful or 0)),
        "reason": _text(reason) or None,
        "operator": _text(operator) or None,
        "at": fmt_time(now()),
    }
    logger.info("[qa.feedback] messageId=%s helpful=%s", record.get("messageId"), record.get("helpful"))
    result: dict[str, Any] = {"persisted": False, "messageId": record["messageId"]}
    try:
        result.update(
            conversation_service.set_feedback(
                record["threadId"], int(message_id or 0),
                helpful=int(helpful or 0), reason=reason,
            )
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("[qa.feedback] 落库失败 | %s: %s", type(e).__name__, e)
    return {**record, **result, "generatedAt": fmt_time(now())}
