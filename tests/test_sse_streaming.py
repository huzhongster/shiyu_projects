# -*- coding: utf-8 -*-
"""SSE 事件流契约：13 种事件名、顺序、时间戳单调、工具配对。"""
from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk

from core.agent_factory import build_agent
from core.chat_runtime import EventType, clip_result_rows, sse_headers, sse_pack, stream_answer
from tests.support.fake_llm import FakeToolChatModel, scripted


class _ScriptedGraph:
    """直接吐预置事件的假图，用来复现并行子代理的 token 交错。"""

    def __init__(self, events: list[dict[str, Any]]) -> None:
        self._events = events

    async def astream_events(self, *args: Any, **kwargs: Any):  # noqa: ANN401
        for event in self._events:
            yield event


def _chunk_event(ns: str, text: str) -> dict[str, Any]:
    return {
        "event": "on_chat_model_stream",
        "run_id": "same-node-run-id",
        "metadata": {"checkpoint_ns": ns, "langgraph_node": "model"},
        "data": {"chunk": AIMessageChunk(content=text)},
    }


def _end_event(ns: str, text: str) -> dict[str, Any]:
    return {
        "event": "on_chat_model_end",
        "run_id": "same-node-run-id",
        "metadata": {"checkpoint_ns": ns, "langgraph_node": "model"},
        "data": {"output": AIMessage(content=text)},
    }



def _drain(agent: Any, text: str, **kwargs: Any) -> list[dict[str, Any]]:
    async def collect() -> list[dict[str, Any]]:
        return [event async for event in stream_answer(agent, text, **kwargs)]

    return asyncio.run(collect())


def _visible_text(events: list[dict[str, Any]]) -> str:
    """按前端语义回放 token 帧：遇到 ``reset`` 就清空已显示文本。"""
    text = ""
    for event in events:
        if event["type"] != EventType.TOKEN:
            continue
        if event.get("reset"):
            text = ""
        else:
            text += event["text"]
    return text


def test_event_names_are_stable() -> None:
    assert len(EventType.ALL) == 13
    assert set(EventType.ALL) == {
        "start", "step", "token", "tool_start", "tool_end", "subagent_start",
        "subagent_end", "usage", "message", "error", "done", "heartbeat", "meta",
    }


def test_sse_headers_disable_proxy_buffering() -> None:
    headers = sse_headers()
    assert headers["Content-Type"].startswith("text/event-stream")
    assert headers["X-Accel-Buffering"] == "no"
    assert "no-cache" in headers["Cache-Control"]


def test_sse_pack_is_a_single_data_frame() -> None:
    frame = sse_pack({"type": "token", "text": "中文"})
    assert frame.startswith("data: ") and frame.endswith("\n\n")
    assert json.loads(frame[6:].strip())["text"] == "中文"
    assert frame.count("\n\n") == 1


def test_plain_answer_stream() -> None:
    agent = build_agent(llm=scripted("最终答案"))
    events = _drain(agent, "你好", thread_id="sse-plain")
    types = [event["type"] for event in events]

    assert types[0] == EventType.START
    assert types[-1] == EventType.DONE
    assert EventType.MESSAGE in types
    assert [event["at_ms"] for event in events] == sorted(event["at_ms"] for event in events)

    message = next(event for event in events if event["type"] == EventType.MESSAGE)
    assert "最终答案" in message["text"]
    assert events[-1]["chars"] == len(message["text"])


def test_steps_are_paired_running_then_done() -> None:
    agent = build_agent(llm=scripted("第一步", "第二步"))
    events = _drain(agent, "两轮", thread_id="sse-steps")
    steps = [event for event in events if event["type"] == EventType.STEP]
    running = [event for event in steps if event["state"] == "running"]
    done = [event for event in steps if event["state"] == "done"]
    assert running and len(running) == len(done)
    assert {event["step_id"] for event in running} == {event["step_id"] for event in done}
    assert all(event["duration_ms"] >= 0 for event in done)


