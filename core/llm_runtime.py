# -*- coding: utf-8 -*-
"""LLM 构建与探活。

原则：
* **不缓存全局单例**给测试留口子 —— ``get_llm()`` 每次按当前配置新建，构建成本
  只是几个对象，可忽略；
* 没有 ``LLM_API_KEY`` 时**不抛异常**，返回 ``None``，由上层决定「只读路由可用、
  对话返回 503」。这样离线跑 pytest 不需要 key，服务也能起来看 ``/health``；
* 探活 ``probe_llm()`` 真正发一次最小请求，``/health?deep=1`` 用它。
"""
from __future__ import annotations

import logging
from typing import Any

from .config_manager import get_llm_config

LOGGER = logging.getLogger("mes.llm")

__all__ = ["get_llm", "llm_available", "probe_llm", "describe_llm"]


def llm_available() -> bool:
    cfg = get_llm_config()
    return bool(cfg.get("api_key") and cfg.get("model"))


def describe_llm() -> dict[str, Any]:
    """给 ``/health`` 与 ``/meta`` 的安全摘要（不含 key）。"""
    cfg = get_llm_config()
    return {
        "model": cfg.get("model"),
        "base_url": cfg.get("base_url"),
        "configured": bool(cfg.get("api_key")),
        "temperature": cfg.get("temperature"),
        "max_tokens": cfg.get("max_tokens"),
    }


def get_llm(*, streaming: bool = True) -> Any | None:
    """按配置构造 ``ChatOpenAI``；缺 key 返回 ``None``。"""
    cfg = get_llm_config()
    if not cfg.get("api_key"):
        LOGGER.warning("未配置 LLM_API_KEY，对话能力禁用")
        return None
    try:
        from langchain_openai import ChatOpenAI
    except ImportError:  # pragma: no cover - 依赖缺失
        LOGGER.exception("缺少 langchain-openai，无法启用对话")
        return None

    kwargs: dict[str, Any] = {
        "model": cfg["model"],
        "api_key": cfg["api_key"],
        "base_url": cfg.get("base_url") or None,
        "temperature": cfg.get("temperature", 0.1),
        "max_tokens": cfg.get("max_tokens") or None,
        "timeout": cfg.get("timeout_s") or 120,
        "max_retries": cfg.get("max_retries", 2),
        "streaming": streaming,
    }
    if cfg.get("stream_usage"):
        kwargs["stream_usage"] = True
    seed = cfg.get("seed")
    if seed is not None:
        kwargs["seed"] = seed
    extra_body = {}
    if cfg.get("disable_thinking"):
        # DeepSeek / 兼容 OpenAI 的推理模型用这个开关关掉思维链，提速降本。
        extra_body["thinking"] = {"type": "disabled"}
    if extra_body:
        kwargs["extra_body"] = extra_body
    kwargs = {k: v for k, v in kwargs.items() if v is not None}
    LOGGER.debug(
        "LLM 客户端构建 | model=%s | base_url=%s | temperature=%s | max_tokens=%s | "
        "timeout=%ss | stream=%s",
        kwargs.get("model"), kwargs.get("base_url"), kwargs.get("temperature"),
        kwargs.get("max_tokens"), kwargs.get("timeout"), streaming,
    )
    try:
        return ChatOpenAI(**kwargs)
    except Exception:  # pragma: no cover - 配置错误
        LOGGER.exception("构造 LLM 失败")
        return None


def probe_llm(timeout_s: int = 20) -> dict[str, Any]:
    """发一次极短的同步请求，确认 key / base_url / 网络可用。"""
    llm = get_llm(streaming=False)
    if llm is None:
        return {"ok": False, "reason": "not_configured"}
    try:
        from langchain_core.messages import HumanMessage

        result = llm.invoke([HumanMessage(content="ping")], config={"timeout": timeout_s})
        text = getattr(result, "content", "") or ""
        LOGGER.info("LLM 探活成功 | chars=%d | timeout=%ss", len(str(text)), timeout_s)
        return {"ok": True, "chars": len(str(text))}
    except Exception as exc:  # noqa: BLE001 - 探活要把任何异常变成状态
        LOGGER.warning("LLM 探活失败: %s", exc, exc_info=True)
        return {"ok": False, "reason": type(exc).__name__, "message": str(exc)[:300]}
