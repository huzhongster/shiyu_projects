# -*- coding: utf-8 -*-
"""访问日志中间件与 trace 头的轻量测试（不启动真实 server.py）。"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.http_logging import access_log_middleware, should_log_request


def _app() -> FastAPI:
    app = FastAPI()
    app.middleware("http")(access_log_middleware)

    @app.get("/ok")
    def ok() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    return app


def test_trace_header_is_echoed() -> None:
    client = TestClient(_app())
    response = client.get("/ok", headers={"X-Trace-Id": "trace-abc-001"})
    assert response.status_code == 200
    assert response.headers["X-Trace-Id"] == "trace-abc-001"
    assert "X-Query-Ms" in response.headers


def test_invalid_trace_header_is_replaced() -> None:
    client = TestClient(_app())
    response = client.get("/ok", headers={"X-Trace-Id": "bad trace with space"})
    assert response.headers["X-Trace-Id"] != "bad trace with space"
    assert len(response.headers["X-Trace-Id"]) >= 8


def test_access_log_skip_rules() -> None:
    assert should_log_request("/health", 200) is False
    assert should_log_request("/health", 500) is True
    assert should_log_request("/api/v1/ts/live/scan", 200) is False
    assert should_log_request("/api/v1/ts/live/scan", 503) is True
    assert should_log_request("/api/v1/ping", 200) is True
