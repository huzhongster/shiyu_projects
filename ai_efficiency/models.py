# -*- coding: utf-8 -*-
"""AI 人效常量与行转换 —— 表的形状在这里定义一次，路由与仓储都从这里取。

数值都按「长城同名同义」对齐；差别只有一处：华翔**没有用户体系**，
所以 ``user_id`` 恒 ``0``、``username`` 恒「匿名用户」、``is_anonymous`` 恒 ``true``。
"""
from __future__ import annotations

import json
from typing import Any

__all__ = [
    "ANONYMOUS_USER_ID",
    "ANONYMOUS_USERNAME",
    "PRIMARY_SOURCES",
    "SOURCE_CONVERSATION",
    "SOURCE_REPORT",
    "SOURCE_TOOL",
    "VALID_DIMENSIONS",
    "ORDER_BY_WHITELIST",
    "ORDER_DIRECTIONS",
    "RECORD_COLUMNS",
    "normalize_record",
    "row_to_json",
]

#: 匿名哨兵：没有用户体系时所有记录都落 0。
ANONYMOUS_USER_ID = 0
ANONYMOUS_USERNAME = "匿名用户"

#: 主记录来源：去重开启时只有这两类计入总量，技能调用仅作下钻。
SOURCE_CONVERSATION = "conversation"
SOURCE_REPORT = "report"
SOURCE_TOOL = "tool"
PRIMARY_SOURCES: tuple[str, ...] = (SOURCE_CONVERSATION, SOURCE_REPORT)

#: 维度白名单 —— 动态拼 SQL 前必须过这一关。
VALID_DIMENSIONS: tuple[str, ...] = ("all", "intent", "skill", "source")

#: 排序白名单 —— 前端传什么都不能直接进 SQL。
ORDER_BY_WHITELIST: tuple[str, ...] = (
    "created_at",
    "saved_hours",
    "saved_value",
    "ai_elapsed_ms",
    "id",
)

ORDER_DIRECTIONS: tuple[str, ...] = ("asc", "desc")

#: 明细查询的完整列集合。
RECORD_COLUMNS: tuple[str, ...] = (
    "id",
    "event_id",
    "source_type",
    "user_id",
    "username",
    "endpoint",
    "intent",
    "skill_name",
    "thread_id",
    "request_id",
    "ai_elapsed_ms",
    "multiplier",
    "multiplier_key",
    "hourly_rate",
    "saved_hours",
    "saved_value",
    "currency",
    "capped",
    "status",
    "metadata_json",
    "created_at",
)


def _round(value: Any, digits: int = 4) -> float:
    try:
        return round(float(value or 0), digits)
    except (TypeError, ValueError):
        return 0.0


def row_to_json(row: dict[str, Any]) -> dict[str, Any]:
    """库里的行 → 接口 JSON。金额/工时统一 4 位小数，``capped`` 转 bool。"""
    payload = dict(row)
    payload["ai_elapsed_ms"] = int(payload.get("ai_elapsed_ms") or 0)
    payload["multiplier"] = _round(payload.get("multiplier"), 4)
    payload["hourly_rate"] = _round(payload.get("hourly_rate"), 2)
    payload["saved_hours"] = _round(payload.get("saved_hours"))
    payload["saved_value"] = _round(payload.get("saved_value"), 2)
    payload["capped"] = bool(payload.get("capped"))
    payload["is_anonymous"] = int(payload.get("user_id") or 0) == ANONYMOUS_USER_ID
    payload["currency"] = payload.get("currency") or "CNY"

    raw_meta = payload.get("metadata_json")
    if isinstance(raw_meta, str) and raw_meta.strip():
        try:
            payload["metadata"] = json.loads(raw_meta)
        except ValueError:
            payload["metadata"] = None
    else:
        payload["metadata"] = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else None
    payload.pop("metadata_json", None)

    created = str(payload.get("created_at") or "")
    payload["created_at"] = created.replace("T", " ")[:19]
    payload["intent"] = payload.get("intent") or None
    payload["skill_name"] = payload.get("skill_name") or None
    return payload


def normalize_record(row: dict[str, Any]) -> dict[str, Any]:
    """聚合行转换（不涉及明细字段）。"""
    payload = dict(row)
    payload["event_count"] = int(payload.get("event_count") or 0)
    payload["total_elapsed_ms"] = int(payload.get("total_elapsed_ms") or 0)
    payload["total_saved_hours"] = _round(payload.get("total_saved_hours"))
    payload["total_saved_value"] = _round(payload.get("total_saved_value"), 2)
    return payload
