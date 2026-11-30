# -*- coding: utf-8 -*-
"""模型计价 —— 读 ``conf/usage_pricing.json``（mtime 热加载），算单次/聚合费用。

## 单位

文件里是「元 / 百万 token」，所有计算都先除 ``1_000_000`` 再相加，
最后 ``round(..., 6)`` —— 先加后除会丢精度，先除后加不会。

## 缓存命中

``prompt_tokens`` 是**总**输入量，``cache_hit_tokens`` 是其中命中缓存的子集。
计费时拆成两段：``miss = prompt - hit`` 走 ``input`` 价，``hit`` 走 ``cache_hit`` 价。

## 模型名匹配（三级，宁可匹配错也不要算成 0）

1. 配置键是模型名的子串（``deepseek`` ⊂ ``deepseek-v4-flash``）
2. 模型名是配置键的子串
3. 双方 token 集合有交集（``deepseek-v4`` ∩ ``deepseek-reasoner`` → ``deepseek``）

都不中则用 ``default`` 单价，并在结果里标 ``pricing_key="default"``。
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Any

from core import paths

__all__ = [
    "PRICING_PATH",
    "load_pricing",
    "reset_cache",
    "get_model_pricing",
    "calculate_cost",
    "pricing_table",
]

LOGGER = logging.getLogger("mes.usage.pricing")

PRICING_PATH = paths.CONF_DIR / "usage_pricing.json"

_LOCK = threading.Lock()
_CACHE: tuple[float, dict[str, Any]] | None = None

_PER_UNIT = 1_000_000.0

_DEFAULT_RATES: dict[str, float] = {"input": 0.0, "output": 0.0, "cache_hit": 0.0}


def _rates(value: Any) -> dict[str, float]:
    table = value if isinstance(value, dict) else {}
    payload: dict[str, float] = {}
    for key in ("input", "output"):
        try:
            payload[key] = float(table.get(key) or 0.0)
        except (TypeError, ValueError):
            payload[key] = 0.0
    raw_cache = table.get("cache_hit")
    # 配置注释约定：cache_hit 留空 = 按 input 单价计。转成 0 会让缓存
    # 命中的 token 变成免费，和文档/页面规则不一致。
    if raw_cache in (None, ""):
        payload["cache_hit"] = payload["input"]
    else:
        try:
            payload["cache_hit"] = float(raw_cache)
        except (TypeError, ValueError):
            payload["cache_hit"] = payload["input"]
    return payload


def load_pricing(force: bool = False) -> dict[str, Any]:
    """当前生效的价目表。**永不抛异常**，读不到就用全 0（费用显示 ¥0.00 而不是崩）。"""
    global _CACHE
    try:
        stamp = PRICING_PATH.stat().st_mtime
    except OSError:
        stamp = 0.0
    with _LOCK:
        if not force and _CACHE is not None and _CACHE[0] == stamp:
            return _CACHE[1]
        raw: dict[str, Any] = {}
        try:
            with PRICING_PATH.open("r", encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict):
                raw = loaded
        except FileNotFoundError:
            LOGGER.warning("价目表不存在，费用将按 0 计：%s", PRICING_PATH)
        except (OSError, ValueError) as exc:
            LOGGER.warning("价目表读取失败（按 0 计）: %s", exc)

        models_raw = raw.get("models")
        models: dict[str, dict[str, float]] = {}
        if isinstance(models_raw, dict):
            for name, value in models_raw.items():
                models[str(name)] = _rates(value)
        #: ``null`` 单价是「还没填」，不是「免费」—— 费用一律按 0 计但不许当成真账单。
        configured = any(
            isinstance(value, dict)
            and (value.get("input") is not None or value.get("output") is not None)
            for value in (models_raw.values() if isinstance(models_raw, dict) else ())
        )
        payload = {
            "currency": str(raw.get("currency") or "CNY"),
            "unit": str(raw.get("unit") or "per_1m_tokens"),
            "models": models,
            "default": _rates(raw.get("default")),
            "configured": configured,
            "note": str(raw.get("note") or ""),
        }
        if not payload["default"]["input"] and not payload["default"]["output"]:
            payload["default"] = dict(_DEFAULT_RATES)
        _CACHE = (stamp, payload)
        return payload


def reset_cache() -> None:
    global _CACHE
    with _LOCK:
        _CACHE = None


def _tokens(text: str) -> set[str]:
    return {part for part in str(text or "").lower().replace("_", "-").split("-") if part}


def get_model_pricing(model: str | None) -> tuple[str, dict[str, float]]:
    """``(命中的键, 单价)``；``pricing_key == "default"`` 表示没匹配到具体模型。"""
    table = load_pricing()
    models = table["models"]
    name = str(model or "").strip().lower()
    if name and models:
        if name in models:
            return name, models[name]
        for key, rates in models.items():
            if key and key.lower() in name:
                return key, rates
        for key, rates in models.items():
            if key and name in key.lower():
                return key, rates
        tokens = _tokens(name)
        if tokens:
            best: tuple[int, str, dict[str, float]] | None = None
            for key, rates in models.items():
                overlap = len(tokens & _tokens(key))
                if overlap and (best is None or overlap > best[0]):
                    best = (overlap, key, rates)
            if best is not None:
                return best[1], best[2]
    return "default", table["default"]


def calculate_cost(
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cache_hit_tokens: int = 0,
    model: str | None = None,
) -> dict[str, Any]:
    """单次（或已聚合的）费用。``cache_discount`` 只用于展示「命中缓存省了多少」。"""
    table = load_pricing()
    key, rates = get_model_pricing(model)

    prompt = max(int(prompt_tokens or 0), 0)
    completion = max(int(completion_tokens or 0), 0)
    hit = min(max(int(cache_hit_tokens or 0), 0), prompt)
    miss = prompt - hit

    prompt_cost = (miss * rates["input"] + hit * rates["cache_hit"]) / _PER_UNIT
    completion_cost = completion * rates["output"] / _PER_UNIT
    cache_discount = hit * max(rates["input"] - rates["cache_hit"], 0.0) / _PER_UNIT
    total = prompt_cost + completion_cost

    return {
        "currency": table["currency"],
        "model": str(model or ""),
        "pricing_key": key,
        "rates": dict(rates),
        "prompt_cost": round(prompt_cost, 6),
        "completion_cost": round(completion_cost, 6),
        "cache_discount": round(cache_discount, 6),
        "total_cost": round(total, 6),
    }


def pricing_table() -> dict[str, Any]:
    """给「计费规则」页用的价目表（含 default 行）。

    没配单价时不返回模型行 —— 列一排 ``0.00`` 会让人以为「免费」，
    比空白更容易被误读。前端据 ``configured`` 显示填写提示。
    """
    table = load_pricing()
    rows = (
        [
            {"model": name, **rates, "is_default": False}
            for name, rates in sorted(table["models"].items())
        ]
        if table["configured"]
        else []
    )
    rows.append({"model": "default", **table["default"], "is_default": True})
    return {
        "currency": table["currency"],
        "unit": table["unit"],
        "models": rows,
        "default": table["default"],
        "configured": table["configured"],
        "note": table["note"],
    }
