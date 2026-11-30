# -*- coding: utf-8 -*-
"""prompts — Prompt 加载工具与主 Agent 系统提示词。

* :func:`load_prompt` 读取 ``prompts/*.md``，并把 ``{{current_datetime}}``
  替换为当前时间（避免模型编造"今天"，也避免把日期写死在文件里）。
* :data:`prompts.system_main.MAIN_SYSTEM_PROMPT` 是主 Agent 的系统提示词。
* :data:`prompts.conclusion_protocol.SUBAGENT_CONCLUSION_PROTOCOL` 是执行型
  子 Agent 的轻量结论状态协议（仅内部诊断，不面向最终用户展示）。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .conclusion_protocol import (
    CONCLUSION_REASON_PREFIX,
    CONCLUSION_STATUS_NONE,
    CONCLUSION_STATUS_PARTIAL,
    CONCLUSION_STATUS_PREFIX,
    CONCLUSION_STATUS_SUFFIX,
    CONCLUSION_STATUS_VALID,
    SUBAGENT_CONCLUSION_PROTOCOL,
)

__all__ = [
    "PROMPTS_DIR",
    "CONCLUSION_REASON_PREFIX",
    "CONCLUSION_STATUS_NONE",
    "CONCLUSION_STATUS_PARTIAL",
    "CONCLUSION_STATUS_PREFIX",
    "CONCLUSION_STATUS_SUFFIX",
    "CONCLUSION_STATUS_VALID",
    "SUBAGENT_CONCLUSION_PROTOCOL",
    "load_prompt",
]

PROMPTS_DIR = Path(__file__).resolve().parent


def load_prompt(filename: str) -> str:
    """读取 prompt 模板并把 ``{{current_datetime}}`` 换成当前时间。

    Args:
        filename: ``prompts/`` 下的文件名，如 ``"query_rewriter_prompt.md"``

    Returns:
        替换过日期的 prompt 文本。

    Raises:
        FileNotFoundError: 文件不存在（调用方应在导入期暴露，而不是运行时静默降级）。
    """
    path = PROMPTS_DIR / filename
    raw = path.read_text(encoding="utf-8")
    current_datetime = datetime.now().strftime("%Y-%m-%d %H:%M")
    return raw.replace("{{current_datetime}}", current_datetime)
