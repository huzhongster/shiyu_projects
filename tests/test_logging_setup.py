# -*- coding: utf-8 -*-
"""日志基础设施：按日文件、字段格式、异常堆栈、query 脱敏。"""
from __future__ import annotations

import logging
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.logging_setup import (
    DailyFileHandler,
    ExceptionContextFilter,
    RequestLoggingMiddleware,
    _mask_query,
)


def _today_file(tmp_path):
    return tmp_path / f"{datetime.now().strftime('%Y%m%d')}.log"


def test_daily_file_handler_writes_date_named_file_with_caller_info(tmp_path) -> None:
    logger = logging.getLogger("pytest.daily")
    logger.handlers[:] = []
    logger.propagate = False
    logger.setLevel(logging.DEBUG)

    handler = DailyFileHandler(tmp_path)
    handler.setFormatter(logging.Formatter(
        "%(asctime)s | %(levelname)s | %(filename)s:%(lineno)d | %(funcName)s | %(message)s"
    ))
    handler.addFilter(ExceptionContextFilter())
    logger.addHandler(handler)
    try:
        logger.info("hello daily log")
    finally:
        logger.removeHandler(handler)
        handler.close()

    path = _today_file(tmp_path)
    assert path.is_file(), path
    text = path.read_text(encoding="utf-8")
    assert "hello daily log" in text
    assert "test_logging_setup.py:" in text
    assert "test_daily_file_handler_writes_date_named_file_with_caller_info" in text
    assert datetime.now().strftime("%Y-%m-%d") in text


def test_exception_filter_adds_traceback_for_swallowed_exception(tmp_path) -> None:
    logger = logging.getLogger("pytest.exc-filter")
    logger.handlers[:] = []
    logger.propagate = False
    logger.setLevel(logging.DEBUG)

    handler = DailyFileHandler(tmp_path)
    handler.setFormatter(logging.Formatter(
        "%(asctime)s | %(levelname)s | %(filename)s:%(lineno)d | %(funcName)s | %(message)s"
    ))
    handler.addFilter(ExceptionContextFilter())
    logger.addHandler(handler)
    try:
        try:
            1 / 0
        except ZeroDivisionError as exc:
            logger.warning("计算失败：%s", exc)
    finally:
        logger.removeHandler(handler)
        handler.close()

    text = _today_file(tmp_path).read_text(encoding="utf-8")
    assert "计算失败" in text
    assert "Traceback (most recent call last)" in text
    assert "ZeroDivisionError" in text


def test_api_warning_does_not_attach_framework_traceback(tmp_path) -> None:
    logger = logging.getLogger("mes.api")
    logger.handlers[:] = []
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    handler = DailyFileHandler(tmp_path)
    handler.setFormatter(logging.Formatter("%(levelname)s | %(message)s"))
    handler.addFilter(ExceptionContextFilter())
    logger.addHandler(handler)
    try:
        try:
            raise RuntimeError("client-side 404 detail")
        except RuntimeError:
            logger.warning("HTTP 异常 | 404")
    finally:
        logger.removeHandler(handler)
        handler.close()
    text = _today_file(tmp_path).read_text(encoding="utf-8")
    assert "HTTP 异常" in text
    assert "Traceback" not in text


def test_daily_handler_switches_file_when_date_changes(tmp_path) -> None:
    logger = logging.getLogger("pytest.daily-switch")
    logger.handlers[:] = []
    logger.propagate = False
    logger.setLevel(logging.DEBUG)

    handler = DailyFileHandler(tmp_path)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    try:
        # 伪造"昨天"的文件指针，下一条记录应切回今天
        handler._record_date = datetime(2000, 1, 1).date()
        handler.baseFilename = str(handler._path_for(handler._record_date))
        logger.info("switch-day")
    finally:
        logger.removeHandler(handler)
        handler.close()

    assert _today_file(tmp_path).is_file()
    assert "switch-day" in _today_file(tmp_path).read_text(encoding="utf-8")


def test_mask_query_hides_sensitive_values() -> None:
    masked = _mask_query(b"token=abc123&name=alice&api_key=secret")
    assert "token=***" in masked
    assert "api_key=***" in masked
    assert "abc123" not in masked
    assert "secret" not in masked
    assert "name=alice" in masked


def _make_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestLoggingMiddleware)

    @app.get("/ping")
    def ping():
        return {"ok": True}

    @app.get("/mask")
    def mask():
        return {"ok": True}

    @app.get("/boom")
    def boom():
        raise RuntimeError("boom-for-log")

    return app


def test_request_middleware_logs_request_and_response(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="mes.http")
    client = TestClient(_make_app())

    response = client.get("/ping?name=alice", headers={"X-Request-Id": "req-123"})
    assert response.status_code == 200
    assert response.headers["x-request-id"] == "req-123"
    assert "HTTP GET /ping?name=alice -> 200" in caplog.text
    assert "rid=req-123" in caplog.text


def test_request_middleware_masks_query(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="mes.http")
    TestClient(_make_app()).get("/mask?token=abc123&name=alice")
    messages = [r.getMessage() for r in caplog.records if r.name == "mes.http"]
    assert any("token=***" in message for message in messages)
    assert all("abc123" not in message for message in messages)


def test_request_middleware_logs_exception_with_traceback(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="mes.http")
    client = TestClient(_make_app(), raise_server_exceptions=False)

    response = client.get("/boom")
    assert response.status_code == 500
    assert "HTTP GET /boom 处理异常" in caplog.text
    assert "RuntimeError: boom-for-log" in caplog.text