def test_tool_events_are_paired_by_name_and_order() -> None:
    model = FakeToolChatModel(
        responses=[
            AIMessage(content="", tool_calls=[{"name": "list_mes_skills", "args": {}, "id": "c1"}]),
            AIMessage(content="技能已列出"),
        ]
    )
    events = _drain(build_agent(llm=model), "列技能", thread_id="sse-tool")
    starts = [event for event in events if event["type"] == EventType.TOOL_START]
    ends = [event for event in events if event["type"] == EventType.TOOL_END]
    assert len(starts) == len(ends) == 1
    assert starts[0]["name"] == ends[0]["name"] == "list_mes_skills"
    assert starts[0]["step_id"] == ends[0]["step_id"]
    assert ends[0]["ok"] is True
    assert "fmg-mes" in ends[0]["preview"]


def test_preamble_before_tool_call_is_not_part_of_answer() -> None:
    """带工具调用那一轮的文字是调度旁白，不能混进最终答案。"""
    model = FakeToolChatModel(
        responses=[
            AIMessage(
                content="我先查一下字典技能，再核实表结构。",
                tool_calls=[{"name": "list_mes_skills", "args": {}, "id": "c1"}],
            ),
            AIMessage(content="## 结论\n\n最终答案。"),
        ]
    )
    events = _drain(build_agent(llm=model), "追溯怎么查", thread_id="sse-preamble")
    message = next(event for event in events if event["type"] == EventType.MESSAGE)
    assert message["text"].startswith("## 结论")
    assert "我先查一下" not in message["text"]
    # 旁白可能实时推给前端了，但必须紧跟一条 reset 撤回去
    assert any(event.get("reset") for event in events)
    assert "我先查一下" not in _visible_text(events)
    assert "最终答案" in _visible_text(events)


def test_answer_tokens_arrive_before_message_event() -> None:
    """正文要随模型流式到达，而不是等 message 事件一次性给。"""
    events = _drain(build_agent(llm=scripted("逐字出现的答案")), "流式", thread_id="sse-live")
    types = [event["type"] for event in events]
    assert EventType.TOKEN in types
    assert types.index(EventType.TOKEN) < types.index(EventType.MESSAGE)


def test_stream_reports_model_errors_as_events() -> None:
    class Boom(FakeToolChatModel):
        def _next(self, messages):  # noqa: D102, ANN001
            raise RuntimeError("模型炸了")

    agent = build_agent(llm=Boom())
    events = _drain(agent, "触发错误", thread_id="sse-error")
    errors = [event for event in events if event["type"] == EventType.ERROR]
    assert errors, [event["type"] for event in events]
    assert errors[0]["code"] == 50001
    assert events[-1]["type"] == EventType.DONE


def test_parallel_subagent_streams_do_not_interleave() -> None:
    """主代理 + 子代理并行时，两路 token 交错到达也不能拼成乱码。"""
    top_ns = "model:top-task"
    inner_ns = "tools:abc|model:sub-task"
    events = _ScriptedGraph(
        [
            _chunk_event(top_ns, "【主】"),
            _chunk_event(inner_ns, "子代理内部推理"),
            _chunk_event(top_ns, "真实答案"),
            _end_event(inner_ns, "子代理内部推理"),
            _end_event(top_ns, "【主】真实答案"),
        ]
    )
    got = _drain(events, "并行", thread_id="sse-parallel")
    message = next(event for event in got if event["type"] == EventType.MESSAGE)
    assert message["text"] == "【主】真实答案"
    assert "子代理内部推理" not in message["text"]
    assert _visible_text(got) == "【主】真实答案"


