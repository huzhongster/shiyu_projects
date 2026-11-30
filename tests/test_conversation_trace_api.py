# -*- coding: utf-8 -*-
"""``GET /api/v1/conversations/{id}/trace`` 的接口级测试。

不跑 LLM：直接往临时会话目录里写两条记录（一条带 ``trace``、一条不带），
验证「读得出来 / 老会话不报错 / 明细接口不夹带 trace」。
"""
from __future__ import annotations

import json

from tests.conftest import assert_envelope


def _write_thread(directory, thread_id: str, records: list[dict]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{thread_id}.jsonl"
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
        encoding="utf-8",
    )


def test_trace_returns_steps_of_each_turn(client, tmp_path, monkeypatch) -> None:
    from core import paths

    monkeypatch.setattr(paths, "CONVERSATION_DIR", tmp_path)
    _write_thread(
        tmp_path,
        "thread-trace",
        [
            {"ts": "2026-01-01T10:00:00", "role": "user", "content": "帮我看看 OEE 为什么掉"},
            {
                "ts": "2026-01-01T10:00:01",
                "role": "assistant",
                "content": "设备停机 3 次……",
                "trace": {
                    "version": 1,
                    "model": "qwen-max",
                    "elapsed_ms": 9000,
                    "usage": {"total_tokens": 500},
                    "ok": True,
                    "error": None,
                    "chars": 12,
                    "heartbeats": 0,
                    "truncated": False,
                    "steps": [
                        {"step_id": "llm-1", "kind": "llm", "label": "第 1 次推理",
                         "state": "done", "duration_ms": 1200, "interrupted": False},
                    ],
                },
            },
            {"ts": "2026-01-01T10:01:00", "role": "user", "content": "第二个问题"},
            {"ts": "2026-01-01T10:01:05", "role": "assistant", "content": "老记录没有轨迹"},
        ],
    )

    payload = client.get("/api/v1/conversations/thread-trace/trace").json()
    data = assert_envelope(payload)

    assert data["thread_id"] == "thread-trace"
    assert data["count"] == 1, "没有 trace 的老记录跳过，不伪造空轨迹"
    turn = data["turns"][0]
    assert turn["question"] == "帮我看看 OEE 为什么掉"
    assert turn["model"] == "qwen-max"
    assert turn["elapsed_ms"] == 9000
    assert turn["usage"] == {"total_tokens": 500}
    assert turn["steps"][0]["step_id"] == "llm-1"
    assert payload["meta"]["turns"] == 1


def test_trace_of_unknown_thread_is_404(client, tmp_path, monkeypatch) -> None:
    from core import paths

    monkeypatch.setattr(paths, "CONVERSATION_DIR", tmp_path)
    payload = client.get("/api/v1/conversations/no-such-thread/trace").json()
    error = assert_envelope(payload, code=40401)
    assert "no-such-thread" in error["message"]


def test_detail_excludes_trace_blob(client, tmp_path, monkeypatch) -> None:
    """明细接口若带上 trace，一次会话回传体积会翻几倍 —— 必须剔除。"""
    from core import paths

    monkeypatch.setattr(paths, "CONVERSATION_DIR", tmp_path)
    _write_thread(
        tmp_path,
        "thread-heavy",
        [
            {"ts": "2026-01-01T10:00:00", "role": "user", "content": "问题"},
            {
                "ts": "2026-01-01T10:00:01",
                "role": "assistant",
                "content": "答案",
                "attachments": ["a.xlsx"],
                "trace": {"version": 1, "steps": [{"step_id": "x"}], "chars": 2},
            },
        ],
    )

    data = assert_envelope(client.get("/api/v1/conversations/thread-heavy").json())
    assistant = [m for m in data["messages"] if m["role"] == "assistant"][0]
    assert "trace" not in assistant["extras"]
    assert assistant["extras"]["attachments"] == ["a.xlsx"], "其它 extras 要照常返回"
