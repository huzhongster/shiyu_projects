# -*- coding: utf-8 -*-
"""会话留痕：JSONL 落盘、读取顺序、接口可见。"""
from __future__ import annotations

import uuid
from typing import Any, Iterator

import pytest

from core import app_lifecycle


@pytest.fixture(autouse=True)
def _clean_session_files() -> Iterator[None]:
    """用例自己擦干净。

    这些 ``pytest-*`` 会话会出现在前端的会话列表里 —— 跑一遍测试就在用户
    侧边栏多出七八条垃圾记录，之前正是这么攒了一百多个文件。
    """
    folder = app_lifecycle.session_path("x").parent
    existed = {path.name for path in folder.glob("pytest-*.jsonl")}
    yield
    for path in folder.glob("pytest-*.jsonl"):
        if path.name not in existed:
            path.unlink(missing_ok=True)


def _thread() -> str:
    return f"pytest-{uuid.uuid4().hex[:10]}"


def test_append_and_read_roundtrip() -> None:
    thread_id = _thread()
    app_lifecycle.append_record(thread_id, "user", "这包电芯是谁供的？")
    app_lifecycle.append_record(thread_id, "assistant", "正在查追溯。", model="fake")

    records = app_lifecycle.read_session(thread_id)
    assert [record["role"] for record in records] == ["user", "assistant"]
    assert records[0]["content"] == "这包电芯是谁供的？"
    assert records[1].get("model") == "fake"
    assert all(record.get("ts") for record in records)


def test_session_is_visible_in_listing() -> None:
    thread_id = _thread()
    app_lifecycle.append_record(thread_id, "user", "ping")
    ids = [item["thread_id"] for item in app_lifecycle.list_sessions(limit=200)]
    assert thread_id in ids


def test_thread_id_is_sanitized() -> None:
    """路径穿越必须被压平，不能写到数据目录之外。"""
    path = app_lifecycle.session_path("../../etc/passwd")
    assert ".." not in str(path)
    assert path.parent == app_lifecycle.session_path("x").parent


def test_read_unknown_thread_is_empty() -> None:
    assert app_lifecycle.read_session(_thread()) == []


def test_chat_session_endpoint_returns_history(client: Any) -> None:
    thread_id = _thread()
    app_lifecycle.append_record(thread_id, "user", "接口留痕")
    response = client.get(f"/chat/sessions/{thread_id}")
    assert response.status_code == 200
    body = response.json()
    assert "接口留痕" in str(body)


def test_health_report_shape(client: Any) -> None:
    report = client.get("/health").json()
    assert {"ok", "service", "agent", "llm"} <= set(report)
    assert isinstance(report["agent"]["ready"], bool)