def test_subagent_answer_is_used_only_as_whole_fallback() -> None:
    """顶层没有任何答复时，兜底取子代理最后一段完整文本，而不是拼接。"""
    inner_ns = "tools:abc|model:sub-task"
    events = _ScriptedGraph(
        [
            _chunk_event(inner_ns, "第一段"),
            _end_event(inner_ns, "第一段"),
            _chunk_event("tools:def|model:sub2", "第二段更长"),
            _end_event("tools:def|model:sub2", "第二段更长"),
        ]
    )
    got = _drain(events, "兜底", thread_id="sse-fallback")
    message = next(event for event in got if event["type"] == EventType.MESSAGE)
    assert message["text"] == "第二段更长"
    # 兜底文本不能既实时推过又整段补发（会拼成「第一段第二段更长」）
    assert _visible_text(got) == "第二段更长"


def test_subagent_round_streams_live_when_top_is_silent() -> None:
    """答案由子代理产出时也要逐 token 出字，而不是等 MESSAGE 一次性给。"""
    inner_ns = "tools:abc|model:sub-task"
    events = _ScriptedGraph(
        [
            _chunk_event(inner_ns, "子代理"),
            _chunk_event(inner_ns, "逐字产出"),
            _end_event(inner_ns, "子代理逐字产出"),
        ]
    )
    got = _drain(events, "子代理流式", thread_id="sse-inner-live")
    types = [event["type"] for event in got]
    assert EventType.TOKEN in types
    assert types.index(EventType.TOKEN) < types.index(EventType.MESSAGE)
    assert _visible_text(got) == "子代理逐字产出"
    message = next(event for event in got if event["type"] == EventType.MESSAGE)
    assert message["text"] == "子代理逐字产出"


def test_top_level_answer_takes_over_from_subagent_lane() -> None:
    """子代理先占过通道，主代理最终答案到达时要先撤回再接管。"""
    inner_ns = "tools:abc|model:sub-task"
    top_ns = "model:top-task"
    events = _ScriptedGraph(
        [
            _chunk_event(inner_ns, "子代理草稿"),
            _end_event(inner_ns, "子代理草稿"),
            _chunk_event(top_ns, "最终答案"),
            _end_event(top_ns, "最终答案"),
        ]
    )
    got = _drain(events, "接管", thread_id="sse-takeover")
    assert any(event.get("reset") for event in got)
    assert _visible_text(got) == "最终答案"
    message = next(event for event in got if event["type"] == EventType.MESSAGE)
    assert message["text"] == "最终答案"


def test_tool_preview_folds_long_result_tables() -> None:
    """工具返回的结果集明细不进前端：只留表头 + 前几行 + 「另有 N 行」。"""
    rows = "\n".join(f"| {index} | 值{index} |" for index in range(40))
    raw = "命中 40 行：\n\n| id | v |\n|---|---|\n" + rows
    preview = clip_result_rows(raw)
    assert preview.startswith("命中 40 行：")
    assert "另有 37 行明细已省略" in preview
    assert "| 0 |" in preview and "| 2 |" in preview
    assert "| 3 |" not in preview


def test_tool_preview_keeps_short_text_and_ignores_blank_separators() -> None:
    assert clip_result_rows("ok：12 行") == "ok：12 行"
    assert clip_result_rows(None) == ""
    # 「a|b」后面跟空行不能误判成表格分隔行
    assert clip_result_rows("a|b\n\n结论：ok") == "a|b\n\n结论：ok"


def test_chat_endpoint_without_llm_is_503(client: Any, llm_ready: bool) -> None:
    """未配 key 时 /chat 必须 503 + 50302。

    配了 key 就走上游真实调用，这条降级分支无从触发 —— 直接 skip 而不是失败。
    """
    if llm_ready:
        pytest.skip("已配置 LLM_API_KEY，/chat 降级分支不适用")
    response = client.post("/chat", json={"message": "你好", "thread_id": "no-llm"})
    assert response.status_code == 503
    payload = response.json()
    assert payload["code"] == 50302
    assert payload["data"] is None


@pytest.mark.parametrize("path", ["/chat/health", "/chat/sessions"])
def test_chat_aux_endpoints(client: Any, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 200
