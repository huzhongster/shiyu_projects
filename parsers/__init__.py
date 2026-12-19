# -*- coding: utf-8 -*-
"""
日志格式解析器层
=================
提供统一的日志解析接口，支持：
  - 正则表达式匹配解析
  - 自动格式检测
  - 多行日志合并
  - 结构化字段提取
"""

from __future__ import annotations

import re
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("deepagent_plc.parsers")


@dataclass
class ParsedLogEntry:
    """解析后的日志条目。"""

    raw_line: str
    parser_name: str
    fields: dict[str, Any] = field(default_factory=dict)
    timestamp: str | None = None
    level: str | None = None
    message: str | None = None
    is_multiline: bool = False


class LogFormatParser(ABC):
    """日志格式解析器抽象基类。"""

    name: str = "base"

    @abstractmethod
    def parse(self, line: str) -> ParsedLogEntry | None:
        """解析单行日志，无法匹配则返回 None。"""
        ...

    def can_parse(self, line: str) -> bool:
        """快速判断此解析器是否能处理该行。"""
        return self.parse(line) is not None


class RegexLogParser(LogFormatParser):
    """基于正则表达式的日志解析器。"""

    def __init__(
        self,
        name: str,
        pattern: str | re.Pattern,
        field_names: list[str],
        multiline_continuation_pattern: str | None = None,
    ) -> None:
        """
        Args:
            name: 解析器名称
            pattern: 正则表达式（含命名组或位置组）
            field_names: 正则组对应的字段名列表
            multiline_continuation_pattern: 续行识别模式
        """
        self.name = name
        self.pattern = re.compile(pattern) if isinstance(pattern, str) else pattern
        self.field_names = field_names
        self._continuation = (
            re.compile(multiline_continuation_pattern)
            if multiline_continuation_pattern
            else None
        )

    def parse(self, line: str) -> ParsedLogEntry | None:
        match = self.pattern.match(line.strip())
        if not match:
            return None

        fields: dict[str, Any] = {}
        try:
            # 命名组
            fields = match.groupdict()
        except (AttributeError, IndexError):
            # 位置组
            for i, name in enumerate(self.field_names):
                try:
                    fields[name] = match.group(i + 1)
                except IndexError:
                    fields[name] = ""

        # 提取常见字段
        timestamp = fields.get("timestamp") or fields.get("time") or fields.get("datetime")
        level = fields.get("level") or fields.get("severity") or fields.get("log_level")
        message = fields.get("message") or fields.get("msg") or fields.get("content")

        return ParsedLogEntry(
            raw_line=line,
            parser_name=self.name,
            fields=fields,
            timestamp=str(timestamp) if timestamp else None,
            level=str(level).upper() if level else None,
            message=str(message) if message else None,
        )

    def is_continuation(self, line: str) -> bool:
        """判断该行是否为上一条日志的续行。"""
        if self._continuation:
            return bool(self._continuation.match(line))
        return False


# ── 内置解析器 ──

BUILTIN_PARSERS: dict[str, RegexLogParser] = {
    # 通用 PLC 日志格式:
    # [2026-01-15 14:32:01] [ERROR] [Station_01] Alarm 1234: Motor Overheat
    "plc_alarm": RegexLogParser(
        name="plc_alarm",
        pattern=r"\[(?P<timestamp>[^\]]+)\]\s*\[(?P<level>[^\]]+)\]\s*\[(?P<station>[^\]]+)\]\s*(?P<message>.*)",
        field_names=["timestamp", "level", "station", "message"],
    ),

    # Python logging 格式:
    # 2026-01-15 14:32:01,123 - root - ERROR - something failed
    "python_logging": RegexLogParser(
        name="python_logging",
        pattern=r"(?P<timestamp>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2},\d{3})\s*-\s*(?P<logger>[^-]+)\s*-\s*(?P<level>[^-]+)\s*-\s*(?P<message>.*)",
        field_names=["timestamp", "logger", "level", "message"],
    ),

    # Syslog 格式:
    # Jan 15 14:32:01 hostname process[1234]: error message
    "syslog": RegexLogParser(
        name="syslog",
        pattern=r"(?P<timestamp>\w{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2})\s+(?P<hostname>\S+)\s+(?P<process>\S+?)(?:\[(?P<pid>\d+)\])?:\s*(?P<message>.*)",
        field_names=["timestamp", "hostname", "process", "pid", "message"],
    ),

    # JSON 日志格式:
    # {"timestamp": "2026-01-15T14:32:01Z", "level": "error", "message": "..."}
    "json_log": RegexLogParser(
        name="json_log",
        pattern=r'^\s*\{.*\}$',
        field_names=[],
    ),
}
