# -*- coding: utf-8 -*-
"""core.locale —— 请求级语言上下文（中 / 英）。

## 为什么用 ContextVar 而不是给每个函数加 `lang` 参数

语言是**请求级横切关注点**：``routes/api_v1/*`` 里有 20+ 个端点，服务层
（``services/*``）又有几十个函数。把 ``lang`` 一路透传会污染所有签名，且很容易
漏传（漏传 = 那一屏文案不切换，很难发现）。

FastAPI 的每个请求在独立 task 里执行，``ContextVar`` 天然按请求隔离，
中间件里 ``set`` 一次，服务层任意深度 ``get_current_lang()`` 都能拿到。

## 口径

* 缺省 ``zh-CN``：任何没有 ``Accept-Language`` 的调用（脚本、老前端、curl）
  行为与改造前**完全一致**。
* ``en*`` 一律归一成 ``en-US``；其余未知值回落 ``zh-CN``。
* 中文仍是**唯一**的 wire 值来源（枚举、状态），只有展示文案走 ``tr()``。
"""
from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Final

ZH: Final = "zh-CN"
EN: Final = "en-US"
SUPPORTED_LANGS: Final = (ZH, EN)

DEFAULT_LANG: Final = ZH

_current_lang: ContextVar[str] = ContextVar("jac_current_lang", default=DEFAULT_LANG)


def normalize_lang(raw: object) -> str:
    """把任意语言标记归一成 ``zh-CN`` / ``en-US``。

    接受 ``en``、``en-US``、``en-GB``、``EN_us`` 等写法；``zh`` / ``zh-Hans`` /
    ``zh-TW``（本演示只有简体）都归到 ``zh-CN``。
    """
    text = str(raw or "").strip().lower()
    if not text:
        return DEFAULT_LANG
    if text.startswith("en"):
        return EN
    if text.startswith("zh"):
        return ZH
    return DEFAULT_LANG


def parse_accept_language(header: str | None) -> str:
    """解析 ``Accept-Language`` 头。

    只做「按 q 权重取第一优先语言」这一件事——POC 不需要完整 RFC 4647 匹配，
    但要能正确处理浏览器发的 ``en-US,en;q=0.9,zh-CN;q=0.8``。
    """
    raw = (header or "").strip()
    if not raw:
        return DEFAULT_LANG

    best_lang, best_q = DEFAULT_LANG, -1.0
    for part in raw.split(","):
        piece = part.strip()
        if not piece:
            continue
        tag, _, qtxt = piece.partition(";")
        tag = tag.strip().lower()
        try:
            q = float(qtxt.strip()[2:]) if qtxt.strip().lower().startswith("q=") else 1.0
        except ValueError:
            q = 1.0
        if q > best_q:
            best_lang, best_q = normalize_lang(tag), q
        if best_q >= 1.0:
            break
    return best_lang


def get_current_lang() -> str:
    """当前请求的语言（无中间件时为 ``zh-CN``）。"""
    return _current_lang.get()


def set_current_lang(lang: object) -> Token:
    """设置当前请求语言，返回 token 供 ``reset_current_lang`` 复原。"""
    return _current_lang.set(normalize_lang(lang))


def reset_current_lang(token: Token | None) -> None:
    """复原语言上下文（中间件 ``finally`` 里调用，避免跨请求串味）。"""
    if token is None:
        return
    try:
        _current_lang.reset(token)
    except ValueError:  # token 来自其它 context（如线程池）时忽略
        pass


def is_english() -> bool:
    return get_current_lang() == EN


def tr(zh: str, en: str) -> str:
    """按当前语言二选一。中文为默认，故 ``en`` 缺省可不填。"""
    return en if is_english() else zh


def language_instruction() -> str:
    """给 LLM 的语言指令（英文时才需要，中文是模型的默认行为）。

    追加在**用户消息末尾**而不是系统提示词里：``create_deep_agent`` 的系统提示词
    在进程启动时就固化了，逐请求改它需要重建 agent（很贵）。放在消息末尾同样有效，
    且不会破坏提示词缓存命中的前缀。
    """
    if not is_english():
        return ""
    return (
        "[SYSTEM LANGUAGE INSTRUCTION] "
        "The user has switched the interface to English. "
        "You MUST answer entirely in English, including analysis, tables, "
        "conclusions and recommendations. Keep identifiers, codes, point IDs, "
        "part numbers, plant names and API paths unchanged. "
        "Do NOT output any Chinese text."
    )


__all__ = [
    "ZH",
    "EN",
    "DEFAULT_LANG",
    "SUPPORTED_LANGS",
    "normalize_lang",
    "parse_accept_language",
    "get_current_lang",
    "set_current_lang",
    "reset_current_lang",
    "is_english",
    "tr",
    "language_instruction",
]
