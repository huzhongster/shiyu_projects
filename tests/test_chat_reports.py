# -*- coding: utf-8 -*-
"""对话链路里的报告产物：SSE meta/done、历史 extras、非流式返回。"""
from __future__ import annotations

import json
from typing import Any, Iterator

import pytest

from core import app_lifecycle
from services import report_service
from tests.support.fake_llm import scripted

THREAD = "pytest-chat-report"

ARTIFACT = {
    "id": "rep_test123",
    "name": "测试报告_20261127-150000.pdf",
    "title": "测试报告",
    "ext": "pdf",
    "kind": "report",
    "format": "PDF 报告",
    "mime": "application/pdf",
    "size": 1024,
    "mtime": 1770000000,
    "path": "log/output/pytest-chat-report/reports/测试报告.pdf",
    "is_primary": True,
    "status": "ready",
}


@pytest.fixture()
def clean_thread() -> Iterator[str]:
    app_lifecycle.session_path(THREAD).unlink(missing_ok=True)
    yield THREAD
    app_lifecycle.session_path(THREAD).unlink(missing_ok=True)


def _agent(monkeypatch: pytest.MonkeyPatch) -> None:
    from core.agent_factory import build_agent

    agent = build_agent(llm=scripted("报告正文：扭矩均值 9.98 Nm，Cpk 1.33。"))
    monkeypatch.setattr(app_lifecycle, "require_agent", lambda: agent)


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


def test_stream_emits_artifact_meta_and_done(
    client: Any, clean_thread: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _agent(monkeypatch)
    monkeypatch.setattr(report_service, "should_generate", lambda *a, **k: True)
    monkeypatch.setattr(
        report_service, "create_report",
        lambda *a, **k: {"artifacts": [ARTIFACT], "warning": None},
    )

    response = client.post(
        "/chat/stream",
        json={"message": "帮我生成一份扭矩分析报告", "thread_id": clean_thread},
    )
    assert response.status_code == 200, response.text
    events = _sse_events(response.text)

    meta = [e for e in events if e.get("type") == "meta" and e.get("kind") == "artifacts"]
    assert meta and meta[0]["artifacts"][0]["id"] == "rep_test123"
    done = next(e for e in events if e.get("type") == "done")
    assert done["artifacts"][0]["path"].endswith("测试报告.pdf")

    records = app_lifecycle.read_session(clean_thread)
    assistant = next(r for r in records if r.get("role") == "assistant")
    assert assistant["artifacts"][0]["id"] == "rep_test123"


def test_stream_without_report_intent_has_no_artifacts(
    client: Any, clean_thread: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _agent(monkeypatch)
    monkeypatch.setattr(report_service, "should_generate", lambda *a, **k: False)

    response = client.post(
        "/chat/stream",
        json={"message": "你好", "thread_id": clean_thread},
    )
    events = _sse_events(response.text)
    assert not [e for e in events if e.get("type") == "meta" and e.get("kind") == "artifacts"]
    done = next(e for e in events if e.get("type") == "done")
    assert "artifacts" not in done


def test_non_stream_returns_artifacts(
    client: Any, clean_thread: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _agent(monkeypatch)
    monkeypatch.setattr(report_service, "should_generate", lambda *a, **k: True)
    monkeypatch.setattr(
        report_service, "create_report",
        lambda *a, **k: {"artifacts": [ARTIFACT], "warning": "PDF 生成失败"},
    )

    response = client.post(
        "/chat",
        json={"message": "导出报告", "thread_id": clean_thread},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["artifacts"][0]["id"] == "rep_test123"
    assert payload["report_warning"] == "PDF 生成失败"

    records = app_lifecycle.read_session(clean_thread)
    assistant = next(r for r in records if r.get("role") == "assistant")
    assert assistant["artifacts"][0]["id"] == "rep_test123"
    assert assistant["report_warning"] == "PDF 生成失败"
