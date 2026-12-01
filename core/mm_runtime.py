# -*- coding: utf-8 -*-
"""core.mm_runtime —— 图片多模态理解（问答附件的「图片 → 文本」桥）。

## 为什么必须单独调一次模型

主 Agent 走的是 ``core.llm_runtime._DeepSeekTextOnlyMiddleware``，它会在**每次**
模型调用前把 ``image_url`` / ``file`` 等非文本 content block 替换成
``[非文本内容已过滤: ...]``。所以图片放进 Agent 的消息里等于直接丢掉。

正确做法是**在进入 Agent 之前**先用一次独立的视觉调用把图片读成文字，
再把这段文字当普通文本内联进 ``HumanMessage`` —— 主链路保持纯文本，
既不改中间件，也不影响工具调用与 SSE 帧格式。

## 配置

``config/llm_config.json`` 的 ``multimodal`` 段，缺省全部继承主 LLM
（同一 OpenAI 兼容端点、同一 key），可用环境变量覆盖::

    MM_ENABLED=0            关闭视觉（图片降级为「元信息 + 未解析」）
    MM_MODEL=xxx
    MM_BASE_URL=https://...
    MM_API_KEY=sk-...

## 失败语义

视觉调用可能因为模型不支持图片、超时、鉴权失败而报错。这里**不抛异常**，
返回 ``{"ok": False, "error": "..."}``，由调用方在 Prompt 里写明
「（图片解析失败：原因）」。降级后用户依然能提问，只是答复里不会引用图片内容。
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from core.attachment_runtime import mime_of

logger = logging.getLogger("jac_s800.mm")

__all__ = ["mm_config", "mm_enabled", "describe_image", "clear_cache", "PROMPT"]

_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "llm_config.json"

#: 视觉调用的固定提问模板（与用户问题解耦：先用「通用读图」拿事实，
#: 再让主 Agent 结合用户问题做推理，避免图片描述被提问带偏）。
PROMPT = """你是汽车制造质量分析助手，请仔细阅读这张图片，输出中文要点，严格按以下四段（没有内容就写「无」）：

1. 图片类型：是现场照片、检测报告截图、控制图/趋势图、表格截图、还是示意图？
2. 可见文字与数字：逐条列出你能看清的标题、字段名、数值、单位、编号（看不清的标注「模糊」）。
3. 图表/表格结构：如果是图表，说明横纵轴含义、量程、曲线走势与异常点；如果是表格，说明列名与行数。
4. 与质量相关的疑点：超差、判异、报警、异常趋势、缺失项等。

