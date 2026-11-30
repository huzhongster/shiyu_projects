# -*- coding: utf-8 -*-
"""AI 人效核算（对齐长城 ``ai_efficiency`` 口径）。

.. code-block:: python

    from ai_efficiency import save_record, compute_savings

    save_record(event_id="usage:12", ai_elapsed_ms=42_000,
                intent="data_query", endpoint="/chat/stream", thread_id="...")

    折算结果 = compute_savings(ai_elapsed_ms=42_000, intent="data_query")
    # {'multiplier': 12.0, 'saved_hours': 0.14, 'saved_value': 11.2, ...}

四个子模块：

* ``models``  —— 表形状 / 白名单 / 行转 JSON
* ``service`` —— 折算公式与落库（**永不抛异常**）
* ``repo``    —— 实时聚合查询（summary / timeline / 维度 / 明细 / 溯源）
* 配置读 ``core.ai_efficiency_config``（mtime 热加载）
"""
from __future__ import annotations

from . import models, repo, service
from .models import (
    ANONYMOUS_USER_ID,
    ANONYMOUS_USERNAME,
    PRIMARY_SOURCES,
    SOURCE_CONVERSATION,
    SOURCE_REPORT,
    SOURCE_TOOL,
)
from .repo import (
    by_dimension,
    by_user,
    conversation,
    insert_record,
    records,
    timeline,
    totals,
)
from .service import compute_savings, save_record

__all__ = [
    "models",
    "repo",
    "service",
    "ANONYMOUS_USER_ID",
    "ANONYMOUS_USERNAME",
    "PRIMARY_SOURCES",
    "SOURCE_CONVERSATION",
    "SOURCE_REPORT",
    "SOURCE_TOOL",
    "by_dimension",
    "by_user",
    "conversation",
    "compute_savings",
    "insert_record",
    "records",
    "save_record",
    "timeline",
    "totals",
]
