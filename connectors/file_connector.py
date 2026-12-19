# -*- coding: utf-8 -*-
"""
文件日志连接器 (FileConnector)
===============================
将本地日志文件作为数据源接入系统。支持：

  - 自动格式检测（JSON / PLC 报警 / Python logging / Syslog ...）
  - 结构化字段提取（时间戳 / 级别 / 站点 / 消息 等）
  - 类 SQL 语义的过滤查询
  - Schema 自动发现（字段名 + 类型推断 + 枚举值提取）
  - 大文件分页读取（line_offset + line_limit）

使用场景一：单个日志文件
  POST /admin/datasources
  {
    "source_id": "my_logs",
    "source_type": "file",
    "connection_params": {
      "file_path": "/data/logs/production_20260608.log",
      "encoding": "utf-8",
      "max_parse_lines": 50000
    }
  }

使用场景二：云端日志目录（自动扫描整个文件夹下的多个日志文件）
  POST /admin/datasources
  {
    "source_id": "cloud_logs",
    "source_type": "file",
    "connection_params": {
      "dir_path": "/mnt/cloud/logs",        # 日志目录绝对路径
      "file_glob": "*.log",                  # 文件名匹配模式 (默认 *.log)
      "recursive": true,                     # 是否递归子目录 (默认 false)
      "encoding": "utf-8",
      "max_files": 200,                      # 最多扫描文件数 (默认 200)
      "max_parse_lines": 100000              # 全部文件合计最大解析行数
    }
  }
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from core.connector_base import (
    ColumnInfo,
    DataSourceConnector,
    DataSourceConfig,
    QueryResult,
    TableSchema,
)
from parsers.auto_detect_parser import AutoDetectParser
from parsers import ParsedLogEntry

logger = logging.getLogger("deepagent_plc.connectors.file")

# ── 类型推断辅助 ──

_TYPE_HIERARCHY = ["int", "float", "bool", "str"]  # str 兜底


def _infer_field_type(values: list[Any]) -> str:
    """从样例值列表推断最窄的数据类型。"""
    current_type = "null"
    for v in values:
        if v is None:
            continue
        if isinstance(v, bool):
            t = "bool"
        elif isinstance(v, int):
            t = "int"
        elif isinstance(v, float):
            t = "float"
        else:
            t = "str"
        if _TYPE_HIERARCHY.index(t) > _TYPE_HIERARCHY.index(current_type) if current_type in _TYPE_HIERARCHY else True:
            current_type = t
    return current_type if current_type != "null" else "str"


def _collect_enum_values(values: list[Any], max_enums: int = 20) -> list[str] | None:
    """收集枚举值（去重、排序、限制数量）。"""
    unique = sorted({str(v) for v in values if v is not None})
    if len(unique) <= max_enums:
        return unique
    return None  # 太多值则不作为枚举


# ══════════════════════════════════════════════════════════════
# FileConnector
# ══════════════════════════════════════════════════════════════

class FileConnector(DataSourceConnector):
    """
    日志文件/目录连接器。

    connection_params (单文件模式):
        file_path       — str   日志文件绝对路径
        encoding        — str   文件编码 (默认 utf-8)
        max_parse_lines — int   最大解析行数 (默认 100_000, 0=不限制)

    connection_params (目录模式):
        dir_path        — str   日志目录绝对路径
        file_glob       — str   文件名匹配模式 (默认 *.log)
        recursive       — bool  是否递归子目录 (默认 False)
        max_files       — int   最多扫描文件数 (默认 200)
        encoding        — str   文件编码 (默认 utf-8)
        max_parse_lines — int   全部文件合计最大解析行数 (默认 100_000, 0=不限制)

    file_path 与 dir_path 至少提供其一；同时提供时优先 dir_path。
    """

    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        self._entries: list[ParsedLogEntry] = []
        self._parser: AutoDetectParser | None = None
        self._detected_format: str = "unknown"
        self._file_path: Path | None = None
        self._dir_path: Path | None = None
        self._source_files: list[Path] = []

    # ── 公共属性 ──

    @property
    def entry_count(self) -> int:
        return len(self._entries)

    @property
    def detected_format(self) -> str:
        return self._detected_format

    # ── DataSourceConnector 接口 ──

    async def connect(self) -> bool:
        """打开文件或目录、自动检测格式并解析全部行。"""
        params = self.config.connection_params
        dir_path = params.get("dir_path", "")
        file_path = params.get("file_path", "")

        encoding = params.get("encoding", "utf-8")
        max_lines = int(params.get("max_parse_lines", 100_000))

        # ── 解析待读取的文件列表 ──
        if dir_path:
            self._dir_path = Path(dir_path).expanduser().resolve()
            if not self._dir_path.exists():
                logger.error("目录不存在: %s", self._dir_path)
                return False
            if not self._dir_path.is_dir():
                logger.error("路径不是目录: %s", self._dir_path)
                return False

            file_glob = params.get("file_glob", "*.log")
            recursive = bool(params.get("recursive", False))
            max_files = int(params.get("max_files", 200))

            globber = self._dir_path.rglob if recursive else self._dir_path.glob
            self._source_files = sorted(
                p for p in globber(file_glob) if p.is_file()
            )[:max_files]

            if not self._source_files:
                logger.error("目录下未匹配到任何文件: %s (glob=%s recursive=%s)",
                             self._dir_path, file_glob, recursive)
                return False
            logger.info("目录扫描完成: %s | 匹配 %d 个文件 (glob=%s)",
                        self._dir_path, len(self._source_files), file_glob)
        elif file_path:
            self._file_path = Path(file_path).expanduser().resolve()
            if not self._file_path.exists():
                logger.error("文件不存在: %s", self._file_path)
                return False
            if not self._file_path.is_file():
                logger.error("路径不是文件: %s", self._file_path)
                return False
            self._source_files = [self._file_path]
        else:
            logger.error("缺少 connection_params.file_path 或 dir_path")
            return False

        # ── 逐文件读取所有行（记录来源文件名）──
        try:
            lines, line_sources = self._read_all_files(encoding, max_lines)
        except Exception as e:
            logger.error("读取文件失败: %s | error=%s", self._dir_path or self._file_path, e)
            return False

        if not lines:
            logger.warning("未读取到任何日志行: %s", self._dir_path or self._file_path)
            self._connected = True
            return True

        # 自动检测格式（用前 200 行采样）
        self._parser = AutoDetectParser()
        self._detected_format = self._parser.detect_format(lines[:200])
        logger.info("格式检测: %s → %s",
                    (self._dir_path or self._file_path).name, self._detected_format)

        # 解析全部行
        self._entries = self._parser.parse_many(lines)

        # 将来源文件名注入每条日志的 fields，便于按文件过滤/溯源
        for entry, src in zip(self._entries, line_sources):
            if src and "source_file" not in entry.fields:
                entry.fields["source_file"] = src

        logger.info("解析完成: %d 条日志 (共 %d 行, 来自 %d 个文件)",
                    len(self._entries), len(lines), len(self._source_files))

        self._connected = True
        return True

    async def execute_query(self, query: str, params: tuple | None = None) -> QueryResult:
        """
        执行过滤查询。

        query 支持两种格式：
          1. 纯字符串 — 按关键词在 message 字段中搜索 (不区分大小写)
          2. JSON 对象 — 结构化过滤，支持的字段：
             {
               "level": "ERROR",           # 日志级别精确匹配
               "keyword": "motor",         # 关键词（在 message 中搜索）
               "parser_name": "plc_alarm", # 按解析器名称过滤
               "time_from": "2026-01-01",  # 时间范围起
               "time_to":   "2026-01-31",  # 时间范围止
               "line_offset": 0,           # 分页偏移 (行号)
               "line_limit":  100          # 分页大小
             }
        """
        import time
        t0 = time.monotonic()

        # 解析查询
        filters: dict[str, Any] = {}
        if query.strip().startswith("{"):
            try:
                filters = json.loads(query)
            except json.JSONDecodeError:
                return QueryResult(error=f"无效的 JSON 查询: {query[:200]}")
        elif query.strip():
            filters = {"keyword": query.strip()}

        # 过滤
        matched = self._entries
        if "level" in filters:
            lvl = filters["level"].upper()
            matched = [e for e in matched if e.level and e.level.upper() == lvl]
        if "keyword" in filters:
            kw = filters["keyword"].lower()
            matched = [e for e in matched if e.message and kw in e.message.lower()]
        if "parser_name" in filters:
            pn = filters["parser_name"]
            matched = [e for e in matched if e.parser_name == pn]
        if "time_from" in filters:
            tf = filters["time_from"]
            matched = [e for e in matched if e.timestamp and e.timestamp >= tf]
        if "time_to" in filters:
            tt = filters["time_to"]
            matched = [e for e in matched if e.timestamp and e.timestamp <= tt]

        total = len(matched)

        # 分页
        offset = max(0, int(filters.get("line_offset", 0)))
        limit = min(10000, max(1, int(filters.get("line_limit", total or 100))))
        page = matched[offset:offset + limit]

        # 构造列
        columns = self._get_entry_columns(page)

        rows = [
            [self._serialize_value(e.fields.get(col)) if col in e.fields
             else getattr(e, col, None)
             for col in columns]
            for e in page
        ]

        elapsed = (time.monotonic() - t0) * 1000
        return QueryResult(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            elapsed_ms=round(elapsed, 2),
        )

    async def discover_schema(self, table_names: list[str] | None = None) -> list[TableSchema]:
        """
        从解析后的日志中自动发现 Schema。

        每个日志文件作为一个"虚拟表"，表名为文件名（不含扩展名）。
        """
        if not self._entries:
            logger.warning("没有解析数据，返回空 Schema")
            return []

        # 表名：单文件用文件名，目录用目录名 + "_logs"
        if self._dir_path:
            table_name = f"{self._dir_path.name}_logs"
        elif self._file_path:
            table_name = self._file_path.stem
        else:
            table_name = "log_file"

        # 采样（取前 500 条做字段统计）
        sample = self._entries[:500]
        if not sample:
            return []

        # 聚合所有字段名
        all_field_names: dict[str, int] = {}
        for e in sample:
            for key in e.fields:
                all_field_names[key] = all_field_names.get(key, 0) + 1

        # 标准字段 (ParsedLogEntry 顶层属性)
        columns: list[ColumnInfo] = []
        standard_fields = [
            ("timestamp", "DATETIME", False),
            ("level", "VARCHAR(20)", False),
            ("message", "TEXT", False),
            ("parser_name", "VARCHAR(50)", False),
        ]
        for col_name, col_type, is_pk in standard_fields:
            values = [getattr(e, col_name, None) for e in sample]
            non_null = [v for v in values if v is not None]
            columns.append(ColumnInfo(
                column_name=col_name,
                data_type=col_type,
                nullable=len(non_null) < len(values),
                is_primary_key=is_pk,
                value_examples=[str(v)[:60] for v in non_null[:3]],
                enum_values=_collect_enum_values(non_null),
            ))

        # 自定义字段 (从 ParsedLogEntry.fields 中提取)
        for fname in sorted(all_field_names.keys()):
            values = [e.fields.get(fname) for e in sample]
            non_null = [v for v in values if v is not None]
            inferred_type = _infer_field_type(non_null)
            # 映射到 SQL 风格类型名
            type_map = {"int": "BIGINT", "float": "DOUBLE", "bool": "BOOLEAN", "str": "VARCHAR(255)"}
            sql_type = type_map.get(inferred_type, "VARCHAR(255)")
            columns.append(ColumnInfo(
                column_name=fname,
                data_type=sql_type,
                nullable=len(non_null) < len(values),
                is_primary_key=False,
                value_examples=[str(v)[:60] for v in non_null[:5]],
                enum_values=_collect_enum_values(non_null),
            ))

        # 样例数据
        sample_data = []
        for e in sample[:5]:
            row = {
                "timestamp": e.timestamp,
                "level": e.level,
                "message": e.message[:200] if e.message else None,
                "parser_name": e.parser_name,
            }
            row.update(e.fields)
            sample_data.append(row)

        return [TableSchema(
            table_name=table_name,
            columns=columns,
            sample_data=sample_data,
            business_description=self._build_description(),
            row_count_estimate=len(self._entries),
        )]

    async def get_sample_data(self, table: str, limit: int = 5) -> list[dict[str, Any]]:
        """获取前 N 条解析后的日志作为样例数据。"""
        results: list[dict[str, Any]] = []
        for e in self._entries[:limit]:
            row = {
                "timestamp": e.timestamp,
                "level": e.level,
                "message": e.message[:500] if e.message else None,
                "parser_name": e.parser_name,
            }
            row.update(e.fields)
            results.append(row)
        return results

    async def close(self) -> None:
        """释放缓存的解析数据。"""
        self._entries.clear()
        self._parser = None
        self._connected = False
        logger.info("文件连接器已关闭: %s", self._dir_path or self._file_path or "(unknown)")

    async def health_check(self) -> bool:
        """健康检查：验证文件/目录仍可访问。"""
        if self._dir_path:
            return self._dir_path.exists() and self._dir_path.is_dir()
        if self._file_path:
            return self._file_path.exists()
        return self._connected

    def _build_description(self) -> str:
        """构造表的业务描述。"""
        if self._dir_path:
            return (f"日志目录 {self._dir_path.name} "
                    f"(共 {len(self._source_files)} 个文件, 格式: {self._detected_format})")
        if self._file_path:
            return f"日志文件 {self._file_path.name} (格式: {self._detected_format})"
        return f"日志数据 (格式: {self._detected_format})"

    # ── 内部辅助 ──

    def _read_all_files(self, encoding: str, max_lines: int) -> tuple[list[str], list[str]]:
        """
        逐文件按行读取，返回 (所有行, 每行对应的来源文件名)。

        max_lines 为全部文件合计上限 (0=不限制)。
        """
        lines: list[str] = []
        line_sources: list[str] = []
        for fp in self._source_files:
            try:
                with open(fp, "r", encoding=encoding, errors="replace") as f:
                    for line in f:
                        lines.append(line)
                        line_sources.append(fp.name)
                        if 0 < max_lines <= len(lines):
                            logger.info("达到 max_parse_lines=%d 上限，停止读取", max_lines)
                            return lines, line_sources
            except Exception as e:
                logger.warning("跳过无法读取的文件: %s | error=%s", fp, e)
        return lines, line_sources

    @staticmethod
    def _get_entry_columns(entries: list[ParsedLogEntry]) -> list[str]:
        """从一组条目中提取所有列名。"""
        cols = ["timestamp", "level", "message", "parser_name"]
        seen = set(cols)
        for e in entries:
            for key in e.fields:
                if key not in seen:
                    cols.append(key)
                    seen.add(key)
        return cols

    @staticmethod
    def _serialize_value(value: Any) -> Any:
        """将 Python 值转为 JSON 兼容的序列化形式。"""
        if value is None:
            return None
        if isinstance(value, (bool, int, float, str)):
            return value
        if isinstance(value, (list, dict)):
            return json.dumps(value, ensure_ascii=False, default=str)
        return str(value)
