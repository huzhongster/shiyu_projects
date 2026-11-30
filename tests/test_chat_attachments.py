# -*- coding: utf-8 -*-
"""对话侧的附件集成：附件-only、摘要注入、meta 事件、历史落库。

这些是「上传成功」之后的另一半链路 —— 文件躺在磁盘上不等于模型能看到：

* `message` 为空 + 附件不为空必须放行；
* Prompt 里要有附件摘要和 `attachment_id`；
* SSE 要在首个 `start` 帧之后补 `meta.attachment_parse`；
* 会话 JSONL 里的 `attachments` 要存 DTO（含 file_id），刷新后还能显示。
"""
from __future__ import annotations

import io
import json
from typing import Any, Iterator

import pytest

from core import app_lifecycle, attachment_parse, attachment_store
from tests.support.fake_llm import scripted

THREAD = "pytest-chat-attach"


def _xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "扭矩"
    sheet.append(["工位", "扭矩(Nm)"])
    sheet.append(["OP10", 9.98])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


@pytest.fixture()
def clean_thread() -> Iterator[str]:
    attachment_parse._ACTIVE.clear()
    app_lifecycle.session_path(THREAD).unlink(missing_ok=True)
    for item in attachment_store.list_files(THREAD):
        attachment_store.delete(THREAD, item["stored_name"])
    try:
        (attachment_store.UPLOAD_ROOT / THREAD).rmdir()
    except OSError:
        pass
    yield THREAD
    app_lifecycle.session_path(THREAD).unlink(missing_ok=True)
    for item in attachment_store.list_files(THREAD):
        attachment_store.delete(THREAD, item["stored_name"])
    try:
        (attachment_store.UPLOAD_ROOT / THREAD).rmdir()
    except OSError:
        pass


def _sse_events(body: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in body.splitlines():
        if not line.startswith("data: "):
            continue
        try:
            events.append(json.loads(line[6:]))
        except json.JSONDecodeError:
            continue
    return events


def _agent(monkeypatch: pytest.MonkeyPatch):
    from core.agent_factory import build_agent

    agent = build_agent(llm=scripted("已根据附件完成分析。"))
    monkeypatch.setattr(app_lifecycle, "require_agent", lambda: agent)
    return agent


def test_empty_message_with_attachment_is_allowed(
    client: Any, clean_thread: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _agent(monkeypatch)
    dto = attachment_parse.ingest(clean_thread, "扭矩.xlsx", _xlsx_bytes())

    response = client.post(
        "/chat/stream",
        json={"message": "", "thread_id": clean_thread, "attachments": [dto["file_id"]]},
    )
    assert response.status_code == 200, response.text
    events = _sse_events(response.text)

    assert events[0]["type"] == "start"
    assert events[-1]["type"] == "done"
    meta = [
        e for e in events
        if e.get("type") == "meta" and e.get("kind") == "attachment_parse"
    ]
    assert meta, "附件解析结果要以 meta.attachment_parse 下发"
    assert meta[0]["attachment"]["file_id"] == dto["file_id"]
    assert meta[0]["attachment"]["parse_status"] == "ready"

    records = app_lifecycle.read_session(clean_thread)
    user = next(r for r in records if r.get("role") == "user")
    # 附件-only 也要有可读正文，否则会话标题/轨迹会空白
    assert user["content"].startswith("请分析我上传的附件")
    assert user["attachments"][0]["file_id"] == dto["file_id"]
    assert user["attachments"][0]["name"] == "扭矩.xlsx"


def test_more_than_20_attachment_refs_is_rejected(client: Any, clean_thread: str) -> None:
    response = client.post(
        "/chat",
        json={
            "message": "x",
            "thread_id": clean_thread,
            "attachments": [f"fake-{i}" for i in range(21)],
        },
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == 40001


def test_empty_message_and_no_attachment_is_400(client: Any, clean_thread: str) -> None:
    response = client.post(
        "/chat/stream",
        json={"message": "", "thread_id": clean_thread, "attachments": []},
    )
    assert response.status_code == 400, response.text
    payload = response.json()
    assert payload["code"] == 40001


def test_non_stream_chat_returns_attachment_dto(
    client: Any, clean_thread: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _agent(monkeypatch)
    dto = attachment_parse.ingest(clean_thread, "扭矩.xlsx", _xlsx_bytes())

    response = client.post(
        "/chat",
        json={"message": "看一下", "thread_id": clean_thread, "attachments": [dto["stored_name"]]},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["text"]
    assert payload["attachments"][0]["file_id"] == dto["file_id"]
    assert payload["attachments"][0]["parseStatus"] == "ready"
