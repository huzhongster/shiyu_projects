# -*- coding: utf-8 -*-
"""日志核心模块的单元测试：日期文件、格式字段、trace、脱敏、保留期。"""
from __future__ import annotations

import logging
import re
import time
from datetime import date, timedelta
from pathlib import Path

from core.logging_setup import (
    DateNamedFileHandler,
    MaskingFormatter,
    TraceContextFilter,
    log_context,
    mask_text,
    purge_old_logs,
)
from core.trace import new_trace_id


def _formatter() -> MaskingFormatter:
    return MaskingFormatter(
        fmt=(
            "%(asctime)s.%(msecs)03d | %(levelname)-8s | "
            "pid=%(process)d tid=%(threadName)s | trace=%(trace_id)s | "
            "%(name)s | %(filename)s:%(funcName)s:%(lineno)d | %(message)s"
        ),
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _logger(name: str, handler: logging.Handler) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    return logger


def test_date_named_handler_writes_dated_file_and_fields(tmp_path: Path) -> None:
    handler = DateNamedFileHandler(tmp_path, "unit", level=logging.DEBUG)
    handler.setFormatter(_formatter())
    handler.addFilter(TraceContextFilter())
    logger = _logger("test.jac.logging.date", handler)
    try:
        with log_context(trace_id="abc123", task_id="task-1"):
            logger.info("hello %s", "world")
        handler.flush()
        expected = tmp_path / f"unit-{date.today().strftime('%Y%m%d')}.log"
        assert expected.is_file()
        text = expected.read_text(encoding="utf-8")
        assert "hello world" in text
        assert "trace=abc123" in text
        # 文件:函数:行号 必须出现（test_date_named_handler... 是函数名）
        assert re.search(r"test_logging_setup\.py:test_date_named_handler", text)
        assert re.search(r":\d+ \| hello world", text)
    finally:
        handler.close()
        logger.handlers = []


def test_masking_formatter_masks_passwords_and_keys() -> None:
    record = logging.LogRecord(
        name="test.secret",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="dsn=mysql://root:CHANGE_ME@db:3306/x password=abcdef sk-abcdefghijklmn Bearer token-abc",
        args=(),
        exc_info=None,
    )
    text = _formatter().format(record)
    assert "CHANGE_ME" not in text
    assert "abcdef" not in text.split("password=")[1][:10]
    assert "sk-abcdefghijklmn" not in text
    assert "Bearer token-abc" not in text
    assert "***" in text


def test_mask_text_handles_json_and_dsn() -> None:
    text = mask_text('{"password": "CHANGE_ME", "api_key": "sk-CHANGE_ME7890abc"} '
                     'mysql://root:pw123@127.0.0.1:3306/db')
    assert "CHANGE_ME" not in text
    assert "sk-CHANGE_ME7890abc" not in text
    assert "pw123" not in text


def test_purge_old_logs_only_removes_dated_matching_files(tmp_path: Path) -> None:
    old_date = (date.today() - timedelta(days=40)).strftime("%Y%m%d")
    new_date = date.today().strftime("%Y%m%d")
    old = tmp_path / f"api-{old_date}.log"
    new = tmp_path / f"api-{new_date}.log"
    keep = tmp_path / "notes.txt"
    old.write_text("old", encoding="utf-8")
    new.write_text("new", encoding="utf-8")
    keep.write_text("keep", encoding="utf-8")

    removed = purge_old_logs(tmp_path, days=30)
    assert old.name in removed
    assert not old.exists()
    assert new.exists()
    assert keep.exists()


def test_new_trace_id_reuses_request_context() -> None:
    generated = new_trace_id()
    assert re.fullmatch(r"[0-9a-f]{12}", generated)
    with log_context(trace_id="ctx-trace-001"):
        assert new_trace_id() == "ctx-trace-001"
