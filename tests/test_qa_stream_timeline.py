"""``/qa/stream`` 事件契约（13 种帧）—— 前端「执行过程」与打字机效果的地基。

这个文件是**契约的看门人**：前端 ``src/chat/stream.js`` 的 reducer、
``AskTrace.vue`` 的步骤表、``AskMessageAi.vue`` 的动作行都按这里断言的字段写死。
改 ``services/qa.py::stream()`` 的帧形状必须同步改这里，否则前端会静默退化
（少一个字段 → 那一行不显示，不报错）。

## 13 种帧与顺序硬保证

``start / meta / step / token / tool_start / tool_end / subagent_start /
subagent_end / usage / message / error / done / heartbeat``

* ``start`` 第一帧且 ``at_ms == 0``，带 ``thread_id`` 与 ``model``；
* ``usage`` → ``message`` → ``meta[kind=artifacts]`` → ``done``；
* 每个 ``tool_start`` 都有**同 ``step_id``** 的 ``tool_end`` 与收口 ``step``；
* ``message`` 是唯一真相（``token`` 只是打字机效果，``reset:true`` 表示撤回）；
* ``done`` 永远是最后一帧。

``run_id`` 在 ``astream_events`` 里是**节点级**的（同一节点内多个工具共用），
配不了对，所以并行同名调用靠 FIFO —— 这里用两个并行 ``mes_sql`` 钉住这条。

全程不碰真 LLM / 真库：agent 是假的，会话归档被打桩。
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from core import chat_runtime
from services import conversation as conversation_service
from services import qa as qa_service

#: 新契约允许的全部帧类型（多一个少一个都应该被这里拦住）
ALLOWED_TYPES = {
    "start", "meta", "step", "token", "tool_start", "tool_end",
    "subagent_start", "subagent_end", "usage", "message", "error", "done",
    "heartbeat",
}


# ============================================================
# 假 agent：按脚本吐 astream_events 事件
# ============================================================
class _FakeToolMessage:
    """够像 ToolMessage 即可：``preview()`` / ``clip_result_rows()`` 只读 ``content``。"""

    def __init__(self, content: str) -> None:
        self.content = content


def _chunk(text: str) -> SimpleNamespace:
    return SimpleNamespace(content=text, additional_kwargs={}, reasoning_content="")


def _model_end(prompt: int, completion: int) -> dict[str, Any]:
    """一次模型调用结束，带用量（``_merge_usage`` 读 ``usage_metadata``）。"""
    return {
        "event": "on_chat_model_end",
        "name": "ChatOpenAI",
        "data": {
            "output": SimpleNamespace(
                usage_metadata={
                    "input_tokens": prompt,
                    "output_tokens": completion,
                    "total_tokens": prompt + completion,
                }
            )
        },
    }


def _tool_start(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"event": "on_tool_start", "name": name, "data": {"input": payload}}


def _tool_end(name: str, output: Any) -> dict[str, Any]:
    return {"event": "on_tool_end", "name": name, "data": {"output": output}}


def _model_start(node: str = "") -> dict[str, Any]:
    return {
        "event": "on_chat_model_start",
        "name": "ChatOpenAI",
        "data": {"input": {}},
        "metadata": {"langgraph_node": node} if node else {},
    }


def _stream(text: str, node: str = "") -> dict[str, Any]:
    return {
        "event": "on_chat_model_stream",
        "name": "ChatOpenAI",
        "data": {"chunk": _chunk(text)},
        "metadata": {"langgraph_node": node} if node else {},
    }


# 一次真实形状的运行：3 轮顶层推理 + 2 个并行 mes_sql + 1 个子 Agent（内部调 run_skill）
_SCRIPT: list[dict[str, Any]] = [
    _model_start("agent"),
    _model_end(100, 10),
    _tool_start("mes_sql", {"sql": "select 1"}),
    _tool_start("mes_sql", {"sql": "select 2"}),
    _tool_end("mes_sql", _FakeToolMessage('{"ok": true, "rows": 1}')),
    _tool_end("mes_sql", _FakeToolMessage('{"ok": true, "rows": 2}')),
    _model_start("agent"),
    _model_end(200, 20),
    _tool_start("task", {"subagent_type": "rca_investigator", "description": "根因"}),
    _tool_start("run_skill", {"skill": "jac-mysql-skill", "argv": ["--lot", "LOT-1"]}),
    _tool_end("run_skill", "skill stdout"),
    # 子 Agent 自己也推理一轮：不单独播 step，也不占推理轮次号
    _model_start("subagent"),
    _stream("子 Agent 结论", "subagent"),
    _model_end(300, 30),
    _tool_end("task", "子 Agent 结论"),
    _model_start("agent"),
    _stream("最终答案正文", "agent"),
    _model_end(400, 40),
]

#: 「先旁白 → 调工具 → 再给正式答案」：旁白必须被 reset 撤回
_NARRATIVE_SCRIPT: list[dict[str, Any]] = [
    _model_start("agent"),
    _stream("我先查一下 mes_sql", "agent"),
    _model_end(100, 10),
    _tool_start("mes_sql", {"sql": "select 1"}),
    _tool_end("mes_sql", _FakeToolMessage('{"ok": true, "rows": 1}')),
    _model_start("agent"),
    _stream(
        "最终答案正文：这是足够长的一段正式答复，用来证明「调工具前的旁白」不会顶掉"
        "真正的结论段落。",
        "agent",
    ),
    _model_end(200, 20),
]


class _FakeAgent:
    def __init__(self, script: list[dict[str, Any]]) -> None:
        self._script = script

    async def astream_events(self, inputs: Any, config: Any = None, version: str = "v2"):
        for ev in self._script:
            # 让出一拍，模拟真实流的异步节奏
            await asyncio.sleep(0)
            yield ev


class _BoomAgent:
    """发出 ``at`` 个事件之后炸掉，验证「中断也要收口」。"""

    def __init__(self, script: list[dict[str, Any]], at: int) -> None:
        self._script = script
        self._at = at

    async def astream_events(self, inputs: Any, config: Any = None, version: str = "v2"):
        for i, ev in enumerate(self._script):
            if i >= self._at:
                raise RuntimeError("模拟上游断流")
            await asyncio.sleep(0)
            yield ev


def _patch_io(monkeypatch: pytest.MonkeyPatch, seen: dict[str, Any]) -> None:
    """把归档与附件历史打桩（不连库），落库入参塞进 ``seen``。"""

    def _record_assistant(thread_id: str, text: str, **kwargs: Any) -> int:
        seen["assistant"] = {"thread_id": thread_id, "text": text, **kwargs}
        return 42

    monkeypatch.setattr(qa_service, "_recent_prompt", lambda tid, exclude: "")
    monkeypatch.setattr(conversation_service, "record_user", lambda *a, **k: True)
    monkeypatch.setattr(conversation_service, "record_assistant", _record_assistant)


def _patch_agent(monkeypatch: pytest.MonkeyPatch, agent: Any) -> None:
    monkeypatch.setattr(chat_runtime, "resolve_agent", lambda: agent)
    monkeypatch.setattr(
        chat_runtime, "graph_config",
        lambda tid, recursion_limit=0: {"configurable": {"thread_id": tid}},
    )


def _run(monkeypatch: pytest.MonkeyPatch, agent: Any, question: str = "测试问题") -> list[dict[str, Any]]:
    _patch_agent(monkeypatch, agent)
    _patch_io(monkeypatch, {})

    async def _collect() -> list[dict[str, Any]]:
        return [ev async for ev in qa_service.stream(question=question, thread_id="t-contract")]

    return asyncio.run(_collect())


def _run_stream(monkeypatch: pytest.MonkeyPatch, question: str = "测试问题") -> list[dict[str, Any]]:
    return _run(monkeypatch, _FakeAgent(_SCRIPT), question)


def _of(events: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [e for e in events if e.get("type") == kind]


# ============================================================
# 帧类型白名单 + 首尾
# ============================================================
def test_only_contract_event_types(monkeypatch):
    """``status`` / ``log`` / ``full_text`` 是旧契约，已删除，不得回流。"""
    kinds = {e["type"] for e in _run_stream(monkeypatch)}
    assert kinds <= ALLOWED_TYPES, f"出现了契约外的帧：{kinds - ALLOWED_TYPES}"
    assert not ({"status", "log", "full_text"} & kinds), "旧帧类型不该再出现"


def test_stream_starts_with_start_and_ends_with_done(monkeypatch):
    events = _run_stream(monkeypatch)
    head, tail = events[0], events[-1]
    assert head["type"] == "start"
    assert head["at_ms"] == 0, "start 必须带 at_ms=0（前端用它建时间线原点）"
    assert head["thread_id"] == "t-contract"
    assert isinstance(head["model"], str) and head["model"], "前端要在气泡头显示模型名"

    assert tail["type"] == "done"
    assert tail["engine"] == "agent"
    assert tail["thread_id"] == "t-contract"
    assert tail["chars"] == len("最终答案正文")
    assert tail["elapsed_ms"] >= 0
    assert tail["message_id"] == 42 and tail["persisted"] is True
    assert tail["artifacts"] == []
    assert [e["type"] for e in events].count("done") == 1


def test_at_ms_is_monotonic(monkeypatch):
    """``at_ms`` 是绝对偏移：前端靠它配对，倒退就会算出负耗时。"""
    offsets = [e["at_ms"] for e in _run_stream(monkeypatch)]
    assert offsets == sorted(offsets)


# ============================================================
# step 帧：执行过程的骨架
# ============================================================
def test_llm_steps_are_numbered_and_skip_subagent_calls(monkeypatch):
    """子 Agent 内部的推理不播、不占号，否则前端看到「第 1、2、4 次」断号。"""
    steps = [e for e in _of(_run_stream(monkeypatch), "step") if e["kind"] == "llm"]
    labels = [e["label"] for e in steps if e["state"] == "running"]
    assert labels == ["第 1 次推理", "第 2 次推理", "第 3 次推理"]
    for ev in steps:
        assert ev["step_id"].startswith("llm-")
        if ev["state"] == "done":
            assert ev["duration_ms"] is not None and ev["duration_ms"] >= 0


def test_every_step_id_is_unique_and_closed(monkeypatch):
    steps = _of(_run_stream(monkeypatch), "step")
    opened = [e["step_id"] for e in steps if e["state"] == "running"]
    assert len(opened) == len(set(opened)), "step_id 不能重复"
    closed = {e["step_id"] for e in steps if e["state"] != "running"}
    assert set(opened) == closed, f"有步骤没被收口：{set(opened) - closed}"


def test_parallel_same_tool_calls_pair_by_fifo(monkeypatch):
    """两个 mes_sql 并行：``run_id`` 是节点级的，只能靠 FIFO 配对。"""
    events = _run_stream(monkeypatch)
    starts = [e for e in _of(events, "tool_start") if e["name"] == "mes_sql"]
    ends = [e for e in _of(events, "tool_end") if e["name"] == "mes_sql"]
    assert len(starts) == 2 and len(ends) == 2
    assert starts[0]["step_id"] != starts[1]["step_id"], "并行同名调用要有各自的 step_id"
    assert [e["step_id"] for e in ends] == [e["step_id"] for e in starts], "FIFO 顺序不能错位"
    for ev in ends:
        assert ev["duration_ms"] is not None and ev["duration_ms"] >= 0
        assert ev["ok"] is True

    # tool_start 也要有对应的收口 step
    steps = {e["step_id"] for e in _of(events, "step") if e["kind"] == "tool"}
    assert steps == {e["step_id"] for e in _of(events, "tool_start")}


def test_tool_start_carries_args_preview_and_skill(monkeypatch):
    starts = _of(_run_stream(monkeypatch), "tool_start")
    skill = [e for e in starts if e["name"] == "run_skill"]
    assert len(skill) == 1
    assert skill[0]["skill"] == "jac-mysql-skill", "run_skill 要暴露真正的技能目录名"
    assert "jac-mysql-skill" in skill[0]["args"]
    assert skill[0]["input"] == skill[0]["args"], "input 是 args 的兼容别名"
    assert skill[0]["message"], "要有中文描述给步骤行用"
    sql = [e for e in starts if e["name"] == "mes_sql"]
    assert json.loads(sql[0]["args"])["sql"] == "select 1"


def test_tool_end_preview_is_readable(monkeypatch):
    """预览不能是 ``"content='{\\"ok\\": true...'"`` 这种转义噪声。"""
    ends = [e for e in _of(_run_stream(monkeypatch), "tool_end") if e["name"] == "mes_sql"]
    for ev in ends:
        assert "content=" not in ev["preview"]
        assert json.loads(ev["preview"])["ok"] is True
        assert ev["output"] == ev["preview"], "output 是 preview 的兼容别名"


def test_depth_marks_subagent_internal_calls(monkeypatch):
    starts = _of(_run_stream(monkeypatch), "tool_start")
    depths = {(e["name"], e["depth"]) for e in starts}
    assert ("run_skill", 1) in depths, "子 Agent 内部调用要缩进（depth=1）"
    assert ("mes_sql", 0) in depths


# ============================================================
# 子 Agent 窗口
# ============================================================
def test_subagent_window(monkeypatch):
    events = _run_stream(monkeypatch)
    starts = _of(events, "subagent_start")
    ends = _of(events, "subagent_end")
    assert len(starts) == 1 and len(ends) == 1
    assert starts[0]["name"] == "rca_investigator"
    assert starts[0]["subagent_name"] == "rca_investigator"
    assert starts[0]["message"], "子 Agent 要有中文描述"
    assert ends[0]["name"] == "rca_investigator"
    assert ends[0]["ok"] is True
    assert ends[0]["duration_ms"] is not None and ends[0]["duration_ms"] >= 0
    assert ends[0]["output_len"] == len("子 Agent 结论")
    assert ends[0]["output"].startswith("子 Agent 结论")

    # task 是「子 Agent 的窗口」，不占一条工具步骤
    names = {e["name"] for e in _of(events, "tool_start")}
    assert "task" not in names
    assert all(e["name"] != "task" for e in _of(events, "tool_end"))


def test_subagent_text_is_not_leaked_as_token(monkeypatch):
    """子 Agent 的正文只进 ``subagent_end.output``，不能混进主气泡的打字机流。"""
    events = _run_stream(monkeypatch)
    leaked = [e for e in _of(events, "token") if "子 Agent" in e["text"]]
    assert not leaked
    assert _of(events, "message")[0]["text"] == "最终答案正文"


# ============================================================
# token / usage / message
# ============================================================
def test_tokens_stream_before_message(monkeypatch):
    events = _run_stream(monkeypatch)
    kinds = [e["type"] for e in events]
    assert "token" in kinds
    assert kinds.index("token") < kinds.index("message")
    assert "".join(e["text"] for e in _of(events, "token")) == "最终答案正文"


def test_narrative_before_tool_is_withdrawn(monkeypatch):
    """``reset:true`` 是**撤回**，不是空增量；旁白不能变成答案的一部分。"""
    events = _run(monkeypatch, _FakeAgent(_NARRATIVE_SCRIPT))
    tokens = _of(events, "token")
    resets = [e for e in tokens if e.get("reset")]
    assert len(resets) == 1, "调工具前那段旁白要被撤回一次"
    assert resets[0]["text"] == ""
    # 撤回之后才出现正式答案
    assert tokens.index(resets[0]) < len(tokens) - 1
    assert _of(events, "message")[0]["text"].startswith("最终答案正文")


def test_usage_accumulates_across_calls_before_message(monkeypatch):
    """用量要把子 Agent 内部的调用一起算（真实消耗），且必须早于 message。"""
    events = _run_stream(monkeypatch)
    usage = _of(events, "usage")
    assert len(usage) == 1
    assert usage[0]["input_tokens"] == 100 + 200 + 300 + 400
    assert usage[0]["output_tokens"] == 10 + 20 + 30 + 40
    assert usage[0]["total_tokens"] == usage[0]["input_tokens"] + usage[0]["output_tokens"]
    kinds = [e["type"] for e in events]
    assert kinds.index("usage") < kinds.index("message")


# ============================================================
# 归档：trace 快照
# ============================================================
def test_trace_snapshot_is_persisted(monkeypatch):
    seen: dict[str, Any] = {}
    _patch_agent(monkeypatch, _FakeAgent(_SCRIPT))
    _patch_io(monkeypatch, seen)

    async def _collect() -> None:
        _ = [ev async for ev in qa_service.stream(question="q", thread_id="t-contract")]

    asyncio.run(_collect())
    record = seen["assistant"]
    assert record["text"] == "最终答案正文"
    trace = record["trace"]
    assert trace, "trace 快照不能为空，历史会话要靠它回放执行过程"
    assert all(s["state"] in ("done", "error") for s in trace), "落库时不该还有 running 的步骤"
    assert {s["kind"] for s in trace} == {"llm", "tool", "subagent"}
    assert record["usage"]["total_tokens"] == 1100


# ============================================================
# 降级 / 中断
# ============================================================
def test_agent_missing_falls_back_with_error_frame(monkeypatch):
    events = _run(monkeypatch, None)
    kinds = [e["type"] for e in events]
    assert events[0]["type"] == "start"
    err = _of(events, "error")
    assert len(err) == 1
    assert err[0]["code"] == 50302
    assert err[0]["message"] and err[0]["hint"]
    assert kinds.index("error") < kinds.index("message") < kinds.index("done")
    assert events[-1]["type"] == "done"
    assert events[-1]["engine"] == "fallback"


def test_upstream_break_closes_open_steps(monkeypatch):
    """上游断流：还在跑的步骤必须收成 ``error``，否则前端永远转圈。"""
    events = _run(monkeypatch, _BoomAgent(_SCRIPT, at=4))
    steps = _of(events, "step")
    # 同一个 step 会先有 running 帧、再有结束帧，所以看每个 step_id 的**最后状态**
    last: dict[str, str] = {}
    for ev in steps:
        last[ev["step_id"]] = ev["state"]
    assert last, "至少要有步骤帧"
    assert all(s != "running" for s in last.values()), f"这些步骤没收口：{last}"
    # 断流那一刻还开着的两个 mes_sql 必须是 error，而不是假装成功
    assert last["mes_sql-2"] == "error" and last["mes_sql-3"] == "error"
    err = _of(events, "error")
    assert len(err) == 1 and err[0]["code"] == 50001
    assert "模拟上游断流" in err[0]["message"]
    assert events[-1]["type"] == "done"
    assert events[-1]["engine"] == "fallback"


def test_heartbeat_absent_in_fast_run(monkeypatch):
    """跑得比 ``HEARTBEAT_S`` 快就不该有心跳帧（真有心跳也只能是空帧）。"""
    events = _run_stream(monkeypatch)
    assert not _of(events, "heartbeat")
    assert qa_service.HEARTBEAT_S >= 5


# ============================================================
# preview() / clip_result_rows(): 预览文本的降噪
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


def test_clip_result_rows_keeps_table_header_and_three_rows():
    table = "\n".join(
        ["| 批次 | 不良数 |", "|---|---|"] + [f"| LOT-{i} | {i} |" for i in range(1, 25)]
    )
    out = chat_runtime.clip_result_rows(table)
    assert "| 批次 | 不良数 |" in out and "|---|" in out
    assert "LOT-1" in out and "LOT-3" in out
    assert "LOT-4" not in out, "只保留 3 行明细"
    assert "21 行明细已省略" in out, "要告诉用户省略了多少行"


def test_clip_result_rows_flattens_long_text():
    out = chat_runtime.clip_result_rows("x" * 1000, 50)
    assert len(out) <= 51 and out.endswith("…")


def test_tool_failed_recognises_failure_payloads():
    assert chat_runtime.tool_failed('{"ok": false, "error": "boom"}') is True
    assert chat_runtime.tool_failed("技能执行失败：找不到脚本") is True
    assert chat_runtime.tool_failed("SQL 被拒绝：只允许 SELECT") is True
    assert chat_runtime.tool_failed('{"ok": true}') is False
    assert chat_runtime.tool_failed(_FakeToolMessage('{"ok": true}')) is False


# ============================================================
# chart：render_ts_chart 的元数据要透传到 tool_end/meta/done
# ============================================================
def test_render_ts_chart_is_carried_in_tool_end_meta_and_done(monkeypatch):
    chart = {
        "id": "chart_contract_1", "kind": "chart", "format": "echarts",
        "specVersion": "1", "title": "EAU102 轴承温度", "entity": "d_x",
        "param": "bearing_temp_c", "label": "轴承温度", "unit": "℃", "runState": 1,
        "query": {"entity": "d_x", "param": "bearing_temp_c", "start": "2026-08-07 00:00:00",
                  "end": "2026-08-08 00:00:00", "methods": ["drift"], "runState": 1, "maxPoints": 800},
        "window": {}, "dataWindow": {}, "coarse": False,
        "summary": {"verdict": "warning", "n": 100}, "rulesNature": "建议", "notes": [],
    }
    script = [
        _model_start("agent"),
        _model_end(10, 1),
        _tool_start("render_ts_chart", {"entity": "d_x", "param": "bearing_temp_c"}),
        _tool_end("render_ts_chart", json.dumps({"ok": True, "chart": chart}, ensure_ascii=False)),
        _model_start("agent"),
        _stream("趋势图已生成。"),
        _model_end(10, 2),
    ]
    events = _run(monkeypatch, _FakeAgent(script))
    assert events[-1]["type"] == "done"
    assert events[-1]["charts"][0]["id"] == "chart_contract_1"
    tool_end = next(e for e in events if e.get("type") == "tool_end" and e.get("name") == "render_ts_chart")
    assert tool_end["charts"][0]["id"] == "chart_contract_1"
    meta = next(e for e in events if e.get("type") == "meta" and e.get("kind") == "artifacts")
    assert meta["charts"][0]["id"] == "chart_contract_1"
