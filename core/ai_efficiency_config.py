# -*- coding: utf-8 -*-
"""AI 人效核算配置 —— 读 ``conf/ai_efficiency_config.json``，带 mtime 热加载。

## 为什么单独一个模块

折算系数（multiplier）和工时单价（hourly_rate）是**业务口径**，不是代码。
改一个倍率不该重启服务，也不该改 SQL —— 所以：文件 mtime 变了就重读，
所有读取走同一把锁，读坏了回退到内置默认值（保证服务能起）。

## 匹配优先级（照长城口径，别调换）

* ``multiplier``：``by_skill`` → ``by_intent`` → ``by_endpoint`` → ``default``
* ``hourly_rate``：``by_intent`` → ``by_skill`` → ``default``

两者顺序**相反**是有意的：倍率看「用了哪个技能」，单价看「这类分析值多少钱」。

## 环境变量

``AI_EFFICIENCY_ENABLED`` / ``AI_EFFICIENCY_CURRENCY`` / ``AI_EFFICIENCY_DEFAULT_MULTIPLIER``
/ ``AI_EFFICIENCY_MIN_ELAPSED_MS`` / ``AI_EFFICIENCY_MAX_SAVED_HOURS``
/ ``AI_EFFICIENCY_DEFAULT_HOURLY_RATE`` —— 容器里快速改口径，不必改文件。
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from core import paths

__all__ = [
    "CONFIG_PATH",
    "DEFAULTS",
    "load",
    "reset_cache",
    "is_enabled",
    "is_skill_allowed",
    "multiplier_for",
    "hourly_rate_for",
    "endpoint_key",
]

LOGGER = logging.getLogger("mes.ai_efficiency.config")

CONFIG_PATH: Path = paths.CONF_DIR / "ai_efficiency_config.json"

#: 文件缺失/损坏时的兜底 —— 宁可算得保守，也不能让接口 500。
DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "currency": "CNY",
    "default_multiplier": 10.0,
    "min_elapsed_ms": 3000,
    "max_saved_hours": 40.0,
    "multipliers": {"default": 10.0, "by_intent": {}, "by_endpoint": {}, "by_skill": {}},
    "skill_whitelist": [],
    "skill_blacklist": [],
    "labor_rate": {"default_hourly_rate": 80.0, "rates": {}},
    "aggregation": {"dedupe_tool_under_conversation": True},
}

_LOCK = threading.Lock()
_CACHE: tuple[float, dict[str, Any]] | None = None

#: 环境变量 → 配置里的点路径
_ENV_OVERRIDES: tuple[tuple[str, tuple[str, ...], type], ...] = (
    ("AI_EFFICIENCY_ENABLED", ("enabled",), bool),
    ("AI_EFFICIENCY_CURRENCY", ("currency",), str),
    ("AI_EFFICIENCY_DEFAULT_MULTIPLIER", ("default_multiplier",), float),
    ("AI_EFFICIENCY_MIN_ELAPSED_MS", ("min_elapsed_ms",), int),
    ("AI_EFFICIENCY_MAX_SAVED_HOURS", ("max_saved_hours",), float),
    ("AI_EFFICIENCY_DEFAULT_HOURLY_RATE", ("labor_rate", "default_hourly_rate"), float),
)


def _truthy(value: str) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on", "y"}


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """一层深合并：``multipliers`` / ``labor_rate`` 这类嵌套字典不用整体重写。"""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        elif value is not None:
            merged[key] = value
    return merged


def _apply_env(cfg: dict[str, Any]) -> dict[str, Any]:
    for env_name, path, caster in _ENV_OVERRIDES:
        raw = os.environ.get(env_name)
        if raw is None or raw == "":
            continue
        try:
            value: Any = _truthy(raw) if caster is bool else caster(raw)
        except (TypeError, ValueError):
            LOGGER.warning("环境变量 %s=%r 无法解析，已忽略", env_name, raw)
            continue
        cursor = cfg
        for key in path[:-1]:
            nxt = cursor.get(key)
            if not isinstance(nxt, dict):
                nxt = {}
                cursor[key] = nxt
            cursor = nxt
        cursor[path[-1]] = value
    return cfg


def _read(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        LOGGER.warning("人效配置不存在，使用内置默认：%s", path)
        return {}
    except (OSError, ValueError) as exc:
        LOGGER.warning("人效配置读取失败（用内置默认）: %s", exc)
        return {}
    return data if isinstance(data, dict) else {}


def load(force: bool = False) -> dict[str, Any]:
    """取当前生效配置（mtime 热加载）。**永不抛异常。**"""
    global _CACHE
    try:
        stamp = CONFIG_PATH.stat().st_mtime
    except OSError:
        stamp = 0.0
    with _LOCK:
        if not force and _CACHE is not None and _CACHE[0] == stamp:
            return _CACHE[1]
        merged = _merge(DEFAULTS, _read(CONFIG_PATH))
        _apply_env(merged)
        _normalize(merged)
        _CACHE = (stamp, merged)
        return merged


def reset_cache() -> None:
    """测试/热更新用：丢缓存，下次 ``load`` 重读。"""
    global _CACHE
    with _LOCK:
        _CACHE = None


def _normalize(cfg: dict[str, Any]) -> None:
    """把数值字段强制成数字，避免配置里写了字符串导致算术崩。"""
    def _num(value: Any, fallback: float) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return fallback

    cfg["default_multiplier"] = _num(cfg.get("default_multiplier"), 10.0)
    cfg["min_elapsed_ms"] = int(_num(cfg.get("min_elapsed_ms"), 0))
    cfg["max_saved_hours"] = _num(cfg.get("max_saved_hours"), 0.0)

    multipliers = cfg.get("multipliers")
    if not isinstance(multipliers, dict):
        multipliers = {}
        cfg["multipliers"] = multipliers
    multipliers["default"] = _num(multipliers.get("default"), cfg["default_multiplier"])
    for bucket in ("by_intent", "by_endpoint", "by_skill"):
        table = multipliers.get(bucket)
        if not isinstance(table, dict):
            table = {}
        multipliers[bucket] = {
            str(key): _num(value, multipliers["default"]) for key, value in table.items()
        }

    labor = cfg.get("labor_rate")
    if not isinstance(labor, dict):
        labor = {}
        cfg["labor_rate"] = labor
    labor["default_hourly_rate"] = _num(labor.get("default_hourly_rate"), 0.0)
    rates = labor.get("rates")
    if not isinstance(rates, dict):
        rates = {}
    labor["rates"] = {
        str(key): _num(value, labor["default_hourly_rate"]) for key, value in rates.items()
    }

    for key in ("skill_whitelist", "skill_blacklist"):
        value = cfg.get(key)
        cfg[key] = [str(item) for item in value] if isinstance(value, (list, tuple)) else []


def is_enabled(cfg: dict[str, Any] | None = None) -> bool:
    return bool((cfg or load()).get("enabled", True))


def endpoint_key(endpoint: str, table: dict[str, Any]) -> tuple[str, Any] | tuple[None, None]:
    """端点匹配：精确 → 去 query/尾斜杠 → 最长键子串。返回 ``(键, 值)``。"""
    raw = str(endpoint or "").strip()
    if not raw or not table:
        return None, None
    if raw in table:
        return raw, table[raw]
    base = raw.split("?", 1)[0].split("#", 1)[0].rstrip("/") or "/"
    if base in table:
        return base, table[base]
    best: str | None = None
    for key in table:
        if key and key in raw and (best is None or len(key) > len(best)):
            best = key
    if best is not None:
        return best, table[best]
    return None, None


def multiplier_for(
    intent: str | None,
    skill: str | None,
    endpoint: str | None,
    cfg: dict[str, Any] | None = None,
) -> tuple[float, str]:
    """``(系数, 命中的键)``；键形如 ``skill:fmg-mes-oee`` / ``default``。"""
    config = cfg or load()
    table = config.get("multipliers") or {}
    skill_name = str(skill or "").strip()
    intent_name = str(intent or "").strip()

    by_skill = table.get("by_skill") or {}
    if skill_name and skill_name in by_skill:
        return float(by_skill[skill_name]), f"skill:{skill_name}"

    by_intent = table.get("by_intent") or {}
    if intent_name and intent_name in by_intent:
        return float(by_intent[intent_name]), f"intent:{intent_name}"

    key, value = endpoint_key(str(endpoint or ""), table.get("by_endpoint") or {})
    if key is not None:
        return float(value), f"endpoint:{key}"

    default = float(table.get("default") or config.get("default_multiplier") or 1.0)
    return default, "default"


def hourly_rate_for(
    intent: str | None,
    skill: str | None,
    cfg: dict[str, Any] | None = None,
) -> tuple[float, str]:
    """``(元/小时, 命中的键)``。顺序与倍率相反：先 intent，再 skill，再默认。"""
    config = cfg or load()
    labor = config.get("labor_rate") or {}
    rates = labor.get("rates") or {}
    default = float(labor.get("default_hourly_rate") or 0.0)
    intent_name = str(intent or "").strip()
    skill_name = str(skill or "").strip()

    if intent_name and intent_name in rates:
        return float(rates[intent_name]), f"intent:{intent_name}"
    if skill_name and skill_name in rates:
        return float(rates[skill_name]), f"skill:{skill_name}"
    return default, "default"


def is_skill_allowed(skill: str | None, cfg: dict[str, Any] | None = None) -> bool:
    """技能过滤：黑名单直接拒；白名单非空时只放行名单内（无技能名的会话级事件放行）。"""
    config = cfg or load()
    name = str(skill or "").strip()
    blacklist = set(config.get("skill_blacklist") or [])
    whitelist = set(config.get("skill_whitelist") or [])
    if name and name in blacklist:
        return False
    if whitelist and name:
        return name in whitelist
    return True
