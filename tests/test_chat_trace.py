# -*- coding: utf-8 -*-
"""``core.chat_trace`` 的单元测试 —— 只喂事件，不碰 LLM。

重点验证「合并」这件事：一次工具调用会依次产生 ``tool_start`` → ``step(running)``
→ ``tool_end`` → ``step(done)`` 四个事件，同一个 ``step_id``，落盘必须只有**一行**，
否则前端「执行过程」面板会出现 4 条重复项。
"""
from __future__ import annotations

from core.chat_trace import MAX_STEPS, TRACE_VERSION, TraceRecorder, empty_trace


def _tool_lifecycle(rec: TraceRecorder, *, step_id: str = "tool-1", name: str = "sql_query") -> None:
    """真实事件顺序（以 ``core.chat_runtime.stream_answer`` 为准）。"""
    rec.on_event({"type": "tool_start", "step_id": step_id, "name": name,
                  "args": "SELECT TOP 10 * FROM T", "node": "tools", "at_ms": 100})
    rec.on_event({"type": "step", "step_id": step_id, "kind": "tool",
                  "state": "running", "label": f"调用 {name}", "at_ms": 100})
    rec.on_event({"type": "tool_end", "step_id": step_id, "name": name, "ok": True,
                  "preview": "10 行", "duration_ms": 320, "at_ms": 420})
    rec.on_event({"type": "step", "step_id": step_id, "kind": "tool",
                  "state": "done", "duration_ms": 320, "at_ms": 420})


def test_tool_lifecycle_collapses_to_one_row() -> None:
    rec = TraceRecorder(model="qwen-test")
    _tool_lifecycle(rec)
    snap = rec.snapshot()

    assert snap["version"] == TRACE_VERSION
    assert snap["model"] == "qwen-test"
    assert len(snap["steps"]) == 1, "同一 step_id 的四个事件必须合成一行"

    row = snap["steps"][0]
    assert row["step_id"] == "tool-1"
    assert row["kind"] == "tool"
    assert row["name"] == "sql_query"
    assert row["state"] == "done"
    assert row["duration_ms"] == 320
    assert row["ok"] is True
    assert row["preview"] == "10 行"
    assert row["args"].startswith("SELECT TOP 10")
    assert row["interrupted"] is False


def test_llm_step_merges_running_into_done() -> None:
    rec = TraceRecorder()
    rec.on_event({"type": "step", "step_id": "llm-1", "kind": "llm",
                  "state": "running", "label": "第 1 次推理", "at_ms": 0})
    rec.on_event({"type": "step", "step_id": "llm-1", "kind": "llm",
                  "state": "done", "duration_ms": 1290, "at_ms": 1290})
    steps = rec.snapshot()["steps"]
    assert len(steps) == 1
    assert steps[0]["label"] == "第 1 次推理", "done 帧没有 label，不能把已有标签冲掉"
    assert steps[0]["state"] == "done"
    assert steps[0]["duration_ms"] == 1290


def test_subagents_pair_by_name_fifo_and_allow_duplicates() -> None:
    rec = TraceRecorder()
    rec.on_event({"type": "subagent_start", "name": "mes-quality", "at_ms": 10})
    rec.on_event({"type": "subagent_start", "name": "mes-quality", "at_ms": 20})
    rec.on_event({"type": "subagent_end", "name": "mes-quality", "ok": True,
                  "duration_ms": 900, "at_ms": 910})
    rec.on_event({"type": "subagent_end", "name": "mes-quality", "ok": False,
                  "duration_ms": 1500, "at_ms": 1510})
    steps = rec.snapshot()["steps"]

    assert len(steps) == 2, "同名子代理并发必须各占一行"
    assert [s["state"] for s in steps] == ["done", "done"]
    assert steps[0]["duration_ms"] == 900
    assert steps[1]["duration_ms"] == 1500
    assert steps[1]["ok"] is False


def test_unfinished_steps_are_marked_interrupted() -> None:
    rec = TraceRecorder()
    rec.on_event({"type": "tool_start", "step_id": "tool-9", "name": "profile_table",
                  "args": "{}", "at_ms": 5})
    rec.on_event({"type": "heartbeat", "at_ms": 15005})
    snap = rec.snapshot()

    row = snap["steps"][0]
    assert row["state"] == "running", "没收到 done 就保持原状态，不编造耗时"
    assert row["duration_ms"] is None
    assert row["interrupted"] is True, "前端据此显示「已中断」而不是一直转圈"
    assert snap["heartbeats"] == 1


def test_usage_error_and_totals_are_captured() -> None:
    rec = TraceRecorder()
    rec.on_event({"type": "usage", "input_tokens": 1200, "output_tokens": 340,
                  "total_tokens": 1540, "at_ms": 3000})
    rec.on_event({"type": "message", "text": "答案正文 42 字", "at_ms": 3100})
    rec.on_event({"type": "error", "code": 50301, "message": "存储不可用",
                  "hint": "稍后重试", "at_ms": 3200})
    snap = rec.snapshot()

    assert snap["usage"] == {"input_tokens": 1200, "output_tokens": 340, "total_tokens": 1540}
    assert snap["error"]["code"] == 50301
    assert snap["error"]["hint"] == "稍后重试"
    assert snap["ok"] is False
    assert snap["chars"] == len("答案正文 42 字")


def test_done_sets_elapsed_and_final_chars() -> None:
    rec = TraceRecorder()
    rec.on_event({"type": "token", "text": "半", "at_ms": 10})
    rec.on_event({"type": "done", "chars": 987, "at_ms": 13744})
    snap = rec.snapshot()
    assert snap["elapsed_ms"] == 13744
    assert snap["chars"] == 987
    assert snap["ok"] is True
    assert snap["steps"] == []


def test_row_cap_sets_truncated_and_stops_growing() -> None:
    rec = TraceRecorder()
    for index in range(MAX_STEPS + 25):
        rec.on_event({"type": "tool_start", "step_id": f"tool-{index}",
                      "name": "sql_query", "args": "{}", "at_ms": index})
    snap = rec.snapshot()
    assert len(snap["steps"]) == MAX_STEPS
    assert snap["truncated"] is True


def test_args_and_preview_are_clipped() -> None:
    rec = TraceRecorder()
    rec.on_event({"type": "tool_start", "step_id": "t", "name": "sql_query",
                  "args": "x" * 900, "at_ms": 0})
    rec.on_event({"type": "tool_end", "step_id": "t", "ok": True,
                  "preview": "y" * 900, "duration_ms": 5, "at_ms": 5})
    row = rec.snapshot()["steps"][0]
    assert len(row["args"]) <= 161 and row["args"].endswith("…")
    assert len(row["preview"]) <= 401 and row["preview"].endswith("…")


def test_empty_trace_shape() -> None:
    snap = empty_trace(model="m", elapsed_ms=1234, chars=56)
    assert snap["steps"] == []
    assert snap["elapsed_ms"] == 1234
    assert snap["chars"] == 56
    assert snap["ok"] is True
    assert snap["error"] is None
    assert snap["version"] == TRACE_VERSION

    failed = empty_trace(error="boom")
    assert failed["ok"] is False
    assert failed["error"] == {"message": "boom"}


def test_snapshot_is_json_serializable() -> None:
    import json

    rec = TraceRecorder(model="m")
    _tool_lifecycle(rec)
    rec.on_event({"type": "usage", "total_tokens": 1})
    rec.on_event({"type": "done", "chars": 3, "at_ms": 7})
    json.dumps(rec.snapshot(), ensure_ascii=False)  # 不抛异常即可（append_record 会写 jsonl）
