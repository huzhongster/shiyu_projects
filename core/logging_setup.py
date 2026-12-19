# -*- coding: utf-8 -*-
"""core.logging_setup —— 项目统一日志配置（标准库实现，无第三方依赖）。

设计要点
--------
1. **按服务 + 日期命名**：所有日志写入 ``logs/<service>-YYYYMMDD.log``，
   跨日自动切换文件，不需要外部定时任务。
2. **每条记录自带定位信息**：日期时分秒（毫秒）、级别、进程/线程、trace_id、
   logger 名、``文件名:函数名:行号``、正文。
3. **脱敏**：``MaskingFormatter`` 在最终输出上统一遮蔽 password/token/API Key/
   DSN 口令，连 traceback 文本也不会漏。
4. **可重复初始化**：``setup_logging`` 可被多处/多次调用，只清理本模块安装的
   handler；不会把 pytest 或第三方库自己的 handler 干掉。
5. **失败降级**：目录不可写/文件打不开时自动退回控制台，绝不因日志导致服务起不来。

日志目录优先级：``JAC_LOG_DIR`` > ``<项目根>/logs``。
"""
from __future__ import annotations

import contextlib
import contextvars
import datetime as _dt
import logging
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping

__all__ = [
    "PROJECT_ROOT",
    "LOGS_DIR",
    "DateNamedFileHandler",
    "DailyFileWriter",
    "MaskingFormatter",
    "TraceContextFilter",
    "LoggingState",
    "setup_logging",
    "get_logger",
    "log_context",
    "bind_context",
    "current_context",
    "log_phase",
    "purge_old_logs",
    "install_excepthooks",
    "install_asyncio_exception_handler",
    "resolve_logs_dir",
]

#: 项目根（本文件位于 <root>/core/logging_setup.py）
PROJECT_ROOT = Path(__file__).resolve().parent.parent

#: 默认日志目录（可由 JAC_LOG_DIR 覆盖）
LOGS_DIR = PROJECT_ROOT / "logs"

_LOG_FILE_RE = re.compile(r"^(?P<prefix>.+)-(?P<date>\d{8})\.log$")
_TRACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_LEVELS = {
    "CRITICAL": logging.CRITICAL,
    "FATAL": logging.CRITICAL,
    "ERROR": logging.ERROR,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "INFO": logging.INFO,
    "DEBUG": logging.DEBUG,
    "NOTSET": logging.NOTSET,
}

#: 单条日志最多保留的字符数（防止异常消息把磁盘打满）
_MAX_MESSAGE_CHARS = 20000


# ══════════════════════════════════════════════════════════════════════
# 上下文（trace_id / task_id / run_id / phase）
# ══════════════════════════════════════════════════════════════════════
_LOG_CONTEXT: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar(
    "jac_log_context", default={}
)


def current_context() -> dict[str, str]:
    """返回当前日志上下文的副本。"""
    return dict(_LOG_CONTEXT.get())


@contextlib.contextmanager
def log_context(**fields: Any) -> Iterator[None]:
    """在 with 块内注入日志上下文（自动恢复，支持嵌套）。

    例::

        with log_context(trace_id="abc123", task_id="INS-SPC-5M"):
            logger.info("...")   # 记录里自动带 trace=abc123 task=...
    """
    current = _LOG_CONTEXT.get()
    merged = {**current, **{k: str(v) for k, v in fields.items() if v is not None}}
    token = _LOG_CONTEXT.set(merged)
    try:
        yield
    finally:
        _LOG_CONTEXT.reset(token)


def bind_context(**fields: Any) -> None:
    """把上下文绑定到当前线程/任务（不自动恢复，适合子进程生命周期）。"""
    current = _LOG_CONTEXT.get()
    merged = {**current, **{k: str(v) for k, v in fields.items() if v is not None}}
    _LOG_CONTEXT.set(merged)


class TraceContextFilter(logging.Filter):
    """把 ContextVar 中的 trace/task/run/phase 注入 LogRecord。

    若调用方显式传了 ``extra={"trace_id": ...}``，尊重显式值。
    """

    _FIELDS = ("trace_id", "task_id", "run_id", "phase")

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003 - 标准签名
        ctx = _LOG_CONTEXT.get()
        for name in self._FIELDS:
            if getattr(record, name, None) in (None, ""):
                setattr(record, name, ctx.get(name) or "-")
        return True


