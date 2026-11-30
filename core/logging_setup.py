# -*- coding: utf-8 -*-
"""统一日志：按日文件、请求访问日志、异常堆栈。

## 文件命名

日志写到项目已有的 ``log/`` 目录（Docker 已把 ``./log`` 挂到 ``/app/log``）：

    log/20261127.log
    log/20261128.log

按**日志记录时间**的本地日期切换，跨天自动新建文件；每条日志写完立即
``flush``，用 ``tail -f`` 能看到实时输出（尤其是异常）。

## 格式

    %(asctime)s | %(levelname)-7s | pid=%(process)d | %(name)s |
    %(filename)s:%(lineno)d | %(funcName)s | %(message)s

``filename:lineno`` / ``funcName`` 由标准 logging 自动指向**实际打日志的代码**，
exceptions 的 traceback 会跟在 message 后面。

## 为什么需要 ExceptionContextFilter

项目里有大量 ``except Exception as exc: logger.warning("... %s", exc)``。这些
日志没有显式传 ``exc_info``，普通 Formatter 不会输出堆栈。过滤器在 handler
写入前检查 ``sys.exc_info()``，有活动异常就补上 traceback —— 不要求把 100 多个
catch 块逐个改成 ``logger.exception``。

## 请求日志

``RequestLoggingMiddleware`` 是纯 ASGI 中间件（不是 BaseHTTPMiddleware），不会
缓冲 SSE 流。记录方法、路径、脱敏 query、状态码、耗时、响应字节、客户端和
request_id；**不记录请求体**（避免用户问题/SQL/密钥落盘）。
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote_plus, urlencode

from core import paths

__all__ = [
    "LOG_FORMAT",
    "LOG_DATE_FORMAT",
    "DailyFileHandler",
    "ExceptionContextFilter",
    "RequestLoggingMiddleware",
    "setup_logging",
    "install_exception_hooks",
    "request_id_of",
    "current_log_file",
]

LOG_FORMAT = (
    "%(asctime)s | %(levelname)-7s | pid=%(process)d | %(name)s | "
    "%(filename)s:%(lineno)d | %(funcName)s | %(message)s"
)
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_SENSITIVE_QUERY_KEYS = {
    "token", "access_token", "refresh_token", "password", "passwd", "pwd",
    "api_key", "apikey", "key", "secret", "authorization",
}
_SKIP_PATH_PREFIXES = ("/app/",)
_SKIP_PATHS = {"/favicon.ico"}

_LOGGER = logging.getLogger("mes.logging")
_HTTP_LOGGER = logging.getLogger("mes.http")
_FILE_HANDLER: "DailyFileHandler | None" = None


# ============================================================
# Handler / Filter
# ============================================================
class ExceptionContextFilter(logging.Filter):
    """给 WARNING+ 日志补当前异常堆栈（不改变异常处理行为）。"""

    def filter(self, record: logging.LogRecord) -> bool:
        # mes.api 的 4xx 是「客户端错误」，异常处理器已经记录了 method/path/code；
        # 这里不再贴 Starlette 内部 traceback，避免正常 404 被一堆框架栈刷屏。
        # 5xx 的未捕获异常由 envelope 的 LOGGER.exception 显式带栈。
        if record.name == "mes.api":
            return True
        if record.exc_info is None and record.levelno >= logging.WARNING:
            exc_type, exc, tb = sys.exc_info()
            if exc_type is not None:
                record.exc_info = (exc_type, exc, tb)
        return True


class DailyFileHandler(logging.FileHandler):
    """按 ``record.created`` 的本地日期写 ``<log_dir>/YYYYMMDD.log``。"""

    def __init__(self, log_dir: Path | str | None = None, *, level: int = logging.NOTSET):
        directory = Path(log_dir or os.environ.get("MES_LOG_DIR") or paths.LOG_DIR)
        directory.mkdir(parents=True, exist_ok=True)
        self.log_dir = directory
        self._record_date = datetime.now().date()
        self._mes_log_handler = True
        super().__init__(
            str(self._path_for(self._record_date)),
            mode="a",
            encoding="utf-8",
            delay=False,
        )
        self.setLevel(level)

    def _path_for(self, day) -> Path:
        return self.log_dir / f"{day.strftime('%Y%m%d')}.log"

    @property
    def current_path(self) -> Path:
        return self._path_for(self._record_date)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            day = datetime.fromtimestamp(record.created).date()
            if day != self._record_date:
                # 跨天：先关旧流，换 baseFilename，再打开新文件
                self._record_date = day
                if self.stream is not None:
                    try:
                        self.stream.close()
                    finally:
                        self.stream = None
                self.baseFilename = str(self._path_for(day))
                self._open()
        except Exception:  # noqa: BLE001 - 日志失败不能影响业务
            self.handleError(record)
            return
        super().emit(record)
        try:
            self.flush()  # 异常/接口日志实时可 tail
        except Exception:  # noqa: BLE001
            pass


def current_log_file() -> str:
    return str(_FILE_HANDLER.current_path) if _FILE_HANDLER else ""


# ============================================================
# 初始化
# ============================================================
def setup_logging(level: str | int = "INFO", log_dir: Path | str | None = None) -> str:
    """配置 root logger：console + 按日文件。幂等，可重复调用。"""
    global _FILE_HANDLER
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_mes_log_handler", False):
            root.removeHandler(handler)
            try:
                handler.close()
            except Exception:  # noqa: BLE001
                pass

    if isinstance(level, str):
        level = getattr(logging, level.upper(), logging.INFO)
    root.setLevel(level)
    formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT)
    exc_filter = ExceptionContextFilter()

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    console.addFilter(exc_filter)
    console._mes_log_handler = True  # type: ignore[attr-defined]
    root.addHandler(console)

    try:
        file_handler = DailyFileHandler(log_dir)
        file_handler.setFormatter(formatter)
        file_handler.addFilter(exc_filter)
        root.addHandler(file_handler)
        _FILE_HANDLER = file_handler
    except OSError as exc:  # 磁盘/权限问题：服务仍要能启动
        _FILE_HANDLER = None
        _LOGGER.warning("文件日志不可用，仅输出控制台 | %s: %s", type(exc).__name__, exc)

    # uvicorn 的 startup/error 日志走 root；access log 由中间件统一记录
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.setLevel(level)
        logger.propagate = True
    # access 由 RequestLoggingMiddleware 记录；uvicorn 自带的只输出一行无耗时日志
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.setLevel(level)
    access_logger.disabled = True
    # httpx 会把完整 URL（含 query token）打 INFO；这里压到 WARNING，避免泄密
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    _LOGGER.info(
        "日志系统就绪 | level=%s | dir=%s | file=%s",
        logging.getLevelName(level),
        Path(log_dir or os.environ.get("MES_LOG_DIR") or paths.LOG_DIR),
        current_log_file() or "（文件日志不可用）",
    )
    return current_log_file()


# ============================================================
# 未捕获异常钩子
# ============================================================
def _sys_excepthook(exc_type, exc, tb) -> None:  # type: ignore[no-untyped-def]
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    _LOGGER.critical("未捕获异常（进程级）", exc_info=(exc_type, exc, tb))


def _thread_excepthook(args: Any) -> None:
    if args.exc_type is SystemExit:
        return
    _LOGGER.critical(
        "未捕获异常（线程 %s）",
        getattr(args.thread, "name", "unknown"),
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )


def _asyncio_exception_handler(loop: Any, context: dict[str, Any]) -> None:
    exc = context.get("exception")
    message = str(context.get("message") or "未处理的异步异常")
    if exc is not None:
        _LOGGER.error("%s", message, exc_info=(type(exc), exc, exc.__traceback__))
    else:
        _LOGGER.error("%s | context=%s", message, context)


def install_exception_hooks() -> None:
    """安装进程/线程/asyncio 的未捕获异常日志钩子（可在 startup 反复调用）。"""
    sys.excepthook = _sys_excepthook
    threading.excepthook = _thread_excepthook
    try:
        asyncio.get_running_loop().set_exception_handler(_asyncio_exception_handler)
    except RuntimeError:
        pass


def request_id_of(request: Any) -> str:
    """从 FastAPI Request 取中间件写入的 request_id。"""
    return str(getattr(getattr(request, "state", None), "request_id", "-") or "-")


# ============================================================
# 请求访问日志
# ============================================================
def _header(scope: dict[str, Any], name: bytes) -> str:
    for key, value in scope.get("headers") or []:
        if key.lower() == name:
            try:
                return value.decode("latin-1")
            except Exception:  # noqa: BLE001
                return ""
    return ""


def _mask_query(query_string: bytes | str) -> str:
    if not query_string:
        return ""
    raw = (
        query_string.decode("latin-1", errors="replace")
        if isinstance(query_string, (bytes, bytearray))
        else str(query_string)
    )
    try:
        pairs = parse_qsl(raw, keep_blank_values=True)
    except Exception:  # noqa: BLE001
        return raw[:500]
    parts: list[str] = []
    for key, value in pairs:
        if key.lower() in _SENSITIVE_QUERY_KEYS:
            parts.append(f"{quote_plus(key)}=***")
        else:
            parts.append(f"{quote_plus(key)}={quote_plus(value)}")
    return "&".join(parts)


class RequestLoggingMiddleware:
    """纯 ASGI 请求日志：记录每个 HTTP 接口的状态、耗时和 request_id。"""

    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path") or "")
        if path in _SKIP_PATHS or any(path.startswith(prefix) for prefix in _SKIP_PATH_PREFIXES):
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method") or "-").upper()
        query = _mask_query(scope.get("query_string") or b"")
        client = scope.get("client") or ("-", 0)
        client_text = f"{client[0]}:{client[1]}" if isinstance(client, (tuple, list)) and len(client) >= 2 else "-"
        content_length = _header(scope, b"content-length") or "-"

        raw_rid = _header(scope, b"x-request-id")
        rid = re.sub(r"[^A-Za-z0-9_.-]", "", raw_rid)[:32] or uuid.uuid4().hex[:12]
        try:
            scope.setdefault("state", {})["request_id"] = rid
        except Exception:  # noqa: BLE001
            pass

        started = time.perf_counter()
        status = {"code": 500}
        sent = {"bytes": 0}

        async def send_wrapper(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                status["code"] = int(message.get("status") or 500)
                headers = [
                    (key, value)
                    for key, value in (message.get("headers") or [])
                    if key.lower() != b"x-request-id"
                ]
                headers.append((b"x-request-id", rid.encode("latin-1")))
                message["headers"] = headers
            elif message.get("type") == "http.response.body":
                sent["bytes"] += len(message.get("body") or b"")
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:  # noqa: BLE001 - 记录堆栈后交给上层异常处理
            _HTTP_LOGGER.exception(
                "HTTP %s %s 处理异常 | client=%s | rid=%s",
                method, path, client_text, rid,
            )
            raise
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            _HTTP_LOGGER.info(
                "HTTP %s %s%s -> %s | %.1fms | %d bytes | client=%s | len=%s | rid=%s",
                method,
                path,
                f"?{query}" if query else "",
                status["code"],
                elapsed_ms,
                sent["bytes"],
                client_text,
                content_length,
                rid,
            )
