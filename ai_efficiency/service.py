# -*- coding: utf-8 -*-
"""人效折算 —— 把「AI 跑了多久」换算成「等效省了多少工时 / 折合多少钱」。

## 公式（与长城一致，对外汇报请连口径一起给）

.. code-block:: text

    saved_hours = ai_elapsed_ms / 3_600_000 * multiplier
    saved_value = saved_hours * hourly_rate

## 什么不算

四条过滤，命中任意一条就**不落库**（不是落 0）：

* 配置 ``enabled=false``
* 技能在黑名单里（或白名单非空且不在其中）
* ``ai_elapsed_ms <= 0``
* ``ai_elapsed_ms < min_elapsed_ms`` —— 秒回的答案没有「省工时」可言

## 绝不阻塞对话

``save_record`` 内部吞掉所有异常，只打 warning。人效记账失败不能把聊天搞崩。
"""
from __future__ import annotations

import json
import logging
from typing import Any

from core import ai_efficiency_config as config_module
from core import datewin, intent as intent_module
from core import sqlite_store

from . import models, repo

__all__ = ["compute_savings", "save_record", "rebuild_hint"]

LOGGER = logging.getLogger("mes.ai_efficiency")


def _now_text() -> str:
    """``created_at`` 统一 ``YYYY-MM-DD HH:MM:SS``（本地时间，与 usage_events 同源）。"""
    import time

    return time.strftime("%Y-%m-%d %H:%M:%S")


def compute_savings(
    *,
    ai_elapsed_ms: int,
    intent: str | None = None,
    skill_name: str | None = None,
    endpoint: str = "",
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """算一条记录的折算结果；按口径**不该计入**时返回 ``None``。"""
    try:
        config = cfg or config_module.load()
        if not config.get("enabled", True):
            return None
        if not config_module.is_skill_allowed(skill_name, config):
            return None

        elapsed = int(ai_elapsed_ms or 0)
        if elapsed <= 0:
            return None
        if elapsed < int(config.get("min_elapsed_ms") or 0):
            return None

        multiplier, multiplier_key = config_module.multiplier_for(
            intent, skill_name, endpoint, config
        )
        hourly_rate, rate_key = config_module.hourly_rate_for(intent, skill_name, config)

        saved_hours = elapsed / 3_600_000.0 * multiplier
        capped = False
        cap = float(config.get("max_saved_hours") or 0.0)
        if cap > 0 and saved_hours > cap:
            saved_hours = cap
            capped = True

        saved_value = saved_hours * hourly_rate
        return {
            "ai_elapsed_ms": elapsed,
            "multiplier": round(multiplier, 4),
            "multiplier_key": multiplier_key,
            "hourly_rate": round(hourly_rate, 2),
            "hourly_rate_key": rate_key,
            "saved_hours": round(saved_hours, 4),
            "saved_value": round(saved_value, 2),
            "currency": str(config.get("currency") or "CNY"),
            "capped": capped,
        }
    except Exception as exc:  # noqa: BLE001 - 折算失败不能影响主流程
        LOGGER.warning("人效折算失败（已忽略）: %s", exc)
        return None


def save_record(
    *,
    event_id: str,
    source_type: str = models.SOURCE_CONVERSATION,
    ai_elapsed_ms: int = 0,
    intent: str | None = None,
    skill_name: str | None = None,
    endpoint: str = "",
    thread_id: str = "",
    request_id: str = "",
    status: str = "ok",
    created_at: str | None = None,
    metadata: dict[str, Any] | None = None,
    cfg: dict[str, Any] | None = None,
) -> int:
    """算一次、落一行。**永不抛异常**，被过滤或写失败返回 ``0``。"""
    try:
        # 失败请求的耗时不是「节省的工时」；连记录都不落，避免污染人效分母。
        if str(status or "ok").lower() not in ("ok", "success"):
            return 0
        savings = compute_savings(
            ai_elapsed_ms=ai_elapsed_ms,
            intent=intent,
            skill_name=skill_name,
            endpoint=endpoint,
            cfg=cfg,
        )
        if savings is None:
            return 0

        key = str(event_id or "").strip()
        if not key:
            key = f"{source_type}:{thread_id}:{request_id}:{ai_elapsed_ms}"
        if not request_id:
            request_id = key

        meta = dict(metadata or {})
        meta.setdefault("hourly_rate_key", savings.get("hourly_rate_key"))

        payload = {
            "event_id": key,
            "source_type": str(source_type or models.SOURCE_CONVERSATION),
            "user_id": models.ANONYMOUS_USER_ID,
            "username": models.ANONYMOUS_USERNAME,
            "endpoint": str(endpoint or ""),
            "intent": str(intent or "").strip() or None,
            "skill_name": str(skill_name or "").strip() or None,
            "thread_id": str(thread_id or ""),
            "request_id": str(request_id or ""),
            "ai_elapsed_ms": savings["ai_elapsed_ms"],
            "multiplier": savings["multiplier"],
            "multiplier_key": savings["multiplier_key"],
            "hourly_rate": savings["hourly_rate"],
            "saved_hours": savings["saved_hours"],
            "saved_value": savings["saved_value"],
            "currency": savings["currency"],
            "capped": 1 if savings["capped"] else 0,
            "status": str(status or "ok")[:16],
            "metadata_json": json.dumps(meta, ensure_ascii=False) if meta else None,
            "created_at": str(created_at or _now_text())[:19],
        }
        return repo.insert_record(payload)
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("人效落库失败（已忽略）: %s", exc)
        return 0


def rebuild_hint() -> dict[str, Any]:
    """给运维看的一句话说明：口径从哪来、怎么改。"""
    return {
        "config_path": str(config_module.CONFIG_PATH),
        "hot_reload": "配置文件按 mtime 热加载，改完即生效，不回溯历史记录",
        "intents": list(intent_module.INTENTS),
        "store": str(sqlite_store.DB_PATH),
    }