# ══════════════════════════════════════════════════════════════════════
# 脱敏
# ══════════════════════════════════════════════════════════════════════
_SECRET_KEY_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|authorization|"
    r"cookie|set-cookie|session(?:id|cookie)?|remember(?:token|cookie)?|"
    r"csrf|device[_-]?id|captcha(?:id|code|answer)?|otp(?:id|code)?|"
    r"verify[_-]?code|reset[_-]?token|username|email|phone|mobile|"
    r"id[_-]?card|vin|x-jac-[a-z-]+)\b"
    r"(\s*[\"']?\s*[=:]\s*)([\"']?)([^\s,;}\"']+)"
)
_DSN_PASSWORD_RE = re.compile(r"(?i)(://[^:/@\s]+:)([^@\s/]+)(@)")
_SK_KEY_RE = re.compile(r"(?i)\bsk-[A-Za-z0-9_-]{8,}\b")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_QUERY_VALUE_RE = re.compile(r"([?&][^=\s&]+=)([^&\s]+)")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_IDCARD_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")


def _mask_all(text: str) -> str:
    text = _SECRET_KEY_RE.sub(r"\1\2\3***", text)
    text = _DSN_PASSWORD_RE.sub(r"\1***\3", text)
    text = _SK_KEY_RE.sub("sk-***", text)
    text = _BEARER_RE.sub("Bearer ***", text)
    text = _JWT_RE.sub("***JWT***", text)
    text = _QUERY_VALUE_RE.sub(r"\1***", text)
    text = _EMAIL_RE.sub("***@***", text)
    text = _PHONE_RE.sub("***", text)
    text = _IDCARD_RE.sub("***", text)
    return text


class MaskingFormatter(logging.Formatter):
    """统一格式 + 对最终文本（含 traceback）做口令/Key 脱敏。"""

    def format(self, record: logging.LogRecord) -> str:  # noqa: A003
        # 允许单独使用本 Formatter（不挂 TraceContextFilter）时也能工作
        for field in TraceContextFilter._FIELDS:
            if not hasattr(record, field):
                setattr(record, field, "-")
        text = super().format(record)
        if len(text) > _MAX_MESSAGE_CHARS:
            text = text[:_MAX_MESSAGE_CHARS] + " …（日志已截断）"
        return _mask_all(text)


# ══════════════════════════════════════════════════════════════════════
# 按日期命名的文件 handler
# ══════════════════════════════════════════════════════════════════════
def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def resolve_logs_dir(log_dir: str | Path | None = None) -> Path:
    """解析日志目录（``JAC_LOG_DIR`` 支持相对项目根的路径）。"""
    if log_dir is None:
        raw = os.environ.get("JAC_LOG_DIR") or os.environ.get("JAC_LOGS_DIR")
        if raw:
            candidate = Path(str(raw)).expanduser()
            log_dir = candidate if candidate.is_absolute() else PROJECT_ROOT / candidate
        else:
            log_dir = LOGS_DIR
    path = Path(log_dir).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def _date_text(moment: float | None = None) -> str:
    return _dt.datetime.fromtimestamp(moment if moment is not None else time.time()).strftime("%Y%m%d")


def purge_old_logs(
    log_dir: str | Path,
    days: int = 30,
    *,
    prefix: str | None = None,
    logger: logging.Logger | None = None,
) -> list[str]:
    """删除超过保留期的 ``<prefix>-YYYYMMDD.log``，返回被删文件名。

    只处理符合本项目命名规则的文件，绝不删除其它文件；``days<=0`` 表示不清理。
    """
    if days <= 0:
        return []
    directory = Path(log_dir)
    if not directory.is_dir():
        return []
    cutoff = _dt.date.today() - _dt.timedelta(days=days)
    removed: list[str] = []
    for path in directory.glob("*-????????.log"):
        match = _LOG_FILE_RE.match(path.name)
        if not match:
            continue
        if prefix and match.group("prefix") != prefix:
            continue
        try:
            file_date = _dt.datetime.strptime(match.group("date"), "%Y%m%d").date()
        except ValueError:
            continue
        if file_date >= cutoff:
            continue
        try:
            path.unlink()
            removed.append(path.name)
        except OSError:
            continue
    if removed:
        (logger or get_logger("jac_s800.logging")).info(
            "日志保留期清理 | days=%s removed=%d",
            days, len(removed),
        )
    return removed