只描述图片里**确实存在**的信息，不要推测数据来源，不要编造数值。"""

#: 图片理解结果缓存：key = (sha256, 问题哈希) → (expire_at, text, model)
#: 同一张图在一次会话里可能被追问多次，重复计费没有必要。
_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_MAX = 128
_CACHE_TTL = 1800.0
_LOCK = threading.RLock()


def _coerce_bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in ("0", "false", "no", "off", "")


def mm_config() -> dict[str, Any]:
    """读 ``multimodal`` 配置：缺省继承主 LLM，环境变量优先。"""
    main: dict[str, Any] = {}
    mm: dict[str, Any] = {}
    try:
        raw = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(raw.get("llm"), dict):
            main = dict(raw["llm"])
        if isinstance(raw.get("multimodal"), dict):
            mm = dict(raw["multimodal"])
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:  # noqa: BLE001
        logger.warning("读取多模态配置失败：%s | %s", _CONFIG_PATH, e)

    cfg = {
        "enabled": _coerce_bool(mm.get("enabled"), True),
        "model": str(mm.get("model") or main.get("model") or "deepseek-v4-flash"),
        "base_url": str(mm.get("base_url") or main.get("base_url") or "https://api.deepseek.com/v1"),
        "api_key": str(mm.get("api_key") or main.get("api_key") or ""),
        "timeout_s": float(mm.get("timeout_s") or 60),
        "max_tokens": int(mm.get("max_tokens") or 800),
        "max_image_mb": float(mm.get("max_image_mb") or 5),
        "disable_thinking": _coerce_bool(mm.get("disable_thinking", True), True),
    }

    if os.environ.get("MM_ENABLED"):
        cfg["enabled"] = _coerce_bool(os.environ["MM_ENABLED"], True)
    if os.environ.get("MM_MODEL"):
        cfg["model"] = os.environ["MM_MODEL"].strip()
    if os.environ.get("MM_BASE_URL"):
        cfg["base_url"] = os.environ["MM_BASE_URL"].strip()
    if os.environ.get("MM_API_KEY"):
        cfg["api_key"] = os.environ["MM_API_KEY"].strip()
    if not cfg["api_key"]:
        cfg["api_key"] = (
            os.environ.get("LLM_API_KEY") or os.environ.get("DEEPSEEK_API_KEY") or ""
        )
    return cfg


def mm_enabled() -> bool:
    cfg = mm_config()
    return bool(cfg["enabled"] and cfg["api_key"])


def clear_cache() -> int:
    with _LOCK:
        n = len(_CACHE)
        _CACHE.clear()
        return n


def _cache_get(key: str) -> dict[str, Any] | None:
    now = time.monotonic()
    with _LOCK:
        hit = _CACHE.get(key)
        if not hit:
            return None
        expire, value = hit
        if expire <= now:
            _CACHE.pop(key, None)
            return None
        return value


def _cache_put(key: str, value: dict[str, Any]) -> None:
    with _LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)), None)
        _CACHE[key] = (time.monotonic() + _CACHE_TTL, value)


def _data_url(path: Path, mime: str) -> str:
    raw = path.read_bytes()
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def describe_image(
    path: Path | str,
    *,
    question: str = "",
    ext: str = "",
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """把一张图片读成结构化中文说明。

    Args:
        path: 图片绝对路径（调用方已做过白名单校验）。
        question: 用户本轮问题（只参与缓存键，图片描述本身走通用模板）。
        ext: 后缀（缺省取 ``path.suffix``）。

    Returns:
        ``{"ok": bool, "text": str, "model": str, "cached": bool,
        "elapsed_ms": float, "error": str|None}``
    """
    t0 = time.monotonic()
    p = Path(path)
    suffix = str(ext or p.suffix or "").lower()
    cfg = mm_config()
    result: dict[str, Any] = {
        "ok": False, "text": "", "model": cfg["model"], "cached": False,
        "elapsed_ms": 0.0, "error": None,
    }

    if not cfg["enabled"]:
        result["error"] = "多模态能力未启用（multimodal.enabled=false / MM_ENABLED=0）"
        return result
    if not cfg["api_key"]:
        result["error"] = "未配置视觉模型密钥（MM_API_KEY / LLM_API_KEY）"
        return result

    try:
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError as e:
        result["error"] = f"图片读取失败：{type(e).__name__}"
        return result

    key = f"{digest}:{hashlib.sha256((question or '').encode('utf-8')).hexdigest()[:12]}"
    cached = _cache_get(key)
    if cached:
        out = dict(cached)
        out["cached"] = True
        out["elapsed_ms"] = round((time.monotonic() - t0) * 1000, 2)
        return out

    try:
        from langchain_core.messages import HumanMessage  # 惰性导入：无 LLM 依赖也能 import 本模块
        from langchain_openai import ChatOpenAI
    except ImportError as e:  # pragma: no cover - 依赖缺失
        result["error"] = f"缺少 langchain-openai 依赖：{e}"
        return result

    extra_body: dict[str, Any] = {}
    if cfg["disable_thinking"]:
        extra_body["thinking"] = {"type": "disabled"}

    try:
        llm = ChatOpenAI(
            model=cfg["model"],
            api_key=cfg["api_key"],
            base_url=cfg["base_url"],
            temperature=0.1,
            max_tokens=int(cfg["max_tokens"]),
            timeout=float(timeout_s or cfg["timeout_s"]),
            max_retries=1,
            extra_body=extra_body or None,
        )
        message = HumanMessage(
            content=[
                {"type": "text", "text": PROMPT},
                {"type": "image_url", "image_url": {"url": _data_url(p, mime_of(suffix))}},
            ]
        )
        resp = llm.invoke([message])
    except Exception as e:  # noqa: BLE001 - 视觉调用失败一律降级
        result["error"] = f"{type(e).__name__}: {str(e)[:300]}"
        result["elapsed_ms"] = round((time.monotonic() - t0) * 1000, 2)
        logger.warning("[mm.describe] 失败 | %s | %s", p.name, result["error"])
        return result

    text = str(getattr(resp, "content", "") or "").strip()
    if not text:
        result["error"] = "视觉模型返回空内容"
        result["elapsed_ms"] = round((time.monotonic() - t0) * 1000, 2)
        return result

    out = {
        "ok": True, "text": text, "model": cfg["model"], "cached": False,
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2), "error": None,
    }
    _cache_put(key, out)
    logger.info("[mm.describe] ok | %s | %s | %.0fms", p.name, cfg["model"], out["elapsed_ms"])
    return out
