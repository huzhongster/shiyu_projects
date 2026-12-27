# -*- coding: utf-8 -*-
"""core.trace —— 请求/任务 trace id 的生成与校验。

trace id 只用于串联日志与响应，不承载业务语义：
  * 默认生成 12 位十六进制短 id（与 ``routes/api_v1/envelope.py`` 原实现一致）；
  * 允许上游通过 ``X-Trace-Id`` 透传，但只接受 ``[A-Za-z0-9_-]{1,64}``，
    避免把任意头内容写进日志（日志注入/换行污染）。

本模块不依赖任何第三方库，可在日志初始化阶段安全导入。
"""
from __future__ import annotations

import re
import uuid

__all__ = ["TRACE_ID_PATTERN", "new_trace_id", "normalize_trace_id"]

#: 合法 trace id：字母数字、下划线、连字符，最长 64（防日志注入）
TRACE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def new_trace_id() -> str:
    """生成 12 位十六进制短 trace id。

    若当前请求/任务已通过 ``core.logging_setup.log_context`` 绑定了 trace_id，
    直接复用，保证响应体 ``meta.trace_id``、响应头 ``X-Trace-Id`` 与日志一致。
    """
    try:
        from core.logging_setup import current_context

        existing = current_context().get("trace_id")
        if existing:
            return existing
    except Exception:  # noqa: BLE001 - trace 生成绝不能因日志模块异常失败
        pass
    return uuid.uuid4().hex[:12]


def normalize_trace_id(value: str | None) -> str | None:
    """校验并归一上游透传的 trace id；非法返回 ``None``。"""
    if not value:
        return None
    candidate = str(value).strip()
    if not TRACE_ID_PATTERN.match(candidate):
        return None
    return candidate