def _open_restricted_append(path: Path, encoding: str, buffering: int = 1) -> Any:
    """以 0640 权限追加打开日志文件（不依赖进程 umask）。"""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o640)
    return os.fdopen(fd, "a", encoding=encoding, buffering=buffering)


class DateNamedFileHandler(logging.Handler):
    """写入 ``logs/<service>-YYYYMMDD.log``，跨日自动滚动。

    不使用 ``TimedRotatingFileHandler`` 的原因：后者当前文件始终叫
    ``service.log``，只有归档文件带日期，不满足“日志文件以日期命名”。
    """

    def __init__(
        self,
        log_dir: str | Path,
        service: str,
        *,
        level: int = logging.NOTSET,
        retention_days: int = 30,
        encoding: str = "utf-8",
    ) -> None:
        super().__init__(level=level)
        self.log_dir = Path(log_dir)
        self.service = _safe_service(service)
        self.retention_days = int(retention_days)
        self.encoding = encoding
        self.terminator = "\n"
        self._date: str | None = None
        self._stream: Any = None
        self._last_purge_date: str | None = None
        self._closed = False
        self.log_dir.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(self.log_dir, 0o750)

    # ── 内部 ──
    def _path_for(self, date_text: str) -> Path:
        return self.log_dir / f"{self.service}-{date_text}.log"

    def _close_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            with contextlib.suppress(Exception):
                stream.flush()
            with contextlib.suppress(Exception):
                stream.close()

    def _ensure_stream(self, created: float) -> Any:
        today = _date_text(created)
        if self._stream is not None and self._date == today:
            return self._stream
        self._close_stream()
        path = self._path_for(today)
        path.parent.mkdir(parents=True, exist_ok=True)
        # line buffering：崩溃时尽量少丢日志
        self._stream = _open_restricted_append(path, self.encoding, buffering=1)
        self._date = today
        if self._last_purge_date != today:
            self._last_purge_date = today
            with contextlib.suppress(Exception):
                purge_old_logs(
                    self.log_dir,
                    self.retention_days,
                    logger=get_logger("jac_s800.logging"),
                )
        return self._stream

    # ── handler 协议 ──
    def emit(self, record: logging.LogRecord) -> None:  # noqa: D401
        if self._closed:
            return
        try:
            message = self.format(record)
            with self.lock:  # Handler.lock 是 RLock，handle() 已持有时可重入
                stream = self._ensure_stream(record.created)
                stream.write(message + self.terminator)
                stream.flush()
        except Exception:  # noqa: BLE001 - 日志失败不能影响业务
            self.handleError(record)

    def close(self) -> None:
        with self.lock:
            self._closed = True
            self._close_stream()
        super().close()

    @property
    def current_path(self) -> Path | None:
        """当前正在写的文件（调试/测试用）。"""
        if self._date is None:
            return None
        return self._path_for(self._date)

    def path_for_now(self) -> Path:
        """按当前时间计算将写入的文件路径（尚未 emit 时使用）。"""
        return self._path_for(_date_text())


