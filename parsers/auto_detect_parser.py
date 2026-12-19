# -*- coding: utf-8 -*-
"""
自动检测日志解析器
==================
给定一批日志行，自动推断最合适的解析器。
支持：
  - 采样检测（取前 N 行做特征匹配）
  - 基于正则命中率的解析器排名
  - JSON 自动检测和解析
  - 混合格式处理（按行自动切换解析器）
"""

from __future__ import annotations

import json
import logging
from typing import Any

from parsers import (
    BUILTIN_PARSERS,
    LogFormatParser,
    ParsedLogEntry,
    RegexLogParser,
)

logger = logging.getLogger("deepagent_plc.parsers.auto_detect")


class AutoDetectParser(LogFormatParser):
    """
    自动检测解析器。

    不指定具体格式，而是对每条日志尝试内置解析器，
    选取最先匹配的那个。
    """

    name = "auto_detect"

    def __init__(self, custom_parsers: list[LogFormatParser] | None = None) -> None:
        self._parsers: list[LogFormatParser] = list(BUILTIN_PARSERS.values())
        if custom_parsers:
            self._parsers.extend(custom_parsers)

    def parse(self, line: str) -> ParsedLogEntry | None:
        """自动选择最合适的解析器解析单行日志。"""
        line = line.strip()
        if not line:
            return None

        # 先尝试 JSON
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
                return ParsedLogEntry(
                    raw_line=line,
                    parser_name="json",
                    fields=data if isinstance(data, dict) else {"raw": data},
                    timestamp=str(data.get("timestamp") or data.get("time") or data.get("datetime", "")),
                    level=str(data.get("level") or data.get("severity", "")).upper(),
                    message=str(data.get("message") or data.get("msg", "")),
                )
            except json.JSONDecodeError:
                pass

        # 按顺序尝试内置解析器
        for parser in self._parsers:
            if parser.name == "json_log":
                continue  # JSON 已在上方处理
            result = parser.parse(line)
            if result:
                return result

        # 无匹配：作为原始行返回
        return ParsedLogEntry(
            raw_line=line,
            parser_name="raw",
            message=line,
        )

    def parse_many(
        self,
        lines: list[str],
        merge_multiline: bool = True,
    ) -> list[ParsedLogEntry]:
        """
        批量解析多行日志。

        Args:
            lines: 日志行列表
            merge_multiline: 是否合并续行

        Returns:
            解析后的日志条目列表
        """
        results: list[ParsedLogEntry] = []

        for line in lines:
            entry = self.parse(line)
            if entry:
                results.append(entry)

        return results

    def detect_format(
        self,
        sample_lines: list[str],
        sample_size: int = 100,
    ) -> str:
        """
        推断日志格式名称。

        Args:
            sample_lines: 样例日志行
            sample_size: 最多采样行数

        Returns:
            推断出的格式名称 (如 "plc_alarm", "python_logging", "json")
        """
        scores: dict[str, float] = {}

        sample = sample_lines[:sample_size]
        logger.info("格式检测开始 | 样本行数=%d 候选解析器数=%d",
                    len(sample), len(self._parsers))

        for parser in self._parsers:
            if parser.name == "json_log":
                continue
            hits = 0
            for line in sample:
                if parser.parse(line.strip()):
                    hits += 1
            if hits > 0:
                hit_rate = hits / len(sample)
                scores[parser.name] = hit_rate
                logger.debug("  解析器 %-20s 命中率=%.1f%% (%d/%d)",
                            parser.name, hit_rate * 100, hits, len(sample))
                break

        # JSON 检测
        json_count = sum(1 for line in sample
                        if line.strip().startswith("{") and line.strip().endswith("}"))
        json_rate = json_count / max(len(sample), 1)
        if json_rate > 0.5:
            scores["json"] = json_rate
            logger.debug("  格式 json               命中率=%.1f%% (%d/%d)",
                        json_rate * 100, json_count, len(sample))

        if not scores:
            logger.info("格式检测结果 → unknown（无匹配解析器）")
            return "unknown"

        winner = max(scores, key=lambda k: scores[k])
        logger.info("格式检测结果 → %s (得分 %.1f%%, 候选: %s)",
                    winner, scores[winner] * 100,
                    ", ".join(f"{k}={v*100:.0f}%" for k, v in sorted(scores.items(), key=lambda x: -x[1])))
        return winner


# ── 便捷工厂 ──

def create_parser(format_hint: str | None = None) -> LogFormatParser:
    """
    根据格式提示创建解析器。

    Args:
        format_hint: 格式名称或 None（自动检测）

    Returns:
        对应的解析器实例
    """
    if format_hint and format_hint in BUILTIN_PARSERS:
        return BUILTIN_PARSERS[format_hint]
    return AutoDetectParser()
