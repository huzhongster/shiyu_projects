# -*- coding: utf-8 -*-
"""韧性回归：AI 故障不影响确定性 MES 接口；DB 连接失败映射为 503。"""
from __future__ import annotations

from typing import Any

import pytest

from core import app_lifecycle
from core.api_errors import ApiError, ErrorCode
from services import data_service


def _agent_unavailable() -> None:
    raise ApiError(
        ErrorCode.AGENT_UNAVAILABLE,
        "对话代理未装配",
        hint="测试注入：模拟 LLM 不可用",
    )


def test_agent_failure_does_not_break_mes_catalog(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_lifecycle, "require_agent", _agent_unavailable)

    chat = client.post(
        "/chat",
        json={"message": "你好", "thread_id": "pytest-resilience-agent-down"},
    )
    assert chat.status_code == 503, chat.text
    assert chat.json()["code"] != 0

    catalog = client.get("/api/ts/config")
    assert catalog.status_code == 200, catalog.text


def test_chat_stream_agent_failure_is_not_a_naked_500(
    client: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app_lifecycle, "require_agent", _agent_unavailable)
    response = client.post(
        "/chat/stream",
        json={"message": "你好", "thread_id": "pytest-resilience-stream-down"},
    )
    # require_agent 在流开始前抛错，应当是结构化 503，而不是未捕获 500。
    assert response.status_code == 503, response.text
    assert response.json()["code"] != 0


def test_db_connection_error_maps_to_store_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeGuard:
        ok = True
        warnings: list[str] = []

    class _FakeKit:
        @staticmethod
        def guard(_sql: str) -> _FakeGuard:
            return _FakeGuard()

        @staticmethod
        def query(_sql: str, max_rows: int = 0) -> Any:
            raise ConnectionError("database is down")

    monkeypatch.setattr(data_service, "_dbkit", lambda: _FakeKit())
    with pytest.raises(ApiError) as info:
        data_service.raw_query("SELECT 1")
    assert info.value.code == ErrorCode.STORE_UNAVAILABLE