class DailyFileWriter:
    """按日期滚动的字节写入器（供 supervisor 捕获子进程输出等场景）。

    不是 file-like（没有稳定 fileno）；调用方需要通过读取线程/管道把数据喂进来。
    """

    def __init__(
        self,
        log_dir: str | Path,
        service: str,
        *,
        retention_days: int = 30,
        encoding: str = "utf-8",
    ) -> None:
        self.log_dir = Path(log_dir)
        self.service = _safe_service(service)
        self.retention_days = int(retention_days)
        self.encoding = encoding
        self._date: str | None = None
        self._stream: Any = None
        self._lock = threading.RLock()
        self.log_dir.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(self.log_dir, 0o750)

    def _ensure_stream(self) -> Any:
        today = _date_text()
        if self._stream is not None and self._date == today:
            return self._stream
        if self._stream is not None:
            with contextlib.suppress(Exception):
                self._stream.close()
        path = self.log_dir / f"{self.service}-{today}.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        self._stream = _open_restricted_append(path, self.encoding, buffering=1)
        self._date = today
        with contextlib.suppress(Exception):
            purge_old_logs(self.log_dir, self.retention_days)
        return self._stream

    def write(self, data: bytes | str) -> int:
        text = data.decode(self.encoding, errors="replace") if isinstance(data, bytes) else str(data)
        if not text:
            return 0
        with self._lock:
            stream = self._ensure_stream()
            stream.write(text)
            stream.flush()
        return len(text)

    def flush(self) -> None:
        with self._lock:
            if self._stream is not None:
                with contextlib.suppress(Exception):
                    self._stream.flush()

    def close(self) -> None:
        with self._lock:
            if self._stream is not None:
                with contextlib.suppress(Exception):
                    self._stream.close()
                self._stream = None


def _safe_service(service: str) -> str:
    """服务名清洗：只保留字母数字与 ``_.-``，防路径穿越。"""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", str(service or "app")).strip("._")
    return cleaned or "app"


# ══════════════════════════════════════════════════════════════════════
# setup_logging
# ══════════════════════════════════════════════════════════════════════
@dataclass
class LoggingState:
    """一次日志配置的结果（供启动日志/测试断言）。"""

    service: str
    level: int
    console_level: int
    log_dir: Path
    file_enabled: bool
    file_path: Path | None = None
    access_path: Path | None = None
    handlers: list[logging.Handler] = field(default_factory=list)


def _parse_level(value: str | int | None, default: int = logging.INFO) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, int):
        return value
    text = str(value).strip().upper()
    if text.isdigit():
        return int(text)
    return _LEVELS.get(text, default)


def _file_logging_enabled(force_file: bool | None = None) -> bool:
    if force_file is not None:
        return bool(force_file)
    if str(os.environ.get("JAC_LOG_FILE", "1")).strip().lower() in ("0", "false", "no", "off"):
        return False
    # 测试进程默认不落盘，避免污染真实 logs/；需要时显式 JAC_LOG_TEST=1
    if "pytest" in sys.modules and str(os.environ.get("JAC_LOG_TEST", "0")).strip().lower() not in (
        "1", "true", "yes", "on",
    ):
        return False
    return True


def _console_level_default() -> int:
    raw = os.environ.get("JAC_LOG_CONSOLE_LEVEL")
    if raw:
        return _parse_level(raw, logging.INFO)
    # 被 supervisor 托管时，文件日志是主日志；控制台只留 WARNING+，避免重复落盘
    if str(os.environ.get("JAC_SUPERVISED", "")).strip().lower() in ("1", "true", "yes", "on"):
        return logging.WARNING
    return logging.INFO


