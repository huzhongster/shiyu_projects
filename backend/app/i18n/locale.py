"""请求语言上下文。

约定：
- 应用语言只有 zh / en，默认 zh；
- 优先级：X-Locale 头 → Accept-Language 头 → 查询参数 ?locale=/?lang= → zh；
- LocaleMiddleware 在请求入口设置 ContextVar，服务层/序列化器统一用 get_locale() 读取。
"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Any, Literal

Locale = Literal["zh", "en"]

SUPPORTED_LOCALES: tuple[str, ...] = ("zh", "en")

_locale_var: ContextVar[str] = ContextVar("app_locale", default="zh")


def normalize_locale(raw: Any) -> str | None:
    s = str(raw or "").strip().lower().replace("_", "-")
    if not s:
        return None
    # Accept-Language 可能是 "en-US,en;q=0.9" 这种复合串
    first = s.split(",", 1)[0].split(";", 1)[0].strip()
    if first in ("en", "en-us", "en-gb", "english"):
        return "en"
    if first in ("zh", "zh-cn", "zh-tw", "zh-hans", "zh-hant", "chinese"):
        return "zh"
    return None


def resolve_locale(request: Any) -> str:
    headers = getattr(request, "headers", {}) or {}
    for name in ("x-locale", "accept-language"):
        value = headers.get(name) or headers.get(name.title())
        loc = normalize_locale(value)
        if loc:
            return loc
    query = getattr(request, "query_params", None)
    if query is not None:
        for key in ("locale", "lang"):
            loc = normalize_locale(query.get(key))
            if loc:
                return loc
    return "zh"


def get_locale() -> str:
    return _locale_var.get()


def set_locale(locale: str) -> Any:
    return _locale_var.set(normalize_locale(locale) or "zh")


def reset_locale(token: Any) -> None:
    _locale_var.reset(token)


def is_en() -> bool:
    return get_locale() == "en"
