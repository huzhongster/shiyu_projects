"""``/qa/stream`` 事件契约 —— 前端「执行过程」时间线依赖的元数据。

时间线要正确，事件里必须带够信息：

* ``at_ms`` —— 距请求开始的绝对偏移，前端靠它把「开始/结束」配对算耗时；
* ``tool_end.elapsed_ms`` —— 真实墙钟差（曾经硬编码 0.0）；
* ``skill`` —— ``run_skill`` 的技能目录名，否则只能显示笼统的 run_skill；
* ``depth`` —— 子 Agent 内部的调用要缩进展示。

这里用一个假 agent 走一遍 ``services.qa.stream()``，不碰真 LLM / 真库。
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from core import chat_runtime
from services import qa as qa_service


# ============================================================
# 假 agent：按脚本吐 astream_events 事件
# ============================================================
class _FakeToolMessage:
    """够像 ToolMessage 即可：``preview()`` 只读 ``content``。"""

    def __init__(self, content: str) -> None:
        self.content = content


def _chunk(text: str) -> SimpleNamespace:
    return SimpleNamespace(content=text, additional_kwargs={}, reasoning_content="")


# 一次真实形状的运行：推理 → 两个并行 mes_sql → 派子 Agent（内部调 run_skill）→ 收尾推理
_SCRIPT: list[dict[str, Any]] = [
    {"event": "on_chat_model_start", "name": "ChatOpenAI", "data": {"input": {}}},
    {
        "event": "on_tool_start",
        "name": "mes_sql",
        "data": {"input": {"sql": "select 1"}},
    },
    {
        "event": "on_tool_start",
        "name": "mes_sql",
        "data": {"input": {"sql": "select 2"}},
    },
    {
        "event": "on_tool_end",
        "name": "mes_sql",
        "data": {"output": _FakeToolMessage('{"ok": true, "rows": 1}')},
    },
    {
        "event": "on_tool_end",
        "name": "mes_sql",
        "data": {"output": _FakeToolMessage('{"ok": true, "rows": 2}')},
    },
    {
        "event": "on_tool_start",
        "name": "task",
        "data": {"input": {"subagent_type": "rca_investigator", "description": "根因"}},
    },
    {
        "event": "on_tool_start",
        "name": "run_skill",
        "data": {"input": {"skill": "jac-mysql-skill", "argv": ["--lot", "LOT-1"]}},
    },
    {
        "event": "on_tool_end",
        "name": "run_skill",
        "data": {"output": "skill stdout"},
    },
    # 子 Agent 自己也推理一轮：不播 log，它的输出从流式片段累积
    {"event": "on_chat_model_start", "name": "ChatOpenAI", "data": {"input": {}}},
    {"event": "on_chat_model_stream", "name": "ChatOpenAI", "data": {"chunk": _chunk("子 Agent 结论")}},
    {
        "event": "on_tool_end",
        "name": "task",
        "data": {"output": "子 Agent 结论"},
    },
    {"event": "on_chat_model_start", "name": "ChatOpenAI", "data": {"input": {}}},
    {"event": "on_chat_model_stream", "name": "ChatOpenAI", "data": {"chunk": _chunk("最终答案正文")}},
]


class _FakeAgent:
    async def astream_events(self, inputs: Any, config: Any = None, version: str = "v2"):
        for ev in _SCRIPT:
            # 让 at_ms 明显递增，便于断言配对没串行错位
            await asyncio.sleep(0)
            yield ev


def _run_stream(monkeypatch: pytest.MonkeyPatch, question: str = "测试问题") -> list[dict[str, Any]]:
    monkeypatch.setattr(chat_runtime, "resolve_agent", lambda: _FakeAgent())
    monkeypatch.setattr(chat_runtime, "graph_config", lambda tid, recursion_limit=0: {"configurable": {"thread_id": tid}})

    async def _collect() -> list[dict[str, Any]]:
        return [ev async for ev in qa_service.stream(question=question)]

    return asyncio.run(_collect())


def _of(events: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [e for e in events if e.get("type") == kind]


# ============================================================
# 事件契约
# ============================================================
def test_stream_starts_with_status_and_ends_with_done(monkeypatch):
    events = _run_stream(monkeypatch)
    assert events[0]["type"] == "status"
    assert events[0]["phase"] == "thinking"
    assert events[-1]["type"] == "done"
    assert events[-1]["engine"] == "agent"
    assert events[-1]["elapsed_ms"] > 0


def test_log_event_carries_at_ms_not_duration(monkeypatch):
    """推理轮次只播「什么时间开始」，耗时由前端用下一条事件配对算。"""
    logs = _of(_run_stream(monkeypatch), "log")
    # 顶层两轮（首轮 + 收尾），子 Agent 内部那轮不播
    assert [x["message"] for x in logs] == ["LLM 第 1 次推理", "LLM 第 2 次推理"], (
        "子 Agent 内部的推理轮次不该单独播，也不该占号"
    )
    for ev in logs:
        assert isinstance(ev["at_ms"], (int, float))
        assert "elapsed_ms" not in ev


def test_parallel_same_tool_calls_each_get_a_duration(monkeypatch):
    """两个 mes_sql 是并行的：按名字存单个时间戳会丢掉后一个的耗时。"""
    events = _run_stream(monkeypatch)
    starts = [e for e in _of(events, "tool_start") if e["tool_name"] == "mes_sql"]
    ends = [e for e in _of(events, "tool_end") if e["tool_name"] == "mes_sql"]
    assert len(starts) == 2 and len(ends) == 2
    for ev in starts + ends:
        assert isinstance(ev["at_ms"], (int, float))
    for ev in ends:
        assert ev["elapsed_ms"] is not None, "并行调用不能有一端拿不到开始时间"
        assert ev["elapsed_ms"] >= 0


def test_run_skill_exposes_skill_dir_name(monkeypatch):
    """工具名是 run_skill，前端要能显示真正的技能名。"""
    starts = _of(_run_stream(monkeypatch), "tool_start")
    skill = [e for e in starts if e["tool_name"] == "run_skill"]
    assert len(skill) == 1
    assert skill[0]["skill"] == "jac-mysql-skill"
    assert json.loads(skill[0]["input"])["skill"] == "jac-mysql-skill"


def test_subagent_window_and_nesting_depth(monkeypatch):
    events = _run_stream(monkeypatch)
    subs = _of(events, "subagent_start")
    assert len(subs) == 1
    assert subs[0]["subagent_name"] == "rca_investigator"
    assert subs[0]["message"], "子 Agent 要有中文描述"
    assert isinstance(subs[0]["at_ms"], (int, float))

    end = _of(events, "subagent_end")
    assert len(end) == 1
    assert end[0]["subagent_name"] == "rca_investigator"
    assert end[0]["output_len"] == len("子 Agent 结论")
    assert end[0]["output"].startswith("子 Agent 结论")
    assert end[0]["elapsed_ms"] is not None

    # task 本身不算 tool_start；子 Agent 内部的 run_skill 要标 depth=1，外面的是 0
    names = {(e["tool_name"], e["depth"]) for e in _of(events, "tool_start")}
    assert ("run_skill", 1) in names
    assert ("mes_sql", 0) in names


def test_tool_output_preview_is_readable(monkeypatch):
    """返回预览不能是 ``"content='{\\"ok\\": true...'"`` 这种转义噪声。"""
    ends = [e for e in _of(_run_stream(monkeypatch), "tool_end") if e["tool_name"] == "mes_sql"]
    for ev in ends:
        assert "content=" not in ev["output"]
        assert json.loads(ev["output"])["ok"] is True


def test_tokens_stream_before_full_text(monkeypatch):
    events = _run_stream(monkeypatch)
    kinds = [e["type"] for e in events]
    assert "token" in kinds
    assert kinds.index("token") < kinds.index("full_text")
    assert _of(events, "full_text")[0]["text"] == "最终答案正文"


# ============================================================
# preview(): 预览文本的降噪
# ============================================================
def test_preview_unwraps_message_content():
    msg = SimpleNamespace(content='{\n  "ok": true,\n  "rows": 3\n}')
    assert chat_runtime.preview(msg, 200) == '{"ok":true,"rows":3}'


def test_preview_collapses_newlines_and_truncates():
    out = chat_runtime.preview("第一行\n第二行\n第三行", 8)
    assert "\n" not in out
    assert out.endswith("…")
    assert len(out) == 9  # 8 字符 + 省略号


def test_preview_keeps_plain_text_and_objects():
    assert chat_runtime.preview("普通文本", 50) == "普通文本"
    assert chat_runtime.preview({"a": 1}, 50) == '{"a": 1}'