def _clear_owned_handlers(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        if getattr(handler, "_jac_logging_owned", False):
            logger.removeHandler(handler)
            with contextlib.suppress(Exception):
                handler.close()


def _configure_third_party_noise(level: int) -> None:
    """第三方库默认降噪；项目 DEBUG 时也不让 httpx/neo4j 刷屏。"""
    noisy = ("httpx", "httpcore", "urllib3", "neo4j", "asyncio", "multipart")
    for name in noisy:
        logging.getLogger(name).setLevel(max(level, logging.WARNING))
    with contextlib.suppress(Exception):
        logging.getLogger("apscheduler").setLevel(logging.INFO)


def _configure_uvicorn() -> None:
    """uvicorn 日志接入统一格式；access 由应用中间件接管。"""
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
        logger.setLevel(logging.INFO)
    access = logging.getLogger("uvicorn.access")
    access.handlers = []
    access.propagate = False
    access.setLevel(logging.WARNING)


def setup_logging(
    service: str = "app",
    *,
    level: str | int | None = None,
    console_level: str | int | None = None,
    log_dir: str | Path | None = None,
    access: bool = False,
    force_file: bool | None = None,
) -> LoggingState:
    """初始化项目日志（幂等）。

    Args:
        service: 服务名，决定文件名 ``logs/<service>-YYYYMMDD.log``。
        level: 文件日志级别（默认 ``JAC_LOG_LEVEL`` / INFO）。
        console_level: 控制台级别（默认 ``JAC_LOG_CONSOLE_LEVEL``；
            supervisor 托管时默认 WARNING）。
        log_dir: 覆盖日志目录（默认 ``JAC_LOG_DIR`` / ``<root>/logs``）。
        access: 是否额外配置 ``jac.access`` 访问日志（写 ``logs/access-YYYYMMDD.log``）。
        force_file: 显式开关文件日志（测试用；None 按 env/pytest 决定）。
    """
    service = _safe_service(service)
    resolved_level = _parse_level(level or os.environ.get("JAC_LOG_LEVEL"), logging.INFO)
    resolved_console = _parse_level(
        console_level if console_level is not None else None,
        _console_level_default(),
    ) if console_level is None else _parse_level(console_level, logging.INFO)
    directory = resolve_logs_dir(log_dir)
    retention_days = _env_int("JAC_LOG_RETENTION_DAYS", 190)
    file_enabled = _file_logging_enabled(force_file)

    formatter = MaskingFormatter(
        fmt=(
            "%(asctime)s.%(msecs)03d | %(levelname)-8s | "
            "pid=%(process)d tid=%(threadName)s | trace=%(trace_id)s | "
            "%(name)s | %(filename)s:%(funcName)s:%(lineno)d | %(message)s"
        ),
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    context_filter = TraceContextFilter()

    root = logging.getLogger()
    _clear_owned_handlers(root)
    _clear_owned_handlers(logging.getLogger("jac_s800"))
    _clear_owned_handlers(logging.getLogger("jac.access"))

    handlers: list[logging.Handler] = []
    file_path: Path | None = None
    access_path: Path | None = None

    # 控制台：始终保留（文件失败时是最后兜底）
    console = logging.StreamHandler(sys.stderr)
    console.setLevel(resolved_console)
    console.setFormatter(formatter)
    console.addFilter(context_filter)
    console._jac_logging_owned = True  # type: ignore[attr-defined]
    root.addHandler(console)
    handlers.append(console)

    if file_enabled:
        try:
            file_handler = DateNamedFileHandler(
                directory,
                service,
                level=resolved_level,
                retention_days=retention_days,
            )
            file_handler.setFormatter(formatter)
            file_handler.addFilter(context_filter)
            file_handler._jac_logging_owned = True  # type: ignore[attr-defined]
            root.addHandler(file_handler)
            handlers.append(file_handler)
            file_path = file_handler.current_path or file_handler.path_for_now()
        except OSError as exc:  # 目录无权限/磁盘满
            sys.stderr.write(f"[logging] 文件日志不可用（{exc}），退回控制台\n")
            sys.stderr.flush()
            file_enabled = False

    # root 级别取文件/控制台更低者；handler 各自再过滤
    root.setLevel(min(resolved_level, resolved_console))
    _configure_third_party_noise(resolved_level)
    _configure_uvicorn()

    # 访问日志独立文件（避免与业务日志混在一起）
    access_enabled = access and str(os.environ.get("JAC_LOG_ACCESS", "1")).strip().lower() not in (
        "0", "false", "no", "off",
    )
    access_logger = logging.getLogger("jac.access")
    access_logger.propagate = False
    access_logger.disabled = not access_enabled
    if access_enabled and file_enabled:
        try:
            access_handler = DateNamedFileHandler(
                directory,
                "access",
                level=logging.INFO,
                retention_days=retention_days,
            )
            access_handler.setFormatter(formatter)
            access_handler.addFilter(context_filter)
            access_handler._jac_logging_owned = True  # type: ignore[attr-defined]
            access_logger.addHandler(access_handler)
            access_logger.setLevel(logging.INFO)
            handlers.append(access_handler)
            access_path = access_handler.current_path or access_handler.path_for_now()
        except OSError as exc:
            sys.stderr.write(f"[logging] 访问日志不可用（{exc}）\n")
            sys.stderr.flush()
    elif access_enabled:
        # 文件日志关闭时，访问日志退到控制台（不静默丢）
        access_logger.addHandler(console)
        access_logger.setLevel(logging.INFO)

    state = LoggingState(
        service=service,
        level=resolved_level,
        console_level=resolved_console,
        log_dir=directory,
        file_enabled=file_enabled,
        file_path=file_path,
        access_path=access_path,
        handlers=handlers,
    )
    get_logger("jac_s800.logging").info(
        "日志系统已初始化 | service=%s level=%s console=%s access=%s retention_days=%s",
        service,
        logging.getLevelName(resolved_level),
        logging.getLevelName(resolved_console),
        bool(access_path),
        retention_days,
    )
    return state


def get_logger(name: str = "jac_s800") -> logging.Logger:
    """获取项目 logger（保留现有 ``jac_s800.*`` 命名）。"""
    return logging.getLogger(name)


# ══════════════════════════════════════════════════════════════════════
# 启动阶段 / 未捕获异常
# ══════════════════════════════════════════════════════════════════════
@contextlib.contextmanager
def log_phase(
    name: str,
    logger: logging.Logger | None = None,
    *,
    level: int = logging.INFO,
) -> Iterator[None]:
    """记录一个执行阶段的开始/结束/异常（异常会原样抛出）。"""
    log = logger or get_logger("jac_s800.phase")
    started = time.monotonic()
    log.log(level, "[phase] %s 开始", name)
    try:
        yield
    except Exception:
        log.exception(
            "[phase] %s 失败 | elapsed_ms=%.1f", name, (time.monotonic() - started) * 1000
        )
        raise
    else:
        log.log(
            level,
            "[phase] %s 完成 | elapsed_ms=%.1f",
            name,
            (time.monotonic() - started) * 1000,
        )


_HOOKS_INSTALLED = False


def install_excepthooks(logger: logging.Logger | None = None) -> None:
    """安装主线程/子线程未捕获异常钩子（只安装一次）。"""
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return
    _HOOKS_INSTALLED = True
    log = logger or get_logger("jac_s800.uncaught")

    previous_sys = sys.excepthook

    def _sys_hook(exc_type, exc, tb):  # type: ignore[no-untyped-def]
        if issubclass(exc_type, KeyboardInterrupt):
            previous_sys(exc_type, exc, tb)
            return
        log.critical("未捕获异常（主线程）", exc_info=(exc_type, exc, tb))
        previous_sys(exc_type, exc, tb)

    sys.excepthook = _sys_hook

    previous_thread = getattr(threading, "excepthook", None)
    if previous_thread is not None:
        def _thread_hook(args):  # type: ignore[no-untyped-def]
            log.critical(
                "未捕获异常（线程 %s）",
                getattr(getattr(args, "thread", None), "name", "?"),
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )
            if previous_thread is not None:
                previous_thread(args)

        threading.excepthook = _thread_hook  # type: ignore[assignment]


def install_asyncio_exception_handler(loop: Any = None) -> None:
    """把 asyncio 未处理异常接入日志（在事件循环启动后调用）。"""
    import asyncio

    try:
        target = loop or asyncio.get_running_loop()
    except RuntimeError:
        return
    log = get_logger("jac_s800.uncaught")
    previous = target.get_exception_handler()

    def _handler(loop_obj, context):  # type: ignore[no-untyped-def]
        exc = context.get("exception")
        message = context.get("message") or "asyncio 未处理异常"
        if exc is not None:
            log.error("asyncio 异常 | %s", message, exc_info=exc)
        else:
            log.error("asyncio 异常上下文 | %s | %s", message, context)
        if previous is not None:
            previous(loop_obj, context)
        else:
            loop_obj.default_exception_handler(context)

    target.set_exception_handler(_handler)


def mask_text(text: str) -> str:
    """对外暴露的脱敏函数（测试/非 logging 场景可用）。"""
    return _mask_all(text)


def truncate(text: Any, max_chars: int = 500) -> str:
    """安全截断任意对象为单行文本（用于 SQL/参数摘要）。"""
    value = str(text if text is not None else "")
    value = value.replace("\n", " ").replace("\r", " ")
    if len(value) > max_chars:
        return value[:max_chars] + f"…(+{len(value) - max_chars})"
    return value


__all__ += ["mask_text", "truncate"]
